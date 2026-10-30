"""P1 Step 3：范围策略 + 审批挂起 + 编排器不喂回 LLM（ADR-004 / 审计 A0-4、A2-7）。

三条硬约束：
1. 挂了交战但范围校验器缺失/不可用 → **拒绝**（fail-closed），不是放行；
2. 高风险工具在需要审批时 → 返回 `pending_approval`，且 handler **不被执行**；
3. ExploitAgent 拿到挂起结果后，**不能**把 `pending_approval` 当观测写进 fact 喂给 LLM。
"""
from __future__ import annotations

import json

import pytest

from app.agents.exploit import ExploitAgent
from app.kernel.invoke import invoke_tool
from app.kernel.policy import ApprovalPolicy, ScopePolicy
from app.kernel.registry import register
from app.kernel.types import InvocationContext, ToolSpec

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def _isolate():
    """每个用例前后恢复注册表/策略链，避免测试之间互相污染。"""
    from app.kernel import registry
    from app.kernel.invoke import set_policies

    snapshot = dict(registry.all_specs())
    yield
    registry.clear()
    for spec in snapshot.values():
        registry.register(spec)
    set_policies(None)


# ---------------------------------------------------------------- 范围策略

async def _handler(args):
    return {"ok": True, "args": args}


async def test_scope_allows_when_no_engagement(monkeypatch):
    monkeypatch.setenv("KERNEL_SCOPE_ENABLED", "1")
    register(ToolSpec("_p_scope_ok", _handler))
    ctx = InvocationContext(user_id=1)
    out = await invoke_tool("_p_scope_ok", {"url": "https://x.test"},
                            ctx, policies=[ScopePolicy()])
    assert out["ok"] is True


async def test_scope_denies_when_engagement_but_no_checker(monkeypatch):
    """A2-7：挂了交战却没有校验器 → 拒绝，绝不能默默放行。"""
    monkeypatch.setenv("KERNEL_SCOPE_ENABLED", "1")
    register(ToolSpec("_p_scope_nochk", _handler))
    ctx = InvocationContext(user_id=1, extra={"engagement_id": 12})
    out = await invoke_tool("_p_scope_nochk", {"url": "https://x.test"},
                            ctx, policies=[ScopePolicy()])
    assert out["blocked"] is True
    assert out["rule"] == "scope.no_checker"


async def test_scope_denies_when_checker_unavailable(monkeypatch):
    monkeypatch.setenv("KERNEL_SCOPE_ENABLED", "1")

    async def unavailable(engagement_id, user_id, target):
        return None

    register(ToolSpec("_p_scope_unavail", _handler))
    ctx = InvocationContext(user_id=1, extra={"engagement_id": 12})
    out = await invoke_tool("_p_scope_unavail", {"url": "https://x.test"},
                            ctx, policies=[ScopePolicy(checker=unavailable)])
    assert out["blocked"] is True
    assert out["rule"] == "scope.checker_unavailable"


async def test_scope_denies_outside_range(monkeypatch):
    monkeypatch.setenv("KERNEL_SCOPE_ENABLED", "1")
    seen = {}

    async def checker(engagement_id, user_id, target):
        seen["args"] = (engagement_id, user_id, target)
        return False

    register(ToolSpec("_p_scope_out", _handler))
    ctx = InvocationContext(user_id=1, extra={"engagement_id": 12})
    out = await invoke_tool("_p_scope_out", {"url": "https://evil.test"},
                            ctx, policies=[ScopePolicy(checker=checker)])
    assert out["blocked"] is True
    assert out["rule"] == "scope.not_allowed"
    assert seen["args"] == (12, 1, "https://evil.test")


async def test_scope_allows_inside_range(monkeypatch):
    monkeypatch.setenv("KERNEL_SCOPE_ENABLED", "1")

    async def checker(engagement_id, user_id, target):
        return True

    register(ToolSpec("_p_scope_in", _handler))
    ctx = InvocationContext(user_id=1, extra={"engagement_id": 12})
    out = await invoke_tool("_p_scope_in", {"url": "https://app.test"},
                            ctx, policies=[ScopePolicy(checker=checker)])
    assert out["ok"] is True


async def test_scope_checker_error_fails_closed(monkeypatch):
    monkeypatch.setenv("KERNEL_SCOPE_ENABLED", "1")

    async def boom(engagement_id, user_id, target):
        raise RuntimeError("backend down")

    register(ToolSpec("_p_scope_boom", _handler))
    ctx = InvocationContext(user_id=1, extra={"engagement_id": 12})
    out = await invoke_tool("_p_scope_boom", {"url": "https://app.test"},
                            ctx, policies=[ScopePolicy(checker=boom)])
    assert out["blocked"] is True
    assert out["rule"] == "scope.checker_error"


# ---------------------------------------------------------------- 审批策略

async def test_approval_defers_high_risk_and_does_not_run(monkeypatch):
    monkeypatch.setenv("KERNEL_APPROVAL_ENABLED", "1")
    called = {"n": 0}

    async def risky(args):
        called["n"] += 1
        return {"ok": True}

    register(ToolSpec("_p_risk", risky, requires_approval=True, risk="high"))
    out = await invoke_tool("_p_risk", {}, InvocationContext(task_id="91"),
                            policies=[ApprovalPolicy()])
    assert out["pending_approval"]
    assert out["rule"] == "approval.required"
    assert called["n"] == 0


