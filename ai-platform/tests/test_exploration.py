"""Tests for the S5-07 exploration graph core.

Covers the eight-state intent machine (one happy path per state plus forbidden
edges), compare-and-set races, lease expiry / preemption / fencing, the
activity, token and session bookkeeping, and finding lineage backtracking.

Every test drives the graph with an injected fake clock, so lease windows and
rate computations are deterministic.
"""

import pytest

from app.runtime.exploration import (
    ClaimResult,
    EdgeKind,
    ExplorationError,
    ExplorationGraph,
    IllegalIntentTransition,
    IntentCleanup,
    IntentNotFound,
    IntentState,
    LeaseConflict,
    NodeKind,
    NodeNotFound,
    TokenBudgetExceeded,
    build_finding_lineage,
    describe_transitions,
    format_lineage,
    state_rank,
)


class FakeClock:
    """Deterministic monotonic clock for lease and rate assertions."""

    def __init__(self, start: float = 1000.0) -> None:
        self.value = float(start)

    def __call__(self) -> float:
        return self.value

    def advance(self, seconds: float) -> float:
        self.value += float(seconds)
        return self.value


@pytest.fixture()
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture()
def graph(clock: FakeClock) -> ExplorationGraph:
    return ExplorationGraph(exploration_id=42, label="unit", clock=clock)


def build_finding(graph: ExplorationGraph) -> dict:
    """Create asset -> intent -> attempt -> evidence -> finding and return ids."""
    asset = graph.add_asset({"host": "app.local", "port": 443})
    intent = graph.add_intent({"summary": "probe login"}, anchors=[asset])
    graph.claim_intent(intent, "worker-1", lease_seconds=60)
    attempt = graph.add_attempt(intent, {"tool": "curl", "args": ["-i", "/login"]})
    evidence = graph.add_evidence(attempt, {"asset_ids": [asset], "status": 200})
    finding = graph.add_finding(intent, evidence_id=evidence, asset_ids=[asset],
                                payload={"title": "reflected XSS"}, severity="high")
    return {"asset": asset, "intent": intent, "attempt": attempt,
            "evidence": evidence, "finding": finding}


# ---------------------------------------------------------------------------
# the eight states: one happy path each
# ---------------------------------------------------------------------------


def test_queued_intent_is_claimable_and_runs(graph: ExplorationGraph) -> None:
    intent = graph.add_intent({"summary": "queued one"}, priority=3)
    assert graph.get_intent(intent).state is IntentState.QUEUED
    assert graph.get_intent(intent).state.is_claimable is True

    claimed = graph.claim_intent(intent, "worker-1", lease_seconds=30)

    assert isinstance(claimed, ClaimResult)
    assert claimed.claimed is True and bool(claimed) is True
    assert claimed.fencing_token == 1
    node = graph.get_intent(intent)
    assert node.state is IntentState.RUNNING
    assert node.owner == "worker-1"
    assert node.lease_expires_at == 1030.0
    assert graph.frontier() == []
    assert graph.list_intents(IntentState.RUNNING) == [node]


def test_running_intent_completes_to_done(graph: ExplorationGraph) -> None:
    intent = graph.add_intent({"summary": "finish me"})
    graph.claim_intent(intent, "worker-1", lease_seconds=30)

    result = graph.complete_intent(intent, "done: 3 findings", tokens=120)

    node = graph.get_intent(intent)
    assert node.state is IntentState.DONE
    assert node.state.is_terminal is True
    assert node.state.is_open is False
    assert result["state"] == "done"
    assert node.completed_at == 1000.0
    assert node.owner == ""
    assert graph.token_ledger()["spent"]["total"] == 120
    assert graph.token_remaining() is None


