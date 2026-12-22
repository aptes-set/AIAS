"""2A/T1 单测：熔断三修（条件 re-arm / 投影给模型 / 保留原事件）。

对应任务书 §2 的三条：
  ① 新的 channel_id / sessionId 出现时，清空相关工具的 invalid_args streak，写 circuit_rearm
  ② disabled_tools 进 reasoning context（tool/reason/streak_at_disable/rearm_hint）
  ③ tool_disabled_for_task / tool_route.excluded_by_circuit 不动（本文件回归它们）

不碰真实浏览器/后端：client 与 executor 都是内存桩，只验证 runtime 的记账与投影。
"""
from __future__ import annotations

import asyncio

from app.runtime.models import DecisionFrame, TaskContext
from app.runtime.reasoner import PAYLOAD_KEYS, build_prompt_payload
from app.runtime.service import ReasoningRuntime
from app.runtime.tool_router import ToolRouter


class _Client:
    """最小后端桩：事件、上下文、树都放内存。"""

    def __init__(self) -> None:
        self.events: list[dict] = []
        self.context: dict = {}

    async def get_task(self, task_id):
        return {"taskId": task_id, "target": "http://a.example/", "scope": {},
                "state": "running"}

    async def get_events(self, task_id, since=0):
        return {"events": list(self.events)}

    async def get_tree(self, task_id):
        return {"attempts": [], "hypotheses": [{"id": "H1", "claim": "c", "status": "open"}]}

    async def append_event(self, task_id, event_type, payload):
        self.events.append({"type": event_type, "payload": payload})
        return {"seq": len(self.events)}

    async def add_evidence(self, task_id, evidence_type, source, summary, payload=None):
        return {"id": "EV-1"}

    async def record_attempt(self, *args, **kwargs):
        return {"duplicate": False}

    async def update_target_model(self, task_id, patch):
        return {}

    async def add_hypothesis(self, task_id, claim, **kwargs):
        return {"id": "H1"}

    async def transition(self, task_id, to_state, **kwargs):
        return {"state": to_state}

    async def put_context(self, task_id, context=None, **kwargs):
        self.context = dict(context or {})
        return {"ok": True}

    async def get_context(self, task_id):
        return {"context": dict(self.context)}


class _Reasoner:
    """固定决策：只决定能力族，不决定工具（工具由 tool_name 覆盖）。"""

    last_usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}

    def __init__(self, task_id: str, capability: str = "crypto.attack"):
        self.task_id = task_id
        self.capability = capability
        self.seen: list[dict] = []

    async def decide(self, context):
        self.seen.append({
            "disabled_tools": [dict(item) for item in (context.disabled_tools or [])],
            "payload_disabled": build_prompt_payload(context).get("disabled_tools"),
        })
        return DecisionFrame(
            task_id=context.task_id, current_hypothesis="H1", claim="c",
            required_capability=self.capability, next_action="分析这段 JS 里的加密实现",
            risk="low",
        )


class _ScriptedExecutor:
    """按工具名返回预设 observation，并记录调用顺序。"""

    def __init__(self, script: dict[str, dict]) -> None:
        self.script = script
        self.calls: list[str] = []

    async def execute(self, frame, routed, tool, args, **kwargs):
        self.calls.append(tool)
        preset = self.script.get(tool)
        if preset is not None:
            return {
                "tool": tool, "ok": preset.get("ok", True), "summary": "x",
                "data": preset.get("data") or {}, "evidence_ids": [],
                "artifacts": [], "error": preset.get("error", ""),
                "hint": preset.get("hint", ""), "available": preset.get("available") or {},
                "required": preset.get("required") or [],
            }
        return {"tool": tool, "ok": False, "error": "invalid_args", "summary": "x",
                "data": {}, "evidence_ids": [], "artifacts": [],
                "hint": "必填：code_snippet", "available": {}, "required": ["code_snippet"]}


def _runtime(client, reasoner, executor):
    return ReasoningRuntime(reasoner=reasoner, router=ToolRouter(),
                            executor=executor, client=client)


def _types(client):
    return [e["type"] for e in client.events]


# --------------------------------------------------------------------------- ① re-arm

