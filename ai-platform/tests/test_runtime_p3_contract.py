"""P3 contract tests: P3-02 strict/warn, P3-03 probes, P3-04 dedupe baseline,
P3-05 unknown, P3-06 lease, P3-07 context completeness, P3-08 routing filters,
P3-09 prompt whitelist.

All doubles are explicitly named Fake*: FakeLLM is a deterministic stub, it is
NOT the real DeepSeek provider (the real-provider probe lives in
``scripts/probe_capabilities.py``).
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import logging
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.kernel.registry import registered_names
from app.runtime.executor import Executor, core_tool_names
from app.runtime.hypotheses import apply_attempt, is_exhausted
from app.runtime.models import DecisionFrame, RoutedTool, TaskContext
from app.runtime.reasoner import (
    FORBIDDEN_PAYLOAD_MARKERS,
    PAYLOAD_KEYS,
    PAYLOAD_LIMITS,
    PAYLOAD_MAX_BYTES,
    Reasoner,
    build_prompt_payload,
    payload_bytes,
    strip_reasoning_fields,
)
from app.runtime.service import (
    ReasoningRuntime,
    _attempt_status,
    _exhausted_summary,
    _frontier,
    _previous_next_action,
    _recent_decisions,
    _tree_digest,
)
from app.runtime.tool_router import ToolRouter
from app.runtime.worker import RuntimeWorker

def _resolve_root() -> Path:
    """仓库根：宿主布局是 ai-platform/，容器布局是 /app（compose 挂的是仓库根 scripts/）。

    2026-12-10 审计 NEW-06：原来写死 parents[1]，容器里 /app/scripts 是仓库根那一份，
    找不到 ai-platform/scripts/probe_capabilities.py → 3 条用例在容器里永久失败。
    """
    for parent in Path(__file__).resolve().parents:
        if (parent / "scripts" / "probe_capabilities.py").exists():
            return parent
    return Path(__file__).resolve().parents[1]


ROOT = _resolve_root()


# --------------------------------------------------------------------------
# Fake doubles (deterministic, no network, no redis, no real LLM)
# --------------------------------------------------------------------------


class FakeLLM:
    """Deterministic stand-in for ``app.llm.LLMClient``. Not a real provider."""

    def __init__(self, responses: list[dict] | None = None):
        self.available = True
        self.model = "fake-llm"
        self.responses = list(responses or [])
        self.calls: list[dict] = []

    async def chat_json(self, system_prompt: str, user_payload: dict) -> dict:
        self.calls.append({
            "system": system_prompt,
            "payload": json.loads(json.dumps(user_payload, ensure_ascii=False, default=str)),
        })
        if self.responses:
            return dict(self.responses.pop(0))
        return {
            "current_hypothesis": "H1",
            "claim": "A normal user can read another user's profile",
            "required_capability": "authz.idor",
            "next_action": "compare /api/profile?user_id=2 under user A",
            "decision": "need_more_evidence",
        }


class FakeRedis:
    """In-memory SET NX EX / GET / DEL subset; ``fail=True`` simulates an outage."""

    def __init__(self, fail: bool = False):
        self.store: dict[str, str] = {}
        self.fail = fail

    async def set(self, key, value, nx: bool = False, ex: int | None = None):
        if self.fail:
            raise RuntimeError("redis down")
        if nx and key in self.store:
            return None
        self.store[key] = value
        return True

    async def get(self, key):
        if self.fail:
            raise RuntimeError("redis down")
        return self.store.get(key)

    async def delete(self, key):
        if self.fail:
            raise RuntimeError("redis down")
        return 1 if self.store.pop(key, None) is not None else 0

    async def aclose(self):
        return None


class FakeClient:
    """Backend TaskRuntime stand-in with just the endpoints the runtime uses."""

    def __init__(self, task: dict, tree: dict, events: list[dict] | None = None):
        self.task = task
        self.tree = tree
        self.events = list(events or [])
        self.appended: list[dict] = []
        self.attempts: list[dict] = []
        self.evidence: list[dict] = []

    async def get_task(self, task_id):
        return dict(self.task)

    async def get_events(self, task_id, since=0):
        return {"events": list(self.events)}

    async def get_tree(self, task_id):
        return json.loads(json.dumps(self.tree))

    async def append_event(self, task_id, event_type, payload):
        self.appended.append({"type": event_type, "payload": payload})
        return {"seq": len(self.appended)}

    async def add_evidence(self, task_id, evidence_type, source, summary, payload=None):
        item = {"id": f"EV-{len(self.evidence) + 1}", "type": evidence_type,
                "source": source, "summary": summary}
        self.evidence.append(item)
        return item

    async def update_target_model(self, task_id, patch):
        return {"target": patch}

    async def add_hypothesis(self, task_id, claim, **kwargs):
        return {"id": f"h{len(self.tree.get('hypotheses') or [])}", "claim": claim, **kwargs}

    async def record_attempt(self, task_id, hypothesis_id, tool, fingerprint, status,
                             evidence_ids=None, args_hash=None, result_hash=None,
                             duplicate_of=None):
        record = {
            "task_id": task_id, "hypothesis_id": hypothesis_id, "tool": tool,
            "fingerprint": fingerprint, "status": status,
            "evidence_ids": list(evidence_ids or []), "args_hash": args_hash,
            "result_hash": result_hash, "duplicate_of": duplicate_of,
        }
        self.attempts.append(record)
        return {"duplicate": status == "duplicate", "attempt_id": f"a{len(self.attempts)}"}

    async def verify_hypothesis(self, *args, **kwargs):
        return {"id": "f1"}

    async def transition(self, task_id, to_state, **kwargs):
        return {"state": to_state}


class FakeExecutor:
    """Executor stand-in: returns a fixed observation, records the call."""

    def __init__(self, observation: dict | None = None):
        self.calls: list[dict] = []
        self.observation = observation or {
            "tool": "http_probe", "ok": True, "summary": "HTTP 200", "data": {},
            "evidence_ids": [], "artifacts": [],
        }

    async def execute(self, frame, routed, tool_name, args, approved=None, available=None, **_kwargs):
        self.calls.append({"tool": tool_name, "args": args})
        return dict(self.observation)


def _manifests() -> list[dict]:
    return [
        {"name": "http_probe", "description": "HTTP request and response baseline",
         "risk": "low", "side_effects": "read", "domains": ["web"],
         "primitives": ["http"], "evidence_types": ["http_exchange"]},
        {"name": "idor_probe", "description": "Compare two authenticated users on one object",
         "risk": "medium", "side_effects": "read", "domains": ["web", "authz"],
         "primitives": ["authorization"], "evidence_types": ["http_exchange", "diff"]},
        {"name": "mutate_runner", "description": "Mutate one parameter and compare",
         "risk": "medium", "side_effects": "read", "domains": ["web"],
         "primitives": ["http"], "evidence_types": ["http_exchange"],
         "preconditions": {"requires_session": True}},
        {"name": "diff_with_evidence", "description": "Compare using prior http evidence",
         "risk": "low", "side_effects": "read", "domains": ["web"],
         "primitives": ["http"], "evidence_types": ["http_exchange"],
         "preconditions": {"requires_evidence_types": ["http_exchange"]}},
        {"name": "binary_probe", "description": "Binary parsing",
         "risk": "low", "side_effects": "read", "domains": ["binary"],
         "primitives": ["binary"], "evidence_types": ["file"]},
        {"name": "sqlmap_runner", "description": "SQL injection verification",
         "risk": "high", "side_effects": "write", "domains": ["web"],
         "primitives": ["sql"], "evidence_types": ["http_exchange"]},
    ]


def _frame(capability: str = "authz.idor", action: str = "compare /api/profile?user_id=2") -> DecisionFrame:
    return DecisionFrame(
        task_id="t1", current_hypothesis="H1",
        claim="A normal user can read another user's profile",
        gap="no two-account comparison", required_capability=capability,
        next_action=action, expected_result="200 with victim data",
        risk="medium", stop_condition="evidence or exclusion",
    )


def _context(**kwargs) -> TaskContext:
    scope = kwargs.pop("scope", {})
    return TaskContext(
        task_id="t1", target="https://app.example",
        max_risk=kwargs.pop("max_risk", "high"),
        read_only=kwargs.pop("read_only", False),
        scope=scope,
        allowed_capabilities=kwargs.pop("allowed_capabilities", []),
        denied_domains=kwargs.pop("denied_domains", []),
        **kwargs,
    )


def _tree() -> dict:
    return {
        "hypotheses": [
            {"id": "h1", "status": "open", "claim": "open claim", "confidence": 0.5,
             "failure_count": 0},
            {"id": "h2", "status": "verifying", "claim": "verifying claim", "confidence": 0.8,
             "failure_count": 0},
            {"id": "h3", "status": "verified", "claim": "verified claim", "confidence": 0.9},
            {"id": "h4", "status": "exhausted", "claim": "exhausted claim", "confidence": 0.2,
             "failure_count": 3},
            {"id": "h5", "status": "rejected", "claim": "rejected claim", "confidence": 0.1},
            {"id": "h6", "status": "candidate", "claim": "candidate claim", "confidence": 0.3},
        ],
        "edges": [
            {"from": "h4", "to": "h7", "type": "pivot", "status": "candidate",
             "effect": "切换到相邻攻击面"},
        ],
        "attempts": [
            {"id": "a1", "tool": "http_probe", "status": "duplicate", "fingerprint": "f1"},
            {"id": "a2", "tool": "http_probe", "status": "unknown", "fingerprint": "f2"},
            {"id": "a3", "tool": "http_probe", "status": "success", "fingerprint": "f3"},
        ],
        "target": {"tech_stack": ["nginx"], "actors": ["anonymous"]},
        "stats": {"duplicate_rate": 0.3333},
    }


# --------------------------------------------------------------------------
# P3 contract: single hypothesis + reasoning stripped
# --------------------------------------------------------------------------


def test_decision_frame_holds_exactly_one_hypothesis():
    frame = _frame()
    assert isinstance(frame.current_hypothesis, str)
    assert frame.current_hypothesis == "H1"
    with pytest.raises(ValidationError):
        DecisionFrame(
            task_id="t1", current_hypothesis=["H1", "H2"], claim="c",
            required_capability="recon.http", next_action="a",
        )


def test_strip_reasoning_fields_removes_chain_of_thought():
    clean, stripped = strip_reasoning_fields({
        "current_hypothesis": "H1",
        "chain_of_thought": "secret plan",
        "Reasoning": "more secret",
        "next_action": "a",
    })
    assert set(stripped) == {"chain_of_thought", "Reasoning"}
    assert clean == {"current_hypothesis": "H1", "next_action": "a"}


def test_reasoner_strips_provider_reasoning_before_frame_and_event():
    llm = FakeLLM([{
        "current_hypothesis": "H1",
        "claim": "IDOR on /api/profile",
        "required_capability": "authz.idor",
        "next_action": "compare /api/profile?user_id=2",
        "decision": "continue",
        "chain_of_thought": "I think the user id is enumerable",
        "reasoning": "leaked chain",
    }])
    reasoner = Reasoner(llm)
    frame = asyncio.run(reasoner.decide(_context()))
    assert "chain_of_thought" not in frame.model_dump()
    assert "reasoning" not in frame.model_dump()
    assert set(reasoner.last_call["stripped"]) == {"chain_of_thought", "reasoning"}


# --------------------------------------------------------------------------
# P3-07 context completeness
# --------------------------------------------------------------------------


def test_context_scope_comes_from_task_and_cannot_be_loosened():
    task = {
        "taskId": "t1", "target": "https://app.example",
        "scope": {"read_only": True, "allowed_capabilities": ["authz.idor"],
                  "denied_domains": ["binary"], "max_risk": "low"},
    }
    context = ReasoningRuntime._build_context(
        task, [], tree={}, user_intent="", budget={}, read_only=False, max_risk="high"
    )
    assert context.scope == {
        "read_only": True,
        "allowed_capabilities": ["authz.idor"],
        "denied_domains": ["binary"],
        "max_risk": "low",
    }
    assert context.read_only is True
    assert context.allowed_capabilities == ["authz.idor"]
    assert context.denied_domains == ["binary"]
    assert context.max_risk == "low"

    # Request-level flags may only tighten the task scope.
    context = ReasoningRuntime._build_context(
        {"taskId": "t1", "target": "https://app.example", "scope": {"read_only": False}},
        [], tree={}, user_intent="", budget={}, read_only=True, max_risk="medium",
    )
    assert context.read_only is True
    assert context.max_risk == "medium"

    # Missing scope must not become an empty dict of "no restrictions".
    context = ReasoningRuntime._build_context(
        {"taskId": "t1", "target": "https://app.example"},
        [], tree={}, user_intent="", budget={}, read_only=False, max_risk="high",
    )
    assert context.scope["allowed_capabilities"] == []
    assert context.scope["denied_domains"] == []
    assert context.scope["max_risk"] == "high"
    assert context.scope["read_only"] is False


def test_exhausted_summary_lists_exhausted_and_rejected_with_pivot_reason():
    summary = _exhausted_summary(_tree())
    assert len(summary) == 2
    assert summary[0].startswith("[exhausted] exhausted claim")
    assert "pivot: 切换到相邻攻击面" in summary[0]
    assert summary[1].startswith("[rejected] rejected claim")
    assert len(_exhausted_summary({
        "hypotheses": [
            {"id": f"d{i}", "status": "exhausted", "claim": f"claim {i}", "failure_count": 3}
            for i in range(20)
        ]
    })) == 10


def test_tree_digest_counts_statuses_total_and_frontier_top1():
    digest = _tree_digest(_tree())
    assert digest["total"] == 6
    assert (digest["open"], digest["verifying"], digest["verified"]) == (1, 1, 1)
    assert (digest["exhausted"], digest["rejected"], digest["candidate"]) == (1, 1, 1)
    assert digest["attempts"] == 3
    assert digest["duplicates"] == 1
    assert digest["unknown_attempts"] == 1
    assert digest["frontier_top1"]["id"] == "h2"
    assert digest["frontier_top1"]["dimension"] in ("", None) or isinstance(
        digest["frontier_top1"]["dimension"], str
    )

    empty = _tree_digest({})
    assert empty["total"] == 0 and empty["frontier_top1"] is None


def test_recent_decisions_dedupe_by_action_and_capability():
    events = []
    for index in range(3):
        events.append({"seq": index, "type": "decision_frame", "payload": {
            "next_action": "采集基线响应", "required_capability": "recon.http",
            "decision": "continue", "frame_id": f"f{index}"}})
    for index in range(10):
        events.append({"seq": 10 + index, "type": "decision_frame", "payload": {
            "next_action": f"动作 {index}", "required_capability": "web.sqli",
            "decision": "need_more_evidence", "frame_id": f"g{index}"}})
    decisions = _recent_decisions(events)
    assert len(decisions) == 8
    pairs = [(item["next_action"], item["required_capability"]) for item in decisions]
    assert len(pairs) == len(set(pairs))
    assert sum(1 for action, _ in pairs if action == "采集基线响应") == 0  # pushed out by the cap
    assert decisions[-1]["next_action"] == "动作 9"
    assert decisions[0]["next_action"] == "动作 2"
    assert _previous_next_action(events) == "动作 9"


def test_recent_decisions_keep_last_occurrence_order():
    """A,B,A must end with A: recent_decisions[-1] is the latest frame."""
    events = [
        {"seq": 1, "type": "decision_frame", "payload": {
            "next_action": "A", "required_capability": "recon.http"}},
        {"seq": 2, "type": "decision_frame", "payload": {
            "next_action": "B", "required_capability": "recon.http"}},
        {"seq": 3, "type": "decision_frame", "payload": {
            "next_action": "A", "required_capability": "recon.http"}},
    ]
    decisions = _recent_decisions(events)
    assert [item["next_action"] for item in decisions] == ["B", "A"]
    assert decisions[-1]["next_action"] == _previous_next_action(events)


def test_previous_next_action_is_recorded_for_validation():
    events = [{"seq": 1, "type": "decision_frame", "payload": {"next_action": "keep going"}}]
    assert _previous_next_action(events) == "keep going"
    assert _previous_next_action([]) == ""


# --------------------------------------------------------------------------
# P3 contract: next_action must differ for ANY decision
# --------------------------------------------------------------------------


def test_reasoner_retries_then_falls_back_on_repeated_action(caplog):
    repeated = {
        "current_hypothesis": "H1", "claim": "c",
        "required_capability": "authz.idor",
        "next_action": "重复动作",
        "decision": "need_more_evidence",  # NOT "continue": still must differ
    }
    llm = FakeLLM([dict(repeated), dict(repeated)])
    reasoner = Reasoner(llm)
    context = _context(previous_next_action="重复动作")
    with caplog.at_level(logging.WARNING):
        frame = asyncio.run(reasoner.decide(context))
    assert len(llm.calls) == 2
    assert frame.next_action != "重复动作"
    assert reasoner.last_call["retried"] is True
    assert reasoner.last_call["fallback"] is True
    assert any("repeated" in record.message for record in caplog.records)


def test_reasoner_accepts_retry_that_changes_action():
    llm = FakeLLM([
        {"current_hypothesis": "H1", "claim": "c", "required_capability": "authz.idor",
         "next_action": "重复动作", "decision": "continue"},
        {"current_hypothesis": "H1", "claim": "c", "required_capability": "authz.idor",
         "next_action": "新的对照动作", "decision": "continue"},
    ])
    reasoner = Reasoner(llm)
    frame = asyncio.run(reasoner.decide(_context(previous_next_action="重复动作")))
    assert frame.next_action == "新的对照动作"
    assert reasoner.last_call["fallback"] is False


def test_fallback_frame_never_repeats_recent_action():
    context = _context(recent_decisions=[{"next_action": "采集 https://app.example 的响应头、路由和 JS 端点"}])
    frame = Reasoner()._fallback(context)
    assert frame.next_action != "采集 https://app.example 的响应头、路由和 JS 端点"
    assert "变体" in frame.next_action


# --------------------------------------------------------------------------
# P3-09 prompt whitelist
# --------------------------------------------------------------------------


def _big_context() -> TaskContext:
    frontier = [
        {"id": f"h{i}", "dimension": "auth", "claim": f"claim {i} " + "x" * 400,
         "status": "open", "confidence": 0.5, "impact": 0.7, "cost": 0.3,
         "extra_secret": "y" * 500}
        for i in range(20)
    ]
    evidence = [
        {"id": f"EV-{i}", "type": "http_exchange", "tool": "http_request",
         "summary": "s" * 300, "payload": {"headers": {"a": "b"}}}
        for i in range(30)
    ]
    decisions = [
        {"next_action": f"action {i}", "required_capability": "web.sqli",
         "decision": "continue", "frame_id": f"f{i}"}
        for i in range(30)
    ]
    return TaskContext(
        task_id="t1", target="https://app.example", user_intent="找到越权",
        scope={"read_only": False, "allowed_capabilities": ["authz.idor"],
               "denied_domains": ["binary"], "max_risk": "medium", "unexpected": "x"},
        frontier=frontier, evidence_digest=evidence, recent_decisions=decisions,
        exhausted_summary=[f"exhausted {i}" for i in range(30)],
        tree_digest={**_tree_digest(_tree()), "attempts": 3},
        target_model={
            "tech_stack": ["nginx"] * 30, "actors": ["anonymous"] * 10,
            "attack_surface": [f"/a{i}" for i in range(40)],
            "needs_browser": False,
            "sources": {"tech_stack": [{"value": "nginx", "source": "header"}]},
            "evidence_ids": ["x" * 500],
        },
    )


def test_prompt_payload_is_whitelisted_and_bounded():
    payload = build_prompt_payload(_big_context())
    assert set(payload) <= set(PAYLOAD_KEYS)
    assert len(payload["frontier"]) == PAYLOAD_LIMITS["frontier"]
    assert len(payload["evidence_digest"]) == PAYLOAD_LIMITS["evidence_digest"]
    assert len(payload["recent_decisions"]) == PAYLOAD_LIMITS["recent_decisions"]
    assert len(payload["exhausted_summary"]) == PAYLOAD_LIMITS["exhausted_summary"]
    assert len(payload["target_model"]["attack_surface"]) <= PAYLOAD_LIMITS["model_list"]
    assert "extra_secret" not in payload["frontier"][0]
    assert "payload" not in payload["evidence_digest"][0]
    assert "evidence_ids" not in payload["target_model"]
    assert payload["scope"] == {
        "read_only": False,
        "allowed_capabilities": ["authz.idor"],
        "denied_domains": ["binary"],
        "max_risk": "medium",
    }
    blob = json.dumps(payload, ensure_ascii=False, default=str)
    for marker in FORBIDDEN_PAYLOAD_MARKERS:
        assert marker not in blob
    assert payload_bytes(payload) < PAYLOAD_MAX_BYTES


def test_reasoner_sends_no_tool_schema_to_the_provider():
    llm = FakeLLM()
    asyncio.run(Reasoner(llm).decide(_big_context()))
    sent = json.dumps(llm.calls[0]["payload"], ensure_ascii=False, default=str)
    for marker in FORBIDDEN_PAYLOAD_MARKERS:
        assert marker not in sent
    assert len(sent.encode("utf-8")) < PAYLOAD_MAX_BYTES


def test_service_context_reaches_the_reasoner_payload():
    """P3-07: scope / exhausted_summary / tree_digest / deduped decisions arrive."""
    events = [
        {"seq": 1, "type": "decision_frame", "payload": {
            "next_action": "旧动作", "required_capability": "recon.http"}},
        {"seq": 2, "type": "decision_frame", "payload": {
            "next_action": "旧动作", "required_capability": "recon.http"}},
        {"seq": 3, "type": "observation", "payload": {
            "tool": "http_request", "observation": {"ok": True, "summary": "HTTP 200"}}},
    ]
    task = {"taskId": "t1", "target": "https://app.example", "state": "planning",
            "scope": {"read_only": True, "allowed_capabilities": ["recon.http"]}}
    runtime = ReasoningRuntime(
        reasoner=Reasoner(FakeLLM([{
            "current_hypothesis": "h2", "claim": "recon claim",
            "required_capability": "recon.http",
            "next_action": "采集 /login 的响应头", "decision": "continue",
        }])),
        router=ToolRouter(_manifests(), top_k=3),
        executor=FakeExecutor(),
        client=FakeClient(task, _tree(), events),
    )
    asyncio.run(runtime.step("t1"))
    payload = runtime.reasoner.llm.calls[0]["payload"]
    assert payload["scope"]["read_only"] is True
    assert payload["scope"]["allowed_capabilities"] == ["recon.http"]
    assert len(payload["exhausted_summary"]) == 2
    assert payload["tree_digest"]["exhausted"] == 1
    assert payload["tree_digest"]["total"] == 6
    assert len(payload["recent_decisions"]) == 1  # deduped by (action, capability)
    assert payload["recent_decisions"][-1]["next_action"] == "旧动作"
    assert "previous_next_action" not in payload
    assert "session" not in payload
    assert payload["evidence_digest"][0]["type"] == "http_exchange"
    # The repeat check still uses the context, not the prompt.
    assert "旧动作" not in json.dumps(payload["frontier"], ensure_ascii=False)


def test_service_decision_event_has_no_reasoning_fields():
    """Stripped provider fields must not reach task_event (P3 contract)."""
    events: list[dict] = []
    task = {"taskId": "t1", "target": "https://app.example", "state": "planning", "scope": {}}
    client = FakeClient(task, _tree(), events)
    llm = FakeLLM([{
        "current_hypothesis": "h2", "claim": "recon claim",
        "required_capability": "recon.http",
        "next_action": "采集 /login 的响应头",
        "decision": "continue",
        "chain_of_thought": "hidden plan",
        "reasoning": "hidden reasoning",
    }])
    runtime = ReasoningRuntime(
        reasoner=Reasoner(llm), router=ToolRouter(_manifests(), top_k=3),
        executor=FakeExecutor(), client=client,
    )
    result = asyncio.run(runtime.step("t1"))
    frame_events = [event for event in client.appended if event["type"] == "decision_frame"]
    assert len(frame_events) == 1
    blob = json.dumps(frame_events[0]["payload"], ensure_ascii=False)
    assert "chain_of_thought" not in blob
    assert "hidden reasoning" not in blob
    assert "chain_of_thought" not in json.dumps(result["frame"], ensure_ascii=False)


def test_router_reads_attempt_history_for_scoring():
    router = ToolRouter(_manifests(), top_k=5)
    routed = router.route(_frame("recon.http"), _context())
    baseline = {item.name: item.reasons["history"] for item in routed}
    assert baseline["http_probe"] == 0.0
    routed = router.route(
        _frame("recon.http"), _context(),
        history={"http_probe": {"total": 4, "success": 4}},
    )
    assert {item.name: item.reasons["history"] for item in routed}["http_probe"] == 1.0


# --------------------------------------------------------------------------
# P3-08 routing hard filters
# --------------------------------------------------------------------------


def test_router_blocks_capability_outside_allowed_capabilities():
    router = ToolRouter(_manifests(), top_k=5)
    outcome = router.route_detailed(_frame("authz.idor"), _context(allowed_capabilities=["web.sqli"]))
    assert outcome.tools == []
    assert "allowed_capabilities" in outcome.empty_reason
    assert outcome.filtered_reasons == []


def test_router_excludes_denied_domains():
    router = ToolRouter(_manifests(), top_k=10)
    outcome = router.route_detailed(_frame("recon.http"), _context(denied_domains=["binary"]))
    names = [item.name for item in outcome.tools]
    assert "binary_probe" not in names
    reasons = {item["tool"]: item["reason"] for item in outcome.filtered_reasons}
    assert reasons["binary_probe"].startswith("domain_denied")


def test_router_enforces_manifest_preconditions():
    router = ToolRouter(_manifests(), top_k=10)
    context = _context()
    outcome = router.route_detailed(_frame("recon.http"), context)
    reasons = {item["tool"]: item["reason"] for item in outcome.filtered_reasons}
    assert reasons["mutate_runner"] == "precondition_failed:requires_session"
    assert reasons["diff_with_evidence"] == "precondition_failed:requires_evidence_types"

    context.session = {"active": True, "session_id": "s1", "count": 1}
    context.evidence_digest = [{"id": "EV-1", "type": "http_exchange", "tool": "http_request"}]
    outcome = router.route_detailed(_frame("recon.http"), context)
    names = [item.name for item in outcome.tools]
    assert "mutate_runner" in names
    assert "diff_with_evidence" in names


def test_router_filtered_reasons_do_not_consume_top_k():
    router = ToolRouter(_manifests(), top_k=1)
    outcome = router.route_detailed(_frame("recon.http"), _context(read_only=True))
    assert len(outcome.tools) == 1
    assert outcome.filtered_reasons
    assert all(item["tool"] != outcome.tools[0].name for item in outcome.filtered_reasons)


def test_service_reports_no_routed_tool_available():
    task = {"taskId": "t1", "target": "https://app.example", "state": "planning",
            "scope": {"allowed_capabilities": ["web.sqli"]}}
    runtime = ReasoningRuntime(
        reasoner=Reasoner(),  # deterministic fallback -> recon.http
        router=ToolRouter(_manifests(), top_k=3),
        executor=FakeExecutor(),
        client=FakeClient(task, _tree()),
    )
    with pytest.raises(ValueError) as excinfo:
        asyncio.run(runtime.step("t1", user_intent="看看首页"))
    message = str(excinfo.value)
    assert "no routed tool available" in message
    assert "allowed_capabilities" in message


# --------------------------------------------------------------------------
# P3-05 unknown
# --------------------------------------------------------------------------


def test_attempt_status_unknown_vs_failed():
    assert _attempt_status({"ok": True}) == "success"
    assert _attempt_status({"ok": False, "error": "request timeout"}) == "unknown"
    assert _attempt_status({"ok": False, "error": "connection reset by peer"}) == "unknown"
    assert _attempt_status({"ok": False, "error": "ambiguous response"}) == "unknown"
    assert _attempt_status({"ok": False, "error": "undetermined"}) == "unknown"
    assert _attempt_status({"ok": False, "undetermined": True}) == "unknown"
    assert _attempt_status({"ok": False, "error": "invalid_args"}) == "failed"
    assert _attempt_status({"ok": False, "error": "output_schema_invalid"}) == "failed"


def test_three_unknown_rounds_do_not_kill_the_branch():
    hypothesis = {"id": "h1", "status": "open", "claim": "c"}
    for _ in range(3):
        apply_attempt(hypothesis, "unknown")
    assert hypothesis["unknown_rounds"] == 3
    assert hypothesis["failure_count"] == 0
    assert hypothesis["no_evidence_rounds"] == 0
    assert hypothesis["status"] == "open"
    assert is_exhausted(hypothesis) is False


def test_three_failures_or_three_evidence_free_rounds_kill_the_branch():
    failed = {"id": "h1", "status": "open", "claim": "c"}
    for _ in range(3):
        apply_attempt(failed, "failed", has_evidence=False)
    assert failed["status"] == "exhausted"

    no_evidence = {"id": "h2", "status": "open", "claim": "c"}
    for _ in range(3):
        apply_attempt(no_evidence, "success", has_evidence=False)
    assert no_evidence["status"] == "exhausted"

    duplicate = {"id": "h3", "status": "open", "claim": "c"}
    for _ in range(5):
        apply_attempt(duplicate, "duplicate")
    assert duplicate["status"] == "open"
    assert duplicate["failure_count"] == 0


# --------------------------------------------------------------------------
# P3-06 worker lease (fake redis only)
# --------------------------------------------------------------------------


class _RuntimeStub:
    async def step(self, *args, **kwargs):
        return {}


def test_worker_lease_excludes_second_worker_and_releases():
    redis = FakeRedis()
    first = RuntimeWorker(runtime=_RuntimeStub(), client=FakeClient({}, {}), redis=redis)
    second = RuntimeWorker(runtime=_RuntimeStub(), client=FakeClient({}, {}), redis=redis)
    first.worker_id = "worker-a"
    second.worker_id = "worker-b"

    assert asyncio.run(first._claim("t1")) is True
    assert asyncio.run(second._claim("t1")) is False
    assert asyncio.run(first._claim("t1")) is True  # same worker re-enters its own lease

    asyncio.run(first._release("t1"))
    assert asyncio.run(second._claim("t1")) is True


def test_worker_lease_fails_open_and_warns_when_redis_breaks(caplog):
    redis = FakeRedis(fail=True)
    worker = RuntimeWorker(runtime=_RuntimeStub(), client=FakeClient({}, {}), redis=redis)
    with caplog.at_level(logging.WARNING):
        assert asyncio.run(worker._claim("t1")) is True
    assert any("fail-open" in record.message for record in caplog.records)

    caplog.clear()
    with caplog.at_level(logging.WARNING):
        asyncio.run(worker._release("t1"))
    assert any("release failed" in record.message for record in caplog.records)


def test_worker_without_redis_keeps_single_process_behaviour(monkeypatch):
    monkeypatch.delenv("REDIS_URL", raising=False)
    worker = RuntimeWorker(runtime=_RuntimeStub(), client=FakeClient({}, {}))
    assert asyncio.run(worker._claim("t1")) is True


# --------------------------------------------------------------------------
# P3-02 strict / warn output schema
# --------------------------------------------------------------------------


def _patch_executor(monkeypatch, output_errors: list[str]):
    import app.runtime.executor as executor_module

    state = {"calls": 0}

    def fake_validate(schema, value):
        state["calls"] += 1
        return [] if state["calls"] == 1 else list(output_errors)

    async def fake_invoke(tool_name, args, ctx):
        return {"ok": True, "summary": "tool ran"}

    monkeypatch.setattr(executor_module, "validate_args", fake_validate)
    monkeypatch.setattr(executor_module, "invoke_tool", fake_invoke)


def test_executor_strict_output_schema_invalidates_core_tool(monkeypatch):
    _patch_executor(monkeypatch, ["$: forced violation"])
    tool = "http_request"
    assert tool in core_tool_names()
    observation = asyncio.run(Executor().execute(
        _frame("recon.http"), [RoutedTool(name=tool, score=1.0)], tool, {"url": "https://a.test"},
    ))
    assert observation["ok"] is False
    assert observation["error"] == "output_schema_invalid"
    assert observation["output_schema_ok"] is False
    assert observation["output_schema_strict"] is True
    assert "output_schema_warn" not in observation


def test_executor_warns_but_keeps_result_for_non_core_tool(monkeypatch):
    non_core = sorted(set(registered_names()) - set(core_tool_names()))
    assert non_core, "expected at least one non-core tool"
    tool = non_core[0]
    _patch_executor(monkeypatch, ["$: forced violation"])
    observation = asyncio.run(Executor().execute(
        _frame("recon.http"), [RoutedTool(name=tool, score=1.0)], tool, {},
    ))
    assert observation["ok"] is True
    assert observation.get("error") in (None, "")
    assert observation["output_schema_ok"] is False
    assert observation["output_schema_strict"] is False
    assert observation["output_schema_warn"] == ["$: forced violation"]


def test_service_emits_schema_warn_event_for_non_core_tool(monkeypatch):
    """The warn must be auditable, not silent."""
    tool = sorted(set(registered_names()) - set(core_tool_names()))[0]
    task = {"taskId": "t1", "target": "https://app.example", "state": "planning", "scope": {}}
    client = FakeClient(task, _tree())
    executor = FakeExecutor({"tool": tool, "ok": True, "summary": "ran", "data": {},
                             "evidence_ids": [], "artifacts": [],
                             "output_schema_ok": False,
                             "output_schema_warn": ["$: forced violation"]})
    runtime = ReasoningRuntime(
        reasoner=Reasoner(), router=ToolRouter(_manifests(), top_k=3),
        executor=executor, client=client,
    )
    asyncio.run(runtime.step("t1", tool_name=tool, tool_args={}))
    warns = [event for event in client.appended if event["type"] == "schema_warn"]
    assert len(warns) == 1
    assert warns[0]["payload"]["output_schema_ok"] is False
    assert warns[0]["payload"]["warn"] == ["$: forced violation"]


# --------------------------------------------------------------------------
# P3-04 duplicate-rate baseline (fixed deterministic scenarios)
# --------------------------------------------------------------------------


def _script_path(relative: str) -> Path:
    """把 "scripts/x.py" 解析成真实文件：宿主在 ai-platform/scripts/，
    容器里 compose 把它挂到 /app/ai-scripts（仓库根 scripts/ 挂的是 /app/scripts）。

    2026-12-10 审计 NEW-06：容器内两种挂载点不同，写死任何一个都会永久红。
    """
    name = Path(relative).name
    candidates = [ROOT / relative, ROOT / name, ROOT / "ai-scripts" / name]
    for parent in Path(__file__).resolve().parents:
        candidates += [parent / relative, parent / name,
                       parent / "ai-scripts" / name, parent / "scripts" / name]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return ROOT / relative


def _load_module(relative: str, name: str):
    """Load a repo script by path (scripts/ is not an installed package)."""
    path = _script_path(relative)
    assert path.exists(), f"missing {path}"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # dataclasses resolve annotations through this
    spec.loader.exec_module(module)
    return module


def test_duplicate_rate_drops_with_fingerprint_history(tmp_path):
    bench = _load_module("scripts/bench_duplicate_rate.py", "bench_duplicate_rate")
    result = bench.run_benchmark()
    assert set(result) == {"A", "B"}
    a = result["A"]["aggregate"]
    b = result["B"]["aggregate"]
    assert a["attempts"] > 0 and b["attempts"] > 0
    assert a["duplicate_rate"] > 0.3
    assert b["duplicate_rate"] < a["duplicate_rate"] / 2
    assert b["recorded_duplicates"] > 0
    assert len(result["A"]["scenarios"]) == 5 and len(result["B"]["scenarios"]) == 5

    markdown = bench.render_markdown(result)
    assert "duplicate_rate" in markdown
    target = tmp_path / "bench.md"
    assert bench.write_markdown(result, target) == target
    assert target.read_text(encoding="utf-8").startswith("#")


# --------------------------------------------------------------------------
# P3-03 real-provider probe script (structure only; the real run is manual)
# --------------------------------------------------------------------------


def test_probe_script_declares_eight_unique_capabilities():
    probe = _load_module("scripts/probe_capabilities.py", "probe_capabilities")
    capabilities = [item.capability for item in probe.PROBES]
    assert len(capabilities) == 8
    assert len(set(capabilities)) == 8
    assert set(capabilities) == {
        "recon.http", "recon.browser", "auth.login", "auth.jwt",
        "authz.idor", "authz.bfla", "web.sqli", "web.xss",
    }
    assert probe.REPORT_PATH.name == "P3-03-REAL-PROBES.md"


def test_probe_validation_rejects_wrong_capability_and_invalid_frame():
    probe = _load_module("scripts/probe_capabilities.py", "probe_capabilities")
    good = {
        "current_hypothesis": "H1", "claim": "c", "required_capability": "authz.idor",
        "next_action": "a", "decision": "continue",
    }
    assert probe.validate_frame("authz.idor", good) == ""
    mismatch = probe.validate_frame("web.sqli", good)
    assert "required_capability" in mismatch
    missing = probe.validate_frame("authz.idor", {"claim": "c"})
    assert missing
