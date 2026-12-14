"""触发器服务：到期计算 / 事件评估 / 真正起任务。

三段职责划得很清楚，因为每一段都可能被单独问到「为什么没触发」：

``due(now)``
    只回答**时间型**问题：cron 与 interval 这两个条件现在到点了吗。
    返回的是「本该在哪个时刻触发」（槽位），不是「现在」。槽位是幂等的基础：
    同一个计划时刻反复评估得到同一个值，才能用 key 去重。

``evaluate(context)``
    把「此刻的世界状态」拍平成一堆候选触发：本步的 findings 够不够、
    目标状态变了没、有没有命中白名单里的工具调用。**不写存储、不起任务**，
    因此可以在只读路径（``GET /triggers/due``、单测）里安全调用。

``fire(candidates)``
    唯一有副作用的入口：先 ``store.mark_fired(key)`` 抢下这个槽位（返回 False
    说明别人/上一次已经抢过），抢到了才调 ``task_factory`` 起任务，然后写流水、
    更新 ``last_fire``。抢不到就静默跳过——这就是「重启不重复触发」的位置。

**同任务同 key 去重 + 冷却窗口** 是两条独立的闸门，都要：

* key 去重解决「同一个事件被看到很多次」（finding 每步都在 context 里）；
* 冷却窗口解决「同一类事件连着来」（两条不同 finding 在 10 秒内入库，
  key 不同但用户只想要一次巡检）。冷却按**触发器**算，不按 key 算。

``task_factory`` 是可注入的，默认实现去拿 ``TaskRegistry`` 并调
``create_task``——也就是真的落一个任务（写 JSON、进内存表）。注入点存在不是为了
「方便测试」，是因为单测里起真任务会把 ``data/agent_tasks`` 写脏；测试里注入一个
假工厂，断言的是「服务层真的调了工厂、真的记了账」，这比断言 mock 被调用强。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Sequence

from app.triggers.trigger_models import (
    CronSpec,
    FindingSpec,
    GoalSpec,
    IntervalSpec,
    ManualSpec,
    ToolCallSpec,
    Trigger,
    TriggerError,
    TriggerFiring,
    TriggerKind,
    TriggerNotFound,
)
from app.triggers.trigger_store import TriggerStore, now_or, open_store

logger = logging.getLogger(__name__)

#: 默认冷却：0 表示不额外冷却（key 去重已经挡住重复）。生产想「同一触发器 60 秒
#: 内只响一次」把 trigger.cooldown_seconds 设成 60 即可。
DEFAULT_COOLDOWN_SECONDS = 0.0

#: 单次 evaluate 最多收集多少候选（防御「1000 个触发器 × 每步都评估」）。
MAX_CANDIDATES = 200

#: 任务注册表目录的环境变量：没有全局 registry 时按它兜底建一个。
TASK_DIR_ENV = "AIAS_AGENT_TASK_DIR"
#: 触发器库文件的环境变量（空 = 内存实现）。
TRIGGER_DB_ENV = "AIAS_TRIGGER_DB"


# ---------------------------------------------------------------- 上下文


@dataclass
class TriggerContext:
    """一次评估所需的全部「世界状态」。

    刻意做成显式的数据结构而不是「传 tree / 传 task」：触发器服务不该知道
    假设树、AgentTask 长什么样，否则每加一种触发条件就要改一次服务签名。
    调用方（planner / 路由 / 测试）负责把状态拍平到这个结构里。
    """

    task_id: str = ""
    now: float = 0.0
    findings: tuple[dict[str, Any], ...] = ()
    goal_status: str = ""
    tool_calls: tuple[dict[str, Any], ...] = ()
    extra: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.now:
            self.now = now_or(None)
        self.findings = tuple(self.findings or ())
        self.tool_calls = tuple(self.tool_calls or ())

    def at(self, now: float | None = None) -> "TriggerContext":
        """复制一份并换时钟（服务层内部统一时钟用）。"""
        return TriggerContext(
            task_id=self.task_id,
            now=now_or(now if now is not None else self.now),
            findings=self.findings,
            goal_status=self.goal_status,
            tool_calls=self.tool_calls,
            extra=dict(self.extra),
        )


@dataclass
class Candidate:
    """一个「应该触发」的判定结果（还没起任务）。"""

    trigger: Trigger
    key: str
    slot: str
    reason: str = ""
    payload: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "trigger_id": self.trigger.trigger_id,
            "name": self.trigger.name,
            "kind": self.trigger.kind.value,
            "task_id": self.trigger.task_id,
            "key": self.key,
            "slot": self.slot,
            "reason": self.reason,
            "message": self.trigger.message,
        }


@dataclass
class DueEntry:
    """``due()`` 的返回行：一个时间型触发器的到期信息。"""

    trigger: Trigger
    due_at: float
    slot: str
    since: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "trigger_id": self.trigger.trigger_id,
            "name": self.trigger.name,
            "kind": self.trigger.kind.value,
            "task_id": self.trigger.task_id,
            "due_at": float(self.due_at),
            "slot": self.slot,
            "since": float(self.since),
            "cooldown_seconds": float(self.trigger.cooldown_seconds),
            "message": self.trigger.message,
        }


# ---------------------------------------------------------------- 默认工厂


def _registry_from_env():
    """没有全局 registry 时，按 ``AIAS_AGENT_TASK_DIR`` 建一个（不扫描历史）。

    只建不扫：扫描历史会把「服务重启」变成「把所有旧任务再加载一遍」，
    触发器场景下没有必要，而且会让首次 fire 变慢。
    """
    from app.agent.task_registry import TaskRegistry

    directory = (os.getenv(TASK_DIR_ENV) or "").strip()
    if not directory:
        directory = os.path.join("data", "agent_tasks")
    return TaskRegistry(directory)


def default_task_factory(trigger: Trigger) -> str:
    """默认任务工厂：真调 ``TaskRegistry.create_task`` 落一个任务，返回 task_id。

    ``hint`` 取 ``message`` 优先（触发器消息就是这次任务要干什么），
    ``url`` 为空时用一个占位目标——任务创建接口要求 url 非空，而
    「定时巡检」这类触发器确实没有具体目标。
    """
    from app.agent.task_registry import get_registry

    try:
        registry = get_registry()
    except RuntimeError:
        logger.warning("TaskRegistry 未初始化，按 %s 兜底创建", TASK_DIR_ENV)
        registry = _registry_from_env()
    task = registry.create_task(
        user_id=int(trigger.user_id or 0),
        url=str(trigger.url or "about:blank"),
        hint=str(trigger.message or trigger.hint or trigger.name),
        mode=str(trigger.mode or "auto"),
    )
    logger.info("触发器已起任务 trigger=%s task=%s",
                trigger.trigger_id, task.task_id)
    return str(task.task_id)


# ---------------------------------------------------------------- 服务


class TriggerService:
    """触发器编排器。线程安全靠 store 的锁 + 自己的锁（抢槽位与记账顺序）。"""

    def __init__(
        self,
        store: TriggerStore,
        *,
        task_factory: Callable[[Trigger], str] | None = None,
        clock: Callable[[], float] | None = None,
        default_cooldown: float = DEFAULT_COOLDOWN_SECONDS,
    ) -> None:
        self.store = store
        self.task_factory = task_factory or default_task_factory
        self._clock = clock or time.time
        self.default_cooldown = float(default_cooldown)
        self._mutex = threading.RLock()

    # ------------------------------------------------------------ 时钟

    def now(self) -> float:
        return float(self._clock())

    # ------------------------------------------------------------ 到期

    def _since(self, trigger: Trigger) -> float:
        """计算「从什么时候开始算下一次」：上次触发，否则创建时间。"""
        return float(trigger.last_fire if trigger.last_fire is not None
                     else trigger.created_at)

    def _time_slot(self, trigger: Trigger, now: float) -> tuple[float, str] | None:
        """cron / interval 的到期判定，返回 ``(槽位时刻, 槽位串)``。"""
        spec = trigger.parsed()
        since = self._since(trigger)
        if isinstance(spec, CronSpec):
            slot = spec.due_slot(now, since)
            if slot is None:
                return None
            return slot, f"t{int(slot)}"
        if isinstance(spec, IntervalSpec):
            slot = spec.due_slot(now, since)
            if slot is None:
                return None
            return slot, f"i{int(slot)}"
        return None

    def due(self, *, now: float | None = None, task_id: str | None = None,
            limit: int = 200) -> list[DueEntry]:
        """列出当前到点的时间型触发器（cron / interval）。

        语义是「如果现在跑一轮 fire，哪些会被判定为到期」。只读，不写存储。
        """
        stamp = now_or(now if now is not None else self.now())
        out: list[DueEntry] = []
        for trigger in self.store.list_enabled():
            if trigger.kind not in (TriggerKind.CRON, TriggerKind.INTERVAL):
                continue
            if trigger.task_id and task_id is not None and trigger.task_id != task_id:
                continue
            if trigger.cooling(stamp):
                continue
            slot_info = self._time_slot(trigger, stamp)
            if slot_info is None:
                continue
            slot_at, slot = slot_info
            out.append(DueEntry(trigger=trigger, due_at=slot_at, slot=slot,
                                since=self._since(trigger)))
        out.sort(key=lambda item: item.due_at)
        return out[: max(0, int(limit))]

    # ------------------------------------------------------------ 评估

    def _scoped(self, trigger: Trigger, context: TriggerContext) -> bool:
        """触发器是否适用于这个上下文。

        绑定任务的触发器只在**该任务**的上下文里评估；全局触发器（task_id 为空）
        在任何上下文里都评估——包括没有 task_id 的定时轮询。
        """
        if not trigger.task_id:
            return True
        if not context.task_id:
            return False
        return trigger.task_id == context.task_id

    @staticmethod
    def _finding_identity(finding: Mapping[str, Any]) -> str:
        """给一条 finding 一个稳定身份，用作去重槽位。

        优先用规范 id；没有 id 时退化成「内容摘要」——同一批 finding 内容不变，
        摘要就不变，于是「同一批 finding」只会触发一次。
        """
        for key in ("finding_id", "id", "exchange_id", "node_id"):
            value = finding.get(key)
            if value not in (None, ""):
                return str(value)
        try:
            blob = json.dumps(dict(finding), ensure_ascii=False, sort_keys=True,
                              default=str)
        except (TypeError, ValueError):  # pragma: no cover - 极端不可序列化
            blob = repr(sorted((str(k), str(v)) for k, v in dict(finding).items()))
        return "h" + hashlib.sha1(blob.encode("utf-8")).hexdigest()[:16]

    def _candidates(self, trigger: Trigger, context: TriggerContext) -> list[Candidate]:
        """一个触发器在这个上下文里的候选（可能 0 个或多个）。"""
        kind = trigger.kind
        spec = trigger.parsed()
        if kind in (TriggerKind.CRON, TriggerKind.INTERVAL):
            slot_info = self._time_slot(trigger, context.now)
            if slot_info is None:
                return []
            slot_at, slot = slot_info
            return [Candidate(
                trigger=trigger,
                key=trigger.dedupe_key(slot),
                slot=slot,
                reason=f"{kind.value} 到期（计划时刻 {slot_at:.0f}）",
                payload={"due_at": float(slot_at)},
            )]

        if kind is TriggerKind.FINDING and isinstance(spec, FindingSpec):
            matched = [item for item in context.findings
                       if isinstance(item, Mapping) and spec.matches(item)]
            if len(matched) < spec.min_count:
                return []
            identities = sorted({self._finding_identity(item) for item in matched})
            # 槽位用「命中的 finding 身份集合」的摘要：命中集合扩大（来了新 finding）
            # 会得到新 key → 再触发一次；只是重复评估同一批 → key 不变 → 不重复。
            slot = "f" + hashlib.sha1(
                ",".join(identities).encode("utf-8")).hexdigest()[:16]
            return [Candidate(
                trigger=trigger,
                key=trigger.dedupe_key(slot),
                slot=slot,
                reason=f"命中 {len(matched)} 条 finding（阈值 {spec.min_count}）",
                payload={"matched": len(matched), "identities": identities[:20]},
            )]

        if kind is TriggerKind.GOAL and isinstance(spec, GoalSpec):
            status = str(context.goal_status or "").strip().lower()
            if not spec.reached(status):
                return []
            return [Candidate(
                trigger=trigger,
                key=trigger.dedupe_key(f"g{status}"),
                slot=f"g{status}",
                reason=f"目标状态为 {status}",
                payload={"goal_status": status},
            )]

        if kind is TriggerKind.TOOL_CALL and isinstance(spec, ToolCallSpec):
            out: list[Candidate] = []
            for index, call in enumerate(context.tool_calls):
                if not isinstance(call, Mapping):
                    continue
                name = str(call.get("name") or call.get("tool") or "")
                if not spec.matches(name):
                    continue
                ident = str(call.get("id") or call.get("tool_call_id")
                            or f"{name}#{index}")
                out.append(Candidate(
                    trigger=trigger,
                    key=trigger.dedupe_key(f"c{ident}"),
                    slot=f"c{ident}",
                    reason=f"工具 {name} 被调用",
                    payload={"tool": name, "call_id": ident},
                ))
            return out

        # manual（以及将来新增但没实现的类型）：不产生自动候选。
        if isinstance(spec, ManualSpec):
            return []
        return []

    def evaluate(self, context: TriggerContext | Mapping[str, Any] | None = None,
                 *, now: float | None = None) -> list[Candidate]:
        """收集候选触发：去重（同任务同 key）+ 冷却 + 作用域过滤。

        ``context`` 可以是 ``TriggerContext``，也可以是普通 dict（路由层直接用
        JSON 里的 findings/tool_calls）。给了 ``now`` 时以它为准。
        """
        ctx = self._coerce_context(context, now)
        stamp = ctx.now
        seen: dict[str, Candidate] = {}
        skipped_cooling = 0
        skipped_fired = 0
        for trigger in self.store.list_enabled():
            if not self._scoped(trigger, ctx):
                continue
            cooldown = trigger.cooldown_seconds or self.default_cooldown
            if cooldown and trigger.last_fire is not None:
                if stamp < float(trigger.last_fire) + cooldown:
                    skipped_cooling += 1
                    continue
            try:
                items = self._candidates(trigger, ctx)
            except TriggerError as exc:
                # 单个坏 spec 不能拖垮整轮评估（可能是历史数据）。
                logger.warning("触发器 spec 失效，跳过 id=%s err=%s",
                               trigger.trigger_id, exc)
                continue
            for item in items:
                if item.key in seen:
                    continue          # 同任务同 key：本批次内先去重
                if self.store.is_fired(item.key):
                    skipped_fired += 1
                    continue
                seen[item.key] = item
                if len(seen) >= MAX_CANDIDATES:
                    logger.warning("候选触发达到上限 %s，本轮截断", MAX_CANDIDATES)
                    break
            if len(seen) >= MAX_CANDIDATES:
                break
        if skipped_cooling or skipped_fired:
            logger.debug("评估去重：冷却跳过 %s，已触发跳过 %s",
                         skipped_cooling, skipped_fired)
        return sorted(seen.values(), key=lambda item: (item.trigger.trigger_id, item.key))

    def _coerce_context(self, context: TriggerContext | Mapping[str, Any] | None,
                        now: float | None) -> TriggerContext:
        if isinstance(context, TriggerContext):
            ctx = context.at(now if now is not None else None)
        elif isinstance(context, Mapping):
            ctx = TriggerContext(
                task_id=str(context.get("task_id") or ""),
                now=now_or(now if now is not None else
                           (context.get("now") or self.now())),
                findings=tuple(context.get("findings") or ()),
                goal_status=str(context.get("goal_status") or ""),
                tool_calls=tuple(context.get("tool_calls") or ()),
                extra=dict(context.get("extra") or {}),
            )
        else:
            ctx = TriggerContext(task_id="",
                                 now=now_or(now if now is not None else self.now()))
        return ctx

    # ------------------------------------------------------------ 起任务

    def _spawn(self, candidate: Candidate) -> tuple[str, str]:
        """调任务工厂。返回 ``(task_id, error)``——异常一律转成 error 字符串。

        异常不能往上抛：一个触发器把任务工厂搞挂，不应该让整个 agent 主循环
        或一次 HTTP 请求 500。这条在 planner 的接线里尤其重要。
        """
        try:
            task_id = self.task_factory(candidate.trigger)
        except Exception as exc:  # noqa: BLE001 - 工厂是外部实现
            logger.exception("触发器起任务失败 trigger=%s", candidate.trigger.trigger_id)
            return "", f"{type(exc).__name__}: {exc}"
        return str(task_id or ""), ""

    def fire(self, candidates: Sequence[Candidate] | None = None, *,
             now: float | None = None) -> list[TriggerFiring]:
        """真正触发：抢槽位 → 起任务 → 记账。

        ``candidates`` 为空时返回空列表（不隐式评估，避免「fire 一次却评估了
        全库」这种意外）。只想一把梭的调用方用 ``evaluate_and_fire``。
        """
        stamp = now_or(now if now is not None else self.now())
        fired: list[TriggerFiring] = []
        for candidate in candidates or ():
            with self._mutex:
                claimed = self.store.mark_fired(
                    candidate.key, trigger_id=candidate.trigger.trigger_id, at=stamp)
            if not claimed:
                logger.info("槽位已被占用，跳过 key=%s", candidate.key)
                continue
            spawned, error = self._spawn(candidate)
            firing = TriggerFiring.create(
                candidate.trigger, candidate.key, at=stamp,
                reason=candidate.reason, spawned_task_id=spawned, error=error)
            self.store.record_firing(firing)
            try:
                self.store.touch(candidate.trigger.trigger_id, at=stamp)
            except TriggerNotFound:  # pragma: no cover - 并发删除
                logger.warning("触发器在触发过程中被删除 id=%s",
                               candidate.trigger.trigger_id)
            fired.append(firing)
        return fired

    def fire_one(self, trigger_id: str, *, now: float | None = None,
                 reason: str = "手动触发") -> TriggerFiring:
        """手动触发一个触发器（``POST /triggers/{id}/fire``）。

        手动触发同样走 key 去重：槽位是 ``m<毫秒时间戳>``，同一毫秒重复点
        只会触发一次；下一毫秒又会得到新槽位。这样「人工重试」是可行的，
        而「双击按钮起了两个任务」不会发生。
        """
        stamp = now_or(now if now is not None else self.now())
        trigger = self.store.get(trigger_id)
        if not trigger.enabled:
            raise TriggerError(f"触发器 {trigger_id} 已停用，无法触发")
        slot = f"m{int(stamp * 1000)}"
        candidate = Candidate(trigger=trigger, key=trigger.dedupe_key(slot),
                              slot=slot, reason=reason)
        fired = self.fire([candidate], now=stamp)
        if not fired:
            raise TriggerError(f"触发器 {trigger_id} 的本次触发已被占用（重复请求）")
        return fired[0]

    def evaluate_and_fire(self, context: TriggerContext | Mapping[str, Any] | None = None,
                          *, now: float | None = None) -> list[TriggerFiring]:
        """评估 + 触发一步到位（planner 每步开头调这个）。"""
        candidates = self.evaluate(context, now=now)
        if not candidates:
            return []
        return self.fire(candidates, now=now)

    # ------------------------------------------------------------ 汇总

    def stats(self) -> dict[str, Any]:
        """触发器总览：按类型计数 + 最近触发。"""
        triggers = self.store.list()
        by_kind: dict[str, int] = {}
        for item in triggers:
            by_kind[item.kind.value] = by_kind.get(item.kind.value, 0) + 1
        return {
            "total": len(triggers),
            "enabled": sum(1 for item in triggers if item.enabled),
            "by_kind": by_kind,
            "recent_firings": [item.to_dict()
                               for item in self.store.list_firings(limit=20)],
        }

    def close(self) -> None:
        self.store.close()


# ---------------------------------------------------------------- 单例注入

_LOCK = threading.RLock()
_SERVICE: TriggerService | None = None


def configure(*, store: TriggerStore | None = None,
              task_factory: Callable[[Trigger], str] | None = None,
              clock: Callable[[], float] | None = None) -> TriggerService:
    """注入服务（测试/灰度）。只给 ``store`` 时保留现有工厂与时钟。"""
    global _SERVICE
    with _LOCK:
        if _SERVICE is not None and task_factory is None and clock is None:
            _SERVICE = TriggerService(store or _SERVICE.store,
                                      task_factory=_SERVICE.task_factory,
                                      clock=_SERVICE._clock,
                                      default_cooldown=_SERVICE.default_cooldown)
        else:
            _SERVICE = TriggerService(store or _default_store(),
                                      task_factory=task_factory,
                                      clock=clock)
        return _SERVICE


def _default_store() -> TriggerStore:
    """``AIAS_TRIGGER_DB`` 有值 → SQLite；否则进程内实现。"""
    path = (os.getenv(TRIGGER_DB_ENV) or "").strip()
    return open_store(path or None)


def get_service() -> TriggerService:
    """取当前服务（惰性建）。"""
    global _SERVICE
    with _LOCK:
        if _SERVICE is None:
            _SERVICE = TriggerService(_default_store())
        return _SERVICE


def reset_service() -> None:
    """丢弃当前服务（下一个调用重新惰性建）。"""
    global _SERVICE
    with _LOCK:
        _SERVICE = None


__all__ = [
    "Candidate",
    "DEFAULT_COOLDOWN_SECONDS",
    "DueEntry",
    "MAX_CANDIDATES",
    "TASK_DIR_ENV",
    "TRIGGER_DB_ENV",
    "TriggerContext",
    "TriggerService",
    "configure",
    "default_task_factory",
    "get_service",
    "reset_service",
]
