"""P4.5 上下文投影（P45-07）：有界、可裁剪、可关闭。

覆盖：
1) 超长上下文被裁剪到字符预算内（默认 4000 / env 覆盖），必需字段保留；
2) 投影只放 id + 一句话（详情懒加载），六段固定；
3) 接到 reasoner 提示构建上：默认注入，`RUNTIME_PROJECTION_ENABLED=0` 时不注入；
4) service.step 端到端把 task_context 投影进 payload。
"""
from __future__ import annotations

import asyncio
import copy
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.runtime import projection as projection_module
from app.runtime.models import RoutedTool, TaskContext
from app.runtime.projection import project
from app.runtime.reasoner import Reasoner, build_prompt_payload
from app.runtime.service import ReasoningRuntime
from app.runtime.tool_router import RouteOutcome


def _chars(value) -> int:
    return len(json.dumps(value, ensure_ascii=False, default=str))


def _huge_context() -> dict:
    return {
        "target": {
            "summary": "https://app.example " + "x" * 800,
            "tech_stack": [f"stack-{i}" * 3 for i in range(20)],
            "attack_surface": [f"/api/v1/object/{i}" for i in range(40)],
        },
        "scope": {
            "read_only": False,
            "max_risk": "high",
            "allowed_capabilities": ["authz.idor", "web.sqli"] * 8,
            "denied_domains": ["binary"] * 8,
        },
        "tree": {
            "hypotheses": [
                {"id": f"h{i}", "claim": f"假设 {i} " + "y" * 300, "status": "open",
                 "evidence_ids": ["EV-1"]}
                for i in range(30)
            ],
            "total": 30, "open": 30,
        },
        "mechanism": {f"tool_{i}": i for i in range(30)},
        "open_experiments": [
            {"id": f"exp{i}", "summary": f"实验 {i} " + "z" * 200, "status": "open",
             "secret": "should-not-leak"}
            for i in range(20)
        ],
        "recent_evidence": [
            {"id": f"EV-{i}", "type": "http_exchange", "summary": "s" * 200,
             "payload": {"body": "b" * 500}}
            for i in range(40)
        ],
        "budget": {"steps": 12, "seconds": 100, "tokens": 500,
                   "max_steps": 2000, "max_seconds": 21600, "max_tokens": 8_000_000},
    }


# --------------------------------------------------------------------------
# 1) 有界 + 必需字段
# --------------------------------------------------------------------------


def test_projection_is_trimmed_to_the_char_budget():
    context = _huge_context()
    full = project(context, max_chars=10**9)
    assert _chars(full) > 4000, "构造的上下文本来就该超预算"

    trimmed = project(context, max_chars=600)
    assert _chars(trimmed) <= 600
    assert trimmed.get("truncated") is True
    assert "target" in trimmed and "budget" in trimmed, "必需字段永远保留"


def test_required_fields_survive_even_a_tiny_budget():
    trimmed = project(_huge_context(), max_chars=300)
    assert _chars(trimmed) <= 300
    assert "target" in trimmed
    assert "budget" in trimmed
    assert trimmed["budget"]["used"]["steps"] == 12


def test_default_budget_comes_from_env(monkeypatch):
    monkeypatch.setenv("RUNTIME_PROJECTION_MAX_CHARS", "800")
    default = project(_huge_context())
    assert _chars(default) <= 800, "默认预算必须来自 RUNTIME_PROJECTION_MAX_CHARS"
    assert projection_module.projection_max_chars() == 800

    monkeypatch.setenv("RUNTIME_PROJECTION_MAX_CHARS", "5000")
    assert _chars(project(_huge_context())) <= 5000


def test_projection_is_pure_and_bounded_by_shape():
    context = _huge_context()
    snapshot = copy.deepcopy(context)

    first = project(context, max_chars=1200)
    second = project(context, max_chars=1200)

    assert first == second, "同一输入的投影必须稳定"
    assert context == snapshot, "project() 不能改输入上下文"
    assert set(first) <= set(projection_module.KEY_ORDER) | {"truncated"}


def test_projection_keeps_ids_not_details():
    result = project(_huge_context(), max_chars=10**9)
    assert set(result["recent_evidence"][-1]) == {"id", "type"}, "证据只放 id+type"
    assert "payload" not in json.dumps(result["recent_evidence"], ensure_ascii=False)
    assert all(set(item) <= {"id", "claim", "status"} for item in result["tree"]["items"])
    assert "secret" not in json.dumps(result["open_experiments"], ensure_ascii=False)


def test_six_sections_exist_with_empty_input():
    empty = project(None, max_chars=4000)
    for key in projection_module.KEY_ORDER:
        assert key in empty, key
    assert empty["open_experiments"] == [], "P5 数据不存在时留空，不编造"


# --------------------------------------------------------------------------
# 2) 接到 reasoner 提示构建上（可开关）
# --------------------------------------------------------------------------


def _context_with_projection() -> TaskContext:
    return TaskContext(
        task_id="t1", target="https://app.example", user_intent="找越权",
        scope={"read_only": False, "max_risk": "high"}, budget={"steps": 1},
        evidence_digest=[{"id": "EV-1", "type": "http_exchange", "tool": "http_request",
                          "summary": "200 vs 403"}],
        projection=project(_huge_context(), max_chars=4000),
    )