def test_pivot_open_new_channel_rearms_pivot_exec():
    client = _Client()
    reasoner = _Reasoner("t1", capability="network.pivot")
    executor = _ScriptedExecutor({
        "pivot_open": {"ok": True, "data": {"channel_id": "ch-1", "ok": True}},
    })
    runtime = _runtime(client, reasoner, executor)

    # 前 3 步：pivot_exec 一直空参 → 熔断
    for _ in range(3):
        asyncio.run(runtime.step("t1", tool_name="pivot_exec", tool_args={}))
    assert client.context.get("disabled_tools") == ["pivot_exec"]
    assert "tool_disabled_for_task" in _types(client)

    # 第 4 步：pivot_open 成功建了 channel → pivot_exec 解禁 + circuit_rearm
    asyncio.run(runtime.step("t1", tool_name="pivot_open",
                             tool_args={"session_id": "s1", "entry_url": "http://a/e",
                                        "target": "http://a/t"}))
    rearm = [e for e in client.events if e["type"] == "circuit_rearm"]
    assert rearm, _types(client)
    payload = rearm[0]["payload"]
    assert payload["tool"] == "pivot_exec"
    assert payload["reason"] == "new_channel"
    assert payload["new_id"] == "ch-1"
    assert payload["streak_cleared"] == 3
    assert payload["was_disabled"] is True
    assert client.context.get("disabled_tools") == []
    assert client.context.get("invalid_args_streak", {}).get("pivot_exec") is None

    # 第 5 步：路由里必须重新出现 pivot_exec（不再被熔断过滤）
    before = len(client.events)
    result = asyncio.run(runtime.step("t1", tool_name="pivot_exec",
                                      tool_args={"channel_id": "ch-1"}))
    route = [e for e in client.events[before:] if e["type"] == "tool_route"][-1]
    names = [c["name"] for c in route["payload"]["candidates"]]
    assert "pivot_exec" in names, names
    assert route["payload"]["excluded_by_circuit"] == []
    assert not any("disabled_after_invalid_args" in str(r)
                   for r in route["payload"]["filtered_reasons"])
    assert result["tool"] == "pivot_exec"


def test_session_create_new_session_rearms_session_family():
    client = _Client()
    reasoner = _Reasoner("t1", capability="auth.login")
    executor = _ScriptedExecutor({
        "session_create": {"ok": True, "data": {"sessionId": "sess-1", "current": "sess-1"}},
    })
    runtime = _runtime(client, reasoner, executor)

    for _ in range(3):
        asyncio.run(runtime.step("t1", tool_name="session_switch", tool_args={}))
    assert "session_switch" in (client.context.get("disabled_tools") or [])

    asyncio.run(runtime.step("t1", tool_name="session_create",
                             tool_args={"target": "http://a/", "label": "alice"}))
    rearm = [e["payload"] for e in client.events if e["type"] == "circuit_rearm"]
    names = {item["tool"] for item in rearm}
    assert "session_switch" in names
    assert all(item["reason"] == "new_session" for item in rearm)
    assert all(item["new_id"] == "sess-1" for item in rearm)
    assert client.context.get("disabled_tools") == []


def test_same_channel_twice_does_not_rearm_again():
    """同一个 channel_id 反复出现不算"新前置"——否则三振会被洗白。"""
    client = _Client()
    reasoner = _Reasoner("t1", capability="network.pivot")
    executor = _ScriptedExecutor({
        "pivot_open": {"ok": True, "data": {"channel_id": "ch-same"}},
    })
    runtime = _runtime(client, reasoner, executor)
    for _ in range(3):
        asyncio.run(runtime.step("t1", tool_name="pivot_exec", tool_args={}))
    asyncio.run(runtime.step("t1", tool_name="pivot_open", tool_args={"session_id": "s"}))
    first = len([e for e in client.events if e["type"] == "circuit_rearm"])
    assert first >= 1

    # 再熔断一次，再用**同一个** channel 尝试恢复 → 不应再解禁
    for _ in range(3):
        asyncio.run(runtime.step("t1", tool_name="pivot_exec", tool_args={}))
    assert "pivot_exec" in (client.context.get("disabled_tools") or [])
    asyncio.run(runtime.step("t1", tool_name="pivot_open", tool_args={"session_id": "s"}))
    second = len([e for e in client.events if e["type"] == "circuit_rearm"])
    assert second == first
    assert "pivot_exec" in (client.context.get("disabled_tools") or [])


def test_rearm_only_touches_related_tools():
    """session 恢复不能顺手把无关工具（analyze_crypto）也解禁。"""
    client = _Client()
    reasoner = _Reasoner("t1", capability="crypto.attack")
    executor = _ScriptedExecutor({
        "session_create": {"ok": True, "data": {"sessionId": "sess-9"}},
    })
    runtime = _runtime(client, reasoner, executor)
    for _ in range(3):
        asyncio.run(runtime.step("t1", tool_name="analyze_crypto", tool_args={}))
    assert "analyze_crypto" in (client.context.get("disabled_tools") or [])

    reasoner.capability = "auth.login"
    asyncio.run(runtime.step("t1", tool_name="session_create", tool_args={"target": "http://a/"}))
    assert "analyze_crypto" in (client.context.get("disabled_tools") or [])


