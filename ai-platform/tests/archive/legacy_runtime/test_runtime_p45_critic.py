"""P4.5 critic 最小版（P45-?? / critic）：只在「准备 confirmed」时审证据。

约束（00-PLAN P4.5）：审证据、不审决策 —— 不改路线、不选工具。
    · confirmed/verified 但证据不齐 → 降级 candidate + `critic_rejected` 事件 + 理由回灌；
    · 证据齐全 → 静默放行（原 args 不变、零事件）。
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.runtime import critic
from app.runtime.models import RoutedTool
from app.runtime.reasoner import Reasoner
from app.runtime.service import ReasoningRuntime
from app.runtime.tool_router import RouteOutcome


# --------------------------------------------------------------------------
# 单元：critic 本身（纯函数，不碰 runtime）
# --------------------------------------------------------------------------


def test_confirmed_without_evidence_is_downgraded():
    outcome = critic.review(
        "finding_create",
        {"title": "IDOR", "vulnType": "idor", "severity": "high", "status": "confirmed"},
        index={"EV-1"},
    )
    assert outcome.checked is True
    assert outcome.allowed is False
    assert outcome.downgraded is True
    assert outcome.args["status"] == "candidate", "没有证据的 confirmed 必须降级"
    assert outcome.args["severity"] == "high", "critic 不改严重度之外的语义"
    payload = outcome.event_payload()
    assert payload["missing"] == ["evidence_ids"]
    assert "confirmed" in payload["reason"]


def test_confirmed_with_real_evidence_passes_silently():
    args = {"title": "IDOR", "vulnType": "idor", "severity": "high",
            "status": "confirmed", "evidenceIds": ["EV-1"]}
    outcome = critic.review("finding_create", args, index={"EV-1", "EV-2"})
    assert outcome.checked is True
    assert outcome.allowed is True
    assert outcome.downgraded is False
    assert outcome.args == args, "证据齐全时必须原样放行"


def test_confirmed_with_unknown_evidence_is_downgraded():
    outcome = critic.review(
        "finding_create",
        {"status": "confirmed", "evidenceIds": ["EV-1", "EV-GHOST"]},
        index={"EV-1"},
    )
    assert outcome.allowed is False
    assert outcome.args["status"] == "candidate"
    assert outcome.event_payload()["missing"] == ["EV-GHOST"]


def test_implicit_confirmed_is_audited_too():
    """finding_create 不带 status 但带了 evidenceIds：dispatch 默认写 confirmed，同样要审。"""
    allowed = critic.review("finding_create", {"title": "x", "evidenceIds": ["EV-1"]},
                            index={"EV-1"})
    assert allowed.checked is True and allowed.allowed is True

    rejected = critic.review("finding_create", {"title": "x", "evidenceIds": ["EV-GHOST"]},
                             index={"EV-1"})
    assert rejected.allowed is False
    assert rejected.args["status"] == "candidate"


def test_tree_update_confirmed_hypothesis_is_downgraded_to_verifying():
    args = {"target": {}, "hypotheses": [
        {"id": "h1", "status": "verified"},
        {"id": "h2", "status": "exhausted"},
    ]}
    outcome = critic.review("tree_update", args, index={"EV-1"})
    assert outcome.allowed is False
    statuses = [item.get("status") for item in outcome.args["hypotheses"]]
    assert statuses == ["verifying", "exhausted"], "只降级确认态，不动别的状态"


def test_non_confirming_tool_is_not_reviewed():
    outcome = critic.review("http_request", {"url": "https://app.example"}, index=set())
    assert outcome.checked is False
    assert outcome.allowed is True
    assert outcome.args == {"url": "https://app.example"}


def test_verified_claim_needs_real_evidence():
    rejected = critic.review_verified_claim([], index=set())
    assert rejected.allowed is False and rejected.missing == ("evidence_ids",)

    ghost = critic.review_verified_claim(["EV-GHOST"], index={"EV-1"})
    assert ghost.allowed is False and ghost.missing == ("EV-GHOST",)

    allowed = critic.review_verified_claim(["EV-1"], index={"EV-1"})
    assert allowed.allowed is True and allowed.checked is True


# --------------------------------------------------------------------------
# 集成：service.step 里真的降级、真的写事件、理由回灌模型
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
            "claim": "IDOR on /api/profile",
            "required_capability": "authz.idor",
            "next_action": f"确认第 {len(self.calls)} 个发现",
            "decision": "continue",
        }


class FakeRouter:
    def __init__(self, name: str):
        self.name = name

    def route_detailed(self, frame, context, history=None, exclude=None, **_kwargs):
        return RouteOutcome(tools=[RoutedTool(name=self.name, score=1.0)],
                            filtered_reasons=[])


class FakeExecutor:
    def __init__(self, observation: dict | None = None):
        self.calls: list[dict] = []
        self.observation = observation or {
            "tool": "finding_create", "ok": True, "summary": "finding 已记录",
            "data": {}, "verified": False, "evidence_ids": [], "artifacts": [],
        }

    async def execute(self, frame, routed, tool_name, args, approved=None, available=None, **_kwargs):
        self.calls.append({"tool": tool_name, "args": dict(args or {})})
        return dict(self.observation, tool=tool_name)


class FakeClient:
    def __init__(self, task_id: str = "t1", events: list[dict] | None = None):
        self.task_id = task_id
        self.task = {"taskId": task_id, "target": "https://app.example",
                     "state": "running", "scope": {}}
        self.tree = {"hypotheses": [{"id": "h1", "claim": "根假设", "status": "open",
                                     "confidence": 0.5, "failure_count": 0}],
                     "attempts": [], "target": {"tech_stack": ["nginx"]}}
        self.events = list(events or [])
        self.appended: list[dict] = []
        self.state = {"steps": 0, "seconds_spent": 0, "tokens_spent": 0, "context": {}}
        self.verified: list[list[str]] = []
        self._evidence_seq = 0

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
        self._evidence_seq += 1
        return {"id": f"EV-NEW-{self._evidence_seq}", "type": evidence_type,
                "source": source, "summary": summary}

    async def update_target_model(self, task_id, patch):
        return {"target": patch}

    async def add_hypothesis(self, task_id, claim, **kwargs):
        item = {"id": f"h{len(self.tree['hypotheses']) + 1}", "claim": claim,
                "status": "open", **kwargs}
        self.tree["hypotheses"].append(item)
        return item

    async def record_attempt(self, *args, **kwargs):
        return {"duplicate": False}

    async def verify_hypothesis(self, task_id, hypothesis_id, evidence_ids, **kwargs):
        self.verified.append(list(evidence_ids or []))
        return {"id": "f1", "evidence_ids": list(evidence_ids or [])}

    async def transition(self, task_id, to_state, **kwargs):
        return {"state": to_state}

    async def finalize(self, task_id, reason="runtime finalize"):
        raise AssertionError("critic 路径不该 finalize")

    async def get_context(self, task_id):
        return json.loads(json.dumps(self.state))

    async def put_context(self, task_id, *, context=None, steps=None,
                          seconds_spent=None, tokens_spent=None):
        if context is not None:
            self.state["context"] = json.loads(json.dumps(context))
        return json.loads(json.dumps(self.state))


def _runtime(client, executor, llm=None, tool="finding_create") -> ReasoningRuntime:
    return ReasoningRuntime(
        reasoner=Reasoner(llm if llm is not None else FakeLLM()),
        router=FakeRouter(tool),
        executor=executor,
        client=client,
    )


def _critic_events(client) -> list[dict]:
    return [event for event in client.appended if event["type"] == "critic_rejected"]


def test_service_downgrades_confirmed_without_evidence_and_records_event():
    client = FakeClient()
    executor = FakeExecutor()
    llm = FakeLLM()
    runtime = _runtime(client, executor, llm)

    asyncio.run(runtime.step("t1", tool_name="finding_create", tool_args={
        "title": "IDOR", "vulnType": "idor", "severity": "high", "status": "confirmed",
    }))

    assert executor.calls[0]["args"]["status"] == "candidate", "执行前必须已被降级"
    events = _critic_events(client)
    assert len(events) == 1
    payload = events[0]["payload"]
    assert payload["missing"] == ["evidence_ids"]
    assert "confirmed" in payload["reason"]

    # 理由回灌：下一步的 Reasoner 上下文里看得到
    asyncio.run(runtime.step("t1", tool_name="finding_create", tool_args={
        "title": "IDOR", "vulnType": "idor", "severity": "high", "status": "candidate",
    }))
    last = llm.calls[-1]
    assert "critic_note" in last["payload"]
    assert "confirmed" in last["payload"]["critic_note"]["reason"]
    assert "CRITIC REJECTED" in last["system"]


def test_service_passes_through_when_evidence_exists():
    client = FakeClient(events=[{
        "seq": 1, "type": "evidence",
        "payload": {"id": "EV-1", "type": "http_exchange", "source": "http_request",
                    "summary": "200 vs 403 diff"},
    }])
    executor = FakeExecutor()
    runtime = _runtime(client, executor)

    asyncio.run(runtime.step("t1", tool_name="finding_create", tool_args={
        "title": "IDOR", "vulnType": "idor", "severity": "high",
        "status": "confirmed", "evidenceIds": ["EV-1"],
    }))

    assert executor.calls[0]["args"]["status"] == "confirmed", "证据齐全必须原样放行"
    assert _critic_events(client) == [], "放行时 critic 不写事件"


def test_service_rejects_self_declared_verified_with_ghost_evidence():
    client = FakeClient()
    executor = FakeExecutor(observation={
        "tool": "http_request", "ok": True, "summary": "自称已验证",
        "data": {}, "verified": True, "evidence_ids": ["EV-GHOST"], "artifacts": [],
    })
    runtime = _runtime(client, executor, tool="http_request")

    asyncio.run(runtime.step("t1", tool_name="http_request"))
    assert client.verified == [], "自述 verified 但证据不存在 → 不升级"
    assert not any(event["type"] == "verified" for event in client.appended)
    events = _critic_events(client)
    assert len(events) == 1
    assert "EV-GHOST" in events[0]["payload"]["missing"]


def test_service_accepts_self_declared_verified_when_backend_built_the_evidence():
    client = FakeClient()
    executor = FakeExecutor(observation={
        "tool": "http_request", "ok": True, "summary": "两次对照确认越权",
        "data": {}, "verified": True, "evidence_ids": [], "artifacts": [],
    })
    runtime = _runtime(client, executor, tool="http_request")

    asyncio.run(runtime.step("t1", tool_name="http_request"))
    assert client.verified and client.verified[0] == ["EV-NEW-1"], "本步真实写入的证据可以升级"
    assert any(event["type"] == "verified" for event in client.appended)
    assert _critic_events(client) == []
