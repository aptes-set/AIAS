"""Typed contracts shared by Reasoner, ToolRouter and Executor.

Only auditable structured reasoning is stored here. The model is never asked
to emit an unstructured chain of thought; provider payloads that carry one are
stripped before a DecisionFrame exists (see ``Reasoner``).
"""
from __future__ import annotations

from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

DecisionKind = Literal[
    "continue",
    "need_more_evidence",
    "need_new_hypothesis",
    "ready_to_report",
    "blocked",
]
Risk = Literal["low", "medium", "high", "critical"]
AttemptStatus = Literal["success", "failed", "unknown", "duplicate"]
EdgeType = Literal["hypothesis", "pivot", "escalation", "evidence"]
EdgeStatus = Literal["candidate", "confirmed", "dead"]

# Strictness ordering; a higher rank is more dangerous.
RISK_ORDER: dict[str, int] = {"low": 1, "medium": 2, "high": 3, "critical": 4}

# Fields a provider may emit that are intentionally NOT part of the contract.
# They are stripped before validation and never reach an event payload.
REASONING_FIELDS: tuple[str, ...] = (
    "chain_of_thought",
    "chain-of-thought",
    "chainofthought",
    "reasoning",
    "reasoning_content",
    "thinking",
    "thought",
    "thoughts",
    "scratchpad",
    "internal_reasoning",
    "hidden_reasoning",
    "analysis",
)


class DecisionOption(BaseModel):
    action: str
    expected: str = ""


class DecisionFrame(BaseModel):
    """One hypothesis, one next action, one stop condition.

    ``extra="forbid"`` is deliberately NOT used: providers add chatty keys and a
    whole frame must not be lost because of one of them. The runtime strips the
    known reasoning keys explicitly (``Reasoner.strip_reasoning_fields``) and
    Pydantic drops the rest, so nothing outside this contract is persisted.
    """

    model_config = ConfigDict(extra="ignore")

    frame_id: str = Field(default_factory=lambda: f"df_{uuid4().hex}")
    task_id: str
    current_hypothesis: str
    claim: str
    evidence: list[str] = Field(default_factory=list)
    gap: str = ""
    required_capability: str
    options: list[DecisionOption] = Field(default_factory=list)
    next_action: str
    expected_result: str = ""
    # 1B（2026-12-10）：模型可以顺手把"这一步要用的工具参数"结构化交出来。
    # 可选字段 —— 没有它时行为完全不变（service 会从 next_action / 上一步 observation /
    # task.target 里编译，见 runtime/compile_args.py）。
    args_hint: dict[str, Any] = Field(default_factory=dict)
    risk: Risk = "low"
    stop_condition: str = ""
    decision: DecisionKind = "continue"

    @field_validator("current_hypothesis", "claim", "required_capability", "next_action")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value or not value.strip():
            raise ValueError("decision frame fields must not be blank")
        return value.strip()

    @field_validator("args_hint")
    @classmethod
    def _bounded_args_hint(cls, value: dict[str, Any]) -> dict[str, Any]:
        """只留可序列化的标量/数组/对象，且每个值有界（防止模型贴整页 HTML）。"""
        def _clip(item: Any, depth: int = 0) -> Any:
            if depth > 2:
                return None
            if isinstance(item, str):
                return item[:2000]
            if isinstance(item, (int, float, bool)) or item is None:
                return item
            if isinstance(item, list):
                return [_clip(x, depth + 1) for x in item[:20]]
            if isinstance(item, dict):
                return {str(k)[:64]: _clip(v, depth + 1) for k, v in list(item.items())[:20]}
            return None

        clean: dict[str, Any] = {}
        for key, val in list((value or {}).items())[:20]:
            clipped = _clip(val)
            if clipped not in (None, "", [], {}):
                clean[str(key)[:64]] = clipped
        return clean

    @field_validator("options")
    @classmethod
    def _bounded_options(cls, value: list[DecisionOption]) -> list[DecisionOption]:
        return value[:4]

    @model_validator(mode="after")
    def _single_hypothesis(self) -> "DecisionFrame":
        # ``current_hypothesis`` is a scalar on purpose: one frame reasons about
        # exactly one branch. A provider that tries to return a list is rejected
        # by the type system before it can reach the tree.
        if not isinstance(self.current_hypothesis, str):
            raise ValueError("current_hypothesis must be exactly one hypothesis id")
        return self


