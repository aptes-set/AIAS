"""P12-D 验收：机制库 / 攻击链 / trivy·kube-bench 工具化 / MCP 接线。

在 aias-ai 容器内执行（工具 handler 是进程内函数）：

    docker exec -w /app -e PYTHONPATH=/app aias-ai python scripts/e2e/verify_p12d.py

覆盖（docs/acceptance/matrix.json P12D-01..07）：

  P12D-01  机制库加载 + 治理四规则（trust/ttl/acl/conflict）离线判定
  P12D-02  机制检索工具：按 signal 命中 + acl 丢弃 + min_trust 过滤（真工具调用）
  P12D-03  攻击链：confirmed+evidence 的发现被串成有序链（带机制/证据/ATT&CK）
  P12D-04  负向：未确认发现 / 无证据发现不得构造攻击链（必须 ok=false）
  P12D-05  trivy 真扫描：经 engine-tools 扫 IaC 夹具，必须拿到真 findings（degraded=false 且 count>0）；
           拿不到时只能显式降级（ok=false + error=tool_degraded + reason），并标记 [DEGRADED] 不计通过
  P12D-06  kube-bench 真 CIS：非降级结果（节点内实跑 source=node-live，或回放真节点报告
           source=node-report）；拿不到时同上，显式降级且不计通过
  P12D-07  MCP 接线：真起 stdio server → 列工具 → 调用 echo；负向：shell_exec / 未配置 server 被拒
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "scripts" / "e2e" / "mcp_fixture_server.py"
IAC_FIXTURE = "/app/data/iac"
RESULTS: list[dict[str, Any]] = []
PASSED: set[str] = set()
DEGRADED: list[str] = []


def check(item: str, name: str, ok: bool, detail: Any = None) -> bool:
    RESULTS.append({"item": item, "check": name, "ok": bool(ok), "detail": detail})
    if ok:
        PASSED.add(item)
    print(f"[{'PASS' if ok else 'FAIL'}] {item} {name}" + ("" if detail is None else f" -> {detail}"))
    return ok


def degraded(item: str, name: str, detail: Any = None, semantic_ok: bool = True) -> None:
    """降级不是通过：打印 [DEGRADED]，`ok=False` 且不写进 PASSED（items_pass 不计入）。"""
    RESULTS.append({"item": item, "check": f"{name}（degraded，不计通过）", "ok": False,
                    "degraded": True, "detail": detail})
    DEGRADED.append(item)
    print(f"[DEGRADED] {item} {name} -> {detail}")
    RESULTS.append({"item": item, "check": "降级语义：ok=false + error=tool_degraded + reason 非空",
                    "ok": bool(semantic_ok), "detail": detail})
    print(f"[{'PASS' if semantic_ok else 'FAIL'}] {item} 降级语义：ok=false + error=tool_degraded + reason 非空")


async def call(tool: str, args: dict) -> dict:
    from app.kernel.registry import get_spec

    spec = get_spec(tool)
    if spec is None:
        return {"error": f"tool not registered: {tool}"}
    # 进程内直调没有 HTTP 身份：按 app.tenant 的约定显式建立 public actor
    # （default_actor_scope 不会把已有 actor/任务上下文降级成 public）。
    # 别的工具不一定需要，但这一层对无身份要求的工具是透明的。
    from app.tenant import default_actor_scope

    with default_actor_scope(purpose=f"p12d:{tool}"):
        # 不同工具的 handler 签名不同（有的只吃 args，有的带 user_id/task_id）
        try:
            return await spec.handler(args, 0, "p12d-acceptance")
        except TypeError:
            try:
                return await spec.handler(args)
            except Exception as exc:  # noqa: BLE001
                return {"error": f"{type(exc).__name__}: {exc}"}
        except Exception as exc:  # noqa: BLE001
            return {"error": f"{type(exc).__name__}: {exc}"}


# ------------------------------------------------------------------ P12D-01
def check_catalog_rules() -> None:
    from app.mechanisms.catalog import load_catalog, select_mechanisms

    mechanisms = load_catalog()
    check("P12D-01", "机制库加载（>=10 条且带治理字段）",
          len(mechanisms) >= 10 and all(m.trust_level is not None for m in mechanisms),
          {"count": len(mechanisms)})

    everything = select_mechanisms(mechanisms)
    public_cloud = select_mechanisms(mechanisms, domain="cloud")
    acme_cloud = select_mechanisms(mechanisms, domain="cloud", tenant="acme")
    trust_filtered = select_mechanisms(mechanisms, domain="cloud", min_trust=50)
    jwt = select_mechanisms(mechanisms, signal="jwt")
    conflicts = select_mechanisms(mechanisms, domain="authz")

    acl_dropped = [d for d in public_cloud["dropped"] if d["reason"] == "acl"]
    acme_acl = [d for d in acme_cloud["dropped"] if d["reason"] == "acl"]
    check("P12D-01", "治理规则：ACL 丢弃（acme 专属机制在 public 租户不可见）",
          bool(acl_dropped) and not acme_acl,
          {"public_dropped": acl_dropped, "acme_dropped": acme_cloud["dropped"]})

    web_filtered = select_mechanisms(mechanisms, domain="web", min_trust=86)
    web_all = select_mechanisms(mechanisms, domain="web")
    check("P12D-01", "治理规则：低 trust 被 min_trust 过滤",
          web_filtered["count"] < web_all["count"]
          and all(m["trust_level"] >= 86 for m in web_filtered["mechanisms"])
          and any(d["reason"] == "low_trust" for d in web_filtered["dropped"]),
          {"kept": [m["id"] for m in web_filtered["mechanisms"]],
           "all": [m["id"] for m in web_all["mechanisms"]]})

    check("P12D-01", "治理规则：冲突组标记 + 低 trust 不覆盖高 trust",
          any(c["group"] == "jwt-forgery" for c in jwt["conflicts"])
          and any(d["reason"] == "suppressed_by_trust" for d in jwt["dropped"]),
          {"conflicts": jwt["conflicts"], "dropped": jwt["dropped"]})

    from dataclasses import replace

    expired = replace(mechanisms[0], updated_at="2020-01-01T00:00:00Z", ttl_days=30)
    expired_result = select_mechanisms([expired])
    check("P12D-01", "治理规则：ttl 过期不返回",
          expired_result["count"] == 0
          and any(d["reason"] == "expired" for d in expired_result["dropped"]),
          {"dropped": expired_result["dropped"]})


# ------------------------------------------------------------------ P12D-02
async def check_lookup() -> None:
    hit = await call("mechanism_lookup", {"signal": "jwt"})
    ids = [m["id"] for m in hit.get("mechanisms") or []]
    check("P12D-02", "机制检索命中 jwt 相关机制",
          hit.get("ok") and "jwt_kid_traversal" in ids,
          {"ids": ids, "dropped": hit.get("dropped")})
    check("P12D-02", "机制检索对 public 租户丢弃 acl 受限机制",
          any(d.get("reason") == "acl" for d in hit.get("dropped") or []),
          {"dropped": [d for d in hit.get("dropped") or [] if d.get("reason") == "acl"]})
    lower = await call("mechanism_lookup", {"domain": "cloud", "min_trust": 60})
    check("P12D-02", "min_trust 过滤生效（cloud 只剩高 trust 机制）",
          all(m["trust_level"] >= 60 for m in lower.get("mechanisms") or []),
          {"kept": [m["id"] for m in lower.get("mechanisms") or []]})


# ------------------------------------------------------------------ P12D-03
CONFIRMED_FINDINGS = [
    {"id": "f1", "title": "JWT kid 目录遍历重签", "status": "confirmed",
     "evidence_ids": ["e1"], "mechanism": "jwt_kid_traversal",
     "severity": "high", "url": "http://lab/jwt/admin"},
    {"id": "f2", "title": "上传双扩展名解析绕过", "status": "confirmed",
     "evidence_ids": ["e2"], "mechanism": "upload_double_extension",
     "severity": "critical", "url": "http://lab/upload"},
]


async def check_chain() -> None:
    result = await call("attack_chain_build", {"findings": CONFIRMED_FINDINGS,
                                                "target": "http://lab-l1:18100"})
    chain = result.get("chain") or {}
    steps = chain.get("steps") or []
    check("P12D-03", "confirmed 发现被串成有序链（带机制/证据/ATT&CK）",
          result.get("ok") and len(steps) == 2
          and all(s.get("evidence_ids") and s.get("mechanism") for s in steps)
          and all(s.get("attack") for s in steps),
          {"length": chain.get("length"), "mechanisms": chain.get("mechanisms"),
           "score": chain.get("score")})
    check("P12D-03", "链里带 gaps/next_targets（可直接驱动下一步）",
          isinstance(chain.get("gaps"), list) and bool(result.get("next_targets")),
          {"gaps": chain.get("gaps"), "next_targets": result.get("next_targets")})


# ------------------------------------------------------------------ P12D-04
async def check_chain_negative() -> None:
    unconfirmed = [{"id": "f9", "title": "疑似 JWT 问题", "status": "candidate",
                    "evidence_ids": ["e9"], "mechanism": "jwt_kid_traversal"}]
    no_evidence = [{"id": "f8", "title": "已确认但没证据", "status": "confirmed",
                    "evidence_ids": []}]
    result = await call("attack_chain_build", {"findings": unconfirmed})
    second = await call("attack_chain_build", {"findings": no_evidence})
    check("P12D-04", "负向 未确认发现被拒绝（ok=false + 明确 reason）",
          result.get("ok") is False and "confirmed" in str(result.get("reason") or ""),
          {"reason": str(result.get("reason"))[:120], "rejected": result.get("rejected")})
    check("P12D-04", "负向 无 evidence_ids 的发现被拒绝",
          second.get("ok") is False
          and any("no evidence_ids" in str(r.get("reason")) for r in second.get("rejected") or []),
          {"rejected": second.get("rejected")})


# ------------------------------------------------------------------ P12D-05
async def check_trivy() -> None:
    result = await call("container_image_scan", {"target": IAC_FIXTURE, "target_type": "config"})
    degraded_flag = bool(result.get("degraded"))
    count = int(result.get("count") or 0)
    findings = result.get("findings") or []
    reason = str(result.get("reason") or "").strip()
    first = findings[0] if findings else {}
    detail = {"target": IAC_FIXTURE, "degraded": degraded_flag, "count": count,
              "by_severity": result.get("by_severity") or {},
              "first": {k: first.get(k) for k in ("id", "severity", "target", "title")},
              "reason": reason[:150]}
    if result.get("ok") is True and not degraded_flag and count > 0 and findings:
        check("P12D-05", "trivy 真扫描 IaC 夹具：非降级 + 真 findings", True, detail)
        return
    if degraded_flag and result.get("ok") is False and reason:
        semantic_ok = str(result.get("error") or "") == "tool_degraded"
        degraded("P12D-05", "trivy 未能真扫，显式降级（降级不等于通过）", detail, semantic_ok)
        return
    check("P12D-05", "trivy 结论既非真 findings 也不是合法降级（静默成功）", False, detail)


# ------------------------------------------------------------------ P12D-06
async def check_kube_bench() -> None:
    result = await call("k8s_benchmark", {})
    degraded_flag = bool(result.get("degraded"))
    count = int(result.get("count") or 0)
    counts = result.get("counts") or {}
    checks = result.get("checks") or []
    reason = str(result.get("reason") or "").strip()
    first = checks[0] if checks else {}
    detail = {"degraded": degraded_flag, "count": count,
              "fail_count": result.get("fail_count"), "counts": counts,
              "source": result.get("source"), "node": result.get("node"),
              "first": {k: first.get(k) for k in ("id", "status", "title")},
              "reason": reason[:150]}
    if result.get("ok") is True and not degraded_flag and count > 0 and (counts or checks):
        check("P12D-06", "kube-bench 真 CIS 结论：非降级（node-live / node-report）", True, detail)
        return
    if degraded_flag and result.get("ok") is False and reason:
        semantic_ok = str(result.get("error") or "") == "tool_degraded"
        degraded("P12D-06", "kube-bench 未能真跑，显式降级（降级不等于通过）", detail, semantic_ok)
        return
    check("P12D-06", "kube-bench 结论既非真 CIS 也不是合法降级", False, detail)


# ------------------------------------------------------------------ P12D-07
async def check_mcp() -> None:
    config = {
        "servers": [
            {"name": "fixture", "command": [sys.executable, str(FIXTURE)],
             "allow": ["echo", "add"], "timeout": 15},
        ]
    }
    tmp = Path(tempfile.gettempdir()) / "p12d-mcp-servers.json"
    tmp.write_text(json.dumps(config), encoding="utf-8")

    listed = await call("mcp_list_tools", {"server": "fixture", "config_path": str(tmp)})
    names = [t["name"] for t in listed.get("tools") or []]
    check("P12D-07", "MCP 起进程 + initialize + tools/list",
          listed.get("ok") and {"echo", "add", "shell_exec"} <= set(names),
          {"server": listed.get("server"), "tools": names,
           "protocol": listed.get("protocol")})

    called = await call("mcp_call", {"server": "fixture", "tool": "echo",
                                     "arguments": {"text": "p12d-mcp-ok"},
                                     "config_path": str(tmp)})
    text = json.dumps(called.get("result") or {}, ensure_ascii=False)
    check("P12D-07", "MCP tools/call 真调用成功（echo 回显）",
          called.get("ok") and "p12d-mcp-ok" in text,
          {"result": text[:160]})

    denied = await call("mcp_call", {"server": "fixture", "tool": "shell_exec",
                                     "arguments": {"cmd": "id"}, "config_path": str(tmp)})
    unknown = await call("mcp_call", {"server": "nope", "tool": "echo",
                                      "config_path": str(tmp)})
    unconfigured = await call("mcp_call", {"server": "fixture", "tool": "echo",
                                           "config_path": "/tmp/definitely-missing.json"})
    check("P12D-07", "负向 危险工具名/未配置 server/无配置 全部被策略拒绝",
          denied.get("ok") is False and unknown.get("ok") is False
          and unconfigured.get("ok") is False,
          {"shell_exec": str(denied.get("reason"))[:80],
           "unknown": str(unknown.get("reason"))[:80],
           "unconfigured": str(unconfigured.get("reason"))[:80]})
    try:
        tmp.unlink()
    except OSError:
        pass


# ---------------------------------------------------------------------- 主流程
async def main(only: str = "") -> int:
    if not only or only == "P12D-01":
        check_catalog_rules()
    if not only or only == "P12D-02":
        await check_lookup()
    if not only or only == "P12D-03":
        await check_chain()
    if not only or only == "P12D-04":
        await check_chain_negative()
    if not only or only == "P12D-05":
        await check_trivy()
    if not only or only == "P12D-06":
        await check_kube_bench()
    if not only or only == "P12D-07":
        await check_mcp()

    summary = {"pass": sum(1 for r in RESULTS if r["ok"]),
               "fail": sum(1 for r in RESULTS if not r["ok"]),
               "degraded_items": sorted(set(DEGRADED))}
    print(json.dumps({"summary": summary}, ensure_ascii=False))
    if DEGRADED:
        print(f"DEGRADED={'+'.join(sorted(set(DEGRADED)))}（降级不计通过）")
    fail = sum(1 for r in RESULTS if not r["ok"])
    print(f"FAIL={fail}")
    if only:
        print(f"[{'PASS' if only in PASSED else 'FAIL'}] {only} 汇总")
        return 0 if only in PASSED else 1
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", default="")
    args = parser.parse_args()
    sys.exit(asyncio.run(main(args.only)))
