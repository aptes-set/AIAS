"""P4 contract tests: P4-01/P4-10 TargetModel, P4-02/P4-05 hypotheses & pivot,
P4-03 attempt integrity, P4-11 edge integrity.

Fake* doubles only: no backend, no redis, no real LLM.
"""
from __future__ import annotations

import asyncio
import json

import pytest
from pydantic import ValidationError

from app.runtime.hypotheses import (
    NO_EVIDENCE_ROUNDS,
    apply_attempt,
    apply_pivot,
    frontier,
    is_exhausted,
    pivot_edge,
    pivot_hypothesis,
    seed_hypotheses,
)
from app.runtime.models import AttemptRecord, DecisionFrame, EdgeRecord, RoutedTool, TaskContext
from app.runtime.reasoner import Reasoner
from app.runtime.service import ReasoningRuntime, _fingerprint, _frontier
from app.runtime.target_model import (
    MODEL_FIELDS,
    SOURCE_KINDS,
    extract_target_model,
    validate_target_model,
)
from app.runtime.tool_router import ToolRouter


# --------------------------------------------------------------------------
# TargetModel (P4-01 / P4-10)
# --------------------------------------------------------------------------


def _html_observation() -> dict:
    return {
        "summary": "HTTP 200 text/html",
        "evidence_ids": ["EV-1"],
        "data": {
            "headers": {"Server": "nginx", "X-Powered-By": "Express", "Set-Cookie": "sid=1"},
            "body_preview": "<html><body><a href='/login'>login</a><div id='main'>profile</div></body></html>",
            "links": [
                "https://app.example/login",
                "https://app.example/login",
                "https://app.example/search?q=1",
                "https://evil.example/steal",
                "/api/profile",
            ],
            "forms": [{
                "action": "/login",
                "method": "POST",
                "inputs": [
                    {"name": "username", "type": "text", "label": "账号"},
                    {"name": "password", "type": "password", "label": "密码"},
                ],
            }],
        },
    }


def test_target_model_has_every_field_with_traceable_sources():
    model = extract_target_model(_html_observation(), "https://app.example")
    for field in MODEL_FIELDS:
        assert field in model, field
    assert model["tech_stack"] and "nginx" in model["tech_stack"]
    assert "anonymous" in model["actors"]
    assert set(model["attack_surface"]) >= {"/login", "/search?q=1", "/api/profile"}
    assert model["needs_browser"] is False
    assert validate_target_model(model) == []

    # header -> tech_stack, link -> attack_surface, form -> fields/workflows
    tech_sources = {entry["value"]: entry["source"] for entry in model["sources"]["tech_stack"]}
    assert tech_sources["nginx"] == "header"
    surface_sources = {entry["value"]: entry["source"] for entry in model["sources"]["attack_surface"]}
    assert surface_sources["/login"] == "link"
    assert surface_sources["/search?q=1"] == "link"
    workflow_sources = {entry["value"]: entry["source"] for entry in model["sources"]["workflows"]}
    assert workflow_sources["POST /login"] == "form"
    field_sources = {entry["value"]: entry["source"] for entry in model["sources"]["fields"]}
    assert field_sources["password"] == "form"
    assert all(entry["source"] in SOURCE_KINDS for entries in model["sources"].values() for entry in entries)


def test_target_model_normalises_surface_and_drops_external_domains():
    model = extract_target_model(_html_observation(), "https://app.example")
    assert len(model["attack_surface"]) == len(set(model["attack_surface"]))
    assert not any("/steal" in path for path in model["attack_surface"])
    assert any("?" in path for path in model["attack_surface"])


def test_target_model_forms_become_fields_and_workflows():
    model = extract_target_model(_html_observation(), "https://app.example")
    assert [item["name"] for item in model["fields"]] == ["username", "password"]
    assert model["fields"][1]["type"] == "password"
    assert model["fields"][1]["label"] == "密码"
    assert model["fields"][1]["form_action"] == "/login"
    assert "POST /login" in model["workflows"]
    assert "authentication" in model["workflows"]