def test_block_intent_records_reason_and_blocker_fact(graph: ExplorationGraph) -> None:
    intent = graph.add_intent({"summary": "blocked one"})
    graph.claim_intent(intent, "worker-1", lease_seconds=30)

    assert graph.block_intent(intent, "401 wall") is True

    node = graph.get_intent(intent)
    assert node.state is IntentState.BLOCKED
    assert node.blocked_reason == "401 wall"
    assert node.owner == ""
    facts = [graph.get_node(fid).payload for fid in graph.facts_yielded(intent)]
    assert any(item.get("reason") == "401 wall" for item in facts)
    assert EdgeKind.BLOCKER.value in graph.edge_kinds_used()
    assert graph.intent_count(IntentState.BLOCKED) == 1


def test_abandon_intent_from_queued(graph: ExplorationGraph) -> None:
    intent = graph.add_intent({"summary": "dead end"})

    assert graph.abandon_intent(intent, "no signal") is True
    with pytest.raises(IllegalIntentTransition):
        graph.abandon_intent(intent, "again")

    assert graph.get_intent(intent).state is IntentState.ABANDONED
    assert graph.intent_count(IntentState.ABANDONED) == 1
    assert EdgeKind.ABANDON.value in graph.edge_kinds_used()


def test_cancel_intent_keeps_facts_and_closes_session(graph: ExplorationGraph) -> None:
    ids = build_finding(graph)
    session = graph.session_open("s-cancel", intent_id=ids["intent"])
    closed_activity = graph.activity_open(ids["intent"], worker="worker-1", tool="curl")
    graph.activity_close(closed_activity, tokens=50)
    graph.activity_open(ids["intent"], worker="worker-1", tool="nmap")

    cleanup = graph.cancel_intent(ids["intent"], "operator stop")

    assert isinstance(cleanup, IntentCleanup)
    assert cleanup.intents == 1
    assert cleanup.findings == 1
    assert cleanup.activities == 1
    assert cleanup.sessions == 1
    assert graph.get_intent(ids["intent"]).state is IntentState.CANCELLED
    assert graph.findings_for_intent(ids["intent"]) == [ids["finding"]]
    assert session["name"] == "s-cancel"
    assert graph.session_current() == ""
    assert EdgeKind.CANCEL.value in graph.edge_kinds_used()


def test_stale_after_lease_expiry(graph: ExplorationGraph, clock: FakeClock) -> None:
    intent = graph.add_intent({"summary": "slow worker"})
    graph.claim_intent(intent, "worker-1", lease_seconds=5)
    clock.advance(6)

    assert graph.lease_expired(intent) is True
    assert graph.expire_stale_intents() == 1
    assert graph.expire_stale_intents() == 0
    assert graph.get_intent(intent).state is IntentState.STALE
    assert graph.intent_count(IntentState.STALE) == 1


def test_soft_delete_then_restore(graph: ExplorationGraph) -> None:
    intent = graph.add_intent({"summary": "duplicate"})

    deleted = graph.soft_delete_intent(intent, "duplicate of #1")

    assert deleted["state"] == "soft_deleted"
    assert deleted["previous_state"] == "queued"
    assert deleted["delete_reason"] == "duplicate of #1"
    assert deleted["restore_state"] == "queued"
    assert graph.get_intent(intent).state is IntentState.SOFT_DELETED

    restored = graph.restore_intent(intent)

    assert restored["restored"] is True
    assert graph.get_intent(intent).state is IntentState.QUEUED
    assert graph.get_intent(intent).delete_reason == ""
    assert graph.frontier()[0].id == intent


def test_reopen_from_blocked_abandoned_and_cancelled(graph: ExplorationGraph) -> None:
    blocked = graph.add_intent({"summary": "b"})
    graph.block_intent(blocked, "wall")
    abandoned = graph.add_intent({"summary": "a"})
    graph.abandon_intent(abandoned, "dead")
    cancelled = graph.add_intent({"summary": "c"})
    graph.cancel_intent(cancelled, "stop")

    assert graph.reopen_intent(blocked, "retry") is True
    assert graph.reopen_intent(abandoned, "retry") is True
    assert graph.reopen_intent(cancelled, "retry") is True

    for intent in (blocked, abandoned, cancelled):
        assert graph.get_intent(intent).state is IntentState.QUEUED
    assert graph.reopen_blocked_intents() == 0
    assert EdgeKind.REOPEN.value in graph.edge_kinds_used()


