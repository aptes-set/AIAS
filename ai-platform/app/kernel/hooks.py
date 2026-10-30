"""调用后置钩子：证据留档 / 审计 / 事实落地（ADR-004 第 7 步）。

P1-Step0 只做"占位 + 计数"，不改变返回值。
后续阶段在这里接：
- 证据留档：把 request/response 写 http_exchange（P1）
- 审计：写 operation_log（P1，带 task_id）
- 事实落地：grounding → 谓词写 attack_state（P3）
"""
from __future__ import annotations

import logging

from app.kernel.types import Decision, Invocation

logger = logging.getLogger(__name__)

# 调用统计（进程内），供诊断与预算策略参考
STATS: dict[str, int] = {}


def _bump(key: str) -> None:
    STATS[key] = STATS.get(key, 0) + 1


def after(inv: Invocation, result: dict) -> dict:
    """执行成功后的统一后处理。**必须原样返回 result**。"""
    try:
        _bump(f"tool.{inv.name}")
        _bump("tool.total")
        if isinstance(result, dict) and result.get("error"):
            _bump("tool.error")
        # P1: evidence/audit 钩子挂在这里
    except Exception:  # 后置钩子绝不能影响主流程
        logger.exception("kernel hook failed: %s", inv.name)
    return result


def on_blocked(inv: Invocation, decision: Decision) -> None:
    """被策略拦下时的观测点（P1 写审计 + emit 事件）。"""
    try:
        _bump("tool.blocked")
        logger.info(
            "kernel blocked tool=%s rule=%s task=%s user=%s",
            inv.name, decision.rule, inv.ctx.task_id, inv.ctx.user_id,
        )
    except Exception:
        logger.exception("kernel on_blocked hook failed")


def stats() -> dict[str, int]:
    return dict(STATS)


def reset_stats() -> None:
    STATS.clear()
