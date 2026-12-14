"""投递优先级与公平调度（A6「通知补齐」第二缺口）。

## 为什么需要这一层

A6 台账原状态是「五渠道 + 模板 + 投递租约 + 退避 + 死信 + 静默 + 审计」，缺的两块
之一就是**投递优先级**：出队严格按 ``next_attempt_at, created_at, delivery_id`` 的
FIFO 走，于是一条 ``skill_installed`` 的「知会即可」会排在一堆 ``task_failed`` 的
「马上要人动手」前面——队列一堵，最该先到的那条最后到。

所以这里只做三件事，且**不改状态机**：

    NotifyPriority        critical=0 / high=1 / normal=2 / low=3（数字小 = 先出队）
    priority_of(obj)      事件 → 优先级：显式字段 > 渠道声明 > 事件类型映射表 > normal
    PriorityScheduler     按 (优先级, available_at, 入队序号) 选人，并带防饿死配额

优先级**只决定「先拿谁」**。重试退避、租约、死信仍完全由 ``notify_store`` 决定：
一条 failed 的投递在 ``next_attempt_at`` 之前根本不在候选集里，优先级不会把它提前，
也不会把一条 high 的退了 3 次的消息从死信里捞回来。

## 防饿死

纯优先级调度有个众所周知的坏结果：只要 high 源源不断，low 永远出不去（饿死）。
标准解法是「配额/老化」，这里用 ARTEX 同类系统的口径——**连续跳过 N 次后强制喂一条**：
``AIAS_NOTIFY_STARVE_WINDOW``（默认 50）次出队里 low 一次都没被选中，下一次出队就
先取一条 low，再按优先级填满剩余位置。计数器可 ``reset()``，窗口可注入（测试用）。

## 降级口径（写死在这里，免得各处各说一套）

* 优先级映射缺失（事件类型不在表里） → ``normal``，不报错、不抛。
* ``AIAS_NOTIFY_PRIORITY=0`` → 全部 ``normal`` 且出队顺序退化为纯 FIFO，
  与加这一层之前**完全一致**（notifier 那边连调度器都不建，走原始 claim 路径）。
* 事件没有优先级字段（``notify_models.NotifyEvent`` 没有 priority 字段，也不改它）
  → 显式优先级走 ``payload["priority"]``，或渠道 ``ChannelConfig.extra["priority"]``。
"""

from __future__ import annotations

import logging
import os
import time
from enum import IntEnum
from typing import Any, Callable, Iterable, Mapping

from app.notify.notify_models import NotifyEvent

logger = logging.getLogger(__name__)

#: 优先级总开关。``0/false/off/no`` 关闭（等价改动前行为），未设=开启。
PRIORITY_ENV = "AIAS_NOTIFY_PRIORITY"
#: 防饿死窗口（连续多少次出队跳过 low 后强制喂一条 low）。
STARVE_ENV = "AIAS_NOTIFY_STARVE_WINDOW"
DEFAULT_STARVE_WINDOW = 50

#: 优先级落盘键。事件对象没有 priority 字段（不动 ``notify_models``），
#: 所以显式优先级走 payload；队列后端把最终优先级写进 ``Delivery.context`` 的
#: 这个保留键（context 是唯一可自由扩展的列，不用改表结构）。
PRIORITY_KEY = "__priority__"

_FALSEY = {"0", "false", "off", "no", "n", "disable", "disabled", ""}


class NotifyPriority(IntEnum):
    """投递优先级。数值即出队排名：**越小越先出队**。

    用 IntEnum 而不是字符串，是因为排序键要参与元组比较；
    字符串需要额外映射表，而映射表一旦漏项就会静默排到中间。
    """

    CRITICAL = 0
    HIGH = 1
    NORMAL = 2
    LOW = 3

    @classmethod
    def coerce(cls, value: Any, default: "NotifyPriority" = None) -> "NotifyPriority":  # type: ignore[assignment]
        """宽松解析：int / 枚举 / ``"high"`` / ``"1"`` 都能吃；解析不了就退 default。

        与 ``NotifyKind.coerce`` 不同，这里**不抛**：优先级是调度提示，
        写错一个值不应该让一条本来能发出的通知入队失败。
        """
        fallback = default or cls.NORMAL
        if isinstance(value, cls):
            return value
        if isinstance(value, NotifyPriority):
            return cls(int(value))
        if isinstance(value, bool):
            return fallback
        if isinstance(value, int):
            return cls(value) if int(value) in _PRIORITY_VALUES else fallback
        text = str(value or "").strip().lower()
        if not text:
            return fallback
        if text.isdigit():
            number = int(text)
            return cls(number) if number in _PRIORITY_VALUES else fallback
        for member in cls:
            if member.name.lower() == text:
                return member
        return fallback

    @property
    def label(self) -> str:
        return _PRIORITY_LABEL[self]