def test_target_model_flags_js_shell_instead_of_guessing():
    observation = {
        "summary": "HTTP 200",
        "data": {
            "headers": {"Server": "nginx"},
            "body_preview": (
                "<html><body><div id=\"root\"></div>"
                "<noscript>You need to enable JavaScript to run this app.</noscript>"
                "</body></html>"
            ),
            "links": [],
            "forms": [],
        },
    }
    model = extract_target_model(observation, "https://spa.example")
    assert model["needs_browser"] is True
    assert model["workflows"] == []
    assert model["actors"] == ["anonymous"]
    assert "nginx" in model["tech_stack"]  # headers are still real evidence
    assert model["attack_surface"] == ["/"]
    assert validate_target_model(model) == []


def test_target_model_reports_empty_root_without_js_marker():
    observation = {"summary": "", "data": {"body_preview": "<div id=\"app\"></div>"}}
    model = extract_target_model(observation, "https://spa.example")
    assert model["needs_browser"] is True


def test_target_model_contract_detects_missing_provenance():
    model = extract_target_model(_html_observation(), "https://app.example")
    broken = json.loads(json.dumps(model))
    broken["attack_surface"].append("/ghost")
    errors = validate_target_model(broken)
    assert any("no provenance" in item for item in errors)


# --------------------------------------------------------------------------
# Hypotheses (P4-02), exhausted + pivot (P4-05)
# --------------------------------------------------------------------------


def test_seed_hypotheses_has_two_dimensions_and_required_fields():
    seeds = seed_hypotheses({})
    assert len(seeds) >= 2
    assert len({item["dimension"] for item in seeds}) >= 2
    for item in seeds:
        for key in ("dimension", "claim", "impact", "cost", "precondition", "effect"):
            assert key in item and item[key] != "", (key, item)
        assert item["status"] == "open"
        assert 0 <= float(item["impact"]) <= 1
        assert 0 <= float(item["cost"]) <= 1
    assert any(item["status"] == "open" for item in seeds)


def test_seed_hypotheses_uses_observed_surface():
    seeds = seed_hypotheses({
        "tech_stack": ["nginx"],
        "actors": ["anonymous", "admin"],
        "workflows": ["/login", "/admin"],
        "attack_surface": ["/api/profile"],
        "objects": ["/api/profile"],
        "trust_boundaries": ["external:app.example"],
    })
    assert len({item["dimension"] for item in seeds}) >= 2
    assert any("auth" in item["dimension"] for item in seeds)
    assert any("IDOR" in item["claim"] or "越权" in item["claim"] for item in seeds)


def test_three_evidence_free_rounds_exhausted_then_pivot_open():
    hypotheses = [{"id": "h1", "status": "open", "claim": "IDOR on /api/profile",
                   "dimension": "authz", "impact": 0.9, "cost": 0.3, "evidence_ids": []}]
    edges: list[dict] = []
    for _ in range(NO_EVIDENCE_ROUNDS):
        apply_attempt(hypotheses[0], "success", has_evidence=False)
    assert hypotheses[0]["status"] == "exhausted"
    assert is_exhausted(hypotheses[0])

    pivot, edge = apply_pivot(hypotheses, edges, "h1")
    assert pivot["status"] == "open"
    assert pivot["dimension"] == "pivot"
    assert pivot["parent_id"] == "h1"
    assert edge["type"] == "pivot"
    assert edge["status"] == "candidate"
    assert edge["from"] == "h1" and edge["to"] == pivot["id"]
    assert EdgeRecord(**edge).status == "candidate"
    assert len(hypotheses) == 2 and len(edges) == 1


def test_pivot_helpers_are_contract_complete():
    exhausted = {"id": "h1", "status": "exhausted", "claim": "exhausted claim", "impact": 0.8}
    pivot = pivot_hypothesis(exhausted)
    for key in ("dimension", "claim", "impact", "cost", "precondition", "effect", "status"):
        assert key in pivot
    edge = pivot_edge("h1", "p2")
    record = EdgeRecord(**edge)
    assert record.model_dump(by_alias=True)["from"] == "h1"
    for key in ("to", "type", "precondition", "effect", "evidence_ids", "confidence"):
        assert key in record.model_dump(by_alias=True)


