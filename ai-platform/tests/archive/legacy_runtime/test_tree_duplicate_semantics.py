"""S2-05: a repeated attempt is recorded, never terminal, and can be revived.

Tree side: a repeat used to kill the branch. It is now logged as a repeat event,
the hypothesis keeps its status, the walk keeps going, and a branch that stopped
for other reasons is lifted back to ``open`` once the repeat shows up again.

Hypotheses side: ``apply_attempt(..., "duplicate")`` stays a pure no-op, checked
with real calls rather than by grepping the source.
"""
from __future__ import annotations

import copy
import re
from pathlib import Path

import pytest

from app.agent.tree import (
    STATUS_EXHAUSTED,
    STATUS_OPEN,
    add_hypothesis,
    duplicates_of,
    initial_tree,
    next_hypothesis,
    record_attempt,
    record_repeat,
    revive_hypothesis,
)
from app.runtime import hypotheses as hyp_rules

ARGS = {"method": "GET", "url": "http://target/"}


def test_duplicate_is_logged_not_terminal():
    tree = initial_tree("http://target/", "find flag")
    first = record_attempt(tree, "http_request", ARGS, status="failed")
    second = record_attempt(tree, "http_request", ARGS, status="failed")

    assert first["fingerprint"] == second["fingerprint"]
    assert second["status"] == "duplicate"

    h1 = tree["hypotheses"][0]
    assert h1["status"] == STATUS_OPEN      # the branch is still alive
    assert h1["failure_count"] == 1         # a repeat is not a failure

    # the walk still has work: frontier live, new hypotheses still accepted
    assert next_hypothesis(tree)["id"] == "H1"
    added = add_hypothesis(tree, "probe the second surface", dimension="recon")
    assert added["status"] == STATUS_OPEN
    assert [h["id"] for h in tree["hypotheses"]] == ["H1", added["id"]]
    assert tree["stats"]["total"] == 2


def test_duplicate_events_are_recorded_and_readable():
    tree = initial_tree("http://target/")
    record_attempt(tree, "http_request", ARGS, status="failed")            # A1
    second = record_attempt(tree, "http_request", ARGS, status="failed")   # A2
    third = record_attempt(tree, "http_request", ARGS, status="failed")    # A3

    events = duplicates_of(tree)
    assert len(events) == 1
    event = events[0]
    assert event["id"] == second["repeat_id"] == third["repeat_id"]
    assert event["hypothesis_id"] == "H1"
    assert event["fingerprint"] == second["fingerprint"]
    assert event["occurrences"] == second["repeat_count"] + 1
    assert event["attempt_ids"] == [second["id"], third["id"]]
    assert event["state"] == "repeated"
    assert duplicates_of(tree, "H1") == events
    assert duplicates_of(tree, "H7") == []
    assert tree["stats"]["duplicates"] == 2


def test_repeated_hypothesis_returns_to_the_frontier():
    tree = initial_tree("http://target/", "find flag")
    for i in range(3):
        record_attempt(tree, "http_request", {"url": f"http://target/{i}"},
                       status="failed")
    h1 = tree["hypotheses"][0]
    assert h1["status"] == STATUS_EXHAUSTED     # three real failures retire it
    assert next_hypothesis(tree) is None

    repeat_args = {"url": "http://target/0"}
    record_attempt(tree, "http_request", repeat_args, status="failed")
    assert h1["status"] == STATUS_EXHAUSTED     # the first occurrence only logs
    record_attempt(tree, "http_request", repeat_args, status="failed")

    assert h1["status"] == STATUS_OPEN          # the repeat lifts it back
    assert h1["reopened"] is True
    assert h1["reopen_count"] == 1
    assert h1["failure_count"] == 0
    assert next_hypothesis(tree)["id"] == "H1"
    event = duplicates_of(tree, "H1")[-1]
    assert event["state"] == "revived"
    assert event["revived"] is True
    assert tree["stats"]["exhausted"] == 0
    assert tree["stats"]["open"] == 1


def test_explicit_revive_flips_the_status_field():
    tree = initial_tree("http://target/")
    h1 = tree["hypotheses"][0]
    h1["status"] = STATUS_EXHAUSTED
    h1["failure_count"] = 3

    out = revive_hypothesis(tree, "H1", reason="manual")

    assert out is h1
    assert h1["status"] == STATUS_OPEN          # the field really changed
    assert h1["reopened"] is True
    assert h1["reopen_count"] == 1
    assert h1["reopen_reason"] == "manual"
    assert h1["failure_count"] == 0
    assert tree["stats"]["exhausted"] == 0
    assert tree["stats"]["open"] == 1
    assert next_hypothesis(tree)["id"] == "H1"


def test_apply_attempt_duplicate_leaves_object_and_store_unchanged():
    live = {
        "id": "h3", "status": "open", "claim": "c", "confidence": 0.5,
        "failure_count": 1, "no_evidence_rounds": 1, "unknown_rounds": 1,
        "last_status": "failed", "evidence_ids": ["e1"],
    }
    store = [live]
    before = copy.deepcopy(store)

    out = hyp_rules.apply_attempt(live, "duplicate", has_evidence=False)

    assert out is live
    assert store == before                      # the store is untouched
    assert live == before[0]                    # so is the object itself
    assert hyp_rules.frontier(store) == [live]
    assert hyp_rules.is_exhausted(live) is False

    fresh = {"id": "h4", "status": "open"}
    hyp_rules.apply_attempt(fresh, "duplicate")
    assert fresh["status"] == "open"
    assert fresh["failure_count"] == 0
    assert fresh["no_evidence_rounds"] == 0
    assert fresh["unknown_rounds"] == 0


def test_bad_repeat_input_is_rejected():
    tree = initial_tree("http://target/")

    with pytest.raises(KeyError):
        revive_hypothesis(tree, "H404")
    with pytest.raises(ValueError):
        revive_hypothesis(tree, "")
    with pytest.raises(ValueError):
        record_repeat(tree, {"id": "H1"}, {"id": "A1", "fingerprint": ""})

    # the rejected input left no trace: nothing was silently accepted
    assert duplicates_of(tree) == []
    assert [h["id"] for h in tree["hypotheses"]] == ["H1"]
    assert tree["hypotheses"][0]["status"] == STATUS_OPEN


def test_no_repeat_is_ever_followed_by_a_retirement_rule():
    src = (Path(__file__).resolve().parents[1] / "app/agent/tree.py").read_text(
        encoding="utf-8")
    assert not re.search(r"duplicate.{0,240}(exhausted|dead)", src, re.S | re.I)
