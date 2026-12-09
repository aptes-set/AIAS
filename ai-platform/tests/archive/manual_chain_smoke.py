# P10 归档（2026-12-09）：本文件断言的是已删除的旧栈 app.agents.runner（旧 pentest runner）。
# 对应能力现由 现行链路见 app/agent/planner.py + tests/manual_*.py；本目录被 tests/conftest.py 的 collect_ignore 排除收集，保留断言原文以备追溯。
"""真实闭环冒烟：规划器 → 执行 → 三元组证据 → 新事实（跑完即删）。

靶场：sx-lab-web（sentinel-net 内）。工具：`execute_tool`（走内核 → backend → 靶场）。
链路：链 1（LFI 读配置）、链 3（SSRF → 元数据 → 云凭据）。

P4-6：``SANDBOX_BACKEND=runner`` 时，实现器的 ``http_request`` 自动改走
``sandbox_http``（请求在任务沙箱里发出，出网走任务代理）；``SANDBOX_HTTP_IN_TASK=0`` 可回退。
"""
import asyncio
import json
import os

from app.agent.executor import execute_tool
from app.planner.autoplan import BREAK_HIGH, run_chain
from app.planner.loop import LoopAdvisor

BASE = "http://sx-lab-web:8080"
SANDBOX_HTTP = (
    os.getenv("SANDBOX_BACKEND", "").strip().lower() == "runner"
    and os.getenv("SANDBOX_HTTP_IN_TASK", "1").strip() != "0"
)


async def tool(name, args):
    if name == "http_request" and SANDBOX_HTTP:
        name = "sandbox_http"
    return await execute_tool(name, args, user_id=1, task_id="smoke-autoplan")


async def chain1():
    advisor = LoopAdvisor({"predicate": "can_read_file", "args": {"path": "*"}})
    advisor.add_fact("can_control_input", {"where": "/api/download", "kind": "path_or_param"})
    run = await run_chain(advisor, base_url=BASE, tool_fn=tool, max_steps=2)
    return run


async def chain3():
    advisor = LoopAdvisor({"predicate": "has_credential",
                           "args": {"principal": "*", "kind": "cloud"}})
    advisor.add_fact("can_control_input", {"where": "/api/fetch", "kind": "url"})
    advisor.add_fact("can_ssrf", {"host_port": "169.254.169.254"})
    run = await run_chain(advisor, base_url=BASE, tool_fn=tool, max_steps=2)
    return run


async def chain1_full():
    """链 1 完整：已拿到 JWT 密钥 -> 伪造会话 -> 进管理端。"""
    advisor = LoopAdvisor({"predicate": "has_session", "args": {"role": "admin"}})
    advisor.add_fact("has_secret", {"kind": "jwt_secret"})
    run = await run_chain(advisor, base_url=BASE, tool_fn=tool, max_steps=2)
    return run


async def chain2():
    advisor = LoopAdvisor({"predicate": "can_exec_cmd", "args": {"user": "*"}})
    advisor.add_fact("can_deserialize", {"ecosystem": "python"})
    run = await run_chain(advisor, base_url=BASE, tool_fn=tool, max_steps=2)
    return run


async def chain_upload():
    """上传链：登录 -> 上传落地（对照=不带会话）。"""
    advisor = LoopAdvisor({"predicate": "can_upload", "args": {"dir": "*"}})
    advisor.add_fact("can_control_input", {"where": "/upload", "kind": "file"})
    return await run_chain(advisor, base_url=BASE, tool_fn=tool, max_steps=2)


async def breakpoint_check():
    advisor = LoopAdvisor({"predicate": "has_credential",
                           "args": {"principal": "*", "kind": "cloud"}})
    advisor.add_fact("can_control_input", {"where": "/api/fetch", "kind": "url"})
    advisor.add_fact("can_ssrf", {"host_port": "169.254.169.254"})
    return await run_chain(advisor, base_url=BASE, tool_fn=tool, max_steps=1,
                           breakpoint_mode=BREAK_HIGH, approved=set())


def show(name, run):
    print(f"--- {name} ---")
    print("finished=", run.finished, "stopped_for=", run.stopped_for)
    for step in run.steps:
        print(f"  step {step.primitive}: ok={step.ok} rule={step.rule} "
              f"probe={step.probe} control={step.control}")
    print("  facts=", json.dumps([{"p": f["predicate"], "a": f["args"]}
                                  for f in run.facts], ensure_ascii=False))
    if run.next_action:
        print("  next=", (run.next_action or {}).get("primitive"),
              "|", ((run.next_action or {}).get("why") or "")[:80])


async def main():
    print("sandbox_http =", SANDBOX_HTTP, "（实现器 HTTP 调用在任务沙箱里执行）")
    run1 = await chain1_full()
    show("chain1 完整：伪造会话进后台", run1)
    # 顺便渲染报告章节，确认"链图 + 表格"能被人看懂
    from app.agents.runner import PentestRun, _build_report
    pr = PentestRun(task_id=1, user_id=1, url=BASE)
    pr.state = "completed"
    pr.stats = {"autoplan": run1.as_dict()}
    report = _build_report(pr)
    start = report.find("## 攻击链")
    print("--- 报告章节 ---")
    print(report[start:start + 1200] if start >= 0 else "（报告里没有攻击链章节）")
    show("chain1 LFI -> 读配置", await chain1())
    show("chain2 pickle -> RCE", await chain2())
    show("chain3 SSRF -> 云凭据", await chain3())
    show("上传链：登录->上传", await chain_upload())
    run = await breakpoint_check()
    print("--- breakpoint ---")
    print("stopped_for=", run.stopped_for, "steps=", len(run.steps),
          "next=", (run.next_action or {}).get("primitive"))

    # P4-6：把沙箱里的 smoke 任务清掉，避免留 24h 的临时环境
    if SANDBOX_HTTP:
        try:
            from app.sandbox.client import get_runner_client
            await get_runner_client().destroy("smoke-autoplan")
        except Exception as exc:  # noqa: BLE001
            print("cleanup sandbox task failed:", exc)


if __name__ == "__main__":
    asyncio.run(main())