def test_reasoner_frontier_excludes_exhausted_and_rejected():
    tree = {"hypotheses": [
        {"id": "h1", "status": "open", "claim": "open", "confidence": 0.5},
        {"id": "h2", "status": "verifying", "claim": "verifying", "confidence": 0.9},
        {"id": "h3", "status": "exhausted", "claim": "exhausted", "confidence": 0.99},
        {"id": "h4", "status": "rejected", "claim": "rejected", "confidence": 0.99},
        {"id": "h5", "status": "verified", "claim": "verified", "confidence": 0.99},
    ]}
    ids = [item["id"] for item in _frontier(tree)]
    assert ids == ["h2", "h1"]
    assert "h3" not in ids and "h4" not in ids and "h5" not in ids
    assert [item["id"] for item in frontier(tree["hypotheses"])] == ["h2", "h1"]


# --------------------------------------------------------------------------
# Attempt integrity (P4-03)
# --------------------------------------------------------------------------


def test_attempt_record_requires_hashes_and_duplicate_origin():
    base = {"task_id": "t1", "hypothesis_id": "h1", "tool": "http_request",
            "fingerprint": "fp", "args_hash": "a" * 64, "result_hash": "b" * 64}
    attempt = AttemptRecord(**base, status="success", evidence_ids=["EV-1"])
    dumped = attempt.model_dump()
    for key in ("args_hash", "result_hash", "duplicate_of", "evidence_ids", "status"):
        assert key in dumped
    assert dumped["status"] == "success"

    with pytest.raises(ValidationError):
        AttemptRecord(**base, status="duplicate")  # duplicate_of missing
    duplicate = AttemptRecord(**base, status="duplicate", duplicate_of="a0")
    assert duplicate.duplicate_of == "a0"
    with pytest.raises(ValidationError):
        AttemptRecord(**{**base, "result_hash": None}, status="failed")


class _FakeExecutor:
    def __init__(self, observation: dict):
        self.observation = observation

    async def execute(self, frame, routed, tool_name, args, approved=None, available=None, **_kwargs):
        return dict(self.observation)


class _FakeClient:
    def __init__(self, task: dict, tree: dict):
        self.task = task
        self.tree = tree
        self.appended: list[dict] = []
        self.attempts: list[dict] = []

    async def get_task(self, task_id):
        return dict(self.task)

    async def get_events(self, task_id, since=0):
        return {"events": []}

    async def get_tree(self, task_id):
        return json.loads(json.dumps(self.tree))

    async def append_event(self, task_id, event_type, payload):
        self.appended.append({"type": event_type, "payload": payload})
        return {"seq": len(self.appended)}

    async def add_evidence(self, task_id, evidence_type, source, summary, payload=None):
        return {"id": "EV-1", "type": evidence_type, "source": source, "summary": summary}

    async def update_target_model(self, task_id, patch):
        return {"target": patch}

    async def add_hypothesis(self, task_id, claim, **kwargs):
        return {"id": "h9", "claim": claim, **kwargs}

    async def record_attempt(self, task_id, hypothesis_id, tool, fingerprint, status,
                             evidence_ids=None, args_hash=None, result_hash=None,
                             duplicate_of=None):
        record = {"task_id": task_id, "hypothesis_id": hypothesis_id, "tool": tool,
                  "fingerprint": fingerprint, "status": status,
                  "evidence_ids": list(evidence_ids or []), "args_hash": args_hash,
                  "result_hash": result_hash, "duplicate_of": duplicate_of}
        self.attempts.append(record)
        return {"duplicate": status == "duplicate", "attempt_id": f"a{len(self.attempts)}"}

    async def verify_hypothesis(self, *args, **kwargs):
        return {"id": "f1"}

    async def transition(self, task_id, to_state, **kwargs):
        return {"state": to_state}


_MANIFESTS = [
    {"name": "http_probe", "description": "HTTP request and response baseline",
     "risk": "low", "side_effects": "read", "domains": ["web"],
     "primitives": ["http"], "evidence_types": ["http_exchange"]},
]


def _tree(attempts: list[dict] | None = None) -> dict:
    return {
        "hypotheses": [
            {"id": "h1", "status": "open", "claim": "recon", "confidence": 0.5},
            {"id": "h2", "status": "open", "claim": "authz", "confidence": 0.6},
        ],
        "attempts": list(attempts or []),
        "edges": [],
        "target": {},
        "stats": {},
    }


def _runtime(task: dict, tree: dict, observation: dict | None = None) -> tuple[ReasoningRuntime, _FakeClient]:
    client = _FakeClient(task, tree)
    runtime = ReasoningRuntime(
        reasoner=Reasoner(),
        router=ToolRouter(_MANIFESTS, top_k=3),
        executor=_FakeExecutor(observation or {
            "tool": "http_probe", "ok": True, "summary": "HTTP 200", "data": {},
            "evidence_ids": [], "artifacts": [],
        }),
        client=client,
    )
    return runtime, client


