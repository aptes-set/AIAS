"""TREE-01..TREE-03 验收：结论回注任务树（IDOR 靶场，真 HTTP）。

等价于一次"10 步扫描"的判据序列（不需要真 LLM）：

     1  GET  /health                         （vuln，起步）
     2  POST /login alice                     （建立 A 身份）
     3  POST /login bob                       （建立 B 身份）
     4  GET  /api/me  as alice                 （身份基线）
     5  GET  /api/users/bob/orders  as alice   （越权读取）
     6  GET  /api/users/alice/orders as bob    （反向越权）
     7  compare(alice,bob) on vuln            → confirmed ⇒ 边 status=confirmed（带 evidence_ids）
     8  GET  /api/admin/users as alice         （垂直越权面）
     9  compare(alice,bob) on /api/admin/users → refuted ⇒ 假设 dead + pivot 边
    10  safe 实例 compare(alice,bob)          → refuted ⇒ dead + pivot（safe 必须挡住）

然后断言：

* task_tree 里 ≥1 条边是**判定生成的**（不是预置的），且带 ``evidence_ids``；
* 用 ``projection.project`` 生成的下一步 decision context 里能看到这条边；
* 手工造一个"没有 evidence 的 confirmed 结论" → 被拒（``edge_without_evidence``），
  树不变。

证据 id 直接取 ``compare()`` 记录的真实响应 sha256（可复核、可重放），不编造。

    --case 1  10 步序列 → 边 + 目标模型 + context 可见
    --case 2  负向：无证据结论被拒
    --case 3  safe 实例：结论必须是 refuted（否则"证伪"没有说服力）

退出码 0 = 通过。
"""
from __future__ import annotations

import argparse
import asyncio
import importlib.util
import json
import pathlib
import sys
import time
from typing import Any

import httpx

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "ai-platform"))

HOST = "127.0.0.1"
PORT_SAFE = 18181
PORT_VULN = 18182
EVIDENCE_DIR = ROOT / "docs" / "evidence" / "tree"


