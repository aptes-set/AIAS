"""B1 持久层：company / auth_session / 扫描结果九张表的唯一 sqlite 入口。

三个子块的 store 都从 ``app.db`` 拿连接与事务，不各自 ``sqlite3.connect``。
DDL 只有一份：``app/db/schema_b1.sql``。

状态机 CAS 余项（``task_state`` / ``task_transition`` / ``finding_status_history``）
的入口同样收在这里：``cas`` 是原语，``state_machine`` 是判据 + 落库。
"""

from app.db.conn import (  # noqa: F401
    SCHEMA_VERSION,
    connect,
    ensure_schema,
    open_db,
    schema_of,
    schema_path,
    transaction,
)
from app.db.cas import (  # noqa: F401
    CASConflict,
    CASError,
    CASRetryExhausted,
    DEFAULT_BACKOFF,
    DEFAULT_RETRIES,
    bump_version,
    cas_retry,
    cas_update,
)
from app.db.state_machine import (  # noqa: F401
    INITIAL_TASK_STATE,
    TASK_STATES,
    TASK_TRANSITIONS,
    TERMINAL_TASK_STATES,
    IllegalFindingStatus,
    IllegalTaskTransition,
    StaleFindingStatus,
    StaleTaskVersion,
    TaskNotFound,
    TaskStateError,
    TransitionReplayMismatch,
    UnknownTaskState,
    assert_task_transition,
    current_state,
    ensure_task_state,
    normalize_task_state,
    replay,
    set_clock,
    transition_finding,
    transition_task,
)

__all__ = [
    "SCHEMA_VERSION",
    "connect",
    "ensure_schema",
    "open_db",
    "schema_of",
    "schema_path",
    "transaction",
    # --- 状态机 CAS（B1 余项）
    "CASConflict",
    "CASError",
    "CASRetryExhausted",
    "DEFAULT_BACKOFF",
    "DEFAULT_RETRIES",
    "INITIAL_TASK_STATE",
    "TASK_STATES",
    "TASK_TRANSITIONS",
    "TERMINAL_TASK_STATES",
    "IllegalFindingStatus",
    "IllegalTaskTransition",
    "StaleFindingStatus",
    "StaleTaskVersion",
    "TaskNotFound",
    "TaskStateError",
    "TransitionReplayMismatch",
    "UnknownTaskState",
    "assert_task_transition",
    "bump_version",
    "cas_retry",
    "cas_update",
    "current_state",
    "ensure_task_state",
    "normalize_task_state",
    "replay",
    "set_clock",
    "transition_finding",
    "transition_task",
]
