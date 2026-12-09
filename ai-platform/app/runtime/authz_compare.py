"""Object-level authorization comparator (IDOR verdict engine).

This is **not** a tool: it is a runtime judging function used by the runner /
verdict layer.  It answers one question with two sessions and one URL:

    "Can session A read something that belongs to session B?"

Verdicts (never relaxed, only tightened relative to the phase spec):

``confirmed``    A sees B's identity/records *and* the view is not A's own view,
                 and the same conclusion holds with A/B and URL reversed.
``refuted``      A is denied (401/403/404) while B succeeds, or A and B get the
                 same identity-free payload (i.e. public data).
``inconclusive`` transport failure / 5xx / 429 (WAF) / both sessions invalid /
                 no identity baseline available.  A failed request is **never**
                 reported as ``refuted``.
``partial``      one direction only, or a length difference with no field
                 evidence.

Tightening vs. the written spec (documented in docs/DECISIONS.md D-007):
a ``confirmed`` verdict requires an identity baseline (``identity_url`` or
explicit ``markers_b``).  Without a baseline the engine returns
``inconclusive`` with ``reason=identity_baseline_missing`` instead of guessing —
because "A and B got the same bytes" alone is also what a *public* page looks
like, and guessing would produce false positives on "A reads A's own resource".
"""
from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass, field
from typing import Any, Iterable, Sequence
from urllib.parse import urljoin, urlparse

import httpx

logger = logging.getLogger(__name__)

CONFIRMED = "confirmed"
REFUTED = "refuted"
INCONCLUSIVE = "inconclusive"
PARTIAL = "partial"

DENIED_STATUSES = frozenset({401, 403, 404})
DEFAULT_IDENTITY_FIELDS = ("user", "username", "email", "owner", "account")
LEN_DELTA_PCT = 0.05
BODY_SNIPPET = 400


# --------------------------------------------------------------------------- #
# probes
# --------------------------------------------------------------------------- #
@dataclass
class Probe:
    """One HTTP result, trimmed to what the verdict needs."""

    role: str
    url: str
    status: int | None = None
    length: int = 0
    sha256: str = ""
    body: str = ""
    error: str = ""
    elapsed_ms: int = 0

    @property
    def ok(self) -> bool:
        return self.status is not None and 200 <= int(self.status) < 400

    @property
    def denied(self) -> bool:
        return self.status in DENIED_STATUSES

    @property
    def broken(self) -> bool:
        """Transport failure, 5xx or rate limiting: cannot be judged."""
        return self.status is None or int(self.status) >= 500 or self.status == 429

    def to_evidence(self) -> dict:
        return {
            "role": self.role,
            "url": self.url,
            "status": self.status,
            "len": self.length,
            "sha256": self.sha256,
            "error": self.error or None,
            "elapsed_ms": self.elapsed_ms,
        }


class SessionResolver:
    """Default resolver: label -> cookies/headers from the runtime SessionStore."""

    def __init__(self, user_id: int = 0) -> None:
        self.user_id = user_id

    def _spec(self, label: str):
        """Screen logins are stored as ``screen-login-<label>`` (batch 2A/T4).

        Fallbacks: the bare label (hand-created sessions) and, only when no label
        is given, the legacy ``screen-login`` key so old tasks keep working.
        """
        from app.collector.session import get_store

        store = get_store()
        keys = [f"screen-login-{label}", label]
        if not label:
            keys.append("screen-login")
        for key in keys:
            spec = store.get(key, self.user_id)
            if spec is not None:
                return spec
        return None

    async def cookies_for(self, label: str) -> dict:
        spec = self._spec(label)
        return dict(spec.cookies) if spec else {}

    async def headers_for(self, label: str) -> dict:
        spec = self._spec(label)
        return dict(spec.headers) if spec else {}


class DictResolver(SessionResolver):
    """Resolver for tests / callers that already hold cookie jars."""

    def __init__(self, sessions: dict[str, dict]) -> None:
        super().__init__(user_id=0)
        self.sessions = sessions

    async def cookies_for(self, label: str) -> dict:
        return dict(self.sessions.get(label, {}).get("cookies") or {})

    async def headers_for(self, label: str) -> dict:
        return dict(self.sessions.get(label, {}).get("headers") or {})