class TaskContext(BaseModel):
    task_id: str
    target: str
    user_intent: str = ""
    scope: dict[str, Any] = Field(default_factory=dict)
    tree_digest: dict[str, Any] = Field(default_factory=dict)
    target_model: dict[str, Any] = Field(default_factory=dict)
    frontier: list[dict[str, Any]] = Field(default_factory=list)
    dead_summary: list[str] = Field(default_factory=list)
    evidence_digest: list[dict[str, Any]] = Field(default_factory=list)
    recent_decisions: list[dict[str, Any]] = Field(default_factory=list)
    budget: dict[str, Any] = Field(default_factory=dict)
    session: dict[str, Any] = Field(default_factory=dict)
    previous_next_action: str = ""
    read_only: bool = False
    max_risk: Risk = "high"
    allowed_capabilities: list[str] = Field(default_factory=list)
    denied_domains: list[str] = Field(default_factory=list)
    approved: list[str] = Field(default_factory=list)
    # P4.5 stagnation：连续无新证据的计数与提示（只提示，不终止任务）
    stagnation: dict[str, Any] = Field(default_factory=dict)
    # P4.5 projection：有界上下文投影（target/tree/mechanism/experiments/evidence/budget）
    projection: dict[str, Any] = Field(default_factory=dict)
    # P4.5 critic：上一次被拒的确认态调用理由（让模型看到为什么被降级）
    critic_note: dict[str, Any] = Field(default_factory=dict)
    # 2A/T1：本任务内被熔断的工具（tool/reason/streak_at_disable/rearm_hint）。
    # 之前模型只感知到"工具不见了"，看不到原因，会把熔断误判成"没有这个工具"。
    disabled_tools: list[dict[str, Any]] = Field(default_factory=list)


class RoutedTool(BaseModel):
    name: str
    score: float
    capability: str = ""
    risk: str = "low"
    side_effects: str = "read"
    requires_approval: bool = False
    evidence_types: list[str] = Field(default_factory=list)
    reasons: dict[str, float] = Field(default_factory=dict)


class AttemptRecord(BaseModel):
    """P4-03 attempt contract (AI side).

    The backend is the system of record, but the runtime must be able to prove
    that every executed action carries stable hashes and provenance before the
    attempt row is written.
    """

    model_config = ConfigDict(extra="ignore")

    task_id: str
    hypothesis_id: str
    tool: str
    fingerprint: str = ""
    status: AttemptStatus = "unknown"
    args_hash: str = ""
    result_hash: str | None = None
    duplicate_of: str | None = None
    evidence_ids: list[str] = Field(default_factory=list)

    @field_validator("tool", "fingerprint", "args_hash")
    @classmethod
    def _attempt_not_blank(cls, value: str) -> str:
        if not value or not value.strip():
            raise ValueError("attempt tool/fingerprint/args_hash must not be blank")
        return value.strip()

    @model_validator(mode="after")
    def _duplicate_needs_origin(self) -> "AttemptRecord":
        if self.status == "duplicate" and not (self.duplicate_of or "").strip():
            raise ValueError("duplicate attempt must reference duplicate_of")
        if self.status in ("success", "failed") and not (self.result_hash or "").strip():
            raise ValueError("executed attempt must carry result_hash")
        return self


class EdgeRecord(BaseModel):
    """P4-11 edge contract (AI side).

    ``from`` is a Python keyword, so the wire name is kept through an alias.
    An edge can never be ``confirmed`` without evidence ids: promotion is a
    backend evidence-gated operation, not a reasoning shortcut.
    """

    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    from_node: str = Field(alias="from")
    to: str
    type: EdgeType = "hypothesis"
    precondition: str = ""
    effect: str = ""
    evidence_ids: list[str] = Field(default_factory=list)
    confidence: float = 0.5
    status: EdgeStatus = "candidate"

    @field_validator("from_node", "to")
    @classmethod
    def _edge_endpoints(cls, value: str) -> str:
        if not value or not value.strip():
            raise ValueError("edge from/to must not be blank")
        return value.strip()

    @model_validator(mode="after")
    def _unverified_edge_is_candidate(self) -> "EdgeRecord":
        if self.status == "confirmed" and not self.evidence_ids:
            raise ValueError("edge cannot be confirmed without evidence_ids")
        return self
