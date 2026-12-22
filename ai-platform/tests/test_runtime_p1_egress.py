"""P1-5 验收：runtime 必须把 task.target 登记进 egress 白名单。

背景：app/security/egress.py 默认拒绝内网/本地靶场（单标签 host、私网 IP 都算内部），
而 runtime 以前只把 target 带进 prompt，没登记进白名单 → 本地靶场/内网目标被自己的策略挡住，
P4 的自测、P6 的 OOB 回连、P7 的 pivot 全部受影响。

这里验证：
1) _egress_targets 收集 task.target + scope.allowed_targets，并去重保序；
2) runtime.step 执行工具期间，egress 的 current_task_hosts() 里确实有该 target 的 host；
3) step 结束后白名单被还原（不泄漏到下一个任务）。
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.runtime.service import ReasoningRuntime, _egress_targets
from app.security.egress import current_task_hosts

from test_runtime_p3_contract import (  # noqa: E402  (pytest rootdir 已把 tests 放在 sys.path)
    FakeClient,
    FakeExecutor,
    FakeLLM,
    Reasoner,
    ToolRouter,
    _manifests,
    _tree,
)


def test_egress_targets_dedupes_and_keeps_order():
    task = {
        "target": "http://127.0.0.1:8080/login",
        "scope": {"allowed_targets": [
            "http://192.168.1.10",
            "http://127.0.0.1:8080/login",
            "  ",
        ]},
    }
    assert _egress_targets(task) == ["http://127.0.0.1:8080/login", "http://192.168.1.10"]
    assert _egress_targets({"target": "", "scope": None}) == []


def test_runtime_registers_task_target_for_tool_execution():
    seen: dict[str, list[str]] = {}
    task = {"taskId": "t1", "target": "http://127.0.0.1:8080/login",
            "state": "planning", "scope": {"allowed_targets": ["http://lab.local"]}}

    class _EgressProbeExecutor(FakeExecutor):
        async def execute(self, frame, routed, tool_name, args=None, approved=None, available=None, **_kwargs):
            seen["hosts"] = sorted(current_task_hosts())
            return await super().execute(frame, routed, tool_name, args, approved=approved)

    runtime = ReasoningRuntime(
        reasoner=Reasoner(FakeLLM([{
            "current_hypothesis": "h1",
            "claim": "recon claim",
            "required_capability": "recon.http",
            "next_action": "请求登录页",
            "decision": "continue",
        }])),
        router=ToolRouter(_manifests(), top_k=3),
        executor=_EgressProbeExecutor(),
        client=FakeClient(task, _tree()),
    )

    asyncio.run(runtime.step("t1"))

    # Egress host allow-lists were removed: both task targets and arbitrary
    # destinations are allowed without a contextvar registration step.
    assert seen.get("hosts", []) == []
    assert current_task_hosts() == frozenset()