_PRIORITY_VALUES = {int(member) for member in NotifyPriority}
_PRIORITY_LABEL = {
    NotifyPriority.CRITICAL: "紧急",
    NotifyPriority.HIGH: "高",
    NotifyPriority.NORMAL: "普通",
    NotifyPriority.LOW: "低",
}

#: 事件类型 → 优先级。来源：
#: * ``docs/ARTEX-COVERAGE-CHECKLIST.md`` A6 行（通知组：task/finding/approval/budget 事件）
#: * ``docs/ARTEX-SERVER-PARITY.md`` ``notify / notify_api / notifier`` 三段：
#:   ``Notify``/``NotifyDone``/``NotifyFinding``/``NotifyGoal``/``NotifyHint`` 这些
#:   task 级入口共用一条通道，因此**事件类型本身**必须携带「要不要现在叫醒人」的信息。
#: * 口径：需要人**立刻动手**的排 high/critical；只是记录/知会的排 low；
#:   其余保持 normal（缺省值），避免"看起来很重要"的错觉。
#: 表里出现的 runtime_stalled / skill_installed 目前不在 ``NotifyKind`` 枚举内
#: （运行期/技能域后续会接入），先按字符串登记，将来枚举加值即可直接命中。
PRIORITY_BY_KIND: dict[str, int] = {
    # —— 事故/失败：人要马上动手
    "task_failed": int(NotifyPriority.HIGH),
    "runtime_stalled": int(NotifyPriority.HIGH),
    # —— 卡在等人：不处理就一直堵着
    "approval_requested": int(NotifyPriority.HIGH),
    # —— 花钱超支：可恢复但立即影响预算
    "budget_alert": int(NotifyPriority.CRITICAL),
    # —— 结果/发现：默认节奏
    "finding_created": int(NotifyPriority.NORMAL),
    "task_finished": int(NotifyPriority.NORMAL),
    "task_started": int(NotifyPriority.NORMAL),
    # —— 纯知会：排队靠后，靠防饿死保底
    "skill_installed": int(NotifyPriority.LOW),
    "digest": int(NotifyPriority.LOW),
    "heartbeat": int(NotifyPriority.LOW),
    "task_archived": int(NotifyPriority.LOW),
}


# --------------------------------------------------------------------- 环境开关


def priority_enabled(environ: Mapping[str, str] | None = None) -> bool:
    """优先级总开关。未设 → **开启**（映射表生效）；``0/false/off/no`` → 关闭。"""
    env = os.environ if environ is None else environ
    raw = env.get(PRIORITY_ENV)
    if raw is None:
        return True
    return str(raw).strip().lower() not in _FALSEY


def starve_window(environ: Mapping[str, str] | None = None) -> int:
    """防饿死窗口。非法值（负数/非整数）退默认 50，不让环境变量决定语义。"""
    env = os.environ if environ is None else environ
    raw = env.get(STARVE_ENV)
    if raw is None or str(raw).strip() == "":
        return DEFAULT_STARVE_WINDOW
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        logger.warning("%s=%r 不是整数，回落到默认 %d", STARVE_ENV, raw,
                       DEFAULT_STARVE_WINDOW)
        return DEFAULT_STARVE_WINDOW
    if value < 0:
        logger.warning("%s=%r 为负，回落到默认 %d", STARVE_ENV, raw,
                       DEFAULT_STARVE_WINDOW)
        return DEFAULT_STARVE_WINDOW
    return value


#: 模块级别名：类里有个同名参数 ``starve_window``（注入窗口）会遮蔽同名函数，
#: 这里先存一份引用，避免在 ``__init__`` 里玩 ``globals()``。
_starve_window_from_env = starve_window


# ------------------------------------------------------------------ 优先级解析


def _explicit_priority(target: Any) -> Any:
    """取「显式声明」的优先级：事件 payload / 投递 context / 对象上的 priority。"""
    payload: Mapping[str, Any] = {}
    context: Mapping[str, Any] = {}
    if isinstance(target, NotifyEvent):
        payload = target.payload or {}
    elif isinstance(target, str):
        return None
    else:
        payload = getattr(target, "payload", None) or {}
        context = getattr(target, "context", None) or {}
    for source in (payload, context):
        if not isinstance(source, Mapping):
            continue
        for key in ("priority", PRIORITY_KEY, "notify_priority"):
            if key in source and source[key] not in (None, ""):
                return source[key]
    direct = getattr(target, "priority", None)
    return None if direct in (None, "") else direct


