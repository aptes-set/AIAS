"""Exploration graph core (AIAS 8.0, single-card S5-07).

Pure in-memory port of the frozen ARTEX reference ``db/exploration.go``: an
8-state intent machine plus the Activity / Token / Session / Facts topology the
planner, the workers and the UI all read from.

* zero I/O by default -- no database, no filesystem, no network.  The only
  ambient input is an injectable clock (``clock=``), so lease expiry and rate
  windows are deterministic under test.  A host that needs durability installs
  an optional best-effort ``set_on_change`` hook (called after every mutation);
  a failing hook never breaks the graph operation.
* every mutation is validated; an illegal intent transition raises
  :class:`IllegalIntentTransition` instead of corrupting the graph silently.
* every state change leaves a typed event node behind, so a finding's lineage is
  replayable from the nodes themselves rather than from a hidden audit log.
* node records stay live and mutable; every projection used by a caller is
  built on demand, so no snapshot can go stale behind a worker's back.

States: ``queued / running / done / blocked / abandoned / cancelled / stale /
soft_deleted``.  ARTEX ``open`` -> ``queued``, ``exhausted``/``stopped`` ->
``blocked``; its physical delete is split into ``soft_deleted`` (recoverable)
plus :meth:`ExplorationGraph.purge_intent` (explicit graph GC).  Edge kinds cover
the twelve fact families ``attempt / evidence / asset / finding / hypothesis /
blocker / reopen / abandon / cancel / claim / lease / lineage``.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

DEFAULT_LEASE_SECONDS = 60.0
DEFAULT_ACTIVITY_LIMIT = 200
MAX_ACTIVITY_ROWS = 20000
MAX_GRAPH_NODES = 200000
SNAPSHOT_VERSION = 1

logger = logging.getLogger(__name__)


class IntentState(str, Enum):
    """The eight intent states of the S5-07 exploration machine."""

    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    BLOCKED = "blocked"
    ABANDONED = "abandoned"
    CANCELLED = "cancelled"
    STALE = "stale"
    SOFT_DELETED = "soft_deleted"

    @property
    def is_terminal(self) -> bool:
        """True for states no further work may leave (done / cancelled)."""
        return self.value in ("done", "cancelled")

    @property
    def is_open(self) -> bool:
        """True while the intent still owes the planner work."""
        return self.value in ("queued", "running")

    @property
    def is_claimable(self) -> bool:
        """True when a worker would be allowed to take the intent."""
        return self.value in ("queued", "stale")

    def rank(self) -> int:
        """Stable ordinal used for deterministic digest ordering."""
        return STATE_RANK[self.value]


class EdgeKind(str, Enum):
    """The twelve fact families an exploration edge may express."""

    ATTEMPT = "attempt"
    EVIDENCE = "evidence"
    ASSET = "asset"
    FINDING = "finding"
    HYPOTHESIS = "hypothesis"
    BLOCKER = "blocker"
    REOPEN = "reopen"
    ABANDON = "abandon"
    CANCEL = "cancel"
    CLAIM = "claim"
    LEASE = "lease"
    LINEAGE = "lineage"


class NodeKind(str, Enum):
    """Typed reasoning node; only ``intent`` carries the state machine."""

    GOAL = "goal"
    INTENT = "intent"
    ATTEMPT = "attempt"
    EVIDENCE = "evidence"
    ASSET = "asset"
    FINDING = "finding"
    HYPOTHESIS = "hypothesis"
    FACT = "fact"
    OWNER = "owner"
    SESSION = "session"


STATE_RANK: Dict[str, int] = {"queued": 0, "running": 1, "blocked": 2,
                             "abandoned": 3, "stale": 4, "soft_deleted": 5,
                             "done": 6, "cancelled": 7}

PROVENANCE_KIND_ORDER: Dict[str, int] = {
    "goal": 0, "asset": 1, "hypothesis": 2, "intent": 3,
    "attempt": 4, "evidence": 5, "finding": 6, "fact": 7, "owner": 8, "session": 9,
}

REOPENABLE_STATES: Tuple[IntentState, ...] = (
    IntentState.BLOCKED,
    IntentState.ABANDONED,
    IntentState.CANCELLED,
)

#: Legal targets per source state.  ``done`` is immutable, ``cancelled`` may only
#: be reopened (ARTEX "重跑"), ``soft_deleted`` may only be restored, and every
#: reopen edge lands on ``queued``.
TRANSITIONS: Dict[IntentState, frozenset] = {
    IntentState.QUEUED: frozenset((IntentState.RUNNING, IntentState.BLOCKED, IntentState.ABANDONED,
                                   IntentState.CANCELLED, IntentState.STALE, IntentState.SOFT_DELETED)),
    IntentState.RUNNING: frozenset((IntentState.QUEUED, IntentState.DONE, IntentState.BLOCKED,
                                    IntentState.ABANDONED, IntentState.CANCELLED,
                                    IntentState.STALE, IntentState.SOFT_DELETED)),
    IntentState.BLOCKED: frozenset((IntentState.QUEUED, IntentState.ABANDONED,
                                    IntentState.CANCELLED, IntentState.SOFT_DELETED)),
    IntentState.ABANDONED: frozenset((IntentState.QUEUED, IntentState.CANCELLED,
                                      IntentState.SOFT_DELETED)),
    IntentState.STALE: frozenset((IntentState.QUEUED, IntentState.BLOCKED, IntentState.ABANDONED,
                                  IntentState.CANCELLED, IntentState.SOFT_DELETED)),
    IntentState.CANCELLED: frozenset((IntentState.QUEUED,)),
    IntentState.SOFT_DELETED: frozenset((IntentState.QUEUED,)),
    IntentState.DONE: frozenset(),
}

STATE_EVENT_EDGE: Dict[IntentState, Optional[EdgeKind]] = {
    IntentState.QUEUED: EdgeKind.REOPEN, IntentState.RUNNING: None, IntentState.DONE: None,
    IntentState.BLOCKED: EdgeKind.BLOCKER, IntentState.ABANDONED: EdgeKind.ABANDON,
    IntentState.CANCELLED: EdgeKind.CANCEL, IntentState.STALE: EdgeKind.LEASE,
    IntentState.SOFT_DELETED: EdgeKind.CANCEL,
}


class ExplorationError(Exception):
    """Base class for every exploration-graph error."""


class IllegalIntentTransition(ExplorationError, ValueError):
    """Raised when the 8-state machine is asked for a forbidden transition."""

    def __init__(self, intent_id: Optional[int], source: Any, target: Any) -> None:
        self.intent_id = intent_id
        self.source = getattr(source, "value", source)
        self.target = getattr(target, "value", target)
        super().__init__(
            f"intent {intent_id}: illegal transition {self.source!r} -> {self.target!r}")


class IntentNotFound(ExplorationError, KeyError):
    """Raised when an intent id is unknown to this graph."""


class NodeNotFound(ExplorationError, KeyError):
    """Raised when a generic node id is unknown to this graph."""


class TokenBudgetExceeded(ExplorationError, ValueError):
    """Raised when a spend would push a budgeted scope past its cap."""


class LeaseConflict(ExplorationError, ValueError):
    """Raised on an invalid lease operation (owner mismatch, empty owner, ...)."""


@dataclass
class TokenUsage:
    """Per-worker / per-intent / per-session token aggregate."""

    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0

    def add(self, other: "TokenUsage") -> "TokenUsage":
        """Accumulate ``other`` into ``self`` and return ``self``."""
        self.input_tokens += int(other.input_tokens)
        self.output_tokens += int(other.output_tokens)
        self.cache_read_tokens += int(other.cache_read_tokens)
        self.cache_write_tokens += int(other.cache_write_tokens)
        return self

    def copy(self) -> "TokenUsage":
        """Return an independent copy of this usage."""
        return TokenUsage(self.input_tokens, self.output_tokens,
                          self.cache_read_tokens, self.cache_write_tokens)

    def total(self) -> int:
        """Billable total across all four counters."""
        return (self.input_tokens + self.output_tokens
                + self.cache_read_tokens + self.cache_write_tokens)

    def as_dict(self) -> Dict[str, int]:
        """JSON-safe view used by exports and the UI."""
        return {"input_tokens": self.input_tokens, "output_tokens": self.output_tokens,
                "cache_read_tokens": self.cache_read_tokens,
                "cache_write_tokens": self.cache_write_tokens, "total": self.total()}

    @classmethod
    def coerce(cls, value: Any) -> "TokenUsage":
        """Accept an int, a mapping or another usage and normalise it."""
        if isinstance(value, TokenUsage):
            return value.copy()
        if value is None:
            return cls()
        if isinstance(value, Mapping):
            return cls(
                input_tokens=int(value.get("input_tokens", 0) or 0),
                output_tokens=int(value.get("output_tokens", 0) or 0),
                cache_read_tokens=int(value.get("cache_read_tokens", 0) or 0),
                cache_write_tokens=int(value.get("cache_write_tokens", 0) or 0))
        amount = int(value)
        if amount < 0:
            raise ValueError("token amount must be non-negative")
        return cls(input_tokens=amount)


@dataclass
class GraphNode:
    """One typed reasoning node (``kind`` decides which fields matter)."""

    id: int
    kind: NodeKind
    payload: Dict[str, Any] = field(default_factory=dict)
    state: IntentState = IntentState.QUEUED
    priority: int = 0
    origin: str = ""
    owner: str = ""
    blocked_reason: str = ""
    delete_reason: str = ""
    anchors: List[int] = field(default_factory=list)
    created_at: float = 0.0
    updated_at: float = 0.0
    completed_at: Optional[float] = None
    content_version: int = 0
    lease_expires_at: Optional[float] = None
    fencing_token: int = 0
    restore_state: Optional[IntentState] = None

    def is_intent(self) -> bool:
        """True when this node participates in the intent state machine."""
        return self.kind is NodeKind.INTENT

    def summary(self) -> str:
        """Human label taken from the payload, with a kind fallback."""
        text = self.payload.get("summary") or self.payload.get("title") or ""
        return str(text) if text else f"{self.kind.value}#{self.id}"


@dataclass(frozen=True)
class GraphEdge:
    """One immutable directed relation between two nodes."""

    src: int
    rel: EdgeKind
    dst: int
    weight: float = 1.0
    created_at: float = 0.0
    meta: Tuple[Tuple[str, str], ...] = ()

    def key(self) -> Tuple[int, str, int, str]:
        """Dedupe key: endpoints plus a flattened metadata fingerprint."""
        return (self.src, self.rel.value, self.dst, repr(self.meta))


@dataclass
class ActivityRecord:
    """One worker execution step (= ARTEX ``activity`` row)."""

    id: int
    intent_id: Optional[int]
    worker: str
    kind: str
    tool: str
    tool_use_id: str
    is_error: bool
    summary: str
    detail: str
    metadata: Dict[str, Any]
    created_at: float
    closed_at: Optional[float] = None
    tokens: TokenUsage = field(default_factory=TokenUsage)
    session: str = ""
    segment: int = 0
    merged_into: Optional[int] = None

    def duration(self, now: float) -> float:
        """Wall time the step stayed open (0 when closed before it opened)."""
        end = self.closed_at if self.closed_at is not None else now
        return max(0.0, end - self.created_at)

    def as_dict(self, include_detail: bool = False) -> Dict[str, Any]:
        """JSON-safe projection; the detail blob stays opt-in like ARTEX."""
        out: Dict[str, Any] = {
            "id": self.id, "intent_id": self.intent_id, "worker": self.worker,
            "kind": self.kind, "tool": self.tool, "tool_use_id": self.tool_use_id,
            "is_error": self.is_error, "summary": self.summary,
            "created_at": self.created_at, "closed_at": self.closed_at,
            "tokens": self.tokens.as_dict(), "session": self.session,
            "segment": self.segment, "merged_into": self.merged_into}
        if include_detail:
            out["detail"] = self.detail
            out["metadata"] = dict(self.metadata)
        return out


@dataclass
class SessionRecord:
    """One worker/agent conversation session (a token + activity scope)."""

    name: str
    intent_id: Optional[int] = None
    worker: str = ""
    label: str = ""
    opened_at: float = 0.0
    closed_at: Optional[float] = None
    outcome: str = ""
    activity_ids: List[int] = field(default_factory=list)
    tokens: TokenUsage = field(default_factory=TokenUsage)
    segment: int = 0

    def is_open(self) -> bool:
        """True while the session has not been closed."""
        return self.closed_at is None

    def as_dict(self) -> Dict[str, Any]:
        """JSON-safe projection."""
        return {"name": self.name, "intent_id": self.intent_id, "worker": self.worker,
                "label": self.label, "opened_at": self.opened_at,
                "closed_at": self.closed_at, "outcome": self.outcome,
                "activities": len(self.activity_ids),
                "tokens": self.tokens.as_dict(), "segment": self.segment,
                "open": self.is_open()}


@dataclass
class MainSegment:
    """One resettable main-agent conversation segment (ARTEX ``main_sessions``)."""

    seq: int
    opened_at: float = 0.0
    closed_at: Optional[float] = None
    label: str = ""

    def as_dict(self) -> Dict[str, Any]:
        """JSON-safe projection."""
        return {"seq": self.seq, "opened_at": self.opened_at,
                "closed_at": self.closed_at, "label": self.label,
                "open": self.closed_at is None}


@dataclass
class ClaimResult:
    """Outcome of :meth:`ExplorationGraph.claim_intent`."""

    claimed: bool
    intent_id: int
    owner: str
    fencing_token: int
    lease_expires_at: Optional[float]
    previous_owner: str = ""
    reason: str = ""
    preempted: bool = False

    def __bool__(self) -> bool:
        """Truthy exactly when the caller really holds the lease."""
        return self.claimed


@dataclass
class IntentCleanup:
    """Records removed / retired when an intent is cancelled or purged."""

    intents: int = 0
    facts: int = 0
    findings: int = 0
    activities: int = 0
    edges: int = 0
    nodes: int = 0
    sessions: int = 0


@dataclass(frozen=True)
class FindingLineage:
    """The sub-DAG that leads from the exploration root to one node."""

    finding_id: int
    chain: Tuple[str, ...]
    node_ids: Tuple[int, ...]
    edges: Tuple[Tuple[int, str, int], ...]
    intent_id: Optional[int]
    asset_ids: Tuple[int, ...]
    depth: int
    complete: bool
    fingerprint: str


def _coerce_state(value: Any) -> IntentState:
    return value if isinstance(value, IntentState) else IntentState(str(value))


def _coerce_edge(value: Any) -> EdgeKind:
    return value if isinstance(value, EdgeKind) else EdgeKind(str(value))


def _coerce_kind(value: Any) -> NodeKind:
    return value if isinstance(value, NodeKind) else NodeKind(str(value))


def _json_safe(value: Any) -> Any:
    """Deterministically coerce ``value`` into JSON-safe primitives.

    Only used when building snapshots: live graph records are never rewritten,
    so an exotic payload value keeps working in memory and degrades gracefully
    (enum -> value, set -> sorted list, unknown -> str) on disk.
    """
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, Enum):
        return _json_safe(value.value)
    if isinstance(value, Mapping):
        out: Dict[str, Any] = {}
        for key in sorted(value.keys(), key=lambda item: str(item)):
            out[str(key)] = _json_safe(value[key])
        return out
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, (set, frozenset)):
        items = [_json_safe(item) for item in value]
        return sorted(items, key=lambda item: json.dumps(
            item, ensure_ascii=False, sort_keys=True, default=str))
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).decode("utf-8", "replace")
    return str(value)


def _usage_snapshot(usage: TokenUsage) -> Dict[str, int]:
    return {"input_tokens": int(usage.input_tokens),
            "output_tokens": int(usage.output_tokens),
            "cache_read_tokens": int(usage.cache_read_tokens),
            "cache_write_tokens": int(usage.cache_write_tokens)}


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def state_rank(value: Any) -> int:
    """Public ordinal for an intent state (unknown states sort last)."""
    try:
        return STATE_RANK[_coerce_state(value).value]
    except (ValueError, KeyError):
        return 99


def describe_transitions() -> Dict[str, List[str]]:
    """Public sorted view of the legal transition table."""
    return {src.value: sorted(dst.value for dst in targets)
            for src, targets in TRANSITIONS.items()}


def summarize_activity(records: Sequence[ActivityRecord]) -> Dict[str, Any]:
    """Aggregate activity rows into the digest shape ``activity_digest`` returns."""
    tools: Dict[str, int] = {}
    kinds: Dict[str, int] = {}
    errors = 0
    usage = TokenUsage()
    first: Optional[float] = None
    last: Optional[float] = None
    alive = [r for r in records if r.merged_into is None]
    for rec in alive:
        if rec.tool:
            tools[rec.tool] = tools.get(rec.tool, 0) + 1
        kinds[rec.kind] = kinds.get(rec.kind, 0) + 1
        errors += 1 if rec.is_error else 0
        usage.add(rec.tokens)
        first = rec.created_at if first is None else min(first, rec.created_at)
        end = rec.closed_at if rec.closed_at is not None else rec.created_at
        last = end if last is None else max(last, end)
    dominant = sorted(tools.items(), key=lambda kv: (-kv[1], kv[0]))[0][0] if tools else ""
    return {"count": len(alive), "errors": errors, "tools": tools, "kinds": kinds,
            "dominant_tool": dominant, "tokens": usage.as_dict(),
            "first_at": first, "last_at": last,
            "open": sum(1 for r in alive if r.closed_at is None)}


def format_lineage(lineage: FindingLineage) -> str:
    """Render a lineage as ``asset:4 -> intent:2 -> ... -> finding:9``."""
    return " -> ".join(lineage.chain)


def build_finding_lineage(finding: Any, graph: "ExplorationGraph") -> FindingLineage:
    """Walk ``finding -> evidence -> attempt -> intent -> asset`` backwards.

    ``finding`` is a node id or a mapping carrying ``id``.  Only provenance
    relations (``finding`` / ``evidence`` / ``attempt`` / ``asset`` /
    ``hypothesis``) plus the explicit ``lineage`` shortcut are followed, so a
    blocker or lease fact never leaks into the chain.  An unknown id yields an
    empty lineage instead of an exception, mirroring ARTEX ``FindingLineage``.
    """
    node_id = int(finding.get("id", 0) or 0) if isinstance(finding, Mapping) else int(finding)
    return graph.finding_lineage(node_id)


class ExplorationGraph:
    """In-memory reasoning graph for one exploration.

    The graph owns every node, edge, activity row, token counter, session and
    main-agent segment of a single exploration.  It is synchronous and
    single-process by design: a caller that needs cross-process coordination
    persists a lease from :meth:`claim_intent` and re-reads the graph.
    """

    def __init__(self, exploration_id: int = 0, label: str = "",
                 clock: Optional[Callable[[], float]] = None) -> None:
        self.exploration_id = int(exploration_id)
        self.label = label
        self._clock: Callable[[], float] = clock or time.monotonic
        self._nodes: Dict[int, GraphNode] = {}
        self._intents: Dict[int, GraphNode] = {}
        self._edges: List[GraphEdge] = []
        self._out: Dict[int, List[GraphEdge]] = {}
        self._in: Dict[int, List[GraphEdge]] = {}
        self._edge_keys: Set[Tuple[int, str, int, str]] = set()
        self._activities: List[ActivityRecord] = []
        self._activity_index: Dict[int, ActivityRecord] = {}
        self._seq = 0
        self._activity_seq = 0
        self._events: List[Dict[str, Any]] = []
        self._budget = 0
        self._intent_budget: Dict[int, int] = {}
        self._spent = TokenUsage()
        self._spent_by_intent: Dict[int, TokenUsage] = {}
        self._spent_by_session: Dict[str, TokenUsage] = {}
        self._spent_by_worker: Dict[str, TokenUsage] = {}
        self._sessions: Dict[str, SessionRecord] = {}
        self._session_order: List[str] = []
        self._current_session = ""
        self._segments: List[MainSegment] = [MainSegment(seq=0, opened_at=self.now())]
        self._current_seg = 0
        self._owner_nodes: Dict[str, int] = {}
        # Optional persistence hook (host-installed): called after every real
        # mutation, never allowed to break the mutation itself.
        self._on_change: Optional[Callable[["ExplorationGraph"], None]] = None

    # -- clock and internal plumbing --------------------------------------

    def now(self) -> float:
        """Current time from the injected clock (monotonic by default)."""
        return float(self._clock())

    def set_on_change(
        self, callback: Optional[Callable[["ExplorationGraph"], None]]
    ) -> None:
        """Install (or clear) the best-effort post-mutation persistence hook."""
        self._on_change = callback

    def _changed(self) -> None:
        """Notify the host hook after a successful mutation; never raise."""
        callback = self._on_change
        if callback is None:
            return
        try:
            callback(self)
        except Exception:  # noqa: BLE001 - persistence must not break graph writes
            logger.warning("exploration graph change callback failed", exc_info=True)

    def _new_node(self, kind: NodeKind, payload: Optional[Mapping[str, Any]] = None,
                  state: IntentState = IntentState.QUEUED, priority: int = 0,
                  origin: str = "", anchors: Optional[Iterable[int]] = None,
                  now: Optional[float] = None) -> GraphNode:
        if len(self._nodes) >= MAX_GRAPH_NODES:
            raise ExplorationError(f"graph node cap reached ({MAX_GRAPH_NODES})")
        stamp = self.now() if now is None else now
        self._seq += 1
        node = GraphNode(
            id=self._seq, kind=kind, payload=dict(payload or {}), state=state,
            priority=int(priority), origin=origin,
            anchors=[int(a) for a in (anchors or ())], created_at=stamp,
            updated_at=stamp, completed_at=stamp if state.is_terminal else None)
        self._nodes[node.id] = node
        if kind is NodeKind.INTENT:
            self._intents[node.id] = node
        return node

    def _node(self, node_id: Any) -> GraphNode:
        try:
            return self._nodes[int(node_id)]
        except (KeyError, TypeError, ValueError):
            raise NodeNotFound(f"node {node_id!r} not found")

    def _intent(self, intent_id: Any) -> GraphNode:
        try:
            node = self._nodes[int(intent_id)]
        except (KeyError, TypeError, ValueError):
            raise IntentNotFound(f"intent {intent_id!r} not found")
        if node.kind is not NodeKind.INTENT:
            raise IntentNotFound(f"node {intent_id!r} is a {node.kind.value}, not an intent")
        return node

    def _link(self, src: Any, rel: Any, dst: Any, weight: float = 1.0,
              meta: Optional[Mapping[str, Any]] = None,
              dedupe: bool = True) -> Optional[GraphEdge]:
        edge = GraphEdge(
            src=int(src), rel=_coerce_edge(rel), dst=int(dst), weight=float(weight),
            created_at=self.now(),
            meta=tuple(sorted((str(k), str(v)) for k, v in (meta or {}).items())))
        key = edge.key()
        if dedupe and key in self._edge_keys:
            return None
        self._edge_keys.add(key)
        self._edges.append(edge)
        self._out.setdefault(edge.src, []).append(edge)
        self._in.setdefault(edge.dst, []).append(edge)
        return edge

    def _detach_edge(self, edge: GraphEdge) -> bool:
        if edge not in self._edges:
            return False
        self._edges.remove(edge)
        self._edge_keys.discard(edge.key())
        self._out[edge.src] = [e for e in self._out.get(edge.src, []) if e != edge]
        self._in[edge.dst] = [e for e in self._in.get(edge.dst, []) if e != edge]
        return True

    def _drop_node(self, node_id: int) -> int:
        if self._nodes.pop(node_id, None) is None:
            return 0
        removed = sum(1 for edge in list(self._out.get(node_id, []))
                      + list(self._in.get(node_id, [])) if self._detach_edge(edge))
        self._out.pop(node_id, None)
        self._in.pop(node_id, None)
        self._intents.pop(node_id, None)
        return removed

    def _emit(self, intent_id: Optional[int], rel: Optional[EdgeKind], event: str,
              now: float, **extra: Any) -> Optional[GraphNode]:
        payload: Dict[str, Any] = {"event": event, "intent_id": intent_id, "at": now}
        payload.update(extra)
        self._events.append(payload)
        if rel is None or intent_id is None:
            return None
        node = self._new_node(NodeKind.FACT, payload, state=IntentState.DONE,
                              origin="graph", now=now)
        self._link(intent_id, rel, node.id, dedupe=False, meta={"event": event})
        return node

    def _apply(self, node: GraphNode, target: IntentState, now: float,
               reason: str = "") -> bool:
        previous = node.state
        if previous is target:
            node.updated_at = now
            return False
        self._assert_transition(previous, target, node.id)
        node.state = target
        node.updated_at = now
        node.content_version += 1
        node.blocked_reason = reason if target is IntentState.BLOCKED else ""
        if target.is_terminal:
            node.completed_at = now
            node.owner = ""
            node.lease_expires_at = None
        elif target is IntentState.SOFT_DELETED:
            node.restore_state = previous
            node.delete_reason = reason
            node.completed_at = now
            node.owner = ""
            node.lease_expires_at = None
        elif target is IntentState.QUEUED:
            node.completed_at = None
            node.owner = ""
            node.lease_expires_at = None
            node.delete_reason = ""
            if previous is IntentState.SOFT_DELETED:
                node.restore_state = None
        elif target is IntentState.RUNNING:
            node.completed_at = None
            node.delete_reason = ""
        else:
            # blocked / abandoned / stale: the holder is gone, drop the lease so a
            # late worker cannot keep renewing work on an intent nobody owns.
            node.owner = ""
            node.lease_expires_at = None
        return True

    def _assert_transition(self, previous: IntentState, target: IntentState,
                           intent_id: Optional[int] = None) -> bool:
        if target not in TRANSITIONS.get(previous, frozenset()):
            raise IllegalIntentTransition(intent_id, previous, target)
        return True

    def _lease_seconds(self, value: Optional[float]) -> float:
        if value is None:
            return DEFAULT_LEASE_SECONDS
        seconds = _as_float(value, -1.0)
        if seconds <= 0:
            raise LeaseConflict(f"lease_seconds must be positive, got {value!r}")
        return min(seconds, 86400.0)

    def _lease_is_expired(self, node: GraphNode, now: Optional[float] = None) -> bool:
        if node.state is not IntentState.RUNNING:
            return False
        if node.lease_expires_at is None:
            return not node.owner
        return (self.now() if now is None else now) >= node.lease_expires_at

    def _close_open_activities(self, intent_id: Optional[int], now: float,
                               reason: str) -> int:
        closed = 0
        for record in self._activities:
            if record.closed_at is not None or record.merged_into is not None:
                continue
            if intent_id is not None and record.intent_id != intent_id:
                continue
            record.closed_at = now
            record.metadata["closed_by"] = reason
            closed += 1
        return closed

    def _close_intent_sessions(self, intent_id: int, now: float, outcome: str) -> int:
        closed = 0
        for name in self._session_order:
            record = self._sessions.get(name)
            if record is None or record.closed_at is not None or record.intent_id != intent_id:
                continue
            record.closed_at = now
            record.outcome = outcome
            if self._current_session == name:
                self._current_session = ""
            closed += 1
        return closed

    def _retire_claims(self, node: GraphNode) -> int:
        victims = [e for e in self._out.get(node.id, [])
                   if e.rel in (EdgeKind.CLAIM, EdgeKind.LEASE)]
        for edge in victims:
            self._detach_edge(edge)
        return len(victims)

    def _is_shared(self, node_id: int, parents: Mapping[int, Set[int]],
                   victims: Set[int], intent_id: int) -> bool:
        return any(parent != intent_id and parent not in victims
                   for parent in parents.get(node_id, ()))

    def _post_transition(self, node: GraphNode, target: IntentState, now: float,
                         reason: str) -> None:
        rel = STATE_EVENT_EDGE.get(target)
        if target is IntentState.STALE and node.lease_expires_at is None:
            rel = None
        self._emit(node.id, rel, target.value, now, reason=reason)

    def owner_anchor(self, owner: str) -> int:
        """Return (creating on first use) the owner node for ``owner``."""
        key = str(owner)
        existing = self._owner_nodes.get(key)
        if existing is not None and existing in self._nodes:
            return existing
        node = self._new_node(NodeKind.OWNER, {"owner": key},
                              state=IntentState.RUNNING, origin="runtime")
        self._owner_nodes[key] = node.id
        self._changed()
        return node.id

    # -- node creation ----------------------------------------------------

    def add_intent(self, payload: Optional[Mapping[str, Any]] = None, priority: int = 0,
                   anchors: Optional[Iterable[int]] = None,
                   origin: str = "planner") -> int:
        """Create a queued intent node and return its id."""
        node = self._new_node(NodeKind.INTENT, payload, state=IntentState.QUEUED,
                              priority=priority, origin=origin, anchors=anchors)
        for asset_id in node.anchors:
            self._link(node.id, EdgeKind.ASSET, asset_id)
        self._emit(node.id, None, "intent_added", node.created_at, priority=priority)
        self._changed()
        return node.id

    def add_goal(self, payload: Optional[Mapping[str, Any]] = None,
                 origin: str = "user") -> int:
        """Create an open goal node (goals survive intent GC)."""
        node = self._new_node(NodeKind.GOAL, payload, state=IntentState.QUEUED,
                              origin=origin)
        self._emit(None, None, "goal_added", node.created_at, goal=node.id)
        self._changed()
        return node.id

    def add_attempt(self, intent_id: Any, payload: Optional[Mapping[str, Any]] = None,
                    origin: str = "worker") -> int:
        """``intent --attempt--> attempt``: record one concrete try."""
        intent = self._intent(intent_id)
        node = self._new_node(NodeKind.ATTEMPT, payload, origin=origin, now=self.now())
        self._link(intent.id, EdgeKind.ATTEMPT, node.id, dedupe=False)
        self._changed()
        return node.id

    def add_evidence(self, attempt_id: Any,
                     payload: Optional[Mapping[str, Any]] = None,
                     origin: str = "worker") -> int:
        """``attempt --evidence--> evidence`` plus optional asset anchors."""
        attempt = self._node(attempt_id)
        node = self._new_node(NodeKind.EVIDENCE, payload, origin=origin, now=self.now())
        self._link(attempt.id, EdgeKind.EVIDENCE, node.id, dedupe=False)
        body = payload if isinstance(payload, Mapping) else {}
        for asset_id in body.get("asset_ids") or ():
            self._link(node.id, EdgeKind.ASSET, int(asset_id), dedupe=False)
        self._changed()
        return node.id

    def add_asset(self, payload: Optional[Mapping[str, Any]] = None,
                  origin: str = "recon",
                  anchors: Optional[Iterable[int]] = None) -> int:
        """Create a target asset node (host / endpoint / service)."""
        node = self._new_node(NodeKind.ASSET, payload, origin=origin,
                              anchors=anchors)
        self._changed()
        return node.id

    def add_finding(self, intent_id: Any, evidence_id: Optional[Any] = None,
                    payload: Optional[Mapping[str, Any]] = None,
                    asset_ids: Optional[Iterable[int]] = None,
                    severity: str = "medium") -> int:
        """Create a confirmed finding and wire all of its provenance edges."""
        intent = self._intent(intent_id)
        body = dict(payload or {})
        body.setdefault("severity", severity)
        node = self._new_node(NodeKind.FINDING, body, origin="worker", now=self.now())
        if evidence_id is not None:
            self._link(self._node(evidence_id).id, EdgeKind.FINDING, node.id, dedupe=False)
        self._link(intent.id, EdgeKind.FINDING, node.id, dedupe=False)
        self._link(node.id, EdgeKind.LINEAGE, intent.id, dedupe=False)
        for asset_id in asset_ids or ():
            self._link(node.id, EdgeKind.ASSET, int(asset_id), dedupe=False)
        self._changed()
        return node.id

    def add_hypothesis(self, intent_id: Any,
                       payload: Optional[Mapping[str, Any]] = None) -> int:
        """Attach a hypothesis the intent intends to test."""
        intent = self._intent(intent_id)
        node = self._new_node(NodeKind.HYPOTHESIS, payload, origin="planner")
        self._link(intent.id, EdgeKind.HYPOTHESIS, node.id, dedupe=False)
        self._changed()
        return node.id

    def add_fact(self, intent_id: Any, payload: Optional[Mapping[str, Any]] = None,
                 rel: Any = EdgeKind.ATTEMPT) -> int:
        """Attach a worker fact (positive or negative result) to an intent."""
        intent = self._intent(intent_id)
        node = self._new_node(NodeKind.FACT, payload, state=IntentState.DONE,
                              origin="worker")
        self._link(intent.id, rel, node.id, dedupe=False)
        self._changed()
        return node.id

    # -- node and topology reads ------------------------------------------

    def get_node(self, node_id: Any) -> GraphNode:
        """Return the live node record (raises :class:`NodeNotFound`)."""
        return self._node(node_id)

    def get_intent(self, intent_id: Any) -> GraphNode:
        """Return the live intent record (raises :class:`IntentNotFound`)."""
        return self._intent(intent_id)

    def find_evidence_node(self, evidence_id: Any) -> Optional[GraphNode]:
        """Return the evidence node carrying backend ``evidence_id``, if any.

        Additive helper for runtime provenance writes: backend evidence ids are
        strings (UUIDs in production), so callers map them into the graph once
        and reuse the node on retry instead of creating duplicate evidence.
        """
        wanted = str(evidence_id or "").strip()
        if not wanted:
            return None
        for node in self._nodes.values():
            if node.kind is NodeKind.EVIDENCE and \
                    str(node.payload.get("evidence_id") or "").strip() == wanted:
                return node
        return None

    def find_finding_node(self, finding_id: Any) -> Optional[GraphNode]:
        """Return the finding node carrying backend ``finding_id``, if any."""
        wanted = str(finding_id or "").strip()
        if not wanted:
            return None
        for node in self._nodes.values():
            if node.kind is NodeKind.FINDING and \
                    str(node.payload.get("finding_id") or "").strip() == wanted:
                return node
        return None

    def edges(self, rel: Optional[Any] = None, limit: int = 0) -> List[GraphEdge]:
        """List edges in insertion order, optionally filtered by relation."""
        rel_kind = None if rel is None else _coerce_edge(rel)
        out: List[GraphEdge] = []
        for edge in self._edges:
            if rel_kind is not None and edge.rel is not rel_kind:
                continue
            out.append(edge)
            if limit and len(out) >= int(limit):
                break
        return out

    def link(self, src: Any, rel: Any, dst: Any, weight: float = 1.0,
             meta: Optional[Mapping[str, Any]] = None) -> bool:
        """Public raw edge writer; returns True when the edge is new."""
        self._node(src)
        self._node(dst)
        added = self._link(src, rel, dst, weight=weight, meta=meta) is not None
        if added:
            self._changed()
        return added

    def anchor(self, intent_id: Any, asset_id: Any) -> bool:
        """Anchor an intent to an asset (idempotent); True when anything changed."""
        intent = self._intent(intent_id)
        asset = int(asset_id)
        changed = False
        if asset not in intent.anchors:
            intent.anchors.append(asset)
            intent.updated_at = self.now()
            changed = True
        if self._link(intent.id, EdgeKind.ASSET, asset) is not None:
            changed = True
        if changed:
            self._changed()
        return changed

    def stats(self) -> Dict[str, int]:
        """Node counts grouped by kind (ARTEX ``Stats`` parity)."""
        out: Dict[str, int] = {}
        for node in self._nodes.values():
            out[node.kind.value] = out.get(node.kind.value, 0) + 1
        return out


    def edge_kinds_used(self) -> List[str]:
        """Sorted list of relations currently present in the graph."""
        return sorted({edge.rel.value for edge in self._edges})

    def frontier(self, limit: int = 50, include_stale: bool = False) -> List[GraphNode]:
        """Claimable intents ordered by priority desc then id asc (FIFO tie)."""
        states = {IntentState.QUEUED}
        if include_stale:
            states.add(IntentState.STALE)
        pool = sorted((n for n in self._intents.values() if n.state in states),
                      key=lambda n: (-n.priority, n.id))
        return pool[:int(limit)] if limit and limit > 0 else pool

    def list_intents(self, state: Optional[Any] = None, limit: int = 0,
                     offset: int = 0) -> List[GraphNode]:
        """List intents oldest-first, optionally filtered by state."""
        pool = sorted(self._intents.values(), key=lambda n: n.id)
        if state is not None:
            wanted = _coerce_state(state)
            pool = [n for n in pool if n.state is wanted]
        start = max(0, int(offset or 0))
        return pool[start:start + int(limit)] if limit and limit > 0 else pool[start:]

    def intent_count(self, state: Optional[Any] = None) -> int:
        """Count intents, optionally restricted to one state."""
        if state is None:
            return len(self._intents)
        wanted = _coerce_state(state)
        return sum(1 for n in self._intents.values() if n.state is wanted)

    def facts_yielded(self, intent_id: Any) -> List[int]:
        """Fact node ids an intent produced, oldest first (ARTEX parity)."""
        intent = self._intent(intent_id)
        return sorted({e.dst for e in self._out.get(intent.id, [])
                       if e.dst in self._nodes and self._nodes[e.dst].kind is NodeKind.FACT})


    def findings_for_intent(self, intent_id: Any) -> List[int]:
        """Finding node ids produced by an intent, oldest first."""
        intent = self._intent(intent_id)
        return sorted(e.dst for e in self._out.get(intent.id, [])
                      if e.rel is EdgeKind.FINDING and e.dst in self._nodes
                      and self._nodes[e.dst].kind is NodeKind.FINDING)

    def finding_intents(self) -> Dict[int, int]:
        """Map finding id -> producing intent id (the ``lineage`` shortcut)."""
        out: Dict[int, int] = {}
        for edge in self._edges:
            if edge.rel is not EdgeKind.LINEAGE:
                continue
            node, target = self._nodes.get(edge.src), self._nodes.get(edge.dst)
            if node is not None and target is not None \
                    and node.kind is NodeKind.FINDING and target.kind is NodeKind.INTENT:
                out[node.id] = target.id
        return out

    def has_open_goal(self) -> bool:
        """True while at least one goal is still queued (ARTEX parity)."""
        return any(n.kind is NodeKind.GOAL and n.state is IntentState.QUEUED
                   for n in self._nodes.values())

    # -- the eight-state machine ------------------------------------------

    def can_transition(self, source: Any, target: Any) -> bool:
        """Pure predicate: is ``source -> target`` legal for an intent?"""
        try:
            src, dst = _coerce_state(source), _coerce_state(target)
        except ValueError:
            return False
        return dst in TRANSITIONS.get(src, frozenset())

    def set_intent_state(self, intent_id: Any, state: Any, reason: str = "") -> bool:
        """Force one legal transition; an illegal edge raises IllegalIntentTransition."""
        node = self._intent(intent_id)
        target = _coerce_state(state)
        now = self.now()
        if not self._apply(node, target, now, reason):
            return False
        self._post_transition(node, target, now, reason)
        self._changed()
        return True

    def compare_and_set_intent_state(self, intent_id: Any, expected: Any,
                                     state: Any, reason: str = "") -> bool:
        """CAS: apply only if the state still equals ``expected``; False on a lost race."""
        node = self._intent(intent_id)
        want, target = _coerce_state(expected), _coerce_state(state)
        if node.state is not want:
            return False
        if want is target:
            node.updated_at = self.now()
            self._changed()
            return True
        now = self.now()
        if not self._apply(node, target, now, reason):
            return False
        self._post_transition(node, target, now, reason)
        self._changed()
        return True

    def reset_running_intents(self, now: Optional[float] = None,
                              lease_expired_only: bool = False,
                              live_owners: Optional[Iterable[str]] = None) -> int:
        """Return zombie ``running`` intents to ``queued`` (startup recovery)."""
        stamp = self.now() if now is None else float(now)
        live = {str(o) for o in (live_owners or ())}
        count = 0
        for node in list(self._intents.values()):
            if node.state is not IntentState.RUNNING:
                continue
            if live and node.owner and node.owner in live:
                continue
            if lease_expired_only and not self._lease_is_expired(node, stamp):
                continue
            previous_owner = node.owner
            node.fencing_token += 1
            self._close_open_activities(node.id, stamp, "reset_running")
            if self._apply(node, IntentState.QUEUED, stamp, "reset_running"):
                self._emit(node.id, EdgeKind.REOPEN, "reset_running", stamp,
                           previous_owner=previous_owner, fencing=node.fencing_token)
                count += 1
        if count:
            self._changed()
        return count

    def reopen_intent(self, intent_id: Any, reason: str = "") -> bool:
        """Reopen ONE intent: only ``blocked|abandoned|cancelled -> queued``."""
        node = self._intent(intent_id)
        if node.state not in REOPENABLE_STATES:
            raise IllegalIntentTransition(node.id, node.state, IntentState.QUEUED)
        previous = node.state
        now = self.now()
        node.fencing_token += 1
        self._close_open_activities(node.id, now, "reopened")
        if not self._apply(node, IntentState.QUEUED, now, reason):
            return False
        self._emit(node.id, EdgeKind.REOPEN, "reopen", now, reason=reason,
                   from_state=previous.value)
        self._changed()
        return True

    def reopen_blocked_intents(self, reason: str = "", limit: int = 0) -> int:
        """Batch reopen every ``blocked`` intent (post-outage rerun); returns count."""
        count = 0
        for node in sorted(self._intents.values(), key=lambda n: n.id):
            if node.state is not IntentState.BLOCKED:
                continue
            if self.reopen_intent(node.id, reason or "batch_reopen"):
                count += 1
            if limit and count >= int(limit):
                break
        return count

    def soft_delete_intent(self, intent_id: Any, reason: str = "") -> Dict[str, Any]:
        """Recoverable delete: node, facts and lineage survive; only live intents may go."""
        node = self._intent(intent_id)
        deletable = (IntentState.QUEUED, IntentState.RUNNING,
                     IntentState.STALE, IntentState.BLOCKED)
        if node.state not in deletable:
            raise IllegalIntentTransition(node.id, node.state, IntentState.SOFT_DELETED)
        now = self.now()
        previous, summary = node.state, node.summary()
        closed = self._close_open_activities(node.id, now, "soft_deleted")
        retired = self._retire_claims(node)
        self._apply(node, IntentState.SOFT_DELETED, now, reason)
        self._emit(node.id, EdgeKind.CANCEL, "soft_delete", now, reason=reason)
        self._changed()
        return {"intent_id": node.id, "summary": summary,
                "previous_state": previous.value, "state": node.state.value,
                "delete_reason": node.delete_reason,
                "restore_state": (node.restore_state or IntentState.QUEUED).value,
                "activities_closed": closed, "claims_retired": retired}

    def restore_intent(self, intent_id: Any, reason: str = "") -> Dict[str, Any]:
        """Undo a soft delete, landing the intent back in ``queued``."""
        node = self._intent(intent_id)
        if node.state is not IntentState.SOFT_DELETED:
            raise IllegalIntentTransition(node.id, node.state, IntentState.QUEUED)
        now = self.now()
        self._apply(node, IntentState.QUEUED, now, reason or "restored")
        self._emit(node.id, EdgeKind.REOPEN, "restore", now, reason=reason)
        self._changed()
        return {"intent_id": node.id, "state": node.state.value,
                "delete_reason": node.delete_reason, "restored": True}

    def cancel_intent(self, intent_id: Any, reason: str = "") -> IntentCleanup:
        """Terminate an intent, keeping its facts and findings but retiring claim leases."""
        node = self._intent(intent_id)
        if node.state in (IntentState.DONE, IntentState.CANCELLED):
            raise IllegalIntentTransition(node.id, node.state, IntentState.CANCELLED)
        now = self.now()
        cleanup = IntentCleanup(intents=1)
        cleanup.activities = self._close_open_activities(node.id, now, "cancelled")
        cleanup.sessions = self._close_intent_sessions(node.id, now, "cancelled")
        cleanup.findings = len(self.findings_for_intent(node.id))
        cleanup.facts = len(self.facts_yielded(node.id))
        cleanup.edges = self._retire_claims(node)
        self._apply(node, IntentState.CANCELLED, now, reason)
        self._emit(node.id, EdgeKind.CANCEL, "cancelled", now, reason=reason)
        self._changed()
        return cleanup

    def claim_intent(self, intent_id: Any, owner: str,
                     lease_seconds: Optional[float] = None,
                     force: bool = False) -> ClaimResult:
        """Atomically take an intent: queued, lapsed lease, or explicit force preemption."""
        node = self._intent(intent_id)
        if not str(owner):
            raise LeaseConflict("claim requires a non-empty owner")
        now = self.now()
        ttl = self._lease_seconds(lease_seconds)
        previous_owner = node.owner
        preempted = False
        if node.state is IntentState.QUEUED:
            self._apply(node, IntentState.RUNNING, now)
        elif node.state is IntentState.RUNNING:
            if not self._lease_is_expired(node, now) and not force:
                return ClaimResult(False, node.id, node.owner, node.fencing_token,
                                   node.lease_expires_at, previous_owner, "lease_held")
            preempted = bool(previous_owner) and previous_owner != str(owner)
            self._close_open_activities(node.id, now, "preempted")
        else:
            raise IllegalIntentTransition(node.id, node.state, IntentState.RUNNING)
        node.fencing_token += 1
        node.owner = str(owner)
        node.lease_expires_at = now + ttl
        node.updated_at = now
        node.blocked_reason = ""
        anchor_id = self.owner_anchor(str(owner))
        self._link(node.id, EdgeKind.CLAIM, anchor_id, dedupe=False,
                   meta={"fencing": node.fencing_token, "owner": str(owner)})
        self._link(node.id, EdgeKind.LEASE, anchor_id, dedupe=False,
                   meta={"fencing": node.fencing_token,
                         "expires_at": round(node.lease_expires_at, 3)})
        self._emit(node.id, None, "claimed", now, owner=str(owner),
                   fencing=node.fencing_token, preempted=preempted)
        self._changed()
        return ClaimResult(True, node.id, str(owner), node.fencing_token,
                           node.lease_expires_at, previous_owner,
                           "preempted" if preempted else "claimed", preempted)

    def renew_lease(self, intent_id: Any, owner: str,
                    lease_seconds: Optional[float] = None) -> Optional[float]:
        """Extend a held lease; raises on owner mismatch or an already dead lease."""
        node = self._intent(intent_id)
        if node.state is not IntentState.RUNNING:
            raise LeaseConflict(f"intent {intent_id} is {node.state.value}, not running")
        if node.owner != str(owner):
            raise LeaseConflict(
                f"intent {intent_id} is leased by {node.owner!r}, not {owner!r}")
        if self._lease_is_expired(node):
            raise LeaseConflict(f"lease on intent {intent_id} already expired")
        now = self.now()
        node.lease_expires_at = now + self._lease_seconds(lease_seconds)
        node.updated_at = now
        self._emit(node.id, EdgeKind.LEASE, "lease_renewed", now, owner=str(owner),
                   expires_at=node.lease_expires_at)
        self._changed()
        return node.lease_expires_at

    def release_lease(self, intent_id: Any, owner: Optional[str] = None,
                      outcome: str = "requeue") -> Dict[str, Any]:
        """Drop a lease and route the intent to ``outcome`` (default requeue)."""
        node = self._intent(intent_id)
        if node.state is not IntentState.RUNNING:
            raise IllegalIntentTransition(node.id, node.state, IntentState.QUEUED)
        if owner and node.owner and str(owner) != node.owner:
            raise LeaseConflict(
                f"intent {intent_id} is leased by {node.owner!r}, not {owner!r}")
        target = {"requeue": IntentState.QUEUED, "done": IntentState.DONE,
                  "blocked": IntentState.BLOCKED, "stale": IntentState.STALE}.get(
                      str(outcome), IntentState.QUEUED)
        now = self.now()
        released_by = node.owner
        node.fencing_token += 1
        if self._apply(node, target, now, f"released:{outcome}"):
            self._emit(node.id, None, "lease_released", now,
                       owner=released_by, outcome=str(outcome))
        self._changed()
        return {"intent_id": node.id, "released_by": released_by,
                "outcome": str(outcome), "state": node.state.value}

    def lease_expired(self, intent_id: Any, now: Optional[float] = None) -> bool:
        """True when the intent is running on a lease that already lapsed."""
        return self._lease_is_expired(self._intent(intent_id), now)

    def expire_stale_intents(self, now: Optional[float] = None) -> int:
        """Move every lapsed ``running`` intent to ``stale``; returns the count."""
        stamp = self.now() if now is None else float(now)
        count = 0
        for node in list(self._intents.values()):
            if node.state is not IntentState.RUNNING:
                continue
            if not self._lease_is_expired(node, stamp):
                continue
            owner = node.owner
            self._close_open_activities(node.id, stamp, "stale")
            if self._apply(node, IntentState.STALE, stamp, "lease_expired"):
                node.fencing_token += 1
                self._emit(node.id, EdgeKind.LEASE, "lease_expired", stamp, owner=owner)
                count += 1
        if count:
            self._changed()
        return count


    def block_intent(self, intent_id: Any, reason: str,
                     payload: Optional[Mapping[str, Any]] = None) -> bool:
        """Block a live intent with a recorded reason (``intent --blocker--> fact``)."""
        node = self._intent(intent_id)
        if node.state not in (IntentState.QUEUED, IntentState.RUNNING, IntentState.STALE):
            raise IllegalIntentTransition(node.id, node.state, IntentState.BLOCKED)
        now = self.now()
        self._close_open_activities(node.id, now, "blocked")
        if not self._apply(node, IntentState.BLOCKED, now, reason):
            return False
        body = dict(payload or {})
        body["reason"] = reason
        self._emit(node.id, EdgeKind.BLOCKER, "blocked", now, **body)
        self._changed()
        return True

    def abandon_intent(self, intent_id: Any, reason: str = "") -> bool:
        """Give up on an intent (budget cut, dead end); it stays reopenable."""
        node = self._intent(intent_id)
        if node.state not in (IntentState.QUEUED, IntentState.RUNNING,
                              IntentState.BLOCKED, IntentState.STALE):
            raise IllegalIntentTransition(node.id, node.state, IntentState.ABANDONED)
        now = self.now()
        self._close_open_activities(node.id, now, "abandoned")
        if not self._apply(node, IntentState.ABANDONED, now, reason):
            return False
        self._emit(node.id, EdgeKind.ABANDON, "abandoned", now, reason=reason)
        self._changed()
        return True


    def complete_intent(self, intent_id: Any, summary: str = "",
                        tokens: Optional[Any] = None) -> Dict[str, Any]:
        """Finish a ``running`` intent; optionally book its token spend."""
        node = self._intent(intent_id)
        if node.state is not IntentState.RUNNING:
            raise IllegalIntentTransition(node.id, node.state, IntentState.DONE)
        now = self.now()
        if summary:
            node.payload["summary"] = summary
        if tokens is not None:
            self.token_spend(tokens, intent_id=node.id)
        node.fencing_token += 1
        self._close_open_activities(node.id, now, "result")
        self._apply(node, IntentState.DONE, now, "")
        self._emit(node.id, None, "completed", now, summary=summary)
        self._changed()
        return {"intent_id": node.id, "state": node.state.value,
                "completed_at": node.completed_at, "fencing": node.fencing_token}

    def purge_intent(self, intent_id: Any) -> IntentCleanup:
        """Physically remove an intent plus its exclusively-owned descendants."""
        intent = self._intent(intent_id)
        provenance = {EdgeKind.ATTEMPT, EdgeKind.EVIDENCE,
                      EdgeKind.FINDING, EdgeKind.HYPOTHESIS}
        reachable: Set[int] = set()
        stack = [intent.id]
        while stack:
            for edge in self._out.get(stack.pop(), []):
                if edge.rel in provenance and edge.dst != intent.id \
                        and edge.dst not in reachable:
                    reachable.add(edge.dst)
                    stack.append(edge.dst)
        parents: Dict[int, Set[int]] = {}
        for edge in self._edges:
            parents.setdefault(edge.dst, set()).add(edge.src)
        victims = {
            nid for nid in reachable
            if nid in self._nodes
            and self._nodes[nid].kind not in (NodeKind.GOAL, NodeKind.ASSET)
            and not self._is_shared(nid, parents, reachable, intent.id)}
        cleanup = IntentCleanup(intents=1, nodes=len(victims))
        for nid in sorted(victims):
            kind = self._nodes[nid].kind
            if kind is NodeKind.FINDING:
                cleanup.findings += 1
            elif kind is NodeKind.FACT:
                cleanup.facts += 1
            cleanup.edges += self._drop_node(nid)
        doomed = [rid for rid, rec in self._activity_index.items()
                  if rec.intent_id == intent.id]
        for rid in doomed:
            self._activity_index.pop(rid, None)
        cleanup.activities = len(doomed)
        self._activities = [r for r in self._activities if r.intent_id != intent.id]
        cleanup.edges += self._drop_node(intent.id)
        self._emit(None, None, "purged", self.now(), intent=intent.id)
        self._changed()
        return cleanup


    # -- activity ---------------------------------------------------------

    def activity_open(self, intent_id: Optional[Any] = None, worker: str = "",
                      kind: str = "step", tool: str = "", summary: str = "",
                      tool_use_id: str = "", session: str = "",
                      metadata: Optional[Mapping[str, Any]] = None) -> int:
        """Open one activity row (a worker step) and return its id."""
        session_name = str(session) if session else self._current_session
        self._activity_seq += 1
        record = ActivityRecord(
            id=self._activity_seq,
            intent_id=None if intent_id is None else int(intent_id),
            worker=str(worker), kind=str(kind), tool=str(tool),
            tool_use_id=str(tool_use_id), is_error=False, summary=str(summary),
            detail="", metadata=dict(metadata or {}), created_at=self.now(),
            session=session_name, segment=self._current_seg)
        self._activities.append(record)
        self._activity_index[record.id] = record
        if session_name and session_name in self._sessions:
            self._sessions[session_name].activity_ids.append(record.id)
        if len(self._activities) > MAX_ACTIVITY_ROWS:
            self.activity_prune(MAX_ACTIVITY_ROWS)
        self._changed()
        return record.id

    def activity_touch(self, activity_id: Any, summary: Optional[str] = None,
                       detail: Optional[str] = None,
                       metadata: Optional[Mapping[str, Any]] = None) -> bool:
        """Append progress to an open step; returns True when the row existed."""
        record = self._activity_index.get(int(activity_id))
        if record is None:
            raise NodeNotFound(f"activity {activity_id!r} not found")
        if summary is not None:
            record.summary = str(summary)
        if detail:
            record.detail = f"{record.detail}\n{detail}".strip() if record.detail else str(detail)
        if metadata:
            record.metadata.update({str(k): v for k, v in metadata.items()})
        self._changed()
        return True

    def activity_close(self, activity_id: Any, is_error: bool = False,
                       summary: Optional[str] = None, tokens: Optional[Any] = None,
                       kind: Optional[str] = None) -> Dict[str, Any]:
        """Close a step, book its tokens and return the settled record."""
        record = self._activity_index.get(int(activity_id))
        if record is None:
            raise NodeNotFound(f"activity {activity_id!r} not found")
        now = self.now()
        if record.closed_at is None:
            record.closed_at = now
        record.is_error = bool(is_error)
        if summary is not None:
            record.summary = str(summary)
        if kind is not None:
            record.kind = str(kind)
        if tokens is not None:
            usage = TokenUsage.coerce(tokens)
            record.tokens.add(usage)
            self.token_spend(usage, intent_id=record.intent_id,
                             session=record.session or None, worker=record.worker)
        self._changed()
        return {"id": record.id, "intent_id": record.intent_id,
                "duration": record.duration(now), "is_error": record.is_error,
                "tokens": record.tokens.as_dict(), "kind": record.kind}

    def activity_count(self, intent_id: Optional[Any] = None,
                       kind: Optional[str] = None,
                       include_merged: bool = False) -> int:
        """Count activity rows matching the intent / kind filters."""
        return sum(1 for r in self._activities
                   if (include_merged or r.merged_into is None)
                   and (intent_id is None or r.intent_id == int(intent_id))
                   and (kind is None or r.kind == str(kind)))

    def activity_since(self, since_id: int = 0,
                       limit: int = DEFAULT_ACTIVITY_LIMIT) -> List[Dict[str, Any]]:
        """Poll rows by global id cursor (UI long-poll parity)."""
        out: List[Dict[str, Any]] = []
        for record in self._activities:
            if record.id <= int(since_id or 0) or record.merged_into is not None:
                continue
            out.append(record.as_dict())
            if limit and len(out) >= int(limit):
                break
        return out

    def activity_by_intent(self) -> Dict[int, int]:
        """Map intent id -> activity count (merged rows excluded)."""
        out: Dict[int, int] = {}
        for record in self._activities:
            if record.merged_into is None and record.intent_id is not None:
                out[record.intent_id] = out.get(record.intent_id, 0) + 1
        return dict(sorted(out.items()))

    def activity_digest(self, intent_id: Optional[Any] = None) -> Dict[str, Any]:
        """Rolling digest (tools, kinds, errors, tokens, span) for one intent."""
        rows = list(self._activities) if intent_id is None else [
            r for r in self._activities if r.intent_id == int(intent_id)]
        digest = summarize_activity(rows)
        digest["intent_id"] = None if intent_id is None else int(intent_id)
        return digest

    def activity_timeline(self, intent_id: Optional[Any] = None,
                          limit: int = 0) -> List[Tuple[int, str, str, str]]:
        """Ordered ``(id, kind, tool, summary)`` tuples for the trace panel."""
        rows = [r for r in self._activities if r.merged_into is None
                and (intent_id is None or r.intent_id == int(intent_id))]
        rows.sort(key=lambda r: r.id)
        if limit and limit > 0:
            rows = rows[-int(limit):]
        return [(r.id, r.kind, r.tool, r.summary) for r in rows]

    def activity_rate(self, intent_id: Optional[Any] = None,
                      window_seconds: float = 60.0,
                      now: Optional[float] = None) -> float:
        """Steps per second over the trailing window (0.0 for an empty window)."""
        window = _as_float(window_seconds, 0.0)
        if window <= 0:
            return 0.0
        stamp = self.now() if now is None else float(now)
        lower = stamp - window
        hits = sum(1 for r in self._activities
                   if r.merged_into is None
                   and (intent_id is None or r.intent_id == int(intent_id))
                   and lower <= r.created_at <= stamp)
        return hits / window

    def activity_last(self, intent_id: Optional[Any] = None,
                      limit: int = 1) -> List[Dict[str, Any]]:
        """Newest rows first, optionally scoped to one intent."""
        rows = [r for r in self._activities if r.merged_into is None
                and (intent_id is None or r.intent_id == int(intent_id))]
        rows.sort(key=lambda r: -r.id)
        return [r.as_dict() for r in rows[:max(0, int(limit))]]

    def activity_merge(self, intent_id: Any,
                       ids: Optional[Iterable[Any]] = None) -> Dict[str, Any]:
        """Fold duplicate ``(tool, summary)`` rows into the earliest one."""
        iid = int(intent_id)
        pool = [r for r in self._activities
                if r.intent_id == iid and r.merged_into is None]
        if ids is not None:
            wanted = {int(i) for i in ids}
            pool = [r for r in pool if r.id in wanted]
        groups: Dict[Tuple[str, str], List[ActivityRecord]] = {}
        for record in pool:
            groups.setdefault((record.tool, record.summary), []).append(record)
        merged, kept = 0, []
        for rows in groups.values():
            if len(rows) < 2:
                continue
            rows.sort(key=lambda r: r.id)
            survivor = rows[0]
            kept.append(survivor.id)
            for loser in rows[1:]:
                survivor.tokens.add(loser.tokens)
                survivor.metadata.setdefault("merged", []).append(loser.id)
                if loser.detail and loser.detail not in survivor.detail:
                    survivor.detail = f"{survivor.detail}\n{loser.detail}".strip()
                loser.merged_into = survivor.id
                merged += 1
        if merged:
            self._changed()
        return {"intent_id": iid, "merged": merged, "kept": sorted(set(kept))}

    def activity_prune(self, keep: int = 2000, now: Optional[float] = None) -> int:
        """Drop the oldest closed rows beyond ``keep``; returns rows removed."""
        stamp = self.now() if now is None else float(now)
        excess = len(self._activities) - max(0, int(keep))
        if excess <= 0:
            return 0
        removable = sorted((r for r in self._activities if r.closed_at is not None),
                           key=lambda r: r.created_at)
        removed = 0
        for record in removable:
            if removed >= excess:
                break
            self._activity_index.pop(record.id, None)
            self._activities.remove(record)
            for session in self._sessions.values():
                session.activity_ids = [i for i in session.activity_ids
                                        if i != record.id]
            removed += 1
        if removed:
            self._emit(None, None, "activity_pruned", stamp, removed=removed)
            self._changed()
        return removed

    def activity_export(self, intent_id: Optional[Any] = None) -> List[Dict[str, Any]]:
        """JSON-safe dump of activity rows (rehydrated by ``activity_import``)."""
        out = []
        for record in self._activities:
            if intent_id is not None and record.intent_id != int(intent_id):
                continue
            row = record.as_dict(include_detail=True)
            row["metadata"] = dict(record.metadata)
            out.append(row)
        return out

    def activity_import(self, rows: Iterable[Mapping[str, Any]]) -> int:
        """Rehydrate activity rows from :meth:`activity_export`; returns count."""
        count = 0
        for raw in rows or ():
            try:
                rid = int(raw["id"])
            except (KeyError, TypeError, ValueError):
                continue
            record = ActivityRecord(
                id=rid,
                intent_id=None if raw.get("intent_id") is None else int(raw["intent_id"]),
                worker=str(raw.get("worker", "") or ""),
                kind=str(raw.get("kind", "") or ""),
                tool=str(raw.get("tool", "") or ""),
                tool_use_id=str(raw.get("tool_use_id", "") or ""),
                is_error=bool(raw.get("is_error", False)),
                summary=str(raw.get("summary", "") or ""),
                detail=str(raw.get("detail", "") or ""),
                metadata=dict(raw.get("metadata", {}) or {}),
                created_at=_as_float(raw.get("created_at")),
                closed_at=raw.get("closed_at"),
                tokens=TokenUsage.coerce(raw.get("tokens")),
                session=str(raw.get("session", "") or ""),
                segment=int(raw.get("segment", 0) or 0))
            self._activity_index[rid] = record
            self._activities = [r for r in self._activities if r.id != rid]
            self._activities.append(record)
            self._activity_seq = max(self._activity_seq, rid)
            count += 1
        self._activities.sort(key=lambda r: r.id)
        if count:
            self._changed()
        return count

    def activity_trace(self, intent_id: Any, limit: int = 50) -> List[Dict[str, Any]]:
        """Summary-only trace for one intent, oldest first (ARTEX parity)."""
        rows = [r for r in self._activities
                if r.intent_id == int(intent_id) and r.merged_into is None]
        rows.sort(key=lambda r: r.id)
        if limit and limit > 0:
            rows = rows[-int(limit):]
        return [r.as_dict() for r in rows]


    # -- tokens -----------------------------------------------------------

    def token_budget_set(self, amount: int,
                         intent_id: Optional[Any] = None) -> Dict[str, Any]:
        """Cap the whole graph (or one intent) at ``amount`` tokens."""
        cap = int(amount)
        if cap < 0:
            raise ValueError("token budget must be non-negative")
        if intent_id is None:
            self._budget = cap
        else:
            iid = int(intent_id)
            self._intent(intent_id)
            self._intent_budget[iid] = cap
        self._changed()
        return {"scope": "graph" if intent_id is None else "intent",
                "intent_id": None if intent_id is None else int(intent_id),
                "budget": cap, "spent": self._spent.total(),
                "remaining": self.token_remaining(intent_id)}

    def token_spend(self, usage: Any, intent_id: Optional[Any] = None,
                    session: Optional[str] = None,
                    worker: str = "") -> Dict[str, Any]:
        """Book token usage, refusing spends that would break a budget."""
        spent = TokenUsage.coerce(usage)
        amount = spent.total()
        if amount < 0:
            raise ValueError("token spend must be non-negative")
        iid = None if intent_id is None else int(intent_id)
        if iid is not None:
            self._intent(iid)
        if self._budget and self._spent.total() + amount > self._budget:
            raise TokenBudgetExceeded(
                f"graph budget {self._budget} exceeded by spend of {amount} "
                f"(would reach {self._spent.total() + amount})")
        if iid is not None and iid in self._intent_budget:
            cap = self._intent_budget[iid]
            already = self._spent_by_intent.get(iid, TokenUsage()).total()
            if cap and already + amount > cap:
                raise TokenBudgetExceeded(
                    f"intent {iid} budget {cap} exceeded by spend of {amount} "
                    f"(would reach {already + amount})")
        self._spent.add(spent)
        if iid is not None:
            self._spent_by_intent.setdefault(iid, TokenUsage()).add(spent)
        if session:
            self._spent_by_session.setdefault(str(session), TokenUsage()).add(spent)
            if str(session) in self._sessions:
                self._sessions[str(session)].tokens.add(spent)
        if worker:
            self._spent_by_worker.setdefault(str(worker), TokenUsage()).add(spent)
        self._changed()
        return {"spent": spent.as_dict(), "total_spent": self._spent.total(),
                "intent_id": iid, "remaining": self.token_remaining(iid)}

    def token_remaining(self, intent_id: Optional[Any] = None) -> Optional[int]:
        """Remaining budget for the graph or one intent (``None`` == uncapped)."""
        if intent_id is not None:
            iid = int(intent_id)
            if iid in self._intent_budget:
                used = self._spent_by_intent.get(iid, TokenUsage()).total()
                return max(0, self._intent_budget[iid] - used)
            return None
        return max(0, self._budget - self._spent.total()) if self._budget else None


    def token_rollup(self, intent_id: Any) -> Dict[str, Any]:
        """Per-intent rollup that survives a purge (irreversible accounting)."""
        iid = int(intent_id)
        rows = [r for r in self._activities if r.intent_id == iid]
        return {"intent_id": iid,
                "tokens": self._spent_by_intent.get(iid, TokenUsage()).as_dict(),
                "activities": len(rows),
                "closed_activities": sum(1 for r in rows if r.closed_at is not None),
                "budget": self._intent_budget.get(iid),
                "remaining": self.token_remaining(iid)}

    def token_exhausted(self, intent_id: Optional[Any] = None) -> bool:
        """True when a budget exists and nothing is left under it."""
        remaining = self.token_remaining(intent_id)
        return remaining is not None and remaining <= 0

    def token_stats_by_session(self) -> List[Dict[str, Any]]:
        """Per-session token totals, heaviest first (ARTEX parity)."""
        rows = [{"session": s, **u.as_dict()}
                for s, u in self._spent_by_session.items()]
        rows.sort(key=lambda r: (-r["total"], r["session"]))
        return rows

    def token_ledger(self) -> Dict[str, Any]:
        """Whole-graph ledger: budget, spend, remaining and the per-scope split."""
        return {"budget": self._budget, "spent": self._spent.as_dict(),
                "remaining": self.token_remaining(None),
                "exhausted": self.token_exhausted(None),
                "by_intent": {str(i): u.total()
                              for i, u in sorted(self._spent_by_intent.items())},
                "by_session": {s: u.total()
                               for s, u in sorted(self._spent_by_session.items())},
                "by_worker": {w: u.total()
                              for w, u in sorted(self._spent_by_worker.items())}}

    # -- sessions ---------------------------------------------------------

    def session_open(self, name: str = "", intent_id: Optional[Any] = None,
                     worker: str = "", label: str = "") -> Dict[str, Any]:
        """Open a session scope; it becomes the current activity session."""
        key = str(name) if name else f"s{len(self._session_order) + 1}"
        existing = self._sessions.get(key)
        if existing is not None and existing.closed_at is None:
            raise LeaseConflict(f"session {key!r} is already open")
        record = SessionRecord(
            name=key, intent_id=None if intent_id is None else int(intent_id),
            worker=str(worker), label=str(label), opened_at=self.now(),
            segment=self._current_seg)
        self._sessions[key] = record
        if key not in self._session_order:
            self._session_order.append(key)
        self._current_session = key
        self._changed()
        return record.as_dict()

    def session_current(self) -> str:
        """Name of the session new activities attach to (empty when none)."""
        return self._current_session

    def session_close(self, name: str = "", outcome: str = "done") -> Dict[str, Any]:
        """Close a session scope and stamp its outcome."""
        key = str(name) if name else self._current_session
        record = self._sessions.get(key)
        if record is None:
            raise ExplorationError(f"session {key!r} not found")
        if record.closed_at is None:
            record.closed_at = self.now()
            record.outcome = str(outcome)
        if self._current_session == key:
            self._current_session = ""
        self._changed()
        return record.as_dict()


    # -- main-agent segments ----------------------------------------------

    def segment_new(self, label: str = "") -> int:
        """Start the next main-agent conversation segment; returns its seq."""
        now = self.now()
        current = self._segments[self._current_seg]
        if current.closed_at is None:
            current.closed_at = now
        seq = max(seg.seq for seg in self._segments) + 1
        self._segments.append(MainSegment(seq=seq, opened_at=now, label=str(label)))
        self._current_seg = len(self._segments) - 1
        self._changed()
        return seq

    def segment_current(self) -> int:
        """Sequence number of the active main-agent segment (0 == original)."""
        return self._segments[self._current_seg].seq

    def segment_close(self, seg: Optional[Any] = None) -> Dict[str, Any]:
        """Close one segment (default: the current one)."""
        target = self._segments[self._current_seg] if seg is None else self._find_segment(seg)
        if target.closed_at is None:
            target.closed_at = self.now()
        self._changed()
        return target.as_dict()


    def _find_segment(self, seg: Any) -> MainSegment:
        seq = int(seg)
        for item in self._segments:
            if item.seq == seq:
                return item
        raise ExplorationError(f"segment {seq} not found")

    # -- snapshots --------------------------------------------------------

    def to_snapshot(self) -> Dict[str, Any]:
        """Deterministic, JSON-safe dump of every piece of graph state.

        Includes nodes (all fields, enums as values), edges (with metadata),
        id sequences, activities, budgets/spend, sessions, main-agent segments,
        owner-node index and the internal event trail.  Indexes (``_intents``,
        ``_out`` / ``_in`` / ``_edge_keys``, ``_activity_index``) are derived
        and rebuilt by :meth:`from_snapshot`.
        """
        sessions: List[SessionRecord] = []
        seen: Set[str] = set()
        for name in self._session_order:
            record = self._sessions.get(name)
            if record is not None and name not in seen:
                sessions.append(record)
                seen.add(name)
        for name in sorted(self._sessions):
            if name not in seen:
                sessions.append(self._sessions[name])
                seen.add(name)
        return {
            "version": SNAPSHOT_VERSION,
            "exploration_id": int(self.exploration_id),
            "label": str(self.label),
            "seq": int(self._seq),
            "activity_seq": int(self._activity_seq),
            "nodes": [{
                "id": int(node.id),
                "kind": node.kind.value,
                "payload": _json_safe(node.payload),
                "state": node.state.value,
                "priority": int(node.priority),
                "origin": str(node.origin),
                "owner": str(node.owner),
                "blocked_reason": str(node.blocked_reason),
                "delete_reason": str(node.delete_reason),
                "anchors": [int(a) for a in node.anchors],
                "created_at": float(node.created_at),
                "updated_at": float(node.updated_at),
                "completed_at": (None if node.completed_at is None
                                 else float(node.completed_at)),
                "content_version": int(node.content_version),
                "lease_expires_at": (None if node.lease_expires_at is None
                                     else float(node.lease_expires_at)),
                "fencing_token": int(node.fencing_token),
                "restore_state": (None if node.restore_state is None
                                  else node.restore_state.value),
            } for node in sorted(self._nodes.values(), key=lambda n: n.id)],
            "edges": [{
                "src": int(edge.src), "rel": edge.rel.value, "dst": int(edge.dst),
                "weight": float(edge.weight), "created_at": float(edge.created_at),
                "meta": [[str(k), str(v)] for k, v in edge.meta],
            } for edge in self._edges],
            "activities": [{
                "id": int(row.id),
                "intent_id": (None if row.intent_id is None else int(row.intent_id)),
                "worker": str(row.worker), "kind": str(row.kind),
                "tool": str(row.tool), "tool_use_id": str(row.tool_use_id),
                "is_error": bool(row.is_error), "summary": str(row.summary),
                "detail": str(row.detail),
                "metadata": _json_safe(row.metadata),
                "created_at": float(row.created_at),
                "closed_at": (None if row.closed_at is None else float(row.closed_at)),
                "tokens": _usage_snapshot(row.tokens),
                "session": str(row.session), "segment": int(row.segment),
                "merged_into": (None if row.merged_into is None
                                else int(row.merged_into)),
            } for row in self._activities],
            "events": [_json_safe(dict(event)) for event in self._events],
            "budget": int(self._budget),
            "intent_budget": {str(k): int(v) for k, v in
                              sorted(self._intent_budget.items())},
            "spent": _usage_snapshot(self._spent),
            "spent_by_intent": {str(k): _usage_snapshot(v) for k, v in
                                sorted(self._spent_by_intent.items())},
            "spent_by_session": {str(k): _usage_snapshot(v) for k, v in
                                 sorted(self._spent_by_session.items())},
            "spent_by_worker": {str(k): _usage_snapshot(v) for k, v in
                                sorted(self._spent_by_worker.items())},
            "sessions": [{
                "name": record.name,
                "intent_id": (None if record.intent_id is None
                              else int(record.intent_id)),
                "worker": str(record.worker), "label": str(record.label),
                "opened_at": float(record.opened_at),
                "closed_at": (None if record.closed_at is None
                              else float(record.closed_at)),
                "outcome": str(record.outcome),
                "activity_ids": [int(i) for i in record.activity_ids],
                "tokens": _usage_snapshot(record.tokens),
                "segment": int(record.segment),
            } for record in sessions],
            "current_session": str(self._current_session),
            "segments": [{
                "seq": int(segment.seq), "opened_at": float(segment.opened_at),
                "closed_at": (None if segment.closed_at is None
                              else float(segment.closed_at)),
                "label": str(segment.label),
            } for segment in self._segments],
            "current_segment": int(self._current_seg),
            "owner_nodes": {str(k): int(v) for k, v in
                            sorted(self._owner_nodes.items())},
        }

    @classmethod
    def from_snapshot(
        cls, payload: Mapping[str, Any],
        clock: Optional[Callable[[], float]] = None,
    ) -> "ExplorationGraph":
        """Rebuild a graph from :meth:`to_snapshot`; all indexes are re-derived.

        ``clock`` is injectable for deterministic lease checks in tests; the
        snapshot stores whatever timestamps the original clock produced.
        """
        if not isinstance(payload, Mapping):
            raise ExplorationError("exploration snapshot must be a mapping")
        graph = cls(
            exploration_id=int(payload.get("exploration_id") or 0),
            label=str(payload.get("label") or ""),
            clock=clock,
        )
        for raw in payload.get("nodes") or ():
            if not isinstance(raw, Mapping):
                raise ExplorationError("exploration snapshot node must be a mapping")
            restore = raw.get("restore_state")
            node = GraphNode(
                id=int(raw["id"]),
                kind=_coerce_kind(raw.get("kind")),
                payload=dict(raw.get("payload") or {}),
                state=_coerce_state(raw.get("state") or IntentState.QUEUED.value),
                priority=int(raw.get("priority") or 0),
                origin=str(raw.get("origin") or ""),
                owner=str(raw.get("owner") or ""),
                blocked_reason=str(raw.get("blocked_reason") or ""),
                delete_reason=str(raw.get("delete_reason") or ""),
                anchors=[int(a) for a in (raw.get("anchors") or ())],
                created_at=float(raw.get("created_at") or 0.0),
                updated_at=float(raw.get("updated_at") or 0.0),
                completed_at=(None if raw.get("completed_at") is None
                              else float(raw["completed_at"])),
                content_version=int(raw.get("content_version") or 0),
                lease_expires_at=(None if raw.get("lease_expires_at") is None
                                  else float(raw["lease_expires_at"])),
                fencing_token=int(raw.get("fencing_token") or 0),
                restore_state=(None if restore in (None, "")
                               else _coerce_state(restore)),
            )
            graph._nodes[node.id] = node
            if node.kind is NodeKind.INTENT:
                graph._intents[node.id] = node
        graph._seq = max(int(payload.get("seq") or 0), max(graph._nodes, default=0))

        for raw in payload.get("edges") or ():
            if not isinstance(raw, Mapping):
                raise ExplorationError("exploration snapshot edge must be a mapping")
            meta_raw = raw.get("meta") or ()
            if isinstance(meta_raw, Mapping):
                meta = tuple(sorted((str(k), str(v)) for k, v in meta_raw.items()))
            else:
                meta = tuple(sorted((str(pair[0]), str(pair[1]))
                                    for pair in meta_raw))
            edge = GraphEdge(
                src=int(raw["src"]), rel=_coerce_edge(raw.get("rel")),
                dst=int(raw["dst"]),
                weight=(1.0 if raw.get("weight") is None else float(raw["weight"])),
                created_at=float(raw.get("created_at") or 0.0),
                meta=meta,
            )
            graph._edges.append(edge)
            graph._out.setdefault(edge.src, []).append(edge)
            graph._in.setdefault(edge.dst, []).append(edge)
            graph._edge_keys.add(edge.key())

        max_activity = 0
        for raw in payload.get("activities") or ():
            if not isinstance(raw, Mapping):
                raise ExplorationError(
                    "exploration snapshot activity must be a mapping")
            record = ActivityRecord(
                id=int(raw["id"]),
                intent_id=(None if raw.get("intent_id") is None
                           else int(raw["intent_id"])),
                worker=str(raw.get("worker") or ""),
                kind=str(raw.get("kind") or ""),
                tool=str(raw.get("tool") or ""),
                tool_use_id=str(raw.get("tool_use_id") or ""),
                is_error=bool(raw.get("is_error", False)),
                summary=str(raw.get("summary") or ""),
                detail=str(raw.get("detail") or ""),
                metadata=dict(raw.get("metadata") or {}),
                created_at=float(raw.get("created_at") or 0.0),
                closed_at=(None if raw.get("closed_at") is None
                           else float(raw["closed_at"])),
                tokens=TokenUsage.coerce(raw.get("tokens")),
                session=str(raw.get("session") or ""),
                segment=int(raw.get("segment") or 0),
                merged_into=(None if raw.get("merged_into") is None
                             else int(raw["merged_into"])),
            )
            graph._activities.append(record)
            graph._activity_index[record.id] = record
            max_activity = max(max_activity, record.id)
        graph._activity_seq = max(int(payload.get("activity_seq") or 0),
                                  max_activity)

        graph._budget = int(payload.get("budget") or 0)
        graph._intent_budget = {
            int(k): int(v) for k, v in (payload.get("intent_budget") or {}).items()
        }
        graph._spent = TokenUsage.coerce(payload.get("spent"))
        graph._spent_by_intent = {
            int(k): TokenUsage.coerce(v)
            for k, v in (payload.get("spent_by_intent") or {}).items()
        }
        graph._spent_by_session = {
            str(k): TokenUsage.coerce(v)
            for k, v in (payload.get("spent_by_session") or {}).items()
        }
        graph._spent_by_worker = {
            str(k): TokenUsage.coerce(v)
            for k, v in (payload.get("spent_by_worker") or {}).items()
        }

        for raw in payload.get("sessions") or ():
            if not isinstance(raw, Mapping):
                raise ExplorationError(
                    "exploration snapshot session must be a mapping")
            record = SessionRecord(
                name=str(raw.get("name") or ""),
                intent_id=(None if raw.get("intent_id") is None
                           else int(raw["intent_id"])),
                worker=str(raw.get("worker") or ""),
                label=str(raw.get("label") or ""),
                opened_at=float(raw.get("opened_at") or 0.0),
                closed_at=(None if raw.get("closed_at") is None
                           else float(raw["closed_at"])),
                outcome=str(raw.get("outcome") or ""),
                activity_ids=[int(i) for i in (raw.get("activity_ids") or ())],
                tokens=TokenUsage.coerce(raw.get("tokens")),
                segment=int(raw.get("segment") or 0),
            )
            graph._sessions[record.name] = record
            if record.name not in graph._session_order:
                graph._session_order.append(record.name)
        graph._current_session = str(payload.get("current_session") or "")

        segments: List[MainSegment] = []
        for raw in payload.get("segments") or ():
            if not isinstance(raw, Mapping):
                raise ExplorationError(
                    "exploration snapshot segment must be a mapping")
            segments.append(MainSegment(
                seq=int(raw.get("seq") or 0),
                opened_at=float(raw.get("opened_at") or 0.0),
                closed_at=(None if raw.get("closed_at") is None
                           else float(raw["closed_at"])),
                label=str(raw.get("label") or ""),
            ))
        graph._segments = segments or [MainSegment(seq=0, opened_at=graph.now())]
        index = int(payload.get("current_segment") or 0)
        graph._current_seg = (index if 0 <= index < len(graph._segments)
                              else len(graph._segments) - 1)

        owners = payload.get("owner_nodes")
        if isinstance(owners, Mapping):
            graph._owner_nodes = {str(k): int(v) for k, v in owners.items()}
        else:
            graph._owner_nodes = {}
            for node in graph._nodes.values():
                if node.kind is NodeKind.OWNER:
                    owner = str(node.payload.get("owner") or "")
                    if owner and owner not in graph._owner_nodes:
                        graph._owner_nodes[owner] = node.id

        graph._events = [
            dict(event) for event in (payload.get("events") or ())
            if isinstance(event, Mapping)
        ]
        return graph

    # -- lineage ----------------------------------------------------------

    def finding_lineage(self, finding_id: Any) -> FindingLineage:
        """Backtrack provenance: finding -> evidence -> attempt -> intent -> asset."""
        node_id = int(finding_id)
        if node_id not in self._nodes:
            return FindingLineage(node_id, (), (), (), None, (), 0, False, "")
        allowed = {EdgeKind.FINDING, EdgeKind.EVIDENCE, EdgeKind.ATTEMPT,
                   EdgeKind.ASSET, EdgeKind.HYPOTHESIS}
        depth: Dict[int, int] = {node_id: 0}
        queue: List[int] = [node_id]
        while queue:
            current = queue.pop(0)
            for edge in self._in.get(current, []):
                if edge.rel not in allowed or edge.src not in self._nodes:
                    continue
                candidate = depth[current] + 1
                if edge.src in depth and depth[edge.src] <= candidate:
                    continue
                depth[edge.src] = candidate
                queue.append(edge.src)
        for edge in self._out.get(node_id, []):
            if edge.rel is EdgeKind.LINEAGE and edge.dst in self._nodes \
                    and edge.dst not in depth:
                depth[edge.dst] = 1
                queue.append(edge.dst)
        for nid in list(depth):
            for edge in self._out.get(nid, []):
                if edge.rel is EdgeKind.ASSET and edge.dst in self._nodes \
                        and edge.dst not in depth:
                    depth[edge.dst] = depth[nid] + 1
        node_ids = tuple(sorted(depth, key=lambda nid: (depth[nid], nid)))
        internal = tuple(sorted((e.src, e.rel.value, e.dst) for e in self._edges
                                if e.src in depth and e.dst in depth))
        chain = tuple(f"{self._nodes[nid].kind.value}:{nid}" for nid in sorted(
            depth, key=lambda nid: (PROVENANCE_KIND_ORDER.get(
                self._nodes[nid].kind.value, 99), -depth[nid], nid)))
        intent_id = next((nid for nid in node_ids
                          if self._nodes[nid].kind is NodeKind.INTENT), None)
        asset_ids = tuple(sorted(nid for nid in depth
                                 if self._nodes[nid].kind is NodeKind.ASSET))
        return FindingLineage(
            node_id, chain, node_ids, internal, intent_id, asset_ids,
            max(depth.values()), intent_id is not None and bool(asset_ids),
            hashlib.sha256("|".join(chain).encode("utf-8")).hexdigest()[:12])

    def intent_lineage(self, intent_id: Any) -> FindingLineage:
        """Lineage rooted at an intent (same backtracking, different seed)."""
        return self.finding_lineage(intent_id)

    def lineage_path(self, node_id: Any) -> List[str]:
        """Just the ``kind:id`` chain of a lineage, root first."""
        return list(self.finding_lineage(node_id).chain)


# end of module
