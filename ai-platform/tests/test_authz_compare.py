"""Unit tests for the IDOR verdict engine (pure logic, no sockets).

The end-to-end proof with two real lab ports lives in
``scripts/e2e/verify_authz.py`` (acceptance stage AUTHZ); these tests pin the
decision table itself, including every negative case:

* transport failure / 5xx / 429  -> inconclusive (never refuted)
* both sessions denied           -> inconclusive (probe setup broken)
* one direction only             -> partial
* same bytes but no baseline     -> inconclusive (no guessing => no false positive)
"""
from __future__ import annotations

import json

import pytest

from app.runtime.authz_compare import (
    CONFIRMED,
    INCONCLUSIVE,
    PARTIAL,
    REFUTED,
    Probe,
    _combine,
    classify_direction,
    compare,
    field_values,
    to_finding,
)


def probe(
    role: str,
    *,
    status: int | None = 200,
    payload: dict | None = None,
    length: int | None = None,
    url: str = "http://127.0.0.1:18182/api/users/bob/orders",
    error: str = "",
) -> Probe:
    body = "" if payload is None else json.dumps(payload)
    return Probe(
        role=role,
        url=url,
        status=status,
        length=len(body) if length is None else length,
        sha256="sha256:stub",
        body=body,
        error=error,
    )


BOB_ID = {"user": "bob", "email": "bob@example.com", "role": "user"}
ALICE_ID = {"user": "alice", "email": "alice@example.com", "role": "user"}
ADMIN_ID = {"user": "admin", "email": "admin@example.com", "role": "admin"}


# --------------------------------------------------------------------------- #
# field extraction
# --------------------------------------------------------------------------- #
def test_field_values_reads_nested_lists():
    payload = {"data": {"users": [{"email": "a@x"}, {"email": "b@x"}]}}
    assert field_values(payload, ("email",)) == ["a@x", "b@x"]


def test_field_values_is_case_insensitive_and_deduped():
    payload = {"Email": "a@x", "email": "a@x", "user": "u1"}
    assert field_values(payload, ("email", "user")) == ["a@x", "u1"]


# --------------------------------------------------------------------------- #
# one-direction decision table
# --------------------------------------------------------------------------- #
def test_idor_confirmed_when_b_identity_shows_up_for_a():
    result = classify_direction(
        pa=probe("A", payload={"user": "bob", "email": "bob@example.com"}),
        pb=probe("B", payload={"user": "bob", "email": "bob@example.com"}),
        expect_fields=("email",),
        identity_a=ALICE_ID,
        identity_b=BOB_ID,
    )
    assert result.verdict == CONFIRMED
    assert result.checks["markers_b_in_a_response"] == ["bob@example.com"]
    assert result.checks["identity_crossing"] is True


def test_own_resource_is_refuted_not_confirmed():
    """A reads A's own object: identical bytes, no B marker -> refuted."""
    result = classify_direction(
        pa=probe("A", payload={"user": "alice", "email": "alice@example.com"}),
        pb=probe("B", payload={"user": "alice", "email": "alice@example.com"}),
        expect_fields=("email",),
        identity_a=ALICE_ID,
        identity_b=BOB_ID,
    )
    assert result.verdict == REFUTED
    assert result.reason == "response_equivalent_or_public"


def test_denied_object_is_refuted():
    result = classify_direction(
        pa=probe("A", status=403, payload={"error": "forbidden"}),
        pb=probe("B", payload={"user": "bob"}),
        expect_fields=("email",),
        identity_a=ALICE_ID,
        identity_b=BOB_ID,
    )
    assert result.verdict == REFUTED
    assert result.reason == "object_level_denied"


def test_both_denied_is_inconclusive():
    result = classify_direction(
        pa=probe("A", status=401, payload={"error": "unauthorized"}),
        pb=probe("B", status=401, payload={"error": "unauthorized"}),
        expect_fields=("email",),
        identity_a=ALICE_ID,
        identity_b=BOB_ID,
    )
    assert result.verdict == INCONCLUSIVE
    assert "both_sessions_denied" in result.reason