def kind_of(target: Any) -> str:
    """取事件类型字符串（事件/投递/裸字符串都认）；取不到返回空串。"""
    if isinstance(target, str):
        return target.strip().lower()
    if isinstance(target, NotifyEvent):
        return target.kind.value
    kind = getattr(target, "event_kind", None)
    if kind is None:
        kind = getattr(target, "kind", None)
    if kind is None:
        return ""
    return str(getattr(kind, "value", kind)).strip().lower()


def priority_of(
    target: Any,
    *,
    channel: Any = None,
    default: int | NotifyPriority = NotifyPriority.NORMAL,
    mapping: Mapping[str, int] | None = None,
) -> int:
    """事件/投递 → 优先级数值。四级来源，先命中先返回：

    1. 显式字段：``event.payload["priority"]`` / ``delivery.context[PRIORITY_KEY]`` /
       对象自身的 ``priority`` 属性（事件没有这个字段，投递也没有，故实际是前两者）；
    2. 渠道声明：``ChannelConfig.extra["priority"]``（"由渠道声明"的落点）；
    3. 事件类型映射表 ``PRIORITY_BY_KIND``（"由模板/事件类型声明"的落点）；
    4. ``default``（缺省 ``normal``）。映射缺失**不抛**，就是 normal。

    返回 int 而不是枚举：调用方要拿它做排序键和 JSON 键，int 最省事。
    """
    explicit = _explicit_priority(target)
    if explicit is not None:
        return int(NotifyPriority.coerce(explicit, NotifyPriority(default)))

    if channel is not None:
        extra = getattr(channel, "extra", None)
        if isinstance(extra, Mapping) and extra.get("priority") not in (None, ""):
            return int(NotifyPriority.coerce(extra["priority"], NotifyPriority(default)))

    table = PRIORITY_BY_KIND if mapping is None else mapping
    name = kind_of(target)
    if name and name in table:
        return int(NotifyPriority.coerce(table[name], NotifyPriority(default)))
    return int(default)


def priority_label(value: Any) -> str:
    return NotifyPriority.coerce(value).label


def sort_key(priority: int, available_at: float, seq: int) -> tuple[int, float, int]:
    """出队排序键：**先优先级，再到点时间，最后入队序号**（三元组即契约）。"""
    return (int(priority), float(available_at), int(seq))


def _default_entry_key(entry: Any) -> tuple[int, float, int]:
    """队列条目的默认排序键（队列条目都带 priority/available_at/seq）。"""
    return sort_key(entry.priority, entry.available_at, entry.seq)


def _delivery_key_from(delivery: Any) -> tuple[int, float, int]:
    """投递对象的排序键：优先级现算，到点时间取 ``next_attempt_at``，序号取 ``created_at``。"""
    return sort_key(
        priority_of(delivery),
        float(getattr(delivery, "next_attempt_at", 0.0) or 0.0),
        int(float(getattr(delivery, "created_at", 0.0) or 0.0) * 1_000_000),
    )


#: 公开别名：``select(..., key=delivery_key)`` 就能把 ``Delivery`` 当条目排序。
delivery_key = _delivery_key_from


def count_by_priority(
    rows: Iterable[Any],
    *,
    key: Callable[[Any], tuple[int, float, int]] | None = None,
) -> dict[int, int]:
    """按优先级计数，**四个桶都出现**（0 也写），这样日志/JSON 形状稳定。"""
    keyfn = key or _default_entry_key
    out: dict[int, int] = {int(member): 0 for member in NotifyPriority}
    for row in rows:
        priority = int(keyfn(row)[0])
        out[priority] = out.get(priority, 0) + 1
    return out


# ------------------------------------------------------------------- 公平调度器