def test_reopen_blocked_intents_is_a_batch(graph: ExplorationGraph) -> None:
    first = graph.add_intent({"summary": "b1"})
    second = graph.add_intent({"summary": "b2"})
    graph.block_intent(first, "outage")
    graph.block_intent(second, "outage")

    assert graph.reopen_blocked_intents("llm outage over") == 2
    assert graph.reopen_blocked_intents() == 0
    assert graph.intent_count(IntentState.QUEUED) == 2


def test_every_state_is_reachable(graph: ExplorationGraph, clock: FakeClock) -> None:
    queued = graph.add_intent({"summary": "queued"})
    running = graph.add_intent({"summary": "running"})
    done = graph.add_intent({"summary": "done"})
    blocked = graph.add_intent({"summary": "blocked"})
    abandoned = graph.add_intent({"summary": "abandoned"})
    cancelled = graph.add_intent({"summary": "cancelled"})
    stale = graph.add_intent({"summary": "stale"})
    deleted = graph.add_intent({"summary": "deleted"})

    graph.claim_intent(running, "w", lease_seconds=600)
    graph.claim_intent(done, "w")
    graph.complete_intent(done)
    graph.block_intent(blocked, "wall")
    graph.abandon_intent(abandoned, "dead")
    graph.cancel_intent(cancelled, "stop")
    graph.claim_intent(stale, "w", lease_seconds=5)
    clock.advance(10)
    graph.expire_stale_intents()
    graph.soft_delete_intent(deleted, "dup")

    assert graph.intent_count() == 8
    for state in IntentState:
        assert graph.intent_count(state) == 1, state
    assert graph.get_intent(queued).state is IntentState.QUEUED
    assert graph.get_intent(running).state is IntentState.RUNNING


# ---------------------------------------------------------------------------
# illegal transitions
# ---------------------------------------------------------------------------


def test_done_intent_cannot_restart(graph: ExplorationGraph) -> None:
    intent = graph.add_intent({"summary": "finished"})
    graph.claim_intent(intent, "w")
    graph.complete_intent(intent)

    with pytest.raises(IllegalIntentTransition):
        graph.set_intent_state(intent, IntentState.RUNNING)
    with pytest.raises(IllegalIntentTransition):
        graph.claim_intent(intent, "w2")


def test_queued_intent_cannot_jump_to_done(graph: ExplorationGraph) -> None:
    intent = graph.add_intent({"summary": "not started"})

    with pytest.raises(IllegalIntentTransition) as excinfo:
        graph.set_intent_state(intent, IntentState.DONE)

    assert excinfo.value.source == "queued"
    assert excinfo.value.target == "done"
    assert graph.get_intent(intent).state is IntentState.QUEUED


def test_reopen_rejects_running_and_restore_rejects_live(graph: ExplorationGraph) -> None:
    intent = graph.add_intent({"summary": "running now"})
    graph.claim_intent(intent, "w")

    with pytest.raises(IllegalIntentTransition):
        graph.reopen_intent(intent)
    with pytest.raises(IllegalIntentTransition):
        graph.restore_intent(intent)


def test_cancel_rejects_done_and_cancelled(graph: ExplorationGraph) -> None:
    done = graph.add_intent({"summary": "done"})
    graph.claim_intent(done, "w")
    graph.complete_intent(done)
    cancelled = graph.add_intent({"summary": "cancelled"})
    graph.cancel_intent(cancelled)

    with pytest.raises(IllegalIntentTransition):
        graph.cancel_intent(done)
    with pytest.raises(IllegalIntentTransition):
        graph.cancel_intent(cancelled)


def test_soft_delete_rejects_terminal_intent(graph: ExplorationGraph) -> None:
    intent = graph.add_intent({"summary": "done"})
    graph.claim_intent(intent, "w")
    graph.complete_intent(intent)

    with pytest.raises(IllegalIntentTransition):
        graph.soft_delete_intent(intent, "why not")