def test_service_step_records_complete_attempt():
    task = {"taskId": "t1", "target": "https://app.example", "state": "planning", "scope": {}}
    args = {"url": "https://app.example/login"}
    runtime, client = _runtime(task, _tree())
    result = asyncio.run(runtime.step("t1", tool_name="http_probe", tool_args=args))

    assert len(client.attempts) == 1
    attempt = client.attempts[0]
    assert attempt["status"] == "success"
    assert attempt["args_hash"] and attempt["result_hash"]
    assert attempt["fingerprint"] == _fingerprint("http_probe", args, "https://app.example")
    assert attempt["evidence_ids"] == ["EV-1"]
    assert attempt["duplicate_of"] is None
    assert result["attempt"]["status"] == "success"
    assert result["attempt"]["evidence_ids"] == ["EV-1"]

    attempt_events = [event for event in client.appended if event["type"] == "attempt"]
    assert len(attempt_events) == 1
    for key in ("args_hash", "result_hash", "duplicate_of", "evidence_ids", "status"):
        assert key in attempt_events[0]["payload"]


def test_service_step_blocks_duplicate_without_executing():
    task = {"taskId": "t1", "target": "https://app.example", "state": "planning", "scope": {}}
    args = {"url": "https://app.example/login"}
    fingerprint = _fingerprint("http_probe", args, "https://app.example")
    tree = _tree([{"id": "a0", "tool": "http_probe", "fingerprint": fingerprint,
                   "status": "success", "args_hash": "x", "result_hash": "y"}])
    runtime, client = _runtime(task, tree)
    result = asyncio.run(runtime.step("t1", tool_name="http_probe", tool_args=args))

    assert result["duplicate"] is True
    assert runtime.executor.observation  # executor exists but must not run
    assert result["observation"]["error"] == "duplicate fingerprint"
    duplicate = client.attempts[0]
    assert duplicate["status"] == "duplicate"
    assert duplicate["duplicate_of"] == "a0"
    assert duplicate["result_hash"] is None
    events = [event for event in client.appended if event["type"] == "duplicate_attempt"]
    assert events and events[0]["payload"]["duplicate_of"] == "a0"
    attempt_events = [event for event in client.appended if event["type"] == "attempt"]
    assert attempt_events[0]["payload"]["status"] == "duplicate"
    assert attempt_events[0]["payload"]["duplicate_of"] == "a0"


# --------------------------------------------------------------------------
# Edge integrity (P4-11)
# --------------------------------------------------------------------------


def test_edge_contract_fields_and_candidate_default():
    edge = EdgeRecord(
        **{"from": "h1", "to": "h2", "type": "hypothesis"},
        precondition="需要两个身份",
        effect="确认越权",
        confidence=0.6,
    )
    payload = edge.model_dump(by_alias=True)
    assert payload["from"] == "h1"
    assert payload["to"] == "h2"
    assert payload["type"] == "hypothesis"
    assert payload["precondition"] == "需要两个身份"
    assert payload["effect"] == "确认越权"
    assert payload["evidence_ids"] == []
    assert payload["confidence"] == 0.6
    assert payload["status"] == "candidate"


def test_unverified_edge_can_never_be_confirmed():
    with pytest.raises(ValidationError):
        EdgeRecord(**{"from": "h1", "to": "h2"}, status="confirmed")
    confirmed = EdgeRecord(**{"from": "h1", "to": "h2"}, status="confirmed",
                           evidence_ids=["EV-1"])
    assert confirmed.status == "confirmed"
    with pytest.raises(ValidationError):
        EdgeRecord(**{"from": "", "to": "h2"})


def test_ai_side_edges_from_seeding_stay_candidate():
    """Hypothesis seeds + pivot edges are never promoted by the AI side."""
    seeds = seed_hypotheses({"attack_surface": ["/api/profile"]})
    edges = [pivot_edge("root", f"h{i}") for i, _ in enumerate(seeds)]
    for edge in edges:
        assert EdgeRecord(**edge).status == "candidate"
        assert EdgeRecord(**edge).evidence_ids == []