# --------------------------------------------------------------------------- ② 投影

def test_disabled_tools_visible_in_reasoning_context():
    client = _Client()
    reasoner = _Reasoner("t1", capability="crypto.attack")
    runtime = _runtime(client, reasoner, _ScriptedExecutor({}))
    for _ in range(3):
        asyncio.run(runtime.step("t1", tool_name="analyze_crypto", tool_args={}))
    # 第 4 步的 context 才看得到禁用（禁用在第 3 步末尾写入）
    asyncio.run(runtime.step("t1", tool_name="decode_base64",
                             tool_args={"text": "YWJj", "encoding": "b64"}))
    last = reasoner.seen[-1]
    items = last["disabled_tools"]
    assert items and items[0]["tool"] == "analyze_crypto"
    assert items[0]["streak_at_disable"] == 3
    assert "invalid_args" in items[0]["reason"]
    assert items[0]["rearm_hint"]
    # 同一份内容必须也出现在 reasoner 的 payload 里（模型真的看得到）
    payload_items = last["payload_disabled"]
    assert payload_items and payload_items[0]["tool"] == "analyze_crypto"
    assert set(payload_items[0]) >= {"tool", "reason", "streak_at_disable", "rearm_hint"}
    assert "disabled_tools" in PAYLOAD_KEYS


def test_new_task_starts_with_empty_disabled_tools():
    client = _Client()
    reasoner = _Reasoner("t2", capability="recon.http")
    runtime = _runtime(client, reasoner, _ScriptedExecutor({}))
    asyncio.run(runtime.step("t2", tool_name="decode_base64",
                             tool_args={"text": "YWJj", "encoding": "b64"}))
    assert reasoner.seen[-1]["disabled_tools"] == []
    # 空上下文时整段不出现（不让 payload 变形）
    assert "disabled_tools" not in build_prompt_payload(
        TaskContext(task_id="t2", target="http://a.example/"))


# --------------------------------------------------------------------------- ③ 原有事件不动

def test_new_channel_id_reaches_observation_data():
    """re-arm 和参数编译都靠结构化句柄：channel_id/sessionId 必须进 data，不能只在 summary 里。

    修之前（真栈实测）：pivot_open ok=true、summary 里 JSON 带 channel_id，但
    observation.data 只有 status/url/headers/body_preview/links/forms/title，
    于是 from_observation 抽不到、re-arm 也看不到"新前置"。
    """
    from app.agent.observation import normalize

    pivot = normalize("pivot_open", {"ok": True, "channel_id": "ch-1",
                                     "session_id": "s-1", "summary": "opened"})
    assert pivot["data"]["channel_id"] == "ch-1"
    assert pivot["data"]["session_id"] == "s-1"

    session = normalize("session_create", {"ok": True, "sessionId": "sess-9",
                                           "current": "sess-9", "cookie_count": 3})
    assert session["data"]["sessionId"] == "sess-9"
    assert session["data"]["cookie_count"] == 3

    http = normalize("http_request", {"ok": True, "status_code": 200,
                                      "body_preview": "hi"})
    assert http["data"]["status"] == 200
    assert "channel_id" not in http["data"]


def test_existing_circuit_events_unchanged():
    client = _Client()
    reasoner = _Reasoner("t1", capability="crypto.attack")
    runtime = _runtime(client, reasoner, _ScriptedExecutor({}))
    for _ in range(3):
        asyncio.run(runtime.step("t1", tool_name="analyze_crypto", tool_args={}))
    disabled_events = [e for e in client.events if e["type"] == "tool_disabled_for_task"]
    assert len(disabled_events) == 1
    assert disabled_events[0]["payload"]["tool"] == "analyze_crypto"
    assert disabled_events[0]["payload"]["streak"] == 3
    route = [e for e in client.events if e["type"] == "tool_route"][-1]
    assert route["payload"]["excluded_by_circuit"] == []
    # 第 4 步：熔断已生效，tool_route 必须把"被熔断排除"单独列出来（1B 的既有字段）
    asyncio.run(runtime.step("t1", tool_name="decode_base64",
                             tool_args={"text": "YWJj", "encoding": "b64"}))
    route = [e for e in client.events if e["type"] == "tool_route"][-1]
    assert route["payload"]["excluded_by_circuit"] == ["analyze_crypto"]