def test_unknown_state_and_unknown_intent_raise(graph: ExplorationGraph) -> None:
    intent = graph.add_intent({"summary": "x"})

    with pytest.raises(ValueError):
        graph.set_intent_state(intent, "no-such-state")
    with pytest.raises(IntentNotFound):
        graph.claim_intent(9999, "w")
    with pytest.raises(NodeNotFound):
        graph.get_node(9999)


# ---------------------------------------------------------------------------
# compare and set
# ---------------------------------------------------------------------------


def test_cas_applies_when_state_matches(graph: ExplorationGraph) -> None:
    intent = graph.add_intent({"summary": "cas"})

    assert graph.compare_and_set_intent_state(
        intent, IntentState.QUEUED, IntentState.RUNNING) is True
    assert graph.get_intent(intent).state is IntentState.RUNNING
    assert graph.get_intent(intent).owner == ""
    assert graph.compare_and_set_intent_state(
        intent, IntentState.RUNNING, IntentState.RUNNING) is True


def test_cas_conflict_returns_false_without_mutation(graph: ExplorationGraph) -> None:
    intent = graph.add_intent({"summary": "cas"})
    graph.claim_intent(intent, "worker-1")
    version = graph.get_intent(intent).content_version

    assert graph.compare_and_set_intent_state(
        intent, IntentState.QUEUED, IntentState.DONE) is False

    node = graph.get_intent(intent)
    assert node.state is IntentState.RUNNING
    assert node.content_version == version
    assert node.owner == "worker-1"


def test_cas_illegal_edge_raises_when_expected_matches(graph: ExplorationGraph) -> None:
    intent = graph.add_intent({"summary": "blocked"})
    graph.block_intent(intent, "wall")

    with pytest.raises(IllegalIntentTransition):
        graph.compare_and_set_intent_state(
            intent, IntentState.BLOCKED, IntentState.DONE)


# ---------------------------------------------------------------------------
# leases
# ---------------------------------------------------------------------------


def test_claim_refused_while_lease_alive(graph: ExplorationGraph) -> None:
    intent = graph.add_intent({"summary": "leased"})
    first = graph.claim_intent(intent, "worker-1", lease_seconds=30)

    second = graph.claim_intent(intent, "worker-2", lease_seconds=30)

    assert first.claimed is True
    assert second.claimed is False and bool(second) is False
    assert second.reason == "lease_held"
    assert second.owner == "worker-1"
    assert graph.get_intent(intent).fencing_token == 1


def test_claim_after_expiry_preempts_and_fences(graph: ExplorationGraph,
                                                clock: FakeClock) -> None:
    intent = graph.add_intent({"summary": "expiring"})
    graph.claim_intent(intent, "worker-1", lease_seconds=10)
    clock.advance(11)

    takeover = graph.claim_intent(intent, "worker-2", lease_seconds=10)

    assert takeover.claimed is True
    assert takeover.preempted is True
    assert takeover.previous_owner == "worker-1"
    assert takeover.fencing_token == 2
    node = graph.get_intent(intent)
    assert node.owner == "worker-2"
    assert node.lease_expires_at == 1021.0


def test_force_claim_preempts_live_lease(graph: ExplorationGraph) -> None:
    intent = graph.add_intent({"summary": "stuck"})
    graph.claim_intent(intent, "worker-1", lease_seconds=600)

    forced = graph.claim_intent(intent, "worker-2", lease_seconds=60, force=True)

    assert forced.claimed is True
    assert forced.reason == "preempted"
    assert forced.fencing_token == 2
    assert graph.get_intent(intent).owner == "worker-2"


def test_renew_lease_requires_the_holder(graph: ExplorationGraph,
                                        clock: FakeClock) -> None:
    intent = graph.add_intent({"summary": "renew"})
    graph.claim_intent(intent, "worker-1", lease_seconds=10)

    assert graph.renew_lease(intent, "worker-1", 50) == 1050.0
    with pytest.raises(LeaseConflict):
        graph.renew_lease(intent, "worker-2", 50)

    clock.advance(70)
    with pytest.raises(LeaseConflict):
        graph.renew_lease(intent, "worker-1", 50)