async def test_approval_allows_preapproved_action(monkeypatch):
    monkeypatch.setenv("KERNEL_APPROVAL_ENABLED", "1")
    register(ToolSpec("_p_risk2", _handler, requires_approval=True, risk="high"))
    ctx = InvocationContext(task_id="91", extra={"approved_actions": ("_p_risk2",)})
    out = await invoke_tool("_p_risk2", {}, ctx, policies=[ApprovalPolicy()])
    assert out["ok"] is True


# ---------------------------------------------------------------- 上下文透传

async def test_execute_tool_carries_engagement_from_context():
    """编排器 set_engagement 之后，execute_tool 组装的 ctx.extra 必须带上它。"""
    from app.agent.executor import execute_tool
    from app.kernel.context import reset_engagement, set_engagement
    from app.kernel.invoke import set_policies
    from app.kernel.policy import Policy
    from app.kernel.types import Decision

    seen: dict = {}

    class _Capture(Policy):
        name = "capture"

        @property
        def enabled(self) -> bool:
            return True

        async def check(self, inv):
            seen["extra"] = dict(inv.ctx.extra)
            return Decision.allow()

    register(ToolSpec("_p_ctx", _handler))
    token = set_engagement(42)
    try:
        set_policies([_Capture()])
        out = await execute_tool("_p_ctx", {"url": "https://app.test"})
    finally:
        set_policies(None)
        reset_engagement(token)

    assert out["ok"] is True
    assert seen["extra"]["engagement_id"] == 42


async def test_context_is_isolated_after_reset():
    from app.kernel.context import current_extra, reset_engagement, set_engagement

    token = set_engagement(7)
    assert current_extra()["engagement_id"] == 7
    reset_engagement(token)
    assert "engagement_id" not in current_extra()


# ---------------------------------------------------------------- 编排器不喂回 LLM

class _FakeLLM:
    def __init__(self, reply):
        self.reply = reply

    async def chat_json(self, system, prompt):
        return self.reply


class _FakeDag:
    def __init__(self):
        self.created: list[dict] = []
        self._seq = 0

    async def _call(self, method, path, json=None):
        self._seq += 1
        node = dict(json or {})
        node["version"] = 0
        node["id"] = self._seq
        self.created.append(node)
        return node

    async def claim(self, node_id):
        class R:
            claimed = True
            node = {"nodeId": node_id, "content": "试着执行命令", "status": "pending",
                    "version": 1}
            reason = None
        return R()


class _FakeFinding:
    async def create(self, payload):
        return {"id": 1}


class _RecordingBus:
    def __init__(self):
        self.events: list[dict] = []

    def emit(self, event):
        self.events.append(event)


async def test_exploit_pauses_on_pending_approval_without_feeding_llm(monkeypatch):
    # 该用例验证"暂停 + 不把结果喂回 LLM"；关掉 A8-5 自动重试，避免等待审批超时
    monkeypatch.setenv("APPROVAL_AUTO_RESUME", "0")
    bus = _RecordingBus()
    llm = _FakeLLM({"tool": "execute_code", "args": {"code": "id"}, "reasoning": "验证命令执行"})

    async def gated_tool(tool, args, user_id=0, task_id=""):
        return {"pending_approval": "91:execute_code", "rule": "approval.required",
                "reason": "execute_code 属 high 风险动作，需人工批准"}

    agent = ExploitAgent(task_id=91, user_id=1, dag=_FakeDag(), finding=_FakeFinding(),
                         llm=llm, execute_tool_fn=gated_tool, event_bus=bus)
    result = await agent.run("intent-1")

    assert result["needs_human"] is True
    assert result["executed"] is False
    assert result["approval_id"] == "91:execute_code"

    # 事件必须被发出来，前端才能弹审批
    types = [e.get("type") for e in bus.events]
    assert "approval_required" in types

    # 关键：fact 里只能有"等待审批"的门禁信息，绝不能包含工具输出/结果
    dag = agent.dag
    fact = json.loads(dag.created[0]["content"])
    assert fact["gate"] == "approval_required"
    assert "result_summary" not in fact


async def test_exploit_records_blocked_rule_without_execute():
    bus = _RecordingBus()
    llm = _FakeLLM({"tool": "http_request", "args": {"url": "https://evil.test"}, "reasoning": "x"})

    async def blocked_tool(tool, args, user_id=0, task_id=""):
        return {"blocked": True, "rule": "scope.not_allowed", "reason": "不在范围内"}

    agent = ExploitAgent(task_id=91, user_id=1, dag=_FakeDag(), finding=_FakeFinding(),
                         llm=llm, execute_tool_fn=blocked_tool, event_bus=bus)
    result = await agent.run("intent-2")

    assert result["needs_human"] is True
    assert result["rule"] == "scope.not_allowed"
    assert any(e.get("type") == "guard_blocked" for e in bus.events)