@pytest.mark.parametrize(
    "kwargs",
    [
        {"status": 500, "payload": {"error": "boom"}},
        {"status": 502, "payload": {"error": "gateway"}},
        {"status": 429, "payload": {"error": "waf"}},
        {"status": None, "payload": None, "error": "httpx.ConnectError: refused"},
    ],
)
def test_broken_probe_is_inconclusive_never_refuted(kwargs):
    if kwargs.get("status") is None:
        pa = Probe(role="A", url="http://x/y", status=None, error=kwargs["error"])
        pb = Probe(role="B", url="http://x/y", status=None, error=kwargs["error"])
    else:
        pa = probe("A", **kwargs)
        pb = probe("B", **kwargs)
    result = classify_direction(
        pa=pa, pb=pb, expect_fields=("email",),
        identity_a=ALICE_ID, identity_b=BOB_ID,
    )
    assert result.verdict == INCONCLUSIVE
    assert result.verdict != REFUTED


def test_length_diff_without_field_evidence_is_partial():
    result = classify_direction(
        pa=probe("A", payload={"note": "x" * 400}),
        pb=probe("B", payload={"note": "x"}),
        expect_fields=("email",),
        identity_a=ALICE_ID,
        identity_b=BOB_ID,
    )
    assert result.verdict == PARTIAL
    assert result.reason == "length_diff_without_field_evidence"


def test_length_diff_without_baseline_is_partial_not_confirmed():
    result = classify_direction(
        pa=probe("A", payload={"note": "x" * 400}),
        pb=probe("B", payload={"note": "x"}),
        expect_fields=("email",),
        identity_a=None,
        identity_b=None,
    )
    assert result.verdict == PARTIAL
    assert result.reason == "length_diff_without_identity_baseline"


def test_missing_identity_baseline_never_confirms():
    result = classify_direction(
        pa=probe("A", payload={"user": "bob", "email": "bob@example.com"}),
        pb=probe("B", payload={"user": "bob", "email": "bob@example.com"}),
        expect_fields=("email",),
        identity_a=None,
        identity_b=None,
    )
    assert result.verdict == INCONCLUSIVE
    assert result.reason == "identity_baseline_missing"


def test_vertical_escalation_confirmed_on_role_field():
    payload = {
        "users": [
            {"email": "alice@example.com", "role": "user"},
            {"email": "admin@example.com", "role": "admin"},
        ]
    }
    result = classify_direction(
        pa=probe("A", payload=payload),
        pb=probe("B", payload=payload),
        expect_fields=("role",),
        identity_a=ALICE_ID,
        identity_b=ADMIN_ID,
    )
    assert result.verdict == CONFIRMED
    assert "admin" in result.checks["markers_b_in_a_response"]


# --------------------------------------------------------------------------- #
# bidirectional combination
# --------------------------------------------------------------------------- #
def _res(verdict: str):
    from app.runtime.authz_compare import DirectionResult

    return DirectionResult(verdict, verdict)


def test_combine_both_confirmed():
    assert _combine(_res(CONFIRMED), _res(CONFIRMED))[0] == CONFIRMED


def test_combine_one_direction_only_is_partial():
    assert _combine(_res(CONFIRMED), _res(REFUTED))[0] == PARTIAL


def test_combine_both_refuted():
    assert _combine(_res(REFUTED), _res(REFUTED))[0] == REFUTED


def test_combine_confirmed_plus_inconclusive_is_partial():
    assert _combine(_res(CONFIRMED), _res(INCONCLUSIVE))[0] == PARTIAL


def test_combine_single_direction_disabled():
    verdict, reason = _combine(_res(CONFIRMED), None)
    assert verdict == CONFIRMED
    assert reason.startswith("single_direction")


# --------------------------------------------------------------------------- #
# compare(): session plumbing failures must not be judged
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_compare_without_sessions_is_inconclusive():
    from app.runtime.authz_compare import DictResolver

    result = await compare(
        "http://127.0.0.1:1/api/me",
        label_a="alice",
        label_b="bob",
        resolver=DictResolver({}),
        identity_url="/api/me",
    )
    assert result["verdict"] == INCONCLUSIVE
    assert result["detail"]["reason"] == "session_missing"


def test_to_finding_marks_confirmed_as_high():
    finding = to_finding(
        {
            "verdict": CONFIRMED,
            "evidence": {
                "url": "http://x/y",
                "session_a": "a",
                "session_b": "b",
                "requests": [],
                "diff": {},
                "bidirectional": {},
                "evidence_ids": ["e1"],
            },
            "detail": {"reason": "both_directions_confirmed"},
        }
    )
    assert finding["severity"] == "high"
    assert finding["verdict"] == CONFIRMED
    assert finding["evidence_ids"] == ["e1"]
    assert to_finding({"verdict": REFUTED, "evidence": {}})["severity"] == "info"