def test_claim_rejects_empty_owner_and_caps_lease(graph: ExplorationGraph) -> None:
    intent = graph.add_intent({"summary": "caps"})

    with pytest.raises(LeaseConflict):
        graph.claim_intent(intent, "")

    claimed = graph.claim_intent(intent, "worker-1", lease_seconds=10 ** 9)

    assert claimed.claimed is True
    assert claimed.lease_expires_at == 1000.0 + 86400.0


def test_reset_running_intents_recovers_zombies(graph: ExplorationGraph) -> None:
    zombie = graph.add_intent({"summary": "zombie"})
    live = graph.add_intent({"summary": "live"})
    graph.set_intent_state(zombie, IntentState.RUNNING)
    graph.claim_intent(live, "worker-1", lease_seconds=600)

    reset = graph.reset_running_intents(live_owners=["worker-1"])

    assert reset == 1
    assert graph.get_intent(zombie).state is IntentState.QUEUED
    assert graph.get_intent(zombie).fencing_token == 1
    assert graph.get_intent(live).state is IntentState.RUNNING
    assert graph.get_intent(live).owner == "worker-1"


def test_release_lease_requeues(graph: ExplorationGraph) -> None:
    intent = graph.add_intent({"summary": "release"})
    graph.claim_intent(intent, "worker-1", lease_seconds=60)

    released = graph.release_lease(intent, "worker-1", "requeue")

    assert released["state"] == "queued"
    assert released["released_by"] == "worker-1"
    assert graph.get_intent(intent).owner == ""
    assert graph.frontier()[0].id == intent
    with pytest.raises(IllegalIntentTransition):
        graph.release_lease(intent, "worker-1", "requeue")


# ---------------------------------------------------------------------------
# activity
# ---------------------------------------------------------------------------


def test_activity_lifecycle_and_digest(graph: ExplorationGraph,
                                       clock: FakeClock) -> None:
    intent = graph.add_intent({"summary": "activity"})
    first = graph.activity_open(intent, worker="w1", tool="curl", summary="GET /login")
    clock.advance(2)
    graph.activity_touch(first, detail="200 OK", metadata={"status": 200})
    closed = graph.activity_close(first, tokens={"input_tokens": 30, "output_tokens": 10})
    second = graph.activity_open(intent, worker="w1", tool="ffuf", summary="dir brute")
    graph.activity_close(second, is_error=True)

    assert closed["duration"] == 2.0
    assert closed["tokens"]["total"] == 40
    assert graph.activity_count() == 2
    assert graph.activity_count(intent_id=intent) == 2
    assert graph.activity_count(kind="step") == 2
    digest = graph.activity_digest(intent)
    assert digest["count"] == 2
    assert digest["errors"] == 1
    assert digest["tools"] == {"curl": 1, "ffuf": 1}
    assert digest["dominant_tool"] == "curl"
    assert digest["tokens"]["total"] == 40
    assert graph.activity_digest()["count"] == 2
    assert graph.activity_by_intent() == {intent: 2}
    assert [row[0] for row in graph.activity_timeline(intent)] == [first, second]
    assert graph.activity_last(intent, limit=1)[0]["id"] == second
    assert [row["id"] for row in graph.activity_since(0)] == [first, second]
    assert [row["id"] for row in graph.activity_since(first)] == [second]
    assert graph.activity_trace(intent)[0]["id"] == first
    assert graph.activity_rate(intent, window_seconds=60, now=1002.0) > 0.0
    assert graph.activity_rate(intent, window_seconds=0) == 0.0
    assert graph.activity_rate(intent, window_seconds=-5) == 0.0


def test_activity_merge_folds_duplicates(graph: ExplorationGraph) -> None:
    intent = graph.add_intent({"summary": "dupes"})
    first = graph.activity_open(intent, tool="nmap", summary="-sV")
    graph.activity_close(first, tokens=10)
    second = graph.activity_open(intent, tool="nmap", summary="-sV")
    graph.activity_close(second, tokens=5)

    result = graph.activity_merge(intent)

    assert result["merged"] == 1
    assert result["kept"] == [first]
    assert graph.activity_count(intent_id=intent) == 1
    assert graph.activity_count(intent_id=intent, include_merged=True) == 2
    survivors = graph.activity_trace(intent)
    assert survivors[0]["id"] == first
    assert survivors[0]["tokens"]["total"] == 15


