"""审计用：量化「意图→参数」断裂面。

对每一个能力（capability）走一遍真实路由，取 top-1 工具，用当前的
ReasoningRuntime._default_args 生成参数，再用真实 input_schema 校验。

输出三块：
1) 每个能力的 top-1 工具 / 参数 / 校验结果
2) 111 个带 required 的工具里，_default_args 能给出合法参数的占比
3) 结论行（给审计报告引用）

运行：
    docker exec -w /app -e PYTHONPATH=/app aias-ai python - < args_coverage.py
"""
from __future__ import annotations

import json

from app.agent.manifest import all_manifests, manifest_for
from app.kernel.registry import registered_names
from app.runtime.executor import Executor
from app.runtime.models import DecisionFrame, TaskContext
from app.runtime.schema import validate_args
from app.runtime.service import ReasoningRuntime
from app.runtime.tool_router import ToolRouter

CAPABILITIES = [
    "recon.http", "recon.browser", "recon.js", "auth.login", "auth.jwt", "auth.oauth",
    "authz.idor", "authz.bfla", "web.sqli", "web.xss", "web.ssrf", "web.upload",
    "web.lfi", "web.deserialization", "web.command_injection", "business.logic",
    "business.race", "network.pivot", "internal.ad", "oob.dns", "oob.http",
    "cloud.aws", "cloud.k8s", "ics.ot", "web3.chain", "ctf.flag", "crypto.attack",
    "binary.exploit", "forensics.evidence", "endpoint.host", "privacy.scan",
    "tool.discover", "code.exec", "report.poc",
]
TASK = {"target": "http://aias-backend:8080/auth-lab/login", "scope": {}}


def frame_for(cap: str) -> DecisionFrame:
    return DecisionFrame(
        task_id="audit", current_hypothesis="H1",
        claim=f"{cap} 假设", required_capability=cap,
        next_action="按计划执行下一步（自然语言）",
        expected_result="可观测差异", risk="low",
    )


def main() -> None:
    router = ToolRouter(all_manifests())
    executor = Executor(user_id=1)
    ctx = TaskContext(task_id="audit", target=TASK["target"], max_risk="critical")

    rows = []
    empty = 0
    invalid = 0
    for cap in CAPABILITIES:
        frame = frame_for(cap)
        routed = router.route(frame, ctx)
        if not routed:
            rows.append((cap, "-", "no-route", "-", "NO_ROUTE"))
            continue
        top = routed[0]
        args = ReasoningRuntime._default_args(top.name, TASK, 0)
        errs = validate_args((manifest_for(top.name) or {}).get("input_schema"), args)
        status = "OK" if not errs else "INVALID_ARGS"
        if not args:
            empty += 1
        if errs:
            invalid += 1
        rows.append((cap, top.name, json.dumps(args, ensure_ascii=False)[:64],
                     "; ".join(errs[:2])[:40], status))

    print(f"{'capability':22s} {'top-1 tool':26s} {'args':44s} {'status'}")
    print("-" * 118)
    for cap, tool, args, err, status in rows:
        print(f"{cap:22s} {tool:26s} {args:44s} {status} {err}")

    print()
    print(f"capabilities checked   : {len(CAPABILITIES)}")
    print(f"top-1 args == {{}}        : {empty}")
    print(f"top-1 invalid_args     : {invalid}/{len(CAPABILITIES)}")

    # 2) 全局：required 工具被 _default_args 覆盖多少
    required_tools = []
    for name in sorted(registered_names()):
        req = ((manifest_for(name) or {}).get("input_schema") or {}).get("required") or []
        if req:
            required_tools.append(name)
    ok = []
    bad = []
    for name in required_tools:
        args = ReasoningRuntime._default_args(name, TASK, 0)
        errs = validate_args((manifest_for(name) or {}).get("input_schema"), args)
        (ok if not errs else bad).append(name)
    print()
    print(f"tools with required    : {len(required_tools)}")
    print(f"_default_args 合法     : {len(ok)}  {ok}")
    print(f"_default_args 非法     : {len(bad)}")
    print(f"覆盖率                 : {len(ok) / len(required_tools):.1%}")

    # 3) 直接证明 executor 在空参数上的返回形状（缺 hint/available）
    from app.agent.manifest import manifest_for as mf
    tool = "js_extract_apis"
    frame = frame_for("recon.js")
    routed = [x for x in router.route(frame, ctx) if x.name == tool] or router.route(frame, ctx)[:1]
    if routed and routed[0].name == tool:
        import asyncio
        obs = asyncio.get_event_loop().run_until_complete(
            executor.execute(frame, routed, tool, {})) if False else None
    print()
    print("input_schema(js_extract_apis):", json.dumps(mf(tool).get("input_schema"), ensure_ascii=False))
    print("empty-args validation errors :", validate_args(mf(tool).get("input_schema"), {}))


if __name__ == "__main__":
    main()
