"""Runtime provenance (attempt/evidence/finding) and real frontier intent reuse.

These tests drive ``ReasoningRuntime.step`` / ``step_many`` with the Fake*
doubles from ``test_wiring_service`` (no backend, no LLM, no redis) and assert
on the real :class:`ExplorationGraph`:

* a normal tool step writes ``intent --attempt--> attempt --evidence--> evidence``
  with the backend evidence id stored as a string in the evidence payload;
* ``verify_hypothesis`` and tool-returned ``finding_id`` write a finding node
  linked to the intent and evidence nodes;
* ``step(intent_id=...)`` reuses a queued frontier intent (or a RUNNING intent
  already claimed by the same owner) instead of creating an isolated intent;
  non-reusable ids fall back to a new intent with a visible reason;
* ``step_many`` passes each frontier intent id through and evidence lands under
  the matching intent without a double-claim; the worker serial path forwards
  the first planned frontier intent id.
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.runtime.exploration import EdgeKind, IntentState  # noqa: E402
from test_wiring_service import (  # noqa: E402
    FakeClient,
    FakeExecutor,
    _runtime,
)

TARGET = "https://app.example"


def _edges(graph, rel, **match):
    return [edge for edge in graph.edges(rel=rel)
            if all(getattr(edge, key) == value for key, value in match.items())]


def test_step_tool_result_creates_attempt_and_evidence_linked_to_intent():
    client = FakeClient()
    runtime = _runtime(client)

    result = asyncio.run(runtime.step("t1", user_intent="先取基线"))
    graph = runtime._exploration_graphs["t1"]
    intent_id = result["exploration"]["intent_id"]
    attempt_id = result["exploration"]["attempt_node_id"]

    assert intent_id is not None and attempt_id is not None
    assert graph.intent_count() == 1
    assert graph.stats()["attempt"] == 1
    assert graph.stats()["evidence"] == 1

    # backend evidence id (string) is stored in the graph's evidence payload.
    evidence_id = result["observation"]["evidence_ids"][0]
    assert evidence_id == "EV-1"
    evidence_edges = _edges(graph, EdgeKind.EVIDENCE, src=attempt_id)
    assert [edge.dst for edge in evidence_edges] == result["exploration"]["evidence_node_ids"]
    evidence_node = graph.get_node(evidence_edges[0].dst)
    assert evidence_node.kind.value == "evidence"
    assert evidence_node.payload["evidence_id"] == "EV-1"
    assert isinstance(evidence_node.payload["evidence_id"], str)

    # intent --attempt--> attempt and the attempt payload carries real step facts.
    attempt_edges = _edges(graph, EdgeKind.ATTEMPT, src=intent_id)
    assert [edge.dst for edge in attempt_edges] == [attempt_id]
    attempt_node = graph.get_node(attempt_id)
    assert attempt_node.payload["tool"] == "http_request"
    assert attempt_node.payload["stage"] == "execute"
    assert attempt_node.payload["fingerprint"] == result["fingerprint"]
    assert attempt_node.payload["args_hash"]
    assert result["exploration"]["degraded"] == ""
    assert graph.get_intent(intent_id).state is IntentState.DONE


def test_step_verified_finding_creates_finding_linked_to_evidence_and_intent():
    client = FakeClient()
    runtime = _runtime(
        client,
        observation={
            "tool": "http_request", "ok": True, "summary": "SQLi confirmed",
            "data": {}, "verified": True, "evidence_ids": [], "artifacts": [],
            "verification": {"title": "SQL injection", "severity": "high"},
        },
    )

    result = asyncio.run(runtime.step("t1"))
    graph = runtime._exploration_graphs["t1"]
    intent_id = result["exploration"]["intent_id"]
    evidence_id = result["exploration"]["evidence_node_ids"][0]
    finding_id = result["exploration"]["finding_node_ids"][0]

    assert graph.stats()["finding"] == 1
    finding_node = graph.get_node(finding_id)
    assert finding_node.kind.value == "finding"
    assert finding_node.payload["finding_id"] == "f1"
    assert isinstance(finding_node.payload["finding_id"], str)
    assert finding_node.payload["source"] == "verify_hypothesis"

    # finding node is reachable from both the evidence node and the intent.
    finding_sources = {edge.src for edge in _edges(graph, EdgeKind.FINDING, dst=finding_id)}
    assert {evidence_id, intent_id} <= finding_sources
    lineage_edges = _edges(graph, EdgeKind.LINEAGE, src=finding_id, dst=intent_id)
    assert lineage_edges, "finding --lineage--> intent must exist"

    lineage = graph.finding_lineage(finding_id)
    assert lineage.intent_id == intent_id
    assert finding_id in lineage.node_ids
    assert evidence_id in lineage.node_ids
    assert result["exploration"]["attempt_node_id"] in lineage.node_ids
    # asset anchors intentionally stay empty until the asset ledger is wired.
    assert lineage.asset_ids == ()
    assert lineage.complete is False


def test_step_tool_observation_finding_id_creates_linked_finding_node():
    client = FakeClient()
    runtime = _runtime(
        client,
        observation={
            "tool": "http_request", "ok": True, "summary": "finding created",
            "data": {}, "verified": False,
            "evidence_ids": ["EV-tool-9", "EV-tool-9"],
            "finding_id": "f-tool-9", "artifacts": [],
        },
    )

    result = asyncio.run(runtime.step("t1"))
    graph = runtime._exploration_graphs["t1"]
    intent_id = result["exploration"]["intent_id"]

    # duplicate backend evidence ids within a step map to one node.
    assert graph.stats()["evidence"] == 1
    evidence_id = result["exploration"]["evidence_node_ids"][0]
    assert graph.get_node(evidence_id).payload["evidence_id"] == "EV-tool-9"
    assert graph.stats()["finding"] == 1
    finding_id = result["exploration"]["finding_node_ids"][0]
    finding_node = graph.get_node(finding_id)
    assert finding_node.payload["finding_id"] == "f-tool-9"
    assert finding_node.payload["source"] == "tool_observation"
    finding_sources = {edge.src for edge in _edges(graph, EdgeKind.FINDING, dst=finding_id)}
    assert {evidence_id, intent_id} <= finding_sources


def test_step_reuses_queued_intent_when_intent_id_supplied():
    client = FakeClient()
    runtime = _runtime(client)
    graph = runtime._graph_for("t1")
    queued_id = graph.add_intent({"summary": "frontier: verify /login", "task_id": "t1"})

    result = asyncio.run(runtime.step("t1", intent_id=queued_id))
    assert graph.intent_count() == 1, "must reuse the frontier intent, not add another"
    assert result["exploration"]["intent_id"] == queued_id
    assert result["exploration"]["reused"] is True
    assert result["exploration"]["reuse_reason"] == "claimed_queued"
    assert result["exploration"]["cas_done"] is True
    assert graph.get_intent(queued_id).state is IntentState.DONE
    assert _edges(graph, EdgeKind.ATTEMPT, src=queued_id)
    assert _edges(graph, EdgeKind.CLAIM, src=queued_id)


def test_step_without_intent_id_keeps_creating_new_intent():
    client = FakeClient()
    runtime = _runtime(client)
    graph = runtime._graph_for("t1")

    result = asyncio.run(runtime.step("t1"))
    assert graph.intent_count() == 1
    assert result["exploration"]["intent_id"] == graph.list_intents()[0].id
    assert result["exploration"]["reused"] is False
    assert result["exploration"]["reuse_reason"] == "created"
    assert result["exploration"]["cas_done"] is True
    assert result["exploration"]["attempt_node_id"] is not None


def test_step_falls_back_to_new_intent_when_requested_intent_is_done():
    client = FakeClient()
    runtime = _runtime(client)
    graph = runtime._graph_for("t1")
    done_id = graph.add_intent({"summary": "already finished", "task_id": "t1"})
    graph.claim_intent(done_id, owner="runtime:t1", lease_seconds=60)
    graph.set_intent_state(done_id, IntentState.DONE, reason="seed done")

    result = asyncio.run(runtime.step("t1", intent_id=done_id))
    assert graph.intent_count() == 2
    assert result["exploration"]["intent_id"] != done_id
    assert result["exploration"]["reused"] is False
    assert result["exploration"]["reuse_reason"].startswith("fallback:state_done")
    assert "intent_reuse_fallback" in result["exploration"]["degraded"]
    degraded_events = [event for event in client.appended
                       if event["type"] == "exploration_degraded"]
    assert degraded_events and "state_done" in degraded_events[0]["payload"]["reason"]


def test_step_reuses_running_intent_claimed_by_same_owner_without_double_claim():
    client = FakeClient()
    runtime = _runtime(client)
    graph = runtime._graph_for("t1")
    frontier_id = graph.add_intent({"summary": "fanout frontier", "task_id": "t1"})
    claim = graph.claim_intent(frontier_id, owner="runtime:t1", lease_seconds=60)
    assert claim.claimed is True and claim.fencing_token == 1

    result = asyncio.run(runtime.step("t1", intent_id=frontier_id))
    intent = graph.get_intent(frontier_id)
    assert graph.intent_count() == 1
    assert result["exploration"]["intent_id"] == frontier_id
    assert result["exploration"]["reused"] is True
    assert result["exploration"]["reuse_reason"] == "running_same_owner"
    assert intent.fencing_token == 1, "step must not claim the runner-owned intent again"
    assert intent.state is IntentState.RUNNING
    assert result["exploration"]["cas_done"] is False
    # the claim holder (FanOutRunner) releases it to done afterwards.
    graph.release_lease(frontier_id, owner="runtime:t1", outcome="done")
    assert graph.get_intent(frontier_id).state is IntentState.DONE
    assert _edges(graph, EdgeKind.ATTEMPT, src=frontier_id)
    assert _edges(graph, EdgeKind.EVIDENCE, src=result["exploration"]["attempt_node_id"])


def test_step_many_passes_frontier_intent_ids_and_evidence_lands_under_each_intent():
    client = FakeClient()
    runtime = _runtime(client)
    graph = runtime._graph_for("t1")
    first = graph.add_intent({
        "summary": "branch A", "task_id": "t1", "tool": "http_request",
        "args": {"url": f"{TARGET}/a"},
    })
    second = graph.add_intent({
        "summary": "branch B", "task_id": "t1", "tool": "http_request",
        "args": {"url": f"{TARGET}/b"},
    })

    calls: list[dict] = []
    real_step = runtime.step

    async def spy_step(task_id, **kwargs):
        value = await real_step(task_id, **kwargs)
        calls.append({"task_id": task_id, "kwargs": dict(kwargs), "value": value})
        return value

    runtime.step = spy_step  # type: ignore[assignment]
    out = asyncio.run(runtime.step_many("t1", concurrency=2, user_intent="TASK"))
    assert out["degraded"] == "", out["degraded"]
    assert graph.intent_count() == 2, "parallel steps must reuse frontier intents"
    assert sorted(call["kwargs"]["intent_id"] for call in calls) == [first, second]
    assert [item["status"] for item in out["results"]] == ["done", "done"]
    assert sorted(item["intent_id"] for item in out["results"]) == [str(first), str(second)]
    # FanOutRunner claims once per frontier intent; step reuses same-owner RUNNING.
    claim_events = [event for event in graph._events if event["event"] == "claimed"]
    assert len(claim_events) == 2

    seen_backend_ids: set[str] = set()
    for call in calls:
        value = call["value"]
        assert call["kwargs"]["intent_id"] == value["exploration"]["intent_id"]
        intent_id = value["exploration"]["intent_id"]
        assert value["exploration"]["reused"] is True
        assert value["exploration"]["reuse_reason"] == "running_same_owner"
        backend_evidence_id = value["observation"]["evidence_ids"][0]
        assert backend_evidence_id.startswith("EV-")
        seen_backend_ids.add(backend_evidence_id)
        # merge_results may add a dedupe fact with the same "attempt" edge family;
        # only real attempt nodes count as provenance.
        attempt_edges = [
            edge for edge in _edges(graph, EdgeKind.ATTEMPT, src=intent_id)
            if graph.get_node(edge.dst).kind.value == "attempt"
        ]
        assert len(attempt_edges) == 1, "evidence must hang under its own frontier intent"
        attempt_id = attempt_edges[0].dst
        assert value["exploration"]["attempt_node_id"] == attempt_id
        evidence_edges = _edges(graph, EdgeKind.EVIDENCE, src=attempt_id)
        assert len(evidence_edges) == 1
        evidence_node = graph.get_node(evidence_edges[0].dst)
        assert evidence_node.payload["evidence_id"] == backend_evidence_id
    assert seen_backend_ids == {"EV-1", "EV-2"}
    assert all(graph.get_intent(intent_id).state is IntentState.DONE
               for intent_id in (first, second))


def test_worker_serial_path_passes_first_planned_frontier_intent_id(monkeypatch, tmp_path):
    from test_fanout_worker import _KwRuntime, _TokenClient, _three_intents, _worker

    monkeypatch.setenv("AIAS_ENGINE_TICK", "0")
    monkeypatch.setenv("AIAS_RUNTIME_MAX_CONCURRENT_TASKS", "1")
    monkeypatch.setenv("AIAS_FANOUT", "1")
    monkeypatch.setenv("AIAS_FANOUT_CONCURRENCY", "1")
    monkeypatch.delenv("RUNTIME_USER_INTENT", raising=False)
    client = _TokenClient(["t1"])
    runtime = _KwRuntime(graph=_three_intents("t1"))
    worker = _worker(client, runtime, monkeypatch, tmp_path)

    asyncio.run(worker._tick_tasks())

    assert runtime.many_calls == []
    assert len(runtime.step_calls) == 1
    assert runtime.step_calls[0]["intent_id"] == 1
    assert client.put_calls == [("t1", 1)]


def test_provenance_write_failure_degrades_without_breaking_step():
    client = FakeClient()
    runtime = _runtime(client)
    graph = runtime._graph_for("t1")

    def boom(*_args, **_kwargs):
        raise RuntimeError("attempt store down")

    graph.add_attempt = boom
    result = asyncio.run(runtime.step("t1"))

    # the tool step still ran and returned normally.
    assert result["observation"]["ok"] is True
    assert len(runtime.executor.calls) == 1
    assert "attempt_write:RuntimeError" in result["exploration"]["degraded"]
    assert "attempt store down" in result["exploration"]["degraded"]
    assert result["exploration"]["attempt_node_id"] is None
    assert graph.intent_count() == 1