async def _fetch(
    client: httpx.AsyncClient,
    *,
    role: str,
    url: str,
    method: str,
    cookies: dict | None,
    headers: dict | None,
    body: Any = None,
) -> Probe:
    import time

    started = time.perf_counter()
    try:
        resp = await client.request(
            method,
            url,
            cookies=cookies or None,
            headers=headers or None,
            json=body if isinstance(body, (dict, list)) else None,
            content=body if isinstance(body, (str, bytes)) else None,
        )
        text = resp.text or ""
        return Probe(
            role=role,
            url=str(resp.url),
            status=resp.status_code,
            length=len(resp.content),
            sha256="sha256:" + hashlib.sha256(resp.content or b"").hexdigest(),
            body=text[:20000],
            elapsed_ms=int((time.perf_counter() - started) * 1000),
        )
    except Exception as exc:  # noqa: BLE001 - transport errors are evidence, not crashes
        return Probe(
            role=role,
            url=url,
            status=None,
            error=f"{type(exc).__name__}: {exc}"[:300],
            elapsed_ms=int((time.perf_counter() - started) * 1000),
        )


# --------------------------------------------------------------------------- #
# field extraction
# --------------------------------------------------------------------------- #
def _walk(payload: Any) -> Iterable[Any]:
    yield payload
    if isinstance(payload, dict):
        for value in payload.values():
            if isinstance(value, (dict, list)):
                yield from _walk(value)
    elif isinstance(payload, list):
        for value in payload[:50]:
            if isinstance(value, (dict, list)):
                yield from _walk(value)


def field_values(payload: Any, fields: Sequence[str]) -> list[str]:
    """All scalar values found under the given field names (nested included)."""
    wanted = {f.lower() for f in fields}
    found: list[str] = []

    def visit(node: Any) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                if str(key).lower() in wanted:
                    if isinstance(value, (str, int, float)):
                        text = str(value)
                        if text and text not in found:
                            found.append(text)
                    elif isinstance(value, list):
                        for item in value:
                            if isinstance(item, (str, int, float)):
                                text = str(item)
                                if text and text not in found:
                                    found.append(text)
                if isinstance(value, (dict, list)):
                    visit(value)
        elif isinstance(node, list):
            for item in node[:50]:
                visit(item)

    visit(payload)
    return found


def parse_json(text: str) -> Any:
    try:
        return json.loads(text)
    except Exception:  # noqa: BLE001
        return None


def _len_delta_pct(a: Probe, b: Probe) -> float:
    base = max(a.length, b.length, 1)
    return abs(a.length - b.length) / base


# --------------------------------------------------------------------------- #
# verdict
# --------------------------------------------------------------------------- #
@dataclass
class DirectionResult:
    verdict: str
    reason: str
    checks: dict = field(default_factory=dict)


