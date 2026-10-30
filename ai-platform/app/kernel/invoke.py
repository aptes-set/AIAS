"""唯一调用入口：resolve → policy → execute → post-hooks（ADR-004）。

对外行为契约（与重构前的 ``executor.execute_tool`` 逐字一致）：
- 未知工具            -> ``{"error": "unknown tool: <name>"}``
- 已注册但未实现      -> ``{"error": "tool not implemented: <name>"}``
- handler 抛异常      -> ``{"error": "<Type>: <msg>"}`` 且打印栈
- 策略拒绝（新增）    -> ``{"blocked": true, "rule": ..., "reason": ...}``
- 策略挂起（新增）    -> ``{"pending_approval": id, "rule": ..., "reason": ...}``
"""
from __future__ import annotations

import logging
import traceback

from app.agent.tools import TOOL_NAMES
from app.kernel import hooks
from app.kernel.policy import Policy, build_policy_chain
from app.kernel.registry import get_spec
from app.kernel.types import Decision, Invocation, InvocationContext

logger = logging.getLogger(__name__)

# 允许测试替换策略链
_POLICIES: list[Policy] | None = None


def set_policies(policies: list[Policy] | None) -> None:
    """替换全局策略链（测试与灰度用）。传 None 恢复默认。"""
    global _POLICIES
    _POLICIES = policies


def current_policies() -> list[Policy]:
    return _POLICIES if _POLICIES is not None else build_policy_chain()


def _blocked(d: Decision) -> dict:
    if d.deferred:
        return {"pending_approval": d.approval_id, "rule": d.rule, "reason": d.reason}
    return {"blocked": True, "rule": d.rule, "reason": d.reason}


async def invoke_tool(
    name: str,
    args: dict,
    ctx: InvocationContext | None = None,
    *,
    policies: list[Policy] | None = None,
) -> dict:
    """执行一个工具调用。永不抛异常。"""
    ctx = ctx or InvocationContext()
    args = args or {}

    spec = get_spec(name)
    if spec is None:
        # 与旧实现保持相同的两种错误措辞
        if name in TOOL_NAMES:
            return {"error": f"tool not implemented: {name}"}
        return {"error": f"unknown tool: {name}"}

    inv = Invocation(spec=spec, args=args, ctx=ctx)

    for stage in (policies if policies is not None else current_policies()):
        if not stage.enabled:
            continue
        try:
            decision = await stage.check(inv)
        except Exception:  # noqa: BLE001
            # 审计修复：安全类策略（fail_closed=True）出错时必须拒绝，
            # 不能因为策略本身有 bug 就把治理变成"全部放行"。
            logger.exception("policy %s failed", getattr(stage, "name", "?"))
            if getattr(stage, "fail_closed", False):
                decision = Decision.deny(
                    f"policy.{getattr(stage, 'name', 'unknown')}.error",
                    "策略执行异常，按 fail-closed 拒绝（请检查内核日志）",
                )
            else:
                continue
        if decision.denied or decision.deferred:
            hooks.on_blocked(inv, decision)
            return _blocked(decision)

    try:
        result = await spec.call(inv)
    except Exception as exc:  # noqa: BLE001  与旧实现一致：返回错误 dict，不抛
        traceback.print_exc()
        return {"error": f"{type(exc).__name__}: {exc}"}

    return hooks.after(inv, result)


async def invoke(name: str, args: dict, user_id: int = 0, task_id: str = "") -> dict:
    """便捷入口：只需要 user_id/task_id 的调用方用它。"""
    return await invoke_tool(
        name, args, InvocationContext(user_id=user_id, task_id=task_id)
    )
