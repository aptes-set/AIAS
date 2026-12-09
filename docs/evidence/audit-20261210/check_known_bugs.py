"""审计用：已知未修 A–E 的现场证据（B 路由 / D 多步角色 / E 多会话 / __pause__ 吞掉）。

A 的证据来自生产库里的历史证据行（见 a11-sql-evidence.txt），这里只做代码侧补充。
"""
from __future__ import annotations

import json

from app.agent.manifest import all_manifests, manifest_for
from app.agent.observation import normalize
from app.runtime.models import DecisionFrame, TaskContext
from app.runtime.tool_router import ToolRouter

TASK_TARGET = "http://aias-backend:8080/auth-lab/login"


def frame(cap: str, action: str) -> DecisionFrame:
    return DecisionFrame(task_id="audit", current_hypothesis="H1", claim="x",
                         required_capability=cap, next_action=action, risk="low")


def main() -> None:
    router = ToolRouter(all_manifests())
    ctx = TaskContext(task_id="audit", target=TASK_TARGET, max_risk="critical")

    print("=== B: network.pivot 的 top-5（未建 channel 时 pivot_exec 是否仍被排进来）===")
    routed = router.route(frame("network.pivot", "从入口代理转发到内网 10.0.0.5:8080"), ctx)
    for i, item in enumerate(routed[:5], 1):
        pre = (manifest_for(item.name) or {}).get("preconditions") or {}
        print(f"  {i}. {item.name:18s} score={item.score:.3f} preconditions={pre or '{}'}")
    names = [x.name for x in routed]
    print("  pivot_exec 在路由表内:", "pivot_exec" in names)
    print("  pivot_exec 声明的 preconditions:", manifest_for("pivot_exec").get("preconditions"))
    print("  pivot_exec required:", manifest_for("pivot_exec")["input_schema"].get("required"))

    print()
    print("=== D: 多步登录的角色覆盖（auth-lab 第二步字段能否被表达）===")
    from app.agent.executor import _dispatch_session_switch  # noqa: F401  仅确认模块可导入
    roles_known = ("username", "password", "captcha")
    print("  helper PROBE_JS 能产出的角色:", roles_known)
    print("  auth-lab 第二步真实字段: email_code / captchaCode / question(select) / invite / nickname")
    missing = [f for f in ("email_code", "question", "invite", "nickname") if f not in roles_known]
    print("  无法表达的角色:", missing)

    print()
    print("=== E: 多会话（screen-login 是否只能有一个 label）===")
    from app.routers import runtime as _router_mod  # noqa: F401
    import re
    src = open("/app/app/routers/runtime.py", encoding="utf-8").read()
    hits = re.findall(r'"sessionId": "([^"]+)"', src)
    print("  runtime.py 里写死的 sessionId:", sorted(set(hits)))
    src2 = open("/app/app/agent/executor.py", encoding="utf-8").read()
    hits2 = re.findall(r'"screen-login"', src2)
    print("  executor.py 里 screen-login 出现次数:", len(hits2))

    print()
    print("=== __pause__：http_request 命中验证码时返回什么 observation ===")
    pause_result = {"__pause__": {"kind": "image", "reason": "captcha detected",
                                  "task_state": "waiting_captcha"}}
    obs = normalize("http_request", pause_result)
    print("  observation.ok      :", obs["ok"])
    print("  observation.error   :", repr(obs["error"]))
    print("  observation.data    :", json.dumps(obs["data"], ensure_ascii=False))
    print("  observation.summary :", obs["summary"][:120])
    from app.runtime.service import _attempt_status
    print("  _attempt_status     :", _attempt_status(obs), "  <-- 被记成成功证据")


if __name__ == "__main__":
    main()