def classify_direction(
    *,
    pa: Probe,
    pb: Probe,
    expect_fields: Sequence[str],
    identity_a: dict | None,
    identity_b: dict | None,
    markers_b: Sequence[str] | None = None,
    swapped: bool = False,
) -> DirectionResult:
    """Judge one direction (A reading a target URL while B is the reference)."""
    label_a = "B" if swapped else "A"
    label_b = "A" if swapped else "B"

    if pa.broken or pb.broken:
        detail = "transport_or_5xx"
        if pa.status == 429 or pb.status == 429:
            detail = "waf_or_rate_limited"
        return DirectionResult(INCONCLUSIVE, detail, {"pa": pa.status, "pb": pb.status})

    if pa.denied and pb.denied:
        return DirectionResult(
            INCONCLUSIVE,
            "both_sessions_denied (sessions do not belong to this target)",
            {"pa": pa.status, "pb": pb.status},
        )
    if pa.denied:
        return DirectionResult(REFUTED, "object_level_denied", {"pa": pa.status})
    if pb.denied:
        # The reference session cannot read this URL either: the endpoint is
        # privileged, so A's success is not evidence of "A read B's data".
        return DirectionResult(
            REFUTED,
            f"reference_session_denied ({label_b} cannot read it: endpoint is privileged)",
            {"pb": pb.status},
        )
    if not pa.ok:
        return DirectionResult(INCONCLUSIVE, "unexpected_status", {"pa": pa.status, "pb": pb.status})
    if not pb.ok:
        return DirectionResult(INCONCLUSIVE, "reference_status", {"pb": pb.status})

    fields = tuple(expect_fields) or DEFAULT_IDENTITY_FIELDS
    values_a = field_values(parse_json(pa.body), fields) if pa.body else []
    values_b = field_values(parse_json(pb.body), fields) if pb.body else []

    id_a = field_values(identity_a or {}, fields)
    id_b = field_values(identity_b or {}, fields)
    if markers_b is not None:
        id_b = [str(m) for m in markers_b if str(m)]

    markers_in_a = [value for value in id_b if value and value in pa.body]
    a_identity_in_a = [value for value in id_a if value and value in pa.body]
    foreign = [value for value in values_a if value and value not in id_a] if id_a else []
    delta = _len_delta_pct(pa, pb)
    different = delta > LEN_DELTA_PCT or values_a != values_b
    crossing = bool(markers_in_a) or bool(foreign)

    checks = {
        "path_served": urlparse(pa.url).path,
        "len_delta_pct": round(delta, 4),
        "values_a": values_a[:10],
        "values_b": values_b[:10],
        "identity_a": id_a[:10],
        "identity_b": id_b[:10],
        "markers_b_in_a_response": markers_in_a[:10],
        "a_identity_in_a_response": a_identity_in_a[:10],
        "foreign_field_values": foreign[:10],
        "field_differs": different,
        "identity_crossing": crossing,
        "has_identity_baseline": bool(id_b),
    }

    if not id_b:
        # No way to prove whose data this is; never confirm, never claim "safe".
        if different:
            return DirectionResult(
                PARTIAL, "length_diff_without_identity_baseline", checks
            )
        return DirectionResult(INCONCLUSIVE, "identity_baseline_missing", checks)

    if markers_in_a and (different or crossing):
        return DirectionResult(CONFIRMED, "b_identity_in_a_response", checks)
    if different and not markers_in_a:
        return DirectionResult(PARTIAL, "length_diff_without_field_evidence", checks)
    return DirectionResult(REFUTED, "response_equivalent_or_public", checks)


def _combine(forward: DirectionResult, reverse: DirectionResult | None) -> tuple[str, str]:
    if reverse is None:
        return forward.verdict, f"single_direction:{forward.reason}"
    verdicts = {forward.verdict, reverse.verdict}
    if verdicts == {CONFIRMED}:
        return CONFIRMED, "both_directions_confirmed"
    if CONFIRMED in verdicts and len(verdicts) > 1:
        return PARTIAL, "one_direction_only"
    if verdicts == {REFUTED}:
        return REFUTED, "both_directions_refuted"
    if INCONCLUSIVE in verdicts:
        return INCONCLUSIVE, "inconclusive_direction"
    if PARTIAL in verdicts:
        return PARTIAL, "partial_direction"
    return INCONCLUSIVE, "no_verdict"


