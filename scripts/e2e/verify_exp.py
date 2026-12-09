"""EXP-01..03 / DEV-03 验收：探索偏置（离线回放，不跑真 LLM）。

三个 case 都走**真实** ``app.runtime.projection.project`` / ``app.runtime.stagnation``：

    --case 1  偏置有效：同一份 observation 序列，没有 coverage 提示时最多摸到 2 个
              端点；有提示时 3 次里 ≥2 次摸到 ≥3 个端点。
    --case 2  context dump 里能看到"未探测候选"列表（真起 IDOR 靶场拿真 HTTP 观察，
              再叠加一份带 HTML/JS 的页面）。
    --case 3  同一 path 连续 10 步：每一步都能拿到有界 context，第 2 步起就有
              停滞提示，提示里给的是**具体未探测端点**，且没有任何"强制换工具"
              字段（不制造死循环）。

为什么用离线回放：验收要的是"上下文里多了什么、模型据此能走多远"，不需要一次
不确定的真 LLM 调用；出问题时能直接 diff 输入的 observation 序列。

退出码 0 = 通过。
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import pathlib
import sys
import time
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "ai-platform"))

EVIDENCE_DIR = ROOT / "docs" / "evidence" / "exp"
HOST = "127.0.0.1"
IDOR_PORT = 18182  # vuln 实例

PAGE_WITH_JS = (
    "<html><body>"
    '<a href="/api/me">me</a>'
    '<a href="/login">login</a>'
    '<script src="/static/app.js"></script>'
    '<script>fetch("/api/orders/1"); const admin = "/api/admin/users";</script>'
    "</body></html>"
)


def _load(name: str, path: pathlib.Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


harness = _load("lab_harness", ROOT / "labs" / "_harness.py")


def emit(case: str, ok: bool, expect: str, got: str, extra: dict | None = None) -> bool:
    tag = "PASS" if ok else "FAIL"
    print(f"[{tag}] {case} expect={expect} got={got}")
    for key, value in (extra or {}).items():
        print(f"      {key}={value}")
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    path = EVIDENCE_DIR / f"{case}-{stamp}-{int(time.time() * 1000) % 1000}.json"
    path.write_text(
        json.dumps(
            {"case": case, "ok": ok, "expect": expect, "got": got, "extra": extra or {}},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"      evidence={path.relative_to(ROOT).as_posix()}")
    return ok


def _observation(url: str, *, body: str = "", links: list[str] | None = None,
                 status: int = 200) -> dict:
    return {
        "tool": "http_request",
        "ok": True,
        "error": "",
        "data": {
            "status": status,
            "url": url,
            "body_preview": body,
            "links": list(links or []),
        },
    }


# --------------------------------------------------------------------------- #
# case 1：提示 → 可达端点变多
# --------------------------------------------------------------------------- #
def _pick(context: dict, last: dict, *, seeded: int) -> str:
    """极简"模型"：有未探测候选就跟候选，否则只在当前页面链接上打转。"""
    from app.runtime.projection import normalize_path

    coverage = context.get("coverage") or {}
    candidates = [item for item in coverage.get("unexplored") or [] if item]
    if not candidates:
        links = (last.get("data") or {}).get("links") or []
        normalized = [normalize_path(item) for item in links if item]
        if normalized and seeded:
            shift = seeded % len(normalized)
            normalized = normalized[shift:] + normalized[:shift]
        candidates = normalized
    return candidates[0] if candidates else ""


def _replay(*, include_coverage: bool, seeded: int) -> list[str]:
    from app.runtime.projection import project

    last = _observation(
        f"http://{HOST}:{IDOR_PORT}/", body=PAGE_WITH_JS, links=["/api/me", "/login"]
    )
    observations = [last]
    visited = ["/"]
    for _ in range(4):
        context = project(
            {"observations": observations, "budget": {"steps": len(visited)}},
            max_chars=10 ** 6,
            include_coverage=include_coverage,
        )
        nxt = _pick(context, last, seeded=seeded)
        if not nxt or nxt in visited:
            break
        visited.append(nxt)
        last = _observation(f"http://{HOST}:{IDOR_PORT}{nxt}")
        observations.append(last)
    return visited


def case1() -> bool:
    with_hint = [len(_replay(include_coverage=True, seeded=seed)) for seed in range(3)]
    without = [len(_replay(include_coverage=False, seeded=seed)) for seed in range(3)]
    ok = all(count <= 2 for count in without) and sum(
        1 for count in with_hint if count >= 3
    ) >= 2
    return emit(
        "EXP-01",
        ok,
        "无提示 ≤2 个端点；有提示 3 次里 ≥2 次 ≥3 个端点",
        f"with_hint={with_hint},without={without}",
        {"with_hint": with_hint, "without_hint": without},
    )


# --------------------------------------------------------------------------- #
# case 2：context dump 里能看到未探测候选
# --------------------------------------------------------------------------- #
def case2() -> bool:
    import httpx

    from app.runtime.projection import project

    lab = _load("lab_idor_app", ROOT / "labs" / "idor" / "app.py")
    trace: dict[str, Any] = {}
    with harness.run_lab(lambda: lab.create_app("vuln"), HOST, IDOR_PORT):
        base = f"http://{HOST}:{IDOR_PORT}"
        observations: list[dict] = [
            _observation(f"{base}/", body=PAGE_WITH_JS, links=["/api/me", "/login"])
        ]
        with httpx.Client(timeout=10.0, trust_env=False) as client:
            # 真实的 IDOR 对比序列：alice 读 bob 的订单，再让 bob 读自己的订单。
            # vuln 模式下第一步 200（越权成立），两次都是同一个 path → 触发停滞提示。
            for actor in ("alice", "bob"):
                login = client.post(f"{base}/login", json={"user": actor})
                trace[f"login_{actor}"] = login.status_code
                resp = client.get(f"{base}/api/users/bob/orders")
                trace[f"{actor}_reads_bob"] = resp.status_code
                observations.append(
                    _observation(
                        f"{base}/api/users/bob/orders",
                        body=resp.text[:2000],
                        status=resp.status_code,
                    )
                )
    context = project(
        {
            "observations": observations,
            "target": {"summary": base, "attack_surface": ["/api/admin/users"]},
            "budget": {"steps": len(observations)},
        },
        max_chars=10 ** 6,
    )
    coverage = context["coverage"]
    unexplored = coverage.get("unexplored") or []
    last_path = observations[-1]["data"]["url"].replace(f"{base}", "")
    ok = (
        bool(coverage.get("explored"))
        and bool(unexplored)
        and "/api/admin/users" in unexplored
        and (coverage.get("stagnation") or {}).get("path") == last_path
        and trace.get("alice_reads_bob") == 200
    )
    return emit(
        "EXP-02",
        ok,
        "dump 里有未探测候选 且 同一 path 触发停滞提示",
        f"explored={len(coverage.get('explored') or [])},"
        f"unexplored={len(unexplored)},"
        f"stagnation={bool(coverage.get('stagnation'))}",
        {
            **trace,
            "explored": coverage.get("explored"),
            "unexplored": unexplored,
            "stagnation_hint": (coverage.get("stagnation") or {}).get("hint"),
        },
    )


# --------------------------------------------------------------------------- #
# case 3：同一 path 连续 10 步 → 有提示、不崩、不强制
# --------------------------------------------------------------------------- #
def case3() -> bool:
    from app.runtime import stagnation
    from app.runtime.projection import project

    base = f"http://{HOST}:{IDOR_PORT}"
    observations: list[dict] = []
    violations: list[str] = []
    hints: list[str] = []
    sizes: list[int] = []
    state = stagnation.empty_state()
    for step in range(1, 11):
        observations.append(_observation(f"{base}/api/users/1/orders", body=PAGE_WITH_JS))
        context = project(
            {"observations": observations, "budget": {"steps": step, "max_steps": 2000}},
            max_chars=2000,
        )
        sizes.append(len(json.dumps(context, ensure_ascii=False)))
        if "target" not in context or "budget" not in context:
            violations.append(f"step{step}: 必需段缺失")
        coverage = context.get("coverage") or {}
        hint = (coverage.get("stagnation") or {}).get("hint") or ""
        if step >= 2 and not hint:
            violations.append(f"step{step}: 连续同 path 但没有停滞提示")
        if hint:
            hints.append(hint)
        # 停滞状态推进（拿到具体候选端点），供下一步提示使用
        state, _event = stagnation.observe(
            state, [], limit=2, unexplored=coverage.get("unexplored") or []
        )
        if any(key in context for key in ("force_tool", "switch_tool", "must_change")):
            violations.append(f"step{step}: 出现了强制换工具字段")
    final_hint = stagnation.hint_active(state, 2)
    ok = (
        not violations
        and len(hints) >= 9
        and all(size <= 2000 for size in sizes)
        and "未探测候选" in (hints[-1] if hints else "")
        and "未探测候选" in final_hint
    )
    return emit(
        "EXP-03",
        ok,
        "10 步同 path：每步有界且第 2 步起有具体未探测端点的停滞提示",
        f"hints={len(hints)},max_chars={max(sizes) if sizes else 0},"
        f"violations={len(violations)}",
        {
            "violations": violations[:5],
            "hint_first": hints[0] if hints else "",
            "hint_last": hints[-1] if hints else "",
            "stagnation_state_hint": final_hint,
        },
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
            print(f"[FAIL] EXP-0{key} crashed: {type(exc).__name__}: {exc}")
            ok = False
        failures += 0 if ok else 1
    print(f"SUMMARY cases={len(selected)} failed={failures}")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
