"""护栏（P1）：无题解、未来的其它合规拦截都放这里。"""
from app.guard.no_solution import (
    GuardDecision,
    check_query,
    check_result,
    guard_stats,
    record_stat,
)

__all__ = ["GuardDecision", "check_query", "check_result", "guard_stats", "record_stat"]