def test_projection_is_injected_by_default():
    payload = build_prompt_payload(_context_with_projection())
    assert "projection" in payload
    assert payload["projection"]["target"], "投影至少要有 target 摘要"
    assert set(payload["projection"]) >= {"target", "tree", "mechanism",
                                          "open_experiments", "recent_evidence", "budget"}


def test_projection_can_be_switched_off(monkeypatch):
    monkeypatch.setenv("RUNTIME_PROJECTION_ENABLED", "0")
    payload = build_prompt_payload(_context_with_projection())
    assert "projection" not in payload, "关掉开关后不得注入投影段"


# --------------------------------------------------------------------------
# 3) service.step 端到端
# --------------------------------------------------------------------------


class FakeLLM:
    def __init__(self):
        self.available = True
        self.calls: list[dict] = []

    async def chat_json(self, system_prompt: str, user_payload: dict) -> dict:
        self.calls.append({
            "system": system_prompt,
            "payload": json.loads(json.dumps(user_payload, ensure_ascii=False, default=str)),
        })
        return {
            "current_hypothesis": "h1",
            "claim": "越权验证",
            "required_capability": "authz.idor",
            "next_action": f"对照第 {len(self.calls)} 组响应",
            "decision": "continue",
        }


class FakeRouter:
    def route_detailed(self, frame, context, history=None, exclude=None, **_kwargs):
        return RouteOutcome(tools=[RoutedTool(name="http_request", score=1.0)],
                            filtered_reasons=[])


class FakeExecutor:
    async def execute(self, frame, routed, tool_name, args, approved=None, available=None, **_kwargs):
        return {"tool": tool_name, "ok": True, "summary": "HTTP 200",
                "data": {}, "verified": False, "evidence_ids": [], "artifacts": []}


class FakeClient:
    def __init__(self):
        self.task = {"taskId": "t1", "target": "https://app.example",
                     "state": "running", "scope": {"max_risk": "high"}}
        self.tree = {
            "hypotheses": [
                {"id": f"h{i}", "claim": "候选越权点 " + "c" * 300, "status": "open",
                 "confidence": 0.5, "failure_count": 0}
                for i in range(12)
            ],
            "attempts": [],
            "target": {"tech_stack": ["nginx"] * 10,
                       "attack_surface": [f"/api/{i}" for i in range(20)]},
        }
        self.events = [{"seq": 1, "type": "evidence",
                        "payload": {"id": "EV-1", "type": "http_exchange",
                                    "source": "http_request", "summary": "200 vs 403"}}]
        self.appended: list[dict] = []
        self.state = {"steps": 0, "seconds_spent": 0, "tokens_spent": 0, "context": {}}

    async def get_task(self, task_id):
        return dict(self.task)

    async def get_events(self, task_id, since=0):
        return {"events": list(self.events)}

    async def get_tree(self, task_id):
        return json.loads(json.dumps(self.tree))

    async def append_event(self, task_id, event_type, payload):
        record = {"type": event_type, "payload": payload}
        self.appended.append(record)
        self.events.append(record)
        return {"seq": len(self.appended)}

    async def add_evidence(self, task_id, evidence_type, source, summary, payload=None):
        return {"id": "EV-NEW-1", "type": evidence_type, "source": source,
                "summary": summary}

    async def update_target_model(self, task_id, patch):
        return {"target": patch}

    async def add_hypothesis(self, task_id, claim, **kwargs):
        return {"id": "hx", "claim": claim, **kwargs}

    async def record_attempt(self, *args, **kwargs):
        return {"duplicate": False}

    async def verify_hypothesis(self, *args, **kwargs):
        return {"id": "f1"}

    async def transition(self, task_id, to_state, **kwargs):
        return {"state": to_state}

    async def get_context(self, task_id):
        return json.loads(json.dumps(self.state))

    async def put_context(self, task_id, *, context=None, steps=None,
                          seconds_spent=None, tokens_spent=None):
        if context is not None:
            self.state["context"] = json.loads(json.dumps(context))
        return json.loads(json.dumps(self.state))


def _runtime(client, llm) -> ReasoningRuntime:
    return ReasoningRuntime(reasoner=Reasoner(llm), router=FakeRouter(),
                            executor=FakeExecutor(), client=client)


def test_service_step_injects_a_bounded_projection():
    client = FakeClient()
    llm = FakeLLM()
    runtime = _runtime(client, llm)

    asyncio.run(runtime.step("t1"))

    payload = llm.calls[-1]["payload"]
    assert "projection" in payload
    projection = payload["projection"]
    assert _chars(projection) <= projection_module.DEFAULT_MAX_CHARS
    assert projection["target"]["summary"].startswith("https://app.example")
    assert projection["tree"]["items"], "假设摘要必须带 id + 一句话"
    assert all("c" * 300 not in item["claim"] for item in projection["tree"]["items"])
    assert projection["recent_evidence"][-1]["id"] == "EV-1"


def test_service_respects_the_projection_switch(monkeypatch):
    monkeypatch.setenv("RUNTIME_PROJECTION_ENABLED", "0")
    client = FakeClient()
    llm = FakeLLM()
    runtime = _runtime(client, llm)

    asyncio.run(runtime.step("t1"))

    assert "projection" not in llm.calls[-1]["payload"]