def test_activity_prune_keeps_the_newest(graph: ExplorationGraph,
                                        clock: FakeClock) -> None:
    intent = graph.add_intent({"summary": "prune"})
    ids = []
    for index in range(4):
        activity = graph.activity_open(intent, tool=f"tool{index}")
        graph.activity_close(activity)
        ids.append(activity)
        clock.advance(1)

    removed = graph.activity_prune(keep=1)

    assert removed == 3
    assert graph.activity_count() == 1
    assert graph.activity_trace(intent)[0]["id"] == ids[-1]
    assert graph.activity_prune(keep=10) == 0


def test_activity_export_import_roundtrip(graph: ExplorationGraph,
                                          clock: FakeClock) -> None:
    intent = graph.add_intent({"summary": "export"})
    activity = graph.activity_open(intent, worker="w1", tool="whatweb",
                                   summary="fingerprint", metadata={"k": "v"})
    graph.activity_close(activity, tokens=7, is_error=True)
    rows = graph.activity_export()

    other = ExplorationGraph(exploration_id=43, clock=clock)

    assert other.activity_import(rows) == 1
    assert other.activity_count() == 1
    restored = other.activity_last(limit=1)[0]
    assert restored["tool"] == "whatweb"
    assert restored["is_error"] is True
    assert restored["tokens"]["total"] == 7
    assert other.activity_digest()["errors"] == 1


# ---------------------------------------------------------------------------
# tokens
# ---------------------------------------------------------------------------


def test_token_budget_tracks_spend(graph: ExplorationGraph) -> None:
    intent = graph.add_intent({"summary": "budget"})
    assert graph.token_remaining() is None
    assert graph.token_exhausted() is False

    graph.token_budget_set(1000)
    graph.token_spend(300, intent_id=intent, worker="w1")

    assert graph.token_remaining() == 700
    assert graph.token_exhausted() is False
    ledger = graph.token_ledger()
    assert ledger["spent"]["total"] == 300
    assert ledger["by_intent"][str(intent)] == 300
    assert ledger["by_worker"]["w1"] == 300
    assert ledger["remaining"] == 700
    assert graph.token_rollup(intent)["tokens"]["total"] == 300
    assert graph.token_rollup(intent)["activities"] == 0


def test_token_budget_overflow_raises(graph: ExplorationGraph) -> None:
    intent = graph.add_intent({"summary": "cap"})
    graph.token_budget_set(100, intent_id=intent)
    graph.token_spend(60, intent_id=intent)

    with pytest.raises(TokenBudgetExceeded):
        graph.token_spend(50, intent_id=intent)
    assert graph.token_remaining(intent) == 40

    graph.token_budget_set(300)
    assert graph.token_remaining() == 240
    with pytest.raises(TokenBudgetExceeded):
        graph.token_spend(300)
    graph.token_spend(240)
    assert graph.token_exhausted() is True


def test_negative_token_amounts_are_rejected(graph: ExplorationGraph) -> None:
    with pytest.raises(ValueError):
        graph.token_budget_set(-1)
    with pytest.raises(ValueError):
        graph.token_spend({"input_tokens": -5})


# ---------------------------------------------------------------------------
# sessions and segments
# ---------------------------------------------------------------------------


def test_session_scope_collects_activities_and_tokens(graph: ExplorationGraph) -> None:
    intent = graph.add_intent({"summary": "session"})
    session = graph.session_open("s1", intent_id=intent, worker="w1")
    activity = graph.activity_open(intent, worker="w1", tool="curl")
    graph.activity_close(activity, tokens=25)

    assert session["name"] == "s1"
    assert session["open"] is True
    assert graph.session_current() == "s1"
    stats = graph.token_stats_by_session()
    assert stats[0]["session"] == "s1"
    assert stats[0]["total"] == 25

    closed = graph.session_close(outcome="done")

    assert closed["outcome"] == "done"
    assert closed["open"] is False
    assert closed["activities"] == 1
    assert graph.session_current() == ""
    with pytest.raises(ExplorationError):
        graph.session_close("s-missing")