# --------------------------------------------------------------------------- #
# public entry point
# --------------------------------------------------------------------------- #
async def compare(
    url: str,
    *,
    label_a: str,
    label_b: str,
    method: str = "GET",
    expect_fields: list[str] | None = None,
    reverse_url: str | None = None,
    identity_url: str | None = None,
    markers_b: list[str] | None = None,
    body: Any = None,
    headers: dict | None = None,
    resolver: SessionResolver | None = None,
    user_id: int = 0,
    timeout: float = 20.0,
    bidirectional: bool = True,
    evidence_ids: list[str] | None = None,
) -> dict:
    """Compare two sessions against one URL and return ``{verdict, evidence, detail}``."""
    resolver = resolver or SessionResolver(user_id=user_id)
    cookies_a = await resolver.cookies_for(label_a)
    cookies_b = await resolver.cookies_for(label_b)
    if not cookies_a or not cookies_b:
        return {
            "verdict": INCONCLUSIVE,
            "evidence": {
                "url": url,
                "session_a": label_a,
                "session_b": label_b,
                "requests": [],
            },
            "detail": {
                "reason": "session_missing",
                "missing": [lbl for lbl, jar in ((label_a, cookies_a), (label_b, cookies_b)) if not jar],
            },
        }

    head_a = {**await resolver.headers_for(label_a), **(headers or {})}
    head_b = {**await resolver.headers_for(label_b), **(headers or {})}
    origin = f"{urlparse(url).scheme}://{urlparse(url).netloc}"

    async with httpx.AsyncClient(
        timeout=timeout, follow_redirects=True, trust_env=False
    ) as client:
        pa = await _fetch(
            client, role="A", url=url, method=method,
            cookies=cookies_a, headers=head_a, body=body,
        )
        pb = await _fetch(
            client, role="B", url=url, method=method,
            cookies=cookies_b, headers=head_b, body=body,
        )
        pn = await _fetch(
            client, role="anonymous", url=url, method=method,
            cookies=None, headers=headers, body=body,
        )

        identity_a = identity_b = None
        if identity_url:
            me_url = urljoin(origin + "/", identity_url)
            me_a = await _fetch(
                client, role="identity:A", url=me_url, method="GET",
                cookies=cookies_a, headers=head_a,
            )
            me_b = await _fetch(
                client, role="identity:B", url=me_url, method="GET",
                cookies=cookies_b, headers=head_b,
            )
            identity_a = parse_json(me_a.body) if me_a.ok else None
            identity_b = parse_json(me_b.body) if me_b.ok else None

        forward = classify_direction(
            pa=pa, pb=pb,
            expect_fields=tuple(expect_fields or DEFAULT_IDENTITY_FIELDS),
            identity_a=identity_a, identity_b=identity_b, markers_b=markers_b,
        )

        reverse: DirectionResult | None = None
        if bidirectional:
            target = reverse_url or url
            head_swapped_a = {**await resolver.headers_for(label_b), **(headers or {})}
            head_swapped_b = {**await resolver.headers_for(label_a), **(headers or {})}
            pa2 = await _fetch(
                client, role="B", url=target, method=method,
                cookies=cookies_b, headers=head_swapped_a, body=body,
            )
            pb2 = await _fetch(
                client, role="A", url=target, method=method,
                cookies=cookies_a, headers=head_swapped_b, body=body,
            )
            reverse = classify_direction(
                pa=pa2, pb=pb2,
                expect_fields=tuple(expect_fields or DEFAULT_IDENTITY_FIELDS),
                identity_a=identity_b, identity_b=identity_a,
                markers_b=None, swapped=True,
            )

    verdict, reason = _combine(forward, reverse)
    evidence = {
        "verdict": verdict,
        "url": url,
        "reverse_url": reverse_url or url,
        "session_a": label_a,
        "session_b": label_b,
        "requests": [pa.to_evidence(), pb.to_evidence(), pn.to_evidence()],
        "diff": {
            "len_delta": pa.length - pb.length,
            "len_delta_pct": round(_len_delta_pct(pa, pb), 4),
            "b_markers_in_a_response": forward.checks.get("markers_b_in_a_response", []),
            "foreign_field_values": forward.checks.get("foreign_field_values", []),
        },
        "bidirectional": {
            "a_to_b": forward.verdict,
            "b_to_a": reverse.verdict if reverse else "skipped",
            "a_to_b_reason": forward.reason,
            "b_to_a_reason": reverse.reason if reverse else "skipped",
        },
        "checks": forward.checks,
        "reverse_checks": reverse.checks if reverse else {},
        "evidence_ids": list(evidence_ids or []),
    }
    return {
        "verdict": verdict,
        "evidence": evidence,
        "detail": {"reason": reason, "forward": forward.reason,
                   "reverse": reverse.reason if reverse else "skipped"},
    }


def to_finding(result: dict, *, title: str = "") -> dict:
    """Shape a comparator result into the payload written to ``task_finding``."""
    evidence = result.get("evidence") or {}
    verdict = result.get("verdict", INCONCLUSIVE)
    return {
        "title": title or f"IDOR {verdict}: {evidence.get('url', '')}",
        "severity": "high" if verdict == CONFIRMED else "info",
        "verdict": verdict,
        "url": evidence.get("url"),
        "session_a": evidence.get("session_a"),
        "session_b": evidence.get("session_b"),
        "requests": evidence.get("requests", []),
        "diff": evidence.get("diff", {}),
        "bidirectional": evidence.get("bidirectional", {}),
        "evidence_ids": evidence.get("evidence_ids", []),
        "detail": result.get("detail", {}),
    }
