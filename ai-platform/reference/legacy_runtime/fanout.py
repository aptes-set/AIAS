"""B2 并行 agent loop：一个任务内 N 个意图的**有界** fan-out。

为什么这么并发（不是"配了常量就算并行"）
==========================================
单 tick 里 N 个意图串行跑 = N 倍单意图延迟。这些延迟全是 IO/LLM 等待，彼此独立，
所以正确做法是把 N 个意图**同时压到 ``await`` 上**，只用 ``Semaphore`` 卡住"同时
在跑的上限"（``max_concurrency``，默认 3、上限 32）。于是三条硬约束：

1. **真并发、有上限**：``Semaphore`` 内才执行，峰值并发 = 上限（用例用执行体停在
   ``await`` 时的 live 计数断言），不是"配了 N 但一个一个跑"。
2. **一个子炸了/超时了，兄弟照跑**：Python 3.10 没有 ``asyncio.TaskGroup``（3.11+），
   所以统一用 ``gather(..., return_exceptions=True)`` —— 子任务的异常是**结果**而不是
   "整组被炸掉"；每个子再各自套 ``wait_for``，超时只影响它自己。
3. **不留残留任务**：``finally`` 里 ``cancel()`` 所有已建任务再
   ``gather(..., return_exceptions=True)`` 收尾，``asyncio.all_tasks()`` 里不许有剩的。

意图永远回队列
--------------
父级取消（``cancel`` 事件被 set 或外部 ``task.cancel()``）时，**未开始的子**标记
``cancelled`` 并 ``release_lease(outcome="requeue")``：意图是资产，取消只是"这轮不做了"，
不是"这个意图没了"。已启动的子跑完（有 ``intent_timeout_s`` 兜底），不半途砍掉已付出的 token。

去重与抢执行权
--------------
* 去重在建任务**之前**做（``fingerprint_intent``）：重复意图根本不进 ``execute``，
  省掉的不只是时间，还有 token、证据污染和评审噪音。重复项 ``skipped_dup`` 且带
  ``duplicate_of``（跟谁重复）。
* 抢执行权优先走图（``graph.claim_intent``，带 owner/fencing/lease），其次走租约
  （``lease.acquire_intent``）。抢不到 = ``lease_lost``，**不重试**：重试只会把
  "两个 worker 抢同一个意图"从 1 次变成 N 次。
* 图/租约/客户端全部按鸭子类型调用并 ``hasattr``/``try`` 保护：图不可用时**降级**
  （不带租约、不记 token），绝不因为"图坏了"让 fan-out 抛。

事件
----
``fanout_started`` / ``fanout_child`` / ``fanout_done`` 走 ``emit`` 回调；没有回调时
退到 ``client.append_event``；两者都没有就只记日志。收尾永远留**一行**汇总日志。
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import os
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence

from reference.legacy_runtime.fanout_merge import fingerprint_intent, intent_id_of

logger = logging.getLogger(__name__)

MIN_CONCURRENCY = 1
MAX_CONCURRENCY = 32
DEFAULT_MAX_CONCURRENCY = 3
DEFAULT_INTENT_TIMEOUT_S = 90.0
DEFAULT_TASK_GRACE_S = 5.0
DEFAULT_ABORT_AFTER_FAILURES = 0          # 0 = 不因失败提前收手
DEFAULT_RETAIN_ORDER = True

#: 一个子意图的结局（穷举；runner 只产出这些值）。
DONE = "done"
FAILED = "failed"
TIMEOUT = "timeout"
CANCELLED = "cancelled"
SKIPPED_DUP = "skipped_dup"
LEASE_LOST = "lease_lost"
STATUSES = frozenset({DONE, FAILED, TIMEOUT, CANCELLED, SKIPPED_DUP, LEASE_LOST})

ExecuteFn = Callable[[Any], Awaitable[Any]]
EmitFn = Callable[..., Any]
ChildFn = Callable[["FanOutResult"], Any]


# ---------------------------------------------------------------- 参数校验


def _checked_int(value: Any, name: str, low: int, high: int) -> int:
    """整数参数必须在 [low, high]：越界直接抛，**不静默夹到边界**。"""
    if isinstance(value, bool):
        raise TypeError(f"{name} must be an int, got bool")
    try:
        out = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be an int, got {value!r}") from exc
    if out < low or out > high:
        raise ValueError(f"{name} must be within [{low}, {high}], got {out}")
    return out


def _checked_float(value: Any, name: str, minimum: float) -> float:
    if isinstance(value, bool):
        raise TypeError(f"{name} must be a number, got bool")
    try:
        out = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a number, got {value!r}") from exc
    if out < minimum:
        raise ValueError(f"{name} must be >= {minimum}, got {out}")
    return out


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        logger.warning("%s=%r is not an integer, fall back to %s", name, raw, default)
        return default


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        return float(str(raw).strip())
    except (TypeError, ValueError):
        logger.warning("%s=%r is not a number, fall back to %s", name, raw, default)
        return default


def _env_flag(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return default
    return str(raw).strip().lower() not in ("0", "false", "off", "no", "disable", "disabled")


async def _maybe_await(value: Any) -> Any:
    """鸭子类型调用：同步实现原样返回，awaitable 才 await。"""
    if inspect.isawaitable(value):
        return await value
    return value


# ---------------------------------------------------------------- 配置


@dataclass
class FanOutConfig:
    """fan-out 参数：并发上限、单意图超时、任务级宽限、失败阈值、返回顺序。

    - ``max_concurrency``：同时在跑的上限（默认 3）；越界（<1 或 >32）抛 ``ValueError``，
      不静默夹 —— 夹到边界会把"配错了"伪装成"配好了"；
    - ``intent_timeout_s``：单个意图的墙钟上限（默认 90s），超时只影响它自己；
    - ``task_grace_s``：任务级截止点之后还给多少宽限（默认 5s），让"刚好卡点"的意图
      有机会把已经花掉的 token 变成结果，而不是被硬切；
    - ``abort_after_failures``：失败（含超时）累计到这个数就停止**派发新子**（0 = 不停），
      已经在跑的不砍；
    - ``retain_order``：True（默认）时返回顺序 == 输入顺序，完成顺序只体现在 ``elapsed``；
    - ``enabled``：``AIAS_FANOUT=0`` 时为 False —— 退化成串行（语义不变），
      用来在线上"一键关掉并行"而不改调用方。
    """

    max_concurrency: int = DEFAULT_MAX_CONCURRENCY
    intent_timeout_s: float = DEFAULT_INTENT_TIMEOUT_S
    task_grace_s: float = DEFAULT_TASK_GRACE_S
    abort_after_failures: int = DEFAULT_ABORT_AFTER_FAILURES
    retain_order: bool = DEFAULT_RETAIN_ORDER
    enabled: bool = True

    def __post_init__(self) -> None:
        self.max_concurrency = _checked_int(self.max_concurrency, "max_concurrency",
                                            MIN_CONCURRENCY, MAX_CONCURRENCY)
        self.intent_timeout_s = _checked_float(self.intent_timeout_s, "intent_timeout_s",
                                               0.001)
        self.task_grace_s = _checked_float(self.task_grace_s, "task_grace_s", 0.0)
        self.abort_after_failures = _checked_int(self.abort_after_failures,
                                                 "abort_after_failures", 0, 10_000)
        self.retain_order = bool(self.retain_order)
        self.enabled = bool(self.enabled)

    @classmethod
    def from_env(cls, **overrides: Any) -> "FanOutConfig":
        """环境变量 → 配置（``AIAS_FANOUT`` / ``AIAS_FANOUT_CONCURRENCY`` /
        ``AIAS_FANOUT_INTENT_TIMEOUT_SEC``），显式 overrides 优先。

        ``AIAS_FANOUT_CONCURRENCY`` 写了个越界数字（例如 99）**照样抛**：环境变量是
        配置入口，把"配错"静默夹成 32 会让线上表现和配置文件永远对不上。
        """
        base: Dict[str, Any] = {
            "enabled": _env_flag("AIAS_FANOUT", True),
            "max_concurrency": _env_int("AIAS_FANOUT_CONCURRENCY", DEFAULT_MAX_CONCURRENCY),
            "intent_timeout_s": _env_float("AIAS_FANOUT_INTENT_TIMEOUT_SEC",
                                           DEFAULT_INTENT_TIMEOUT_S),
        }
        base.update(overrides)
        return cls(**base)

    @property
    def limit(self) -> int:
        """实际并发上限：``enabled=False`` 时退化 1（串行，保序语义不变）。"""
        return int(self.max_concurrency) if self.enabled else 1


# ---------------------------------------------------------------- 结果


@dataclass
class FanOutResult:
    """一个子意图的结局（runner 的唯一输出格式，可直接 JSON 化）。

    ``status`` 取值见 :data:`STATUSES`；``duplicate_of`` 只在 ``skipped_dup`` 时有意义
    （跟哪个意图重复）；``elapsed`` 是"这个子花了多久"，也是乱序完成的唯一痕迹 ——
    返回顺序被 ``retain_order`` 固定成输入顺序，完成顺序只能从这里读。
    """

    intent_id: str
    status: str
    value: Any = None
    error: str = ""
    tokens: int = 0
    elapsed: float = 0.0
    duplicate_of: str = ""

    def __post_init__(self) -> None:
        text = str(self.status or "").strip().lower()
        if text not in STATUSES:
            logger.warning("fanout unknown status %r, treat as failed", self.status)
            text = FAILED
        self.status = text
        self.intent_id = str(self.intent_id or "")
        self.error = str(self.error or "")
        self.duplicate_of = str(self.duplicate_of or "")
        self.tokens = max(0, int(self.tokens or 0))
        self.elapsed = max(0.0, float(self.elapsed or 0.0))

    def ok(self) -> bool:
        """只有 ``done`` 算成功（超时/失败/取消/重复/丢租约都不是）。"""
        return self.status == DONE

    def as_dict(self) -> Dict[str, Any]:
        """JSON 安全视图（事件与 ``step_many`` 的返回都用它）。"""
        return {
            "intent_id": self.intent_id,
            "status": self.status,
            "error": self.error,
            "tokens": int(self.tokens),
            "elapsed": round(float(self.elapsed), 6),
            "duplicate_of": self.duplicate_of,
            "ok": self.ok(),
        }


# ---------------------------------------------------------------- runner


class FanOutRunner:
    """把一串意图并发跑掉：Semaphore 限流 + wait_for 单子超时 + 去重 + 抢执行权。"""

    def __init__(self, execute: ExecuteFn, graph: Any = None, lease: Any = None,
                 client: Any = None, config: Optional[FanOutConfig] = None,
                 clock: Callable[[], float] | None = None, emit: EmitFn | None = None,
                 *, name: str = "fanout", owner: str = "", target_fp: str = "") -> None:
        if execute is None or not callable(execute):
            raise ValueError("execute must be a callable returning an awaitable")
        self.config = config or FanOutConfig()
        self.graph = graph
        self.lease = lease
        self.client = client
        self.name = str(name or "fanout")
        self._execute = execute
        self._clock = clock or time.time
        self._emit = emit
        self._owner = str(owner or self.name)
        self._target_fp = str(target_fp or "")
        self._task_id = ""
        self._abort = asyncio.Event()
        self._inflight = 0
        self._peak = 0
        self._tokens = 0
        self._counts: Dict[str, int] = {status: 0 for status in STATUSES}
        self._completed: List[int] = []
        self._held_graph: List[str] = []
        self._held_lease: List[str] = []
        self._last_results: List[FanOutResult] = []

    # -------------------------------------------------------- 基础设施
    def now(self) -> float:
        """当前时间（注入 clock；默认 wall clock，因为 deadline_at 是 epoch 秒）。"""
        return float(self._clock())

    def stats(self) -> Dict[str, Any]:
        """本轮计数：并发上限 / 在跑 / 峰值 / 各结局条数 / token 合计。"""
        return {
            "max_concurrency": int(self.config.max_concurrency),
            "inflight": int(self._inflight),
            "peak": int(self._peak),
            "done": self._counts.get(DONE, 0),
            "failed": self._counts.get(FAILED, 0),
            "timeout": self._counts.get(TIMEOUT, 0),
            "cancelled": self._counts.get(CANCELLED, 0),
            "skipped_dup": self._counts.get(SKIPPED_DUP, 0),
            "lease_lost": self._counts.get(LEASE_LOST, 0),
            "tokens": int(self._tokens),
        }

    def last_results(self) -> List[FanOutResult]:
        """上一轮的结果（外部 ``task.cancel()`` 打断时 ``run`` 会把取消继续抛出去，
        结果就只能从这里取）。"""
        return list(self._last_results)

    def held(self) -> Dict[str, List[str]]:
        """当前仍持有的执行权（图意图 id / 租约 id），供审计与排障查看。"""
        return {"graph": list(self._held_graph), "lease": list(self._held_lease)}

    def _reset(self) -> None:
        self._inflight = 0
        self._peak = 0
        self._tokens = 0
        self._counts = {status: 0 for status in STATUSES}
        self._completed = []
        self._held_graph = []
        self._held_lease = []
        self._last_results = []

    def _record(self, result: FanOutResult) -> FanOutResult:
        """记一个结局（计数 + token 汇总；顺带判断要不要提前收手）。"""
        self._counts[result.status] = self._counts.get(result.status, 0) + 1
        self._tokens += max(0, int(result.tokens))
        limit = int(self.config.abort_after_failures)
        if limit > 0 and (self._counts.get(FAILED, 0)
                          + self._counts.get(TIMEOUT, 0)) >= limit:
            self._abort.set()
        return result

    def _fingerprint(self, intent: Any) -> str:
        """意图指纹；算不出来就当"唯一"（空串 = 不参与去重，宁可不折也不误折）。"""
        try:
            return fingerprint_intent(intent, target_fp=self._target_fp)
        except Exception as exc:  # noqa: BLE001 指纹算不出来不许阻断执行
            logger.warning("fanout fingerprint failed, treat as unique: %s", exc)
            return ""

    def _stop_reason(self, cancel: Any) -> str:
        """父级是否要求"别再派发新子"（空串 = 继续）。"""
        is_set = getattr(cancel, "is_set", None)
        if callable(is_set):
            try:
                if is_set():
                    return "parent_cancelled"
            except Exception as exc:  # noqa: BLE001 事件对象坏掉按"没取消"处理
                logger.warning("fanout cancel probe failed: %s", exc)
        if self._abort.is_set():
            return "aborted_after_failures"
        return ""

    def _timeout_for(self, deadline_at: Optional[float]) -> float:
        """单子的 ``wait_for`` 时长：``min(intent_timeout_s, remaining + grace)``。

        任务级截止点之后还留 ``task_grace_s``：让"刚好压在截止点上"的意图有机会把
        已经花掉的 token 落成结果，而不是被一刀切成 ``timeout``。
        """
        base = float(self.config.intent_timeout_s)
        if deadline_at is None:
            return base
        try:
            remaining = float(deadline_at) - self.now()
        except (TypeError, ValueError):
            return base
        return min(base, remaining + float(self.config.task_grace_s))

    # -------------------------------------------------------- 执行权
    async def _claim(self, intent: Any, intent_id: str) -> tuple[bool, str]:
        """抢执行权：图 CAS 优先，其次意图租约；都没配 = 放行（单进程无竞争）。

        图不可用/签名不认/报错一律**降级放行**（reason 打日志），因为"抢不到执行权"
        和"没有执行权机制"是两件事：后者不该让整个 fan-out 停摆。
        """
        claim_intent = getattr(self.graph, "claim_intent", None)
        graph_id = None
        try:
            graph_id = int(str(intent_id).strip())
        except (TypeError, ValueError):
            graph_id = None
        # 能转 int 就转（探索图的意图 id 是 int）；转不了就把原 id 交给图自己判断
        # （鸭子类型：别的图实现可能认字符串 id；真探索图会抛 IntentNotFound → 降级）。
        target = graph_id if graph_id is not None else str(intent_id)
        if callable(claim_intent):
            try:
                out = await _maybe_await(claim_intent(
                    target, self._owner, lease_seconds=self._lease_seconds()))
                granted = bool(getattr(out, "claimed", out))
                if not granted:
                    return False, str(getattr(out, "reason", "") or "claim_lost")
                self._held_graph.append(str(target))
                return True, str(getattr(out, "reason", "") or "claimed")
            except Exception as exc:  # noqa: BLE001 图坏了 → 降级到租约
                logger.warning("fanout graph claim %s failed, degrade: %s", intent_id, exc)
        acquire = getattr(self.lease, "acquire_intent", None)
        if callable(acquire):
            try:
                out = await _maybe_await(acquire(intent_id, self._owner,
                                                 ttl=self._lease_seconds()))
                granted = bool(getattr(out, "ok", out))
                if not granted:
                    return False, str(getattr(out, "reason", "") or "lease_held")
                self._held_lease.append(str(intent_id))
                return True, str(getattr(out, "reason", "") or "leased")
            except Exception as exc:  # noqa: BLE001 租约坏了 → 降级放行
                logger.warning("fanout lease acquire %s failed, degrade: %s", intent_id, exc)
        return True, "no_lease"

    def _lease_seconds(self) -> float:
        """图/租约的 TTL 要比单子超时更长，否则子还在跑、执行权先过期。"""
        return max(1.0, float(self.config.intent_timeout_s) + float(self.config.task_grace_s))

    async def _release(self, intent_id: str, outcome: str) -> None:
        """释放执行权（``outcome="requeue"`` = 意图回队列，不是丢掉）。

        尽力而为：未持有/状态已变（不是 running）都只记 debug —— 释放失败最多让租约
        到期，不该把结果判成失败。
        """
        graph_id = None
        try:
            graph_id = int(str(intent_id).strip())
        except (TypeError, ValueError):
            graph_id = None
        target = graph_id if graph_id is not None else str(intent_id)
        release_lease = getattr(self.graph, "release_lease", None)
        if callable(release_lease):
            try:
                out = release_lease(target, owner=self._owner, outcome=outcome)
                await _maybe_await(out)
                self._held_graph = [x for x in self._held_graph if x != str(target)]
            except TypeError:
                try:
                    release_lease(target, None, outcome)
                    self._held_graph = [x for x in self._held_graph if x != str(target)]
                except Exception as exc:  # noqa: BLE001
                    logger.debug("fanout graph release %s skipped: %s", intent_id, exc)
            except Exception as exc:  # noqa: BLE001
                logger.debug("fanout graph release %s skipped: %s", intent_id, exc)
        release_intent = getattr(self.lease, "release_intent", None)
        if callable(release_intent):
            try:
                await _maybe_await(release_intent(intent_id, self._owner))
                self._held_lease = [x for x in self._held_lease if x != str(intent_id)]
            except Exception as exc:  # noqa: BLE001
                logger.debug("fanout lease release %s skipped: %s", intent_id, exc)

    # -------------------------------------------------------- 事件
    async def _emit_event(self, kind: str, payload: Dict[str, Any]) -> None:
        """对外发事件：``emit`` 回调优先 → ``client.append_event`` → 只记日志。

        回调签名容忍 ``emit(kind, payload)`` 与 ``emit(payload)`` 两种写法：这一层是
        可观测通道，不是业务契约，不该因为回调签名不同让 fan-out 崩掉。
        """
        event: Dict[str, Any] = {"kind": str(kind), "task_id": self._task_id,
                                 "at": self.now()}
        event.update(payload)
        if self._emit is not None:
            try:
                await _maybe_await(self._emit(str(kind), dict(event)))
                return
            except TypeError:
                try:
                    await _maybe_await(self._emit(dict(event)))
                    return
                except Exception as exc:  # noqa: BLE001
                    logger.warning("fanout emit %s failed: %s", kind, exc)
                    return
            except Exception as exc:  # noqa: BLE001
                logger.warning("fanout emit %s failed: %s", kind, exc)
                return
        append = getattr(self.client, "append_event", None)
        if callable(append) and self._task_id:
            try:
                await _maybe_await(append(self._task_id, str(kind), dict(event)))
                return
            except Exception as exc:  # noqa: BLE001
                logger.warning("fanout append_event %s failed: %s", kind, exc)
        logger.info("fanout event kind=%s task=%s status=%s intent=%s",
                    kind, self._task_id or "-", event.get("status", "-"),
                    event.get("intent_id", "-"))

    async def _after_child(self, result: FanOutResult, on_child: Optional[ChildFn]) -> None:
        """一个子出结果后的统一收口：发事件 + 通知父级回调（回调失败只告警）。"""
        await self._emit_event("fanout_child", result.as_dict())
        if on_child is None:
            return
        try:
            await _maybe_await(on_child(result))
        except Exception as exc:  # noqa: BLE001 父级回调不许炸掉 runner
            logger.warning("fanout on_child failed for %s: %s", result.intent_id, exc)

    # -------------------------------------------------------- 单个子
    async def _run_child(self, intent: Any, intent_id: str, index: int,
                         sem: asyncio.Semaphore, *, task_id: str,
                         deadline_at: Optional[float], cancel: Any,
                         on_child: Optional[ChildFn]) -> FanOutResult:
        """一个子意图的完整生命周期：等槽 → 查取消 → 抢执行权 → wait_for → 交还。"""
        started = self.now()
        async with sem:
            # 拿到槽之后再看一眼取消：排队期间父级可能已经收了手。
            stop = self._stop_reason(cancel)
            if stop:
                await self._release(intent_id, "requeue")
                return await self._finish(
                    FanOutResult(intent_id, CANCELLED, error=stop,
                                 elapsed=self.now() - started),
                    index, on_child)
            granted, reason = await self._claim(intent, intent_id)
            if not granted:
                return await self._finish(
                    FanOutResult(intent_id, LEASE_LOST, error=reason,
                                 elapsed=self.now() - started),
                    index, on_child)
            timeout = self._timeout_for(deadline_at)
            if timeout <= 0:
                # 任务级截止点已过（连宽限都没有）：不再消耗，直接按超时交账。
                await self._release(intent_id, "requeue")
                return await self._finish(
                    FanOutResult(intent_id, TIMEOUT, error="task_deadline_passed",
                                 elapsed=self.now() - started),
                    index, on_child)
            self._inflight += 1
            self._peak = max(self._peak, self._inflight)
            outcome = "requeue"
            try:
                value = await asyncio.wait_for(self._execute(intent), timeout=timeout)
                outcome = "done"
                result = FanOutResult(intent_id, DONE, value=value,
                                      tokens=_tokens_of(value),
                                      elapsed=self.now() - started)
            except asyncio.TimeoutError:
                # wait_for 已经把这个子取消掉了：兄弟不受影响，意图回队列下轮再来。
                result = FanOutResult(intent_id, TIMEOUT,
                                      error=f"timeout after {timeout:.3f}s",
                                      elapsed=self.now() - started)
            except asyncio.CancelledError:
                # 外部 task.cancel()：把取消继续抛出去，但先把意图还回队列。
                try:
                    await self._release(intent_id, "requeue")
                except BaseException:  # noqa: BLE001 取消路径上的释放不许掩盖取消
                    pass
                self._record(FanOutResult(intent_id, CANCELLED, error="child_cancelled",
                                          elapsed=self.now() - started))
                raise
            except Exception as exc:  # noqa: BLE001 一个子炸了不影响兄弟
                result = FanOutResult(intent_id, FAILED,
                                      error=f"{type(exc).__name__}: {exc}"[:300],
                                      elapsed=self.now() - started)
            finally:
                self._inflight = max(0, self._inflight - 1)
            await self._release(intent_id, outcome)
            return await self._finish(result, index, on_child)

    async def _finish(self, result: FanOutResult, index: int,
                      on_child: Optional[ChildFn]) -> FanOutResult:
        """登记结果 → 通知父级 → 返回（登记和通知必须成对，漏一个就没法观测）。"""
        self._record(result)
        self._completed.append(index)
        await self._after_child(result, on_child)
        return result

    # -------------------------------------------------------- 主流程
    async def run(self, intents: Sequence[Any], *, task_id: str,
                  deadline_at: Optional[float] = None, cancel: Any = None,
                  on_child: Optional[ChildFn] = None) -> List[FanOutResult]:
        """并发跑完这批意图，返回每个意图的结局（``retain_order`` 决定顺序）。

        ``cancel`` 是个 ``asyncio.Event``（只要 ``is_set()`` 就够）：被 set 之后不再派发
        新子，未开始的子直接 ``cancelled`` + ``release_lease(outcome="requeue")``。
        外部直接 ``task.cancel()`` 时：清理照样做完（``finally`` 里 cancel + gather），
        然后**把取消继续抛出去**（3.10 没有 ``uncancel``，吞掉父级取消是更坏的语义），
        这一轮已经产生的结局从 :meth:`last_results` 读。
        """
        items = list(intents or ())
        self._reset()
        self._task_id = str(task_id or "")
        self._abort = asyncio.Event()
        started = self.now()
        await self._emit_event("fanout_started", {
            "intents": len(items),
            "max_concurrency": int(self.config.max_concurrency),
            "limit": int(self.config.limit),
            "intent_timeout_s": float(self.config.intent_timeout_s),
            "deadline_at": deadline_at,
            "enabled": bool(self.config.enabled),
        })
        results: List[Optional[FanOutResult]] = [None] * len(items)
        tasks: Dict[int, "asyncio.Task[Any]"] = {}
        dedupe: Dict[str, str] = {}
        sem = asyncio.Semaphore(int(self.config.limit))
        try:
            for index, intent in enumerate(items):
                intent_id = intent_id_of(intent, fallback=f"#{index}")
                fingerprint = self._fingerprint(intent)
                if fingerprint:
                    first = dedupe.get(fingerprint)
                    if first is not None:
                        # 重复意图：不调 execute（省 token/证据），也不碰它的执行权。
                        results[index] = await self._finish(
                            FanOutResult(intent_id, SKIPPED_DUP, duplicate_of=first),
                            index, on_child)
                        continue
                    dedupe[fingerprint] = intent_id
                stop = self._stop_reason(cancel)
                if stop:
                    await self._release(intent_id, "requeue")
                    results[index] = await self._finish(
                        FanOutResult(intent_id, CANCELLED, error=stop), index, on_child)
                    continue
                tasks[index] = asyncio.create_task(
                    self._run_child(intent, intent_id, index, sem,
                                    task_id=self._task_id, deadline_at=deadline_at,
                                    cancel=cancel, on_child=on_child),
                    name=f"{self.name}-{intent_id}")
            if tasks:
                gathered = await asyncio.gather(*tasks.values(), return_exceptions=True)
                # return_exceptions=True 把"子的结局"也当结果收回来：正常返回的是
                # FanOutResult，异常/取消留在 gathered 里交给 _drain 兜底。
                for (index, _task), outcome in zip(tasks.items(), gathered):
                    if results[index] is None and isinstance(outcome, FanOutResult):
                        results[index] = outcome
        except asyncio.CancelledError:
            logger.info("fanout task=%s cancelled by parent, draining children",
                        self._task_id)
            raise
        finally:
            await self._drain(tasks, results, items, on_child)
            self._last_results = self._ordered(results)
            await self._emit_event("fanout_done", dict(self.stats(), elapsed=self.now() - started))
            stats = self.stats()
            logger.info(
                "fanout done task=%s intents=%s limit=%s peak=%s done=%s failed=%s "
                "timeout=%s cancelled=%s dup=%s lease_lost=%s tokens=%s elapsed=%.3fs",
                self._task_id or "-", len(items), int(self.config.limit), stats["peak"],
                stats["done"], stats["failed"], stats["timeout"], stats["cancelled"],
                stats["skipped_dup"], stats["lease_lost"], stats["tokens"],
                self.now() - started)
        return self._ordered(results)

    async def _drain(self, tasks: Dict[int, "asyncio.Task[Any]"],
                     results: List[Optional[FanOutResult]], items: Sequence[Any],
                     on_child: Optional[ChildFn]) -> None:
        """收尾：取消所有没跑完的任务并等它们真的退出（不留 pending task）。

        两条纪律：
        1. ``cancel()`` 之后一定要 ``gather(..., return_exceptions=True)`` —— 只 cancel
           不 await，``asyncio.all_tasks()`` 里会留下"正在取消中"的任务；
        2. 没交出结果的子（被取消）在这里补一条 ``cancelled`` 并顺手 ``requeue``。
        """
        if tasks:
            for task in tasks.values():
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks.values(), return_exceptions=True)
        for index, task in tasks.items():
            if results[index] is not None:
                continue
            intent_id = intent_id_of(items[index], fallback=f"#{index}")
            reason = self._stop_reason(None) or "cancelled_by_parent"
            if task.cancelled():
                try:
                    await self._release(intent_id, "requeue")
                except BaseException:  # noqa: BLE001 清理路径不许被二次取消打断
                    pass
                results[index] = self._record(
                    FanOutResult(intent_id, CANCELLED, error=reason))
            else:
                exc = task.exception()
                results[index] = self._record(FanOutResult(
                    intent_id, FAILED,
                    error=f"{type(exc).__name__}: {exc}"[:300] if exc else "unknown"))
            self._completed.append(index)
            try:
                await self._after_child(results[index], on_child)
            except BaseException:  # noqa: BLE001
                pass

    def _ordered(self, results: Sequence[Optional[FanOutResult]]) -> List[FanOutResult]:
        """按 ``retain_order`` 决定输出顺序（默认 == 输入顺序）。"""
        settled = [(index, item) for index, item in enumerate(results) if item is not None]
        if not self.config.retain_order:
            rank = {index: pos for pos, index in enumerate(self._completed)}
            settled.sort(key=lambda pair: rank.get(pair[0], len(rank)))
        return [item for _, item in settled]


def _tokens_of(value: Any) -> int:
    """从 execute 的返回值里取 token 用量（``tokens`` / ``usage.total_tokens``）。"""
    if isinstance(value, dict):
        raw = value.get("tokens")
        if raw is None:
            usage = value.get("usage")
            if isinstance(usage, dict):
                raw = usage.get("total_tokens") or usage.get("totalTokens")
        try:
            return max(0, int(raw or 0))
        except (TypeError, ValueError):
            return 0
    raw = getattr(value, "tokens", None)
    try:
        return max(0, int(raw or 0))
    except (TypeError, ValueError):
        return 0


__all__ = [
    "CANCELLED",
    "DEFAULT_ABORT_AFTER_FAILURES",
    "DEFAULT_INTENT_TIMEOUT_S",
    "DEFAULT_MAX_CONCURRENCY",
    "DEFAULT_TASK_GRACE_S",
    "DONE",
    "FAILED",
    "FanOutConfig",
    "FanOutResult",
    "FanOutRunner",
    "LEASE_LOST",
    "MAX_CONCURRENCY",
    "MIN_CONCURRENCY",
    "SKIPPED_DUP",
    "STATUSES",
    "TIMEOUT",
]