def test_session_open_twice_is_rejected(graph: ExplorationGraph) -> None:
    graph.session_open("dup")

    with pytest.raises(LeaseConflict):
        graph.session_open("dup")


def test_segment_switch_routes_new_activities(graph: ExplorationGraph) -> None:
    intent = graph.add_intent({"summary": "segments"})
    assert graph.segment_current() == 0
    first = graph.activity_open(intent, tool="one")

    assert graph.segment_new("fresh") == 1
    assert graph.segment_current() == 1
    second = graph.activity_open(intent, tool="two")

    segments = {row["id"]: row["segment"] for row in graph.activity_since(0)}
    assert segments[first] == 0
    assert segments[second] == 1
    assert graph.segment_close()["open"] is False
    assert graph.segment_new("again") == 2


# ---------------------------------------------------------------------------
# lineage
# ---------------------------------------------------------------------------


def test_lineage_backtracks_evidence_attempt_intent_asset(graph: ExplorationGraph) -> None:
    ids = build_finding(graph)

    lineage = build_finding_lineage(ids["finding"], graph)

    assert lineage.complete is True
    assert lineage.intent_id == ids["intent"]
    assert lineage.asset_ids == (ids["asset"],)
    assert lineage.depth == 2
    assert lineage.chain == (
        f"asset:{ids['asset']}",
        f"intent:{ids['intent']}",
        f"attempt:{ids['attempt']}",
        f"evidence:{ids['evidence']}",
        f"finding:{ids['finding']}",
    )
    assert format_lineage(lineage) == " -> ".join(lineage.chain)
    assert len(lineage.fingerprint) == 12
    assert any(rel == "evidence" for _, rel, _ in lineage.edges)
    assert any(rel == "attempt" for _, rel, _ in lineage.edges)
    assert graph.lineage_path(ids["finding"]) == list(lineage.chain)
    assert graph.intent_lineage(ids["intent"]).intent_id == ids["intent"]
    assert graph.finding_intents() == {ids["finding"]: ids["intent"]}
    assert ids["asset"] in lineage.node_ids
    assert ids["intent"] in lineage.node_ids


def test_lineage_of_unknown_node_is_empty(graph: ExplorationGraph) -> None:
    lineage = graph.finding_lineage(4242)

    assert lineage.chain == ()
    assert lineage.node_ids == ()
    assert lineage.intent_id is None
    assert lineage.complete is False
    assert lineage.depth == 0
    assert format_lineage(lineage) == ""
    assert build_finding_lineage({"id": 7}, graph).fingerprint == ""


def test_lineage_ignores_blocker_and_lease_facts(graph: ExplorationGraph,
                                                 clock: FakeClock) -> None:
    ids = build_finding(graph)
    graph.block_intent(ids["intent"], "wall")
    clock.advance(61)
    graph.expire_stale_intents()

    lineage = graph.finding_lineage(ids["finding"])

    kinds = {entry.split(":")[0] for entry in lineage.chain}
    assert kinds == {"asset", "intent", "attempt", "evidence", "finding"}
    assert graph.get_intent(ids["intent"]).state is IntentState.BLOCKED


# ---------------------------------------------------------------------------
# topology, frontier and purge
# ---------------------------------------------------------------------------


def test_frontier_orders_by_priority_then_age(graph: ExplorationGraph) -> None:
    low = graph.add_intent({"summary": "low"}, priority=1)
    high = graph.add_intent({"summary": "high"}, priority=9)
    same = graph.add_intent({"summary": "same as low"}, priority=1)

    order = [node.id for node in graph.frontier()]

    assert order == [high, low, same]
    assert [node.id for node in graph.frontier(limit=1)] == [high]
    assert len(graph.frontier(limit=0)) == 3
    graph.set_intent_state(low, IntentState.RUNNING)
    assert low not in [node.id for node in graph.frontier()]