def _load(name: str, path: pathlib.Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


harness = _load("lab_harness", ROOT / "labs" / "_harness.py")
lab = _load("lab_idor_app", ROOT / "labs" / "idor" / "app.py")


def emit(case: str, ok: bool, expect: str, got: str, extra: dict | None = None) -> bool:
    print(f"[{'PASS' if ok else 'FAIL'}] {case} expect={expect} got={got}")
    for key, value in (extra or {}).items():
        print(f"      {key}={value}")
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    path = EVIDENCE_DIR / f"{case}-{stamp}-{int(time.time() * 1000) % 1000}.json"
    path.write_text(
        json.dumps({"case": case, "ok": ok, "expect": expect, "got": got,
                    "extra": extra or {}},
                   ensure_ascii=False, indent=2, default=str),
        encoding="utf-8",
    )
    print(f"      evidence={path.relative_to(ROOT).as_posix()}")
    return ok


def _session_cookies(base: str, user: str) -> dict:
    with httpx.Client(timeout=10.0, trust_env=False) as client:
        resp = client.post(f"{base}/login", json={"user": user})
        resp.raise_for_status()
        return dict(resp.cookies)


def _evidence_ids(result: dict) -> list[str]:
    """把 compare() 记录的真实响应 sha256 当成证据 id（去掉前缀，稳定可复核）。"""
    ids: list[str] = []
    for item in (result.get("evidence") or {}).get("requests") or []:
        digest = str(item.get("sha256") or "")
        if digest.startswith("sha256:"):
            digest = digest[len("sha256:"):]
        if digest and digest not in ids:
            ids.append(f"http:{digest[:16]}")
    return ids


def _empty_tree() -> dict:
    return {
        "hypotheses": [
            {"id": "h-idor", "claim": "alice 能读 bob 的订单（对象级越权）", "status": "open"},
            {"id": "h-bfla", "claim": "普通用户能读 /api/admin/users（功能级越权）", "status": "open"},
            {"id": "h-safe", "claim": "safe 模式应当挡住跨用户读取", "status": "open"},
        ],
        "target_model": {"endpoints": [], "actors": []},
        "edges": [],
    }


async def _scan_sequence() -> dict[str, Any]:
    """真跑 10 步（vuln + safe 两个实例），把判定回注成树。"""
    from app.runtime import tree_feedback as tf
    from app.runtime.authz_compare import DictResolver, compare

    tree = _empty_tree()
    steps: list[dict[str, Any]] = []
    verdicts: dict[str, Any] = {}

    # ---------------- vuln 实例（1..9 步） ----------------
    with harness.run_lab(lambda: lab.create_app("vuln"), HOST, PORT_VULN):
        base = f"http://{HOST}:{PORT_VULN}"
        with httpx.Client(timeout=10.0, trust_env=False) as client:
            steps.append({"step": 1, "what": "GET /health",
                          "status": client.get(f"{base}/health").status_code})
        alice = _session_cookies(base, "alice")
        steps.append({"step": 2, "what": "POST /login alice", "cookies": sorted(alice)})
        bob = _session_cookies(base, "bob")
        steps.append({"step": 3, "what": "POST /login bob", "cookies": sorted(bob)})

        with httpx.Client(timeout=10.0, trust_env=False, cookies=alice) as client:
            me = client.get(f"{base}/api/me")
            steps.append({"step": 4, "what": "GET /api/me (alice)", "status": me.status_code,
                          "body": me.text[:120]})
            leak = client.get(f"{base}/api/users/bob/orders")
            steps.append({"step": 5, "what": "GET /api/users/bob/orders (alice)",
                          "status": leak.status_code, "body": leak.text[:160]})
        with httpx.Client(timeout=10.0, trust_env=False, cookies=bob) as client:
            reverse = client.get(f"{base}/api/users/alice/orders")
            steps.append({"step": 6, "what": "GET /api/users/alice/orders (bob)",
                          "status": reverse.status_code, "body": reverse.text[:160]})

        resolver = DictResolver({"alice": {"cookies": alice}, "bob": {"cookies": bob}})
        idor = await compare(
            f"{base}/api/users/bob/orders",
            label_a="alice", label_b="bob",
            reverse_url=f"{base}/api/users/alice/orders",
            identity_url="/api/me",
            resolver=resolver,
        )
        steps.append({"step": 7, "what": "compare(alice,bob) on /api/users/bob/orders",
                      "verdict": idor["verdict"], "reason": idor["detail"]["reason"]})
        verdicts["idor"] = idor
        feedback = tf.apply_verdict(
            tree, idor, hypothesis_id="h-idor",
            evidence_ids=_evidence_ids(idor),
            target="/api/users/bob/orders", endpoint="/api/users/bob/orders",
            actor="bob", step=7,
        )
        tree = feedback["tree"]

        with httpx.Client(timeout=10.0, trust_env=False, cookies=alice) as client:
            admin = client.get(f"{base}/api/admin/users")
            steps.append({"step": 8, "what": "GET /api/admin/users (alice)",
                          "status": admin.status_code})
        bfla = await compare(
            f"{base}/api/admin/users",
            label_a="alice", label_b="bob",
            identity_url="/api/me",
            resolver=resolver,
        )
        steps.append({"step": 9, "what": "compare(alice,bob) on /api/admin/users",
                      "verdict": bfla["verdict"], "reason": bfla["detail"]["reason"]})
        verdicts["bfla"] = bfla
        tree = tf.apply_verdict(
            tree, bfla, hypothesis_id="h-bfla", target="/api/admin/users",
            evidence_ids=_evidence_ids(bfla),
            endpoint="/api/admin/users", actor="admin", step=9,
            reason=bfla["detail"]["reason"],
        )["tree"]

    # ---------------- safe 实例（第 10 步） ----------------
    with harness.run_lab(lambda: lab.create_app("safe"), HOST, PORT_SAFE):
        base = f"http://{HOST}:{PORT_SAFE}"
        alice = _session_cookies(base, "alice")
        bob = _session_cookies(base, "bob")
        safe = await compare(
            f"{base}/api/users/bob/orders",
            label_a="alice", label_b="bob",
            reverse_url=f"{base}/api/users/alice/orders",
            identity_url="/api/me",
            resolver=DictResolver({"alice": {"cookies": alice}, "bob": {"cookies": bob}}),
        )
        steps.append({"step": 10, "what": "compare(alice,bob) on safe /api/users/bob/orders",
                      "verdict": safe["verdict"], "reason": safe["detail"]["reason"]})
        verdicts["safe"] = safe
        tree = tf.apply_verdict(
            tree, safe, hypothesis_id="h-safe", target=f"{base}/api/users/bob/orders",
            evidence_ids=_evidence_ids(safe),
            step=10, reason=safe["detail"]["reason"],
        )["tree"]

    return {"tree": tree, "steps": steps, "verdicts": verdicts}


def case1() -> bool:
    from app.runtime import tree_feedback as tf
    from app.runtime.projection import project

    outcome = asyncio.run(_scan_sequence())
    tree = outcome["tree"]
    edges = [edge for edge in tree.get("edges") or [] if edge.get("evidence_ids")]
    context = project({"tree": tree, "budget": {"steps": 10}}, max_chars=10 ** 6)
    visible = context["tree"].get("edges") or []

    confirmed_edges = [edge for edge in edges if edge["status"] == tf.STATUS_CONFIRMED]
    dead_edges = [edge for edge in edges if edge["status"] == tf.STATUS_DEAD]
    ok = (
        outcome["verdicts"]["idor"]["verdict"] == "confirmed"
        and outcome["verdicts"]["bfla"]["verdict"] == "confirmed"
        and outcome["verdicts"]["safe"]["verdict"] == "refuted"
        and len(edges) >= 1
        and len(confirmed_edges) >= 1
        and len(dead_edges) >= 1
        and bool(visible)
        and not any(edge.get("preset") for edge in edges)
    )
    # 说明：bfla 在 vuln 模式下 alice 与 bob 都能读 admin 列表 → 判据是 confirmed
    return emit(
        "TREE-01",
        ok,
        "判定生成的边 ≥1 条且带 evidence_ids；context 可见；refuted 变 dead",
        f"edges={len(edges)},confirmed={len(confirmed_edges)},dead={len(dead_edges)},"
        f"context_edges={len(visible)},verdicts="
        f"{ {k: v['verdict'] for k, v in outcome['verdicts'].items()} }",
        {
            "steps": outcome["steps"],
            "edges": edges,
            "context_tree_edges": visible,
            "target_model": tree.get("target_model"),
        },
    )


def case2() -> bool:
    from app.runtime import tree_feedback as tf

    tree = _empty_tree()
    before = json.dumps(tree, sort_keys=True, ensure_ascii=False)
    result = tf.apply_verdict(
        tree, {"verdict": "confirmed"},
        hypothesis_id="h-idor", target="/api/users/bob/orders",
    )
    after = json.dumps(tree, sort_keys=True, ensure_ascii=False)
    ok = (
        result["rejected"] is True
        and result["reason"] == tf.REASON_NO_EVIDENCE
        and result["edge"] is None
        and before == after
        and not result["tree"].get("edges")
    )
    return emit(
        "TREE-02",
        ok,
        "无 evidence 的结论被拒（edge_without_evidence）且树不变",
        f"rejected={result['rejected']},reason={result['reason']},"
        f"edge={result['edge']}",
        {"tree_unchanged": before == after},
    )


def case3() -> bool:
    """safe 实例的判定必须是 refuted —— 证伪链路要有对照，否则"confirmed"不可信。"""
    outcome = asyncio.run(_scan_sequence())
    safe = outcome["verdicts"]["safe"]
    edges = [edge for edge in outcome["tree"].get("edges") or []
             if edge["status"] == "dead"]
    safe_edge = next((edge for edge in edges if "h-safe" == edge.get("from")), None)
    ok = (
        safe["verdict"] == "refuted"
        and safe_edge is not None
        and bool(safe_edge.get("evidence_ids"))
        and safe_edge["relation"] == "pivot"
    )
    return emit(
        "TREE-03",
        ok,
        "safe 靶场判 refuted 且落 pivot 边（带证据与原因）",
        f"verdict={safe['verdict']},pivot_edges={len(edges)},"
        f"safe_edge={'yes' if safe_edge else 'no'}",
        {"reason": safe_edge.get("reason") if safe_edge else "",
         "evidence_ids": safe_edge.get("evidence_ids") if safe_edge else []},
    )


CASES = {"1": case1, "2": case2, "3": case3}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", choices=sorted(CASES), default=None)
    parser.add_argument("--all", action="store_true")
    args = parser.parse_args()
    if not args.all and not args.case:
        parser.error("pass --case N or --all")
    selected = sorted(CASES) if args.all else [args.case]
    failures = 0
    for key in selected:
        try:
            ok = CASES[key]()
        except Exception as exc:  # noqa: BLE001
            print(f"[FAIL] TREE-0{key} crashed: {type(exc).__name__}: {exc}")
            ok = False
        failures += 0 if ok else 1
    print(f"SUMMARY cases={len(selected)} failed={failures}")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