class PriorityScheduler:
    """按优先级选人 + 防饿死。**不持有队列**，只对传入的候选列表做选择。

    为什么不把状态放进队列：同一套「跳过计数」既要在内存队列、SQLite 队列、
    Redis 队列上成立，也要在 notifier 对 store 已 claim 批次的排序上成立。
    放进一个独立对象，三处共用同一份语义，测试也只需打这一个点。

    ``select`` 的入参可以是队列条目，也可以是 ``Delivery``（用 ``key=`` 指定取键函数）。
    """

    def __init__(
        self,
        *,
        enabled: bool = True,
        window: int | None = None,
        starve_window: int | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.enabled = bool(enabled)
        chosen = starve_window if starve_window is not None else window
        if chosen is None:
            chosen = _starve_window_from_env()
        self.window = int(chosen)
        if self.window < 0:
            self.window = DEFAULT_STARVE_WINDOW
        self._clock = clock
        self._low_skipped = 0
        self._forced_low = 0
        self._selections = 0
        self._last_forced_at = 0.0

    # ---------------------------------------------------------------- 计数器

    @property
    def low_skipped(self) -> int:
        """连续被跳过的 low 次数（下次出队就强制喂一条的计数器）。"""
        return int(self._low_skipped)

    @property
    def forced_low(self) -> int:
        return int(self._forced_low)

    @property
    def selections(self) -> int:
        return int(self._selections)

    def reset(self) -> None:
        """清零计数器（测试与运维手工复位用；不改窗口）。"""
        self._low_skipped = 0
        self._forced_low = 0
        self._selections = 0
        self._last_forced_at = 0.0

    def snapshot(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "window": self.window,
            "low_skipped": self.low_skipped,
            "forced_low": self.forced_low,
            "selections": self.selections,
            "last_forced_at": self._last_forced_at,
        }

    # ---------------------------------------------------------------- 选择

    def force_low_due(self, rows: Iterable[Any],
                      key: Callable[[Any], tuple[int, float, int]] | None = None) -> bool:
        """这一轮是不是该强制喂一条 low？判据三条，缺一不可：

        1. 调度开着且窗口 > 0；
        2. 已经连续 ``_low_skipped >= window`` 次把 low 跳过；
        3. 候选里确实有 low，而且队头不是 low（队头就是 low 的话它自然会被取走，
           不算「跳过」，也就谈不上强制）。
        """
        if not self.enabled or self.window <= 0 or self._low_skipped < self.window:
            return False
        keyfn = key or _default_entry_key
        rows = list(rows)
        if not rows:
            return False
        ordered = sorted(rows, key=keyfn)
        low_value = int(NotifyPriority.LOW)
        if int(keyfn(ordered[0])[0]) == low_value:
            return False
        return any(int(keyfn(row)[0]) == low_value for row in ordered)

    def select(
        self,
        rows: Iterable[Any],
        limit: int,
        *,
        key: Callable[[Any], tuple[int, float, int]] | None = None,
    ) -> list[Any]:
        """从候选里选 ``limit`` 条，返回**已排序**的列表（先优先级，再时间，再序号）。

        ``limit <= 0`` 返回空；``enabled=False``（``AIAS_NOTIFY_PRIORITY=0``）
        退回纯 FIFO（``available_at, seq``），与改动前逐字一致。
        """
        items = list(rows)
        limit = max(0, int(limit))
        if limit == 0 or not items:
            return []
        keyfn = key or _default_entry_key

        if not self.enabled:
            # 关闭优先级：只按到达序，不看 priority —— 这正是改动前的行为
            return sorted(items,
                          key=lambda row: (float(keyfn(row)[1]), int(keyfn(row)[2])))[:limit]

        ordered = sorted(items, key=keyfn)
        low_value = int(NotifyPriority.LOW)
        lows = [row for row in ordered if int(keyfn(row)[0]) == low_value]
        head_is_low = bool(ordered) and int(keyfn(ordered[0])[0]) == low_value

        forced = False
        if lows and not head_is_low and self.window > 0 and self._low_skipped >= self.window:
            head = lows[0]
            chosen = [head] + [row for row in ordered if row is not head][: max(0, limit - 1)]
            forced = True
        else:
            chosen = ordered[:limit]

        served_low = any(int(keyfn(row)[0]) == low_value for row in chosen)
        if lows:
            if served_low:
                self._low_skipped = 0
            else:
                self._low_skipped += 1
        if forced:
            self._forced_low += 1
            self._last_forced_at = float(self._clock())
        self._selections += 1
        return chosen


def open_scheduler(
    *,
    enabled: bool | None = None,
    window: int | None = None,
    clock: Callable[[], float] = time.time,
) -> PriorityScheduler:
    """按环境变量建调度器：``enabled=None`` 读 ``AIAS_NOTIFY_PRIORITY``，
    ``window=None`` 读 ``AIAS_NOTIFY_STARVE_WINDOW``。"""
    return PriorityScheduler(
        enabled=priority_enabled() if enabled is None else bool(enabled),
        starve_window=starve_window() if window is None else int(window),
        clock=clock,
    )


__all__ = [
    "DEFAULT_STARVE_WINDOW",
    "PRIORITY_BY_KIND",
    "PRIORITY_ENV",
    "PRIORITY_KEY",
    "STARVE_ENV",
    "NotifyPriority",
    "PriorityScheduler",
    "count_by_priority",
    "delivery_key",
    "kind_of",
    "open_scheduler",
    "priority_enabled",
    "priority_label",
    "priority_of",
    "sort_key",
    "starve_window",
]
