"""内核数据类型：Invocation / Decision / ToolSpec（ADR-004）。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

# 工具风险级别（与 ADR-003 的原语 risk 对齐）
RISK_LEVELS = ("low", "medium", "high", "critical")

# 副作用类别：读 / 写 / 执行。ROE 的 read_only 按此禁止。
SIDE_EFFECTS = ("read", "write", "exec")


@dataclass
class InvocationContext:
    """一次调用的上下文（谁、哪个任务、什么约束）。"""

    user_id: int = 0
    task_id: str = ""
    # 已批准的审批 id 集合；ApprovalPolicy 打开后据此放行
    approved: set[str] = field(default_factory=set)
    # 会话内计数（BudgetPolicy 用）
    counters: dict[str, int] = field(default_factory=dict)
    # 审计/观测：本次调用落在哪个阶段（P1 由编排器传入）
    phase: str = ""
    # 额外上下文（engagement_id 等）
    extra: dict[str, Any] = field(default_factory=dict)

    def bump(self, key: str, step: int = 1) -> int:
        self.counters[key] = int(self.counters.get(key, 0)) + step
        return self.counters[key]


@dataclass(frozen=True)
class Decision:
    """策略判定结果。"""

    allowed: bool
    rule: str = ""
    reason: str = ""
    deferred: bool = False
    approval_id: str = ""

    @classmethod
    def allow(cls) -> "Decision":
        return cls(allowed=True)

    @classmethod
    def deny(cls, rule: str, reason: str = "") -> "Decision":
        return cls(allowed=False, rule=rule, reason=reason or rule)

    @classmethod
    def defer(cls, rule: str, approval_id: str, reason: str = "") -> "Decision":
        return cls(allowed=False, rule=rule, reason=reason or rule,
                   deferred=True, approval_id=approval_id)

    @property
    def denied(self) -> bool:
        return not self.allowed and not self.deferred


@dataclass(frozen=True)
class ToolSpec:
    """工具规格：handler + 元数据（原语、风险、副作用、是否需要审批）。

    ``extra`` 决定调用 handler 时追加哪些参数，顺序固定为 (user_id, task_id)，
    与重构前的 dispatcher 签名保持一致。
    """

    name: str
    handler: Callable[..., Awaitable[dict]]
    extra: tuple[str, ...] = ()
    primitives: tuple[str, ...] = ()
    risk: str = "low"
    side_effects: str = "read"
    requires_approval: bool = False
    domains: tuple[str, ...] = ("web",)
    description: str = ""
    source: str = "builtin"

    def __post_init__(self) -> None:
        if self.risk not in RISK_LEVELS:
            raise ValueError(f"{self.name}: bad risk {self.risk!r}")
        if self.side_effects not in SIDE_EFFECTS:
            raise ValueError(f"{self.name}: bad side_effects {self.side_effects!r}")
        for item in self.extra:
            if item not in ("user_id", "task_id"):
                raise ValueError(f"{self.name}: bad extra {item!r}")

    async def call(self, inv: "Invocation") -> dict:
        """按声明的签名调用 handler，不做任何其他事情。"""
        args: list[Any] = [inv.args]
        if "user_id" in self.extra:
            args.append(inv.ctx.user_id)
        if "task_id" in self.extra:
            args.append(inv.ctx.task_id)
        return await self.handler(*args)


@dataclass
class Invocation:
    """一次待执行的调用。"""

    spec: ToolSpec
    args: dict
    ctx: InvocationContext
    # 被策略改写过的参数（P4 的 egress 重写会用到）
    rewritten_args: dict | None = None

    @property
    def name(self) -> str:
        return self.spec.name

    @property
    def effective_args(self) -> dict:
        return self.rewritten_args if self.rewritten_args is not None else self.args