def test_graph_topology_records_every_fact_family(graph: ExplorationGraph) -> None:
    ids = build_finding(graph)
    graph.add_hypothesis(ids["intent"], {"claim": "login is IDOR"})
    graph.add_fact(ids["intent"], {"event": "negative result"})
    graph.block_intent(ids["intent"], "wall")
    graph.reopen_intent(ids["intent"])
    graph.abandon_intent(ids["intent"], "budget")
    graph.reopen_intent(ids["intent"])
    graph.cancel_intent(ids["intent"], "operator")
    graph.reopen_intent(ids["intent"])
    graph.claim_intent(ids["intent"], "worker-9")

    kinds = set(graph.edge_kinds_used())

    assert {"attempt", "evidence", "asset", "finding", "hypothesis",
            "blocker", "reopen", "abandon", "cancel", "claim", "lease",
            "lineage"} <= kinds
    assert graph.stats()["intent"] == 1
    assert graph.get_node(ids["intent"]).anchors == [ids["asset"]]
    assert graph.anchor(ids["intent"], 77) is True
    assert graph.anchor(ids["intent"], 77) is False
    assert graph.add_goal({"text": "report"}) > 0
    assert graph.has_open_goal() is True
    assert graph.edges(EdgeKind.HYPOTHESIS)
    assert graph.link(ids["intent"], EdgeKind.ASSET, ids["asset"], meta={"k": "v"}) is True


def test_purge_removes_exclusive_descendants_but_keeps_assets(graph: ExplorationGraph) -> None:
    ids = build_finding(graph)

    cleanup = graph.purge_intent(ids["intent"])

    assert cleanup.intents == 1
    assert cleanup.findings == 1
    assert cleanup.activities == 0
    assert cleanup.edges >= 1
    with pytest.raises(IntentNotFound):
        graph.get_intent(ids["intent"])
    with pytest.raises(NodeNotFound):
        graph.get_node(ids["finding"])
    assert graph.get_node(ids["asset"]).kind is NodeKind.ASSET
    assert graph.intent_count() == 0


def test_state_machine_helpers_are_consistent(graph: ExplorationGraph) -> None:
    table = describe_transitions()

    assert "running" in table["queued"]
    assert table["done"] == []
    assert table["cancelled"] == ["queued"]
    assert graph.can_transition("blocked", "queued") is True
    assert graph.can_transition("done", "blocked") is False
    assert graph.can_transition("nonsense", "queued") is False
    assert state_rank("queued") == 0
    assert state_rank("done") == 6
    assert state_rank("unknown") == 99
    assert IntentState.DONE.rank() == 6
    assert IntentState.BLOCKED.is_claimable is False
    assert IntentState.STALE.is_claimable is True


def test_extremes_do_not_blow_up(clock: FakeClock) -> None:
    empty = ExplorationGraph()

    assert empty.frontier() == []
    assert empty.list_intents(limit=-5) == []
    assert empty.activity_count() == 0
    assert empty.activity_rate(window_seconds=0) == 0.0
    assert empty.token_remaining() is None
    assert empty.token_exhausted() is False
    assert empty.stats() == {}
    assert empty.edge_kinds_used() == []
    assert empty.finding_lineage(1).complete is False
    assert empty.intent_count(IntentState.DONE) == 0
    assert empty.activity_import([]) == 0

    graph = ExplorationGraph(exploration_id=0, clock=clock)
    intent = graph.add_intent({"summary": "huge"}, priority=10 ** 6)
    claimed = graph.claim_intent(intent, "w", lease_seconds=0.5)
    assert claimed.claimed is True
    clock.advance(0.6)
    assert graph.claim_intent(intent, "w2", lease_seconds=0.5).claimed is True
    assert graph.activity_count(intent_id=123456) == 0
    assert graph.activity_digest(intent)["count"] == 0
    assert graph.token_rollup(999)["tokens"]["total"] == 0
    assert graph.release_lease(intent, "w2", "unknown-outcome")["state"] == "queued"
