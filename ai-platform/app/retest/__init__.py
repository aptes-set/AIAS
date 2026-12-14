"""S8-05 finding 复测包。

包本体不放逻辑，只做两件事的**门牌**：``retest_service``（状态机 + 执行器 + 写回）
与 ``routers.retest_api``（HTTP 入口）。这里显式 re-export 关键符号，是为了让调用方
写 ``from app.retest import retest_finding`` 时不必知道内部文件布局；一旦有人把
service 拆成多文件，这个门牌是唯一的改名点。
"""

from app.retest.retest_service import (
    ACTIVE_STATES,
    TERMINAL_STATES,
    TRANSITIONS,
    MemoryFindingStore,
    Retest,
    RetestError,
    RetestErrorCode,
    RetestService,
    RetestState,
    RetestVerdict,
    active_retests,
    assert_transition,
    coerce_verdict,
    default_service,
    finish_retest,
    fingerprint_of,
    register_retest_candidate,
    reset_service,
    retest_finding,
    retests_for_finding,
    start_retest,
    verdict_from_result,
)

__all__ = [
    "ACTIVE_STATES",
    "TERMINAL_STATES",
    "TRANSITIONS",
    "MemoryFindingStore",
    "Retest",
    "RetestError",
    "RetestErrorCode",
    "RetestService",
    "RetestState",
    "RetestVerdict",
    "active_retests",
    "assert_transition",
    "coerce_verdict",
    "default_service",
    "finish_retest",
    "fingerprint_of",
    "register_retest_candidate",
    "reset_service",
    "retest_finding",
    "retests_for_finding",
    "start_retest",
    "verdict_from_result",
]
