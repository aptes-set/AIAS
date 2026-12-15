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
EdgeStatus = Literal["candidate", "confirmed", "exhausted"]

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


# --------------------------------------------------------------------------- #
# S2-01 intent 级预算：任务级是**总池**，intent 级是**份额**。
#
# ``TaskContext.budget`` 是任务总池（worker 传 {steps,seconds,tokens,max_steps,
# max_seconds,max_tokens}）；``TaskContext.intent_budget`` 是**本次 intent（plan
# 的一个阶段）的预算切片**。两者不能混用：
#   * 总池回答"这个任务还能烧多少"，由 worker 记账并做续命/收尾；
#   * 切片回答"这个 intent 还能烧多少"，由 app/intent/planner.budget_slice 按
#     playbook 阶段权重切出来，**各切片之和不得超过总池**。
# 写入方只有 planner.budget_slice（生产路径在 runtime/service._build_context），
# 读取方是本文件的校验与 intent_budget_remaining（运行时/报告要知道余量）。
# --------------------------------------------------------------------------- #

# 切片里允许出现、且必须是"非负整数"的键（limit/spent 各两个维度）。
INTENT_BUDGET_INT_KEYS: tuple[str, ...] = (
    "tokens_limit",
    "steps_limit",
    "tokens_spent",
    "steps_spent",
)

# 总池 -> 维度上限的取值键顺序（与 app/runtime/worker.py 的 budgets() 对齐：
# worker 传 max_* 作为本次额度，用户 resume 追加 chunk 时改写成 *_limit）。
_TASK_BUDGET_LIMIT_KEYS: dict[str, tuple[str, ...]] = {
    "tokens": ("tokens_limit", "max_tokens"),
    "steps": ("steps_limit", "max_steps"),
    "seconds": ("seconds_limit", "max_seconds"),
}


def _budget_int(value: Any, where: str) -> int:
    """严格取非负整数：bool / 小数 / 非数字 / 负数一律抛 ValueError。

    这里**故意不**做静默修正（``max(0, ...)`` 之类）：非法预算必须让调用方看见，
    否则一个负数切片会被当成"没有额度"悄悄吃掉一次 intent。
    """
    if isinstance(value, bool):
        raise ValueError(f"{where} must be an integer, got bool")
    if isinstance(value, float) and not value.is_integer():
        raise ValueError(f"{where} must be an integer, got {value!r}")
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{where} must be an integer, got {value!r}") from None
    if number < 0:
        raise ValueError(f"{where} must be >= 0, got {number}")
    return number


def task_budget_limit(budget: dict[str, Any] | None, kind: str) -> int | None:
    """从任务级总池里读某个维度的上限（tokens/steps/seconds）；未给返回 None。

    非法总池值返回 None 而不是抛错：总池的合法性由 worker 契约负责，不能因为
    一次脏的总池把每一步 TaskContext 构造都打挂——切片自己的非法值仍然会抛。
    """
    keys = _TASK_BUDGET_LIMIT_KEYS.get(kind, ())
    data = budget if isinstance(budget, dict) else {}
    for key in keys:
        if key not in data or data[key] is None:
            continue
        try:
            return _budget_int(data[key], f"budget.{key}")
        except ValueError:
            return None
    return None


def intent_budget_remaining(intent_budget: dict[str, Any] | None) -> dict[str, int]:
    """intent 切片的 ``remaining()``：``remaining = max(0, limit - spent)``。

    与任务级 budget 的 remaining 语义一致，作用域只有这一个 intent：
    ``tokens_limit``/``steps_limit`` 是本 intent 的额度，``tokens_spent``/
    ``steps_spent`` 是它已用量（运行时累加），剩余永远不为负。
    """
    data = intent_budget if isinstance(intent_budget, dict) else {}
    out: dict[str, int] = {}
    for name in ("tokens", "steps"):
        limit = data.get(f"{name}_limit")
        spent = data.get(f"{name}_spent")
        limit_n = 0 if limit is None else _budget_int(limit, f"intent_budget.{name}_limit")
        spent_n = 0 if spent is None else _budget_int(spent, f"intent_budget.{name}_spent")
        out[name] = max(0, limit_n - spent_n)
    return out


class TaskContext(BaseModel):
    task_id: str
    target: str
    user_intent: str = ""
    scope: dict[str, Any] = Field(default_factory=dict)
    tree_digest: dict[str, Any] = Field(default_factory=dict)
    target_model: dict[str, Any] = Field(default_factory=dict)
    # 任务资产摘要（共享 runtime AssetGraph 的有界投影；agent/pivot 看到的同一批资产）
    asset_digest: dict[str, Any] = Field(default_factory=dict)
    frontier: list[dict[str, Any]] = Field(default_factory=list)
    exhausted_summary: list[str] = Field(default_factory=list)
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
    # S2-01：本任务 intent profile 的引用。
    # 写：app/intent/planner.analyze_intent 产出，再由 runtime/service._build_context
    #     在唯一的生产构造点填进来（默认空 dict = 老构造点/老任务，不报错）。
    # 读：审计/前端 plan 面板/回归测试（至少含 profile_id / plan_hash / version）。
    profile_ref: dict[str, Any] = Field(default_factory=dict)
    # S2-01：**intent 级预算切片**，不是上面的任务级 budget（总池）。
    # 写：planner.budget_slice 按 playbook 阶段权重从总池切出，service 填首个 intent。
    # 读：运行时判断该 intent 还有多少额度（remaining() 见 intent_budget_remaining）。
    # 契约：limit/spent 必须是非负整数；切片 limit 不得超过任务级 budget 的对应上限。
    intent_budget: dict[str, Any] = Field(default_factory=dict)

    @field_validator("intent_budget")
    @classmethod
    def _intent_budget_numbers(cls, value: dict[str, Any]) -> dict[str, Any]:
        """切片里的 limit/spent 必须是整数且非负；非法输入抛错，而不是静默清零。"""
        for key in INTENT_BUDGET_INT_KEYS:
            if value.get(key) is not None:
                _budget_int(value[key], f"intent_budget.{key}")
        return value

    @model_validator(mode="after")
    def _intent_budget_within_task_pool(self) -> "TaskContext":
        """切片是份额，不能比总池还大：总池给了上限就必须容得下这个 intent。"""
        for name in ("tokens", "steps"):
            limit = self.intent_budget.get(f"{name}_limit")
            if limit is None:
                continue
            pool = task_budget_limit(self.budget, name)
            limit_n = _budget_int(limit, f"intent_budget.{name}_limit")
            if pool is not None and limit_n > pool:
                raise ValueError(
                    f"intent_budget.{name}_limit={limit_n} exceeds "
                    f"task budget {name} pool={pool}"
                )
        return self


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
