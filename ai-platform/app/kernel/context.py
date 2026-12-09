"""内核上下文（P1）：把"本次任务属于哪个交战 / 哪些动作已批准"传给策略层。

为什么不走函数参数：``execute_tool(name, args, user_id, task_id)`` 的签名被 22 个工具、
几十处调用依赖，为了加两个字段去改所有调用方不值得。用 ``contextvars``：

- 编排器在任务开始时 ``set_engagement(eid)``；
- :func:`app.agent.executor.execute_tool` 组装 ``InvocationContext`` 时读一次；
- 任务结束 ``reset``，不会串到下一个任务（含并发任务，因为 contextvar 是协程隔离的）。

这是"最小侵入 + 并发安全"的折中；将来若重构成显式传参，只需要改 executor 一处。
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar, Token

_engagement_id: ContextVar[int | None] = ContextVar("sx_engagement_id", default=None)
_task_id: ContextVar[str] = ContextVar("sx_task_id", default="")
_approved_actions: ContextVar[tuple[str, ...]] = ContextVar("sx_approved_actions", default=())
_approval_id: ContextVar[str] = ContextVar("sx_approval_id", default="")
_phase: ContextVar[str] = ContextVar("sx_phase", default="")
_ctf: ContextVar[bool] = ContextVar("sx_ctf", default=False)
_read_only: ContextVar[bool] = ContextVar("sx_read_only", default=False)
_plan_hash: ContextVar[str] = ContextVar("sx_plan_hash", default="")
_once_approvals: ContextVar[dict[str, str]] = ContextVar("sx_once_approvals", default={})
_budget_used: ContextVar[dict[str, int]] = ContextVar("sx_budget_used", default={})

__all__ = [
    "set_engagement",
    "get_engagement",
    "reset_engagement",
    "set_task_context",
    "reset_task_context",
    "get_task_context",
    "task_context",
    "set_approved_actions",
    "get_approved_actions",
    "set_phase",
    "set_ctf",
    "get_ctf",
    "set_read_only",
    "reset_read_only",
    "is_read_only",
    "set_plan_hash",
    "reset_plan_hash",
    "current_plan_hash",
    "set_once_approvals",
    "reset_once_approvals",
    "take_once_approval",
    "current_extra",
    "bump_budget",
    "reset_budget",
]


def set_engagement(engagement_id: int | None) -> Token:
    return _engagement_id.set(engagement_id)


def get_engagement() -> int | None:
    return _engagement_id.get()


def set_task_context(task_id: str, engagement_id: int | None = None):
    """标记"当前正在跑哪个任务"，同时带上它的交战 id（多租户来源）。

    P14：检索侧的租户 = ``engagement:<id>``；无交战的任务 = ``public``。
    worker 每处理一个任务包一层，退出即还原，不会串到下一个任务。
    返回 (task_token, engagement_token)，成对交给 :func:`reset_task_context`。
    """
    return (_task_id.set(str(task_id or "")), _engagement_id.set(engagement_id))


def reset_task_context(tokens) -> None:
    task_token, engagement_token = tokens
    _engagement_id.reset(engagement_token)
    _task_id.reset(task_token)


def get_task_context() -> tuple[str, int | None]:
    """返回 (task_id, engagement_id)；空 task_id 表示"当前不在任务上下文里"。"""
    return _task_id.get(), _engagement_id.get()


@contextmanager
def task_context(task_id: str, engagement_id: int | None = None):
    tokens = set_task_context(task_id, engagement_id)
    try:
        yield get_task_context()
    finally:
        reset_task_context(tokens)


def reset_engagement(token: Token) -> None:
    _engagement_id.reset(token)


def set_approved_actions(actions) -> Token:
    return _approved_actions.set(tuple(actions or ()))


def get_approved_actions() -> tuple[str, ...]:
    return _approved_actions.get()


def reset_approved_actions(token: Token) -> None:
    _approved_actions.reset(token)


def set_phase(phase: str) -> Token:
    return _phase.set(phase or "")


def set_ctf(ctf: bool) -> Token:
    """标记当前任务是否 CTF：无题解护栏据此启用解法词拦截。"""
    return _ctf.set(bool(ctf))


def get_ctf() -> bool:
    return _ctf.get()


def reset_ctf(token: Token) -> None:
    _ctf.reset(token)


def set_read_only(value: bool) -> Token:
    """ROE 的 read_only：内核据此禁止 write/exec 类工具。"""
    return _read_only.set(bool(value))


def reset_read_only(token: Token) -> None:
    _read_only.reset(token)


def is_read_only() -> bool:
    return _read_only.get()


def set_plan_hash(value: str) -> Token:
    return _plan_hash.set(str(value or ""))


def reset_plan_hash(token: Token) -> None:
    _plan_hash.reset(token)


def current_plan_hash() -> str:
    return _plan_hash.get()


def set_once_approvals(mapping: dict[str, str] | None) -> Token:
    return _once_approvals.set(dict(mapping or {}))


def reset_once_approvals(token: Token) -> None:
    _once_approvals.reset(token)


def take_once_approval(action: str) -> str:
    """取走某动作的一次性审批 id，并从 approved 集合里移除（执行成功后调用）。"""
    mapping = dict(_once_approvals.get())
    approval_id = mapping.pop(action, "")
    _once_approvals.set(mapping)
    if approval_id:
        _approved_actions.set(tuple(a for a in _approved_actions.get() if a != action))
    return approval_id


def bump_budget(task_id: str) -> int:
    """按 task 累计工具调用次数；ContextVar 保证并发任务隔离。"""
    key = str(task_id or "default")
    used = dict(_budget_used.get())
    used[key] = used.get(key, 0) + 1
    _budget_used.set(used)
    return used[key]


def reset_budget(task_id: str | None = None) -> None:
    used = dict(_budget_used.get())
    if task_id is None:
        used.clear()
    else:
        used.pop(str(task_id or "default"), None)
    _budget_used.set(used)


def current_extra() -> dict:
    """组装 ``InvocationContext.extra``：策略层只认这个字典。"""
    extra: dict = {}
    eid = _engagement_id.get()
    if eid:
        extra["engagement_id"] = eid
    approved = _approved_actions.get()
    if approved:
        extra["approved_actions"] = approved
    approval_id = _approval_id.get()
    if approval_id:
        extra["approval_id"] = approval_id
    phase = _phase.get()
    if phase:
        extra["phase"] = phase
    if _ctf.get():
        extra["ctf"] = True
    if _read_only.get():
        extra["read_only"] = True
    plan_hash = _plan_hash.get()
    if plan_hash:
        extra["plan_hash"] = plan_hash
    return extra
