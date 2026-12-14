"""触发器（S8-06）：cron / interval / finding / goal / tool_call / manual。

对外常用入口：

    from app.triggers import Trigger, TriggerKind, get_service, open_store

    service = get_service()                     # 或 configure(store=..., clock=...)
    service.evaluate_and_fire({"task_id": "t1", "findings": [...]})

语义以 ARTEX 的 ``server/triggers.go`` + ``db/triggers.go`` 为准：条件互斥判定、
工具调用必须给非空工具集、已触发事件持久化（重启不重复触发）。
"""

from app.triggers.trigger_models import (
    CronSpec,
    FINDING_FILTER_FIELDS,
    FilterClause,
    FindingSpec,
    GOAL_STATES,
    GoalSpec,
    IntervalSpec,
    MAX_CRON_SCAN_DAYS,
    MAX_INTERVAL_SECONDS,
    MIN_INTERVAL_SECONDS,
    ManualSpec,
    ParsedSpec,
    SEVERITY_ORDER,
    ToolCallSpec,
    Trigger,
    TriggerError,
    TriggerFiring,
    TriggerKind,
    TriggerNotFound,
    TriggerSpecError,
    cron_weekday_name,
    days_in_month,
    next_month_start,
    parse_spec,
    severity_ordinal,
    spec_to_dict,
)
from app.triggers.trigger_service import (
    Candidate,
    DEFAULT_COOLDOWN_SECONDS,
    DueEntry,
    MAX_CANDIDATES,
    TASK_DIR_ENV,
    TRIGGER_DB_ENV,
    TriggerContext,
    TriggerService,
    configure,
    default_task_factory,
    get_service,
    reset_service,
)
from app.triggers.trigger_store import (
    MAX_MEMORY_FIRINGS,
    MemoryTriggerStore,
    SQLiteTriggerStore,
    TriggerStore,
    open_store,
)

__all__ = [
    "Candidate",
    "CronSpec",
    "DEFAULT_COOLDOWN_SECONDS",
    "DueEntry",
    "FINDING_FILTER_FIELDS",
    "FilterClause",
    "FindingSpec",
    "GOAL_STATES",
    "GoalSpec",
    "IntervalSpec",
    "MAX_CANDIDATES",
    "MAX_CRON_SCAN_DAYS",
    "MAX_INTERVAL_SECONDS",
    "MAX_MEMORY_FIRINGS",
    "MIN_INTERVAL_SECONDS",
    "ManualSpec",
    "MemoryTriggerStore",
    "ParsedSpec",
    "SEVERITY_ORDER",
    "SQLiteTriggerStore",
    "TASK_DIR_ENV",
    "TRIGGER_DB_ENV",
    "ToolCallSpec",
    "Trigger",
    "TriggerContext",
    "TriggerError",
    "TriggerFiring",
    "TriggerKind",
    "TriggerNotFound",
    "TriggerService",
    "TriggerSpecError",
    "TriggerStore",
    "configure",
    "cron_weekday_name",
    "days_in_month",
    "default_task_factory",
    "get_service",
    "next_month_start",
    "open_store",
    "parse_spec",
    "reset_service",
    "severity_ordinal",
    "spec_to_dict",
]
