"""B2 意图级并行的**写入语义层**：一个任务内 N 个意图共享什么、分到什么、怎么写。

四条语义（项目负责人拍板，本模块是它们在代码里的唯一落点）
============================================================
1. **``user_intent`` 任务级共享**：一个任务内所有意图共用**同一份** ``user_intent``。
   任务层取一次（:func:`shared_user_intent`）→ 原样传给每个子意图；
   **不按意图复制，也不许子意图各自改写**（子意图自己的 ``summary`` 只是它那一格的
   标签，不是任务意图）。语义落点：:func:`shared_user_intent` +
   :attr:`IntentPlan.user_intent`（service.step_many 用同一份字符串喂所有子）。
2. **预算固定份额 B/N，各 worker 独立计数**：B = 任务剩余预算，N = 本次并行度。
   :func:`budget_shares` 做整数除法切 B（余数给最后一个 worker，总量不超 B）；
   :class:`WorkerBudget` 每个 worker 各记各的账，用超**自己的**份额就停自己
   （:meth:`WorkerBudget.spend` 返回 ``False``），**没有跨 worker 汇总回收** ——
   兄弟不会因为别人超支被牵连，也不会替别人回补。``N == 1`` 时
   ``budget_shares(B, 1) == [B]``，等价"整份 B 给唯一 worker"。
3. **写入分两类**（:data:`APPEND_OPS` / :data:`STRUCTURAL_OPS`）：
   * **追加类**（``add_evidence`` / ``add_fact`` / ``append_event`` / ``token_spend``）
     只增不改 → 允许并发；冲突（CAS/版本/租约竞争）走 ``≤3`` 次重试，
     指数退避 10/20/40ms，退避走**注入的** ``clock``（测试里不真睡）；
   * **结构类**（``add_intent`` / 状态迁移 / 领取租约 / 删除）→ **串行**：
     每任务一把 ``asyncio.Lock``（:class:`TaskLockRegistry`），
     同 task 串行、跨 task 并行（**不是**全局锁）。
4. **降级不抛**：图不可用 / 锁拿不到 / 预算耗尽 → 返回 ``degraded`` 原因 + 记事件，
   调用方（worker）照旧继续跑任务。

为什么 1 和 2 住在同一个模块：它们回答的是同一个问题 ——"一个任务内的 N 个意图
**分摊**什么"。共享一份任务意图、切分一份任务预算，两处各写一份迟早对不上。

为什么结构类必须串行、追加类必须能并发
======================================
探索图（``app/runtime/exploration.py``）本身是**同步**的：单个方法调用是原子的，
但"读状态 → 决定 → 写状态"这类**多步**结构序列一旦在 ``await`` 处被切开，两个 worker
就会各自基于同一份旧状态各写一次（同一个节点被迁两次 = 库里的状态跳了一格，
审计里出现两条互相矛盾的迁移）。所以结构类是"锁内整段"(
:meth:`IntentWriter.structural`)，冲突的一方**必须**走 ``requeue``
（:class:`ClaimOutcome.requeue`）：意图是资产，抢不到只是"这轮没轮到我"，
不是"这个意图没了"。追加类相反 —— 少写一条证据比阻塞 N 个 worker 更贵，
所以它只做 CAS 重试，重试耗尽就降级（``ok=False`` + ``degraded``），绝不抛。

``exploration.py`` 里有什么（2026-12-14 读代码确认的字段名）
==========================================================
* ``add_intent(payload, priority=0, anchors=None, origin="planner") -> int``：
  返回的 int 就是图的**节点序列号**（``ExplorationGraph._seq`` 的下一个值）。
  探索图**没有**公开的 ``version`` 属性；图的版本 == ``_seq``（== 当前最大节点 id），
  所以"两次 add_intent 版本 +2"在数据上等价于"节点序列 +2"。
  逐节点版本是 ``GraphNode.content_version``（每成功迁一次状态 +1）。
  :func:`graph_version` 按 ``version`` → ``_seq`` → 最大节点 id 探测，兼容别的图实现。
* ``claim_intent(intent_id, owner, lease_seconds=None, force=False) -> ClaimResult``
  （``.claimed`` / ``.reason`` / ``.fencing_token``）；抢不到返回
  ``claimed=False, reason="lease_held"``，**不抛**。
* ``release_lease(intent_id, owner=None, outcome="requeue") -> dict``：
  ``queued→requeued`` 的正式出口；状态不是 ``running`` 时抛 ``IllegalIntentTransition``，
  owner 不匹配时抛 ``LeaseConflict``。
* ``token_spend(usage, intent_id=None, session=None, worker="")`` 记账、超预算抛
  ``TokenBudgetExceeded``；``add_fact(intent_id, payload, rel=...)`` 追加事实。
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

# ``fanout._tokens_of`` 是"子结果 → token 用量"的唯一口径（``tokens`` /
# ``usage.total_tokens``）。同包内复用而不是各写一份：口径分叉会让预算账对不上。
from reference.legacy_runtime.fanout import _tokens_of as tokens_of

logger = logging.getLogger(__name__)

#: 追加类写法的冲突重试预算：重试 **3** 次 → 最多 4 次调用，退避 10/20/40ms。
DEFAULT_CAS_RETRIES = 3
MAX_CAS_RETRIES = 8
DEFAULT_BACKOFF_BASE_S = 0.01
BACKOFF_CAP_S = 1.0

#: 结构类写的锁等待上限；拿不到锁只降级，不排队到天荒地老。
DEFAULT_LOCK_TIMEOUT_S = 5.0
DEFAULT_MAX_TASK_LOCKS = 512

#: worker 默认的任务意图（``RUNTIME_USER_INTENT`` 的默认值，与 worker.py 逐字一致）。
DEFAULT_USER_INTENT = "按树前沿验证；优先产出可复现证据；未完成目标不要停"

APPEND = "append"
STRUCTURAL = "structural"

#: 追加类：只增不改，允许并发 + CAS 重试。
APPEND_OPS = frozenset({"add_evidence", "add_graph_evidence", "add_fact",
                        "append_event", "token_spend"})
#: 结构类：状态机/拓扑/租约，必须串行（同 task）。
STRUCTURAL_OPS = frozenset({"add_intent", "claim", "release", "set_state", "delete"})

#: 结构序列的终局（穷举）：``ok`` 写成功；``requeue`` 意图回队列（不是失败）；
#: ``degraded`` 没写成但原因可见。
OUTCOME_OK = "ok"
OUTCOME_REQUEUE = "requeue"
OUTCOME_DEGRADED = "degraded"

#: 子意图报出来的"停止"决定；只有**全部**成功子一致时聚合层才上报（见 aggregate）。
STOP_DECISIONS = frozenset({"blocked", "ready_to_report"})

#: 冲突判据（CAS/版本/租约竞争）。命中才重试；其余异常重试也没用，直接降级。
_CONFLICT_HINTS = ("conflict", "cas", "stale", "version", "fencing", "race", "optimistic")


# ---------------------------------------------------------------- 基础设施


class Clock:
    """退避时钟：真实现就是 ``asyncio.sleep``；测试注入 :class:`RecordingClock`。

    退避一定要走时钟而不是硬 ``asyncio.sleep`` —— 否则"重试 3 次"会让单测真的等
    70ms×N，而那 70ms 恰恰是测试最没耐心的地方。
    """

    def now(self) -> float:
        return time.monotonic()

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(max(0.0, float(seconds)))


class RecordingClock(Clock):
    """测试时钟：只记录退避、不真睡；``sleep(0)`` 仍让出一次事件循环（保证真交错）。"""

    def __init__(self) -> None:
        self.slept: List[float] = []
        self._now = 0.0

    def now(self) -> float:
        return self._now

    async def sleep(self, seconds: float) -> None:
        self.slept.append(round(max(0.0, float(seconds)), 6))
        self._now += max(0.0, float(seconds))
        await asyncio.sleep(0)

    @property
    def total_slept(self) -> float:
        return round(sum(self.slept), 6)


async def _maybe_await(value: Any) -> Any:
    """鸭子类型调用：同步实现原样返回，awaitable 才 await。"""
    if inspect.isawaitable(value):
        return await value
    return value


def _state_text(node: Any) -> str:
    """节点状态 → 小写字符串（``IntentState.RUNNING`` 与 ``"running"`` 都认）。"""
    state = getattr(node, "state", None)
    if state is None:
        return ""
    value = getattr(state, "value", state)
    return str(value or "").strip().lower()


def _is_conflict(exc: BaseException) -> bool:
    """这个异常算不算"抢输了"（CAS/版本/租约竞争）→ 值得重试。

    ``TokenBudgetExceeded`` / ``IllegalIntentTransition`` 这类**语义**拒绝不算冲突：
    重试只会把同一条拒绝重复 3 次，还多花 70ms。
    """
    name = type(exc).__name__.lower()
    text = f"{name} {exc}".lower()
    return any(hint in text for hint in _CONFLICT_HINTS)


def write_kind(op: Any) -> str:
    """一次写属于哪一类：``append`` / ``structural`` / 空串（未知，按追加类保守处理）。"""
    name = str(op or "").strip().lower()
    if name in STRUCTURAL_OPS:
        return STRUCTURAL
    if name in APPEND_OPS:
        return APPEND
    return ""


def graph_version(graph: Any) -> int:
    """图的版本号：``version`` → ``_seq`` → 最大节点 id（探索图走中间那条）。

    先读代码确认字段名（见模块 docstring）：``ExplorationGraph`` 没有公开 ``version``，
    它的版本就是节点序列 ``_seq`` —— ``add_intent`` 返回的 int 正是它的下一个值。
    所以"追加两个意图后版本恰好 +2"在这张图上可以直接断言。
    """
    for name in ("version", "_seq"):
        value = getattr(graph, name, None)
        if isinstance(value, int) and not isinstance(value, bool):
            return int(value)
    nodes = getattr(graph, "_nodes", None)
    if isinstance(nodes, Mapping) and nodes:
        try:
            return max(int(key) for key in nodes)
        except (TypeError, ValueError):
            return 0
    return 0


def shared_user_intent(base: str = "", hint: str = "") -> str:
    """任务级 ``user_intent``：**只算一次**，整轮 N 个意图共用这一份。

    与 worker 改动前的表达式逐字一致（``base + "\\n" + hint``），只是把它提成一个
    有名字的函数：这行字符串属于**任务**，不属于任何一个意图。
    """
    text = str(base if base is not None else DEFAULT_USER_INTENT)
    tail = str(hint or "").strip()
    return f"{text}\n{tail}" if tail else text


# ---------------------------------------------------------------- 预算份额


def budget_shares(total: Any, workers: Any) -> List[int]:
    """B → N 份固定份额：整数除法，余数给**最后一个** worker（总量不超 B）。

    ``N == 1`` 时返回 ``[B]``（整份预算给唯一 worker，与串行语义等价）；
    ``B < N`` 时前面几位是 0（真的没预算可分，不是"随便给点"）。
    """
    amount = max(0, int(total or 0))
    count = max(1, int(workers or 1))
    share, remainder = divmod(amount, count)
    shares = [share] * count
    if remainder:
        shares[-1] += remainder
    return shares


def child_budget(budget: Mapping[str, Any] | None, share: Any) -> Dict[str, Any]:
    """把一个 worker 的份额写进 ``step`` 的 budget；``steps``/``seconds`` 原样保留。"""
    out = dict(budget or {})
    if share is None:
        return out
    value = max(0, int(share))
    out["tokens"] = value
    out["max_tokens"] = value
    return out


class WorkerBudget:
    """**一个** worker 的固定份额：独立计数，用超自己的份额就停自己。

    刻意不提供"从兄弟那里借额度"的入口：需求明确要求各 worker 独立计数、
    不做跨 worker 汇总回收。``spend`` 一旦见过超支就把 ``blocked`` 钉住 ——
    后面的调用即使金额很小也继续返回 ``False``，否则"停自己"会被下一笔 0 token
    的调用悄悄解开。
    """

    def __init__(self, share: Any, *, key: str = "") -> None:
        self.key = str(key or "")
        self.share = max(0, int(share or 0))
        self.spent = 0
        self.overspent = False
        self.blocked = False

    def spend(self, tokens: Any) -> bool:
        """记一笔用量；返回 ``False`` = 已用超自己的份额 → 调用方停这个 worker。"""
        amount = max(0, int(tokens or 0))
        self.spent += amount
        if self.spent > self.share:
            self.overspent = True
            self.blocked = True
            return False
        return not self.blocked

    def allows(self) -> bool:
        return not self.blocked

    def remaining(self) -> int:
        return max(0, self.share - self.spent)

    def report(self) -> Dict[str, Any]:
        return {"key": self.key, "share": int(self.share), "spent": int(self.spent),
                "remaining": int(self.remaining()), "overspent": bool(self.overspent),
                "blocked": bool(self.blocked)}


class BudgetBook:
    """N 个 worker 的份额账：按意图 id 分格，各记各的（不做跨格汇总）。"""

    def __init__(self, shares: Mapping[Any, Any] | None = None) -> None:
        self._budgets: Dict[str, WorkerBudget] = {
            str(key): WorkerBudget(value, key=str(key))
            for key, value in dict(shares or {}).items()
        }

    def budget(self, key: Any) -> Optional[WorkerBudget]:
        return self._budgets.get(str(key))

    def book(self, key: Any, tokens: Any) -> bool:
        """记一笔；``True`` = 还在份额内，``False`` = 这个 worker 已超支（停它自己）。"""
        budget = self.budget(key)
        if budget is None:
            return True
        return budget.spend(tokens)

    def oversized(self) -> List[str]:
        return [key for key, budget in self._budgets.items() if budget.overspent]

    def report(self) -> Dict[str, Any]:
        budgets = [self._budgets[key].report() for key in sorted(self._budgets)]
        return {
            "workers": len(budgets),
            "shares": {item["key"]: item["share"] for item in budgets},
            "spent": {item["key"]: item["spent"] for item in budgets},
            "over": self.oversized(),
            "total_share": sum(item["share"] for item in budgets),
            "total_spent": sum(item["spent"] for item in budgets),
        }


# ---------------------------------------------------------------- per-task 锁


class TaskLockRegistry:
    """每任务一把 ``asyncio.Lock``：同 task 串行、跨 task 并行（不是全局锁）。

    为什么键是 task 而不是"全局一把"：结构类写的竞争只发生在**同一个图**上
    （``service._graph_for`` 是一任务一图）；用全局锁会把"任务 A 的状态迁移"变成
    "任务 B 也得排队"，那是把并行度从 N 变成 1 的另一种写法。

    ``lock_for`` 在锁表过大时顺手清掉**没被持有**的锁：任务跑完不主动回收也不会
    无限涨（正在持有的锁绝不清，那会把串行语义清掉）。
    """

    def __init__(self, factory: Callable[[], asyncio.Lock] | None = None,
                 *, max_locks: int = DEFAULT_MAX_TASK_LOCKS) -> None:
        self._locks: Dict[str, asyncio.Lock] = {}
        self._factory = factory or asyncio.Lock
        self.max_locks = max(1, int(max_locks))

    def lock_for(self, task_id: Any) -> asyncio.Lock:
        key = str(task_id or "")
        lock = self._locks.get(key)
        if lock is None:
            if len(self._locks) >= self.max_locks:
                self._prune()
            lock = self._factory()
            self._locks[key] = lock
        return lock

    def _prune(self) -> int:
        stale = [key for key, lock in self._locks.items() if not lock.locked()]
        for key in stale:
            self._locks.pop(key, None)
        return len(stale)

    def forget(self, task_id: Any) -> None:
        key = str(task_id or "")
        lock = self._locks.get(key)
        if lock is not None and not lock.locked():
            self._locks.pop(key, None)

    def held(self) -> List[str]:
        return [key for key, lock in sorted(self._locks.items()) if lock.locked()]

    def size(self) -> int:
        return len(self._locks)


# ---------------------------------------------------------------- 结局类型


@dataclass
class AppendOutcome:
    """追加类写的结局：``ok`` + 实际调用次数 + （失败时）可读原因。"""

    op: str
    ok: bool = False
    attempts: int = 0
    value: Any = None
    error: str = ""
    degraded: str = ""

    def as_dict(self) -> Dict[str, Any]:
        return {"op": self.op, "ok": bool(self.ok), "attempts": int(self.attempts),
                "error": self.error, "degraded": self.degraded}


@dataclass
class StructuralOutcome:
    """结构类写的结局：``wrote`` 区分"写成功"与"按规则没写"（跳过/抢不到）。

    ``intent_id`` 只在"新建意图"时有意义（``add_intent`` 的返回值 = 新节点 id）。
    """

    op: str
    ok: bool = False
    wrote: bool = False
    value: Any = None
    reason: str = ""
    degraded: str = ""
    skipped: bool = False
    intent_id: str = ""

    @property
    def outcome(self) -> str:
        if self.wrote:
            return OUTCOME_OK
        return OUTCOME_DEGRADED if self.degraded else OUTCOME_REQUEUE

    def as_dict(self) -> Dict[str, Any]:
        return {"op": self.op, "ok": bool(self.ok), "wrote": bool(self.wrote),
                "reason": self.reason, "degraded": self.degraded,
                "intent_id": self.intent_id, "outcome": self.outcome}


@dataclass
class ClaimOutcome:
    """抢执行权的结局：``ok`` 抢到 / ``requeue`` 抢不到（意图回队列，不是失败）。

    ``claimed`` 属性专门给 ``FanOutRunner`` 用（它读 ``getattr(out, "claimed", out)``）；
    ``released`` 说明这次 requeue 有没有真写库 —— 抢输的一方**不该**写库
    （那是赢家的节点），所以通常是 ``False``：库里的状态因此**只变一次**。
    """

    ok: bool = False
    requeue: bool = False
    intent_id: str = ""
    owner: str = ""
    reason: str = ""
    fencing: int = 0
    released: bool = False
    degraded: str = ""

    @property
    def claimed(self) -> bool:
        return bool(self.ok)

    def __bool__(self) -> bool:
        return bool(self.ok)

    @property
    def outcome(self) -> str:
        if self.ok:
            return OUTCOME_OK
        return OUTCOME_DEGRADED if self.degraded else OUTCOME_REQUEUE

    def as_dict(self) -> Dict[str, Any]:
        return {"ok": bool(self.ok), "requeue": bool(self.requeue),
                "intent_id": self.intent_id, "owner": self.owner,
                "reason": self.reason, "fencing": int(self.fencing),
                "released": bool(self.released), "degraded": self.degraded,
                "outcome": self.outcome}


class _SkipWrite(Exception):
    """内部信号：这次结构写"按规则不该写"（不是持有者/状态已变）—— 不算失败。"""


# ---------------------------------------------------------------- 写入器


class IntentWriter:
    """图的写入门面：追加类 → CAS 重试；结构类 → per-task 锁内串行。

    所有方法都返回结局对象，**不抛**（图/锁/客户端缺什么都在结局里说清楚），
    调用方（``service.step_many`` / worker / 测试）只需要看 ``ok`` / ``requeue`` /
    ``degraded``。
    """

    def __init__(self, graph: Any = None, *, client: Any = None,
                 config: Any = None, clock: Clock | None = None,
                 locks: TaskLockRegistry | None = None,
                 lock_timeout_s: float | None = None) -> None:
        self.graph = graph
        self.client = client
        self.config = config
        self.clock = clock or Clock()
        self.locks = locks or TaskLockRegistry()
        self.lock_timeout_s = float(lock_timeout_s if lock_timeout_s is not None
                                    else getattr(config, "lock_timeout_s", 0) or
                                    DEFAULT_LOCK_TIMEOUT_S)
        retries = getattr(config, "cas_retries", DEFAULT_CAS_RETRIES)
        self.cas_retries = max(0, min(MAX_CAS_RETRIES, int(retries)))
        base = getattr(config, "backoff_base_s", DEFAULT_BACKOFF_BASE_S)
        self.backoff_base_s = max(0.0, float(base))
        self.appends = 0
        self.structurals = 0
        self.requeues = 0
        self._version = 0
        self._degraded: List[str] = []

    # -------------------------------------------------------- 状态
    @property
    def version(self) -> int:
        """本写入器成功完成的结构写次数（每写成功一次 +1）。"""
        return int(self._version)

    def degraded(self) -> List[str]:
        """降级原因（去重保序，最多 8 条：事件只该记摘要，不该记成日志流）。"""
        seen: List[str] = []
        for item in self._degraded:
            if item not in seen:
                seen.append(item)
        return seen[:8]

    def _note(self, reason: str) -> None:
        if not reason:
            return
        self._degraded.append(str(reason))
        if len(self._degraded) > 64:
            del self._degraded[:-32]

    def _backoff(self, attempt: int) -> float:
        """第 ``attempt`` 次重试前的退避：base × 2^n（10/20/40ms 量级），封顶 1s。"""
        return min(BACKOFF_CAP_S, self.backoff_base_s * (2.0 ** max(0, int(attempt))))

    def _peek(self, intent_id: Any) -> Any:
        """只读当前节点（拿不到就 None：结构写的守卫不该把"图没这节点"变成异常）。"""
        getter = getattr(self.graph, "get_intent", None)
        if not callable(getter):
            return None
        try:
            return getter(intent_id)
        except Exception:  # noqa: BLE001 节点不存在 → 当作"无可写"
            return None

    async def _report(self, task_id: Any, kind: str, payload: Dict[str, Any]) -> None:
        """降级事件（尽力而为）：审计要看得见原因，但不能因为写审计失败再降一级。"""
        append = getattr(self.client, "append_event", None)
        if not callable(append):
            return
        try:
            await _maybe_await(append(str(task_id or ""), str(kind), dict(payload)))
        except Exception as exc:  # noqa: BLE001
            logger.debug("intent_parallel event %s failed: %s", kind, exc)

    # -------------------------------------------------------- 追加类
    async def append(self, op: str, call: Callable[[], Any], *,
                     task_id: Any = "") -> AppendOutcome:
        """追加类写：冲突（CAS/版本/租约）重试 ``cas_retries`` 次，其余异常直接降级。

        ``attempts`` 是**实际调用次数**（1 = 一次成功；最多 ``cas_retries + 1``）。
        """
        limit = self.cas_retries + 1
        last_error = ""
        attempt = 0
        while attempt < limit:
            attempt += 1
            try:
                value = await _maybe_await(call())
            except Exception as exc:  # noqa: BLE001 追加失败不能把并行轮炸掉
                last_error = f"{type(exc).__name__}: {exc}"[:300]
                conflict = _is_conflict(exc)
                if not conflict or attempt >= limit:
                    degraded = f"{op}:{'conflict_exhausted' if conflict else type(exc).__name__}"
                    self._note(degraded)
                    logger.warning("intent_parallel append %s failed after %s attempt(s): %s",
                                   op, attempt, last_error)
                    await self._report(task_id, "intent_parallel_degraded", {
                        "op": str(op), "kind": APPEND, "attempts": attempt,
                        "reason": degraded, "error": last_error})
                    return AppendOutcome(op=str(op), ok=False, attempts=attempt,
                                         error=last_error, degraded=degraded)
                backoff = self._backoff(attempt - 1)
                logger.debug("intent_parallel append %s conflict, retry in %.3fs: %s",
                             op, backoff, last_error)
                await self.clock.sleep(backoff)
                continue
            self.appends += 1
            return AppendOutcome(op=str(op), ok=True, attempts=attempt, value=value)
        return AppendOutcome(op=str(op), ok=False, attempts=attempt, error=last_error)

    def _client_call(self, name: str, *args: Any, **kwargs: Any) -> Callable[[], Any]:
        def _call() -> Any:
            method = getattr(self.client, name, None)
            if not callable(method):
                raise AttributeError(f"client has no {name}()")
            return method(*args, **kwargs)
        return _call

    async def append_event(self, task_id: Any, kind: str, payload: Any = None, *,
                           op: str = "append_event") -> AppendOutcome:
        """事件追加（只增不改，允许并发）。"""
        return await self.append(op, self._client_call("append_event", str(task_id),
                                                       str(kind), payload or {}),
                                 task_id=task_id)

    async def add_evidence(self, task_id: Any, evidence_type: str, source: str,
                           summary: str, payload: Any = None, *, op: str = "add_evidence"
                           ) -> AppendOutcome:
        """任务证据追加（backend 证据行；同一份证据的去重归 ``fanout_merge``）。"""
        return await self.append(op, self._client_call(
            "add_evidence", str(task_id), str(evidence_type), str(source),
            str(summary), payload if isinstance(payload, Mapping) else {}), task_id=task_id)

    async def add_graph_evidence(self, attempt_id: Any, payload: Any = None,
                                 *, task_id: Any = "",
                                 op: str = "add_graph_evidence") -> AppendOutcome:
        """图里的证据节点（``attempt --evidence--> evidence``）：只增不改。"""
        def _call() -> Any:
            method = getattr(self.graph, "add_evidence", None)
            if not callable(method):
                raise AttributeError("graph has no add_evidence()")
            return method(attempt_id, payload or {})
        return await self.append(op, _call, task_id=task_id)

    async def add_fact(self, *args: Any, task_id: Any = "", op: str = "add_fact",
                       **kwargs: Any) -> AppendOutcome:
        """图里的事实节点（``add_fact(intent_id, payload)`` / ``add_fact(payload)`` 都认）。"""
        def _call() -> Any:
            method = getattr(self.graph, "add_fact", None)
            if not callable(method):
                raise AttributeError("graph has no add_fact()")
            return method(*args, **kwargs)
        return await self.append(op, _call, task_id=task_id)

    async def spend_tokens(self, amount: Any, intent_id: Any = None, *,
                           task_id: Any = "", op: str = "token_spend",
                           **kwargs: Any) -> AppendOutcome:
        """token 记账（按意图）：``TokenBudgetExceeded`` 不是冲突 → 不重试、只降级。"""
        def _call() -> Any:
            method = getattr(self.graph, "token_spend", None)
            if not callable(method):
                raise AttributeError("graph has no token_spend()")
            if intent_id is None:
                return method(amount, **kwargs)
            return method(amount, intent_id=intent_id, **kwargs)
        return await self.append(op, _call, task_id=task_id)

    # -------------------------------------------------------- 结构类
    async def _acquire(self, task_id: Any) -> Tuple[Optional[asyncio.Lock], str]:
        """拿 per-task 锁；拿不到返回 ``(None, reason)`` —— 不抛、不无限等。"""
        try:
            lock = self.locks.lock_for(task_id)
        except Exception as exc:  # noqa: BLE001 锁表坏掉 → 降级，不是崩溃
            return None, f"lock_unavailable: {type(exc).__name__}: {exc}"[:200]
        try:
            await asyncio.wait_for(lock.acquire(), timeout=self.lock_timeout_s)
        except asyncio.TimeoutError:
            return None, f"lock_timeout: {self.lock_timeout_s:.3f}s"
        except Exception as exc:  # noqa: BLE001
            return None, f"lock_unavailable: {type(exc).__name__}: {exc}"[:200]
        return lock, ""

    async def structural(self, op: str, call: Callable[[], Any], *,
                         task_id: Any = "") -> StructuralOutcome:
        """结构类写：per-task 锁内整段串行；冲突/状态拒绝都返回结局而不是抛。"""
        lock, reason = await self._acquire(task_id)
        if lock is None:
            self._note(f"{op}:{reason}")
            await self._report(task_id, "intent_parallel_degraded", {
                "op": str(op), "kind": STRUCTURAL, "reason": reason})
            return StructuralOutcome(op=str(op), degraded=reason, reason=reason)
        try:
            value = await _maybe_await(call())
        except _SkipWrite as exc:
            return StructuralOutcome(op=str(op), skipped=True, reason=str(exc)[:200])
        except Exception as exc:  # noqa: BLE001 结构写失败只降级
            text = f"{type(exc).__name__}: {exc}"[:300]
            degraded = "" if _is_conflict(exc) else f"{op}:{type(exc).__name__}"
            if degraded:
                self._note(degraded)
            logger.warning("intent_parallel structural %s failed (task=%s): %s",
                           op, task_id or "-", text)
            return StructuralOutcome(op=str(op), ok=False, reason=text,
                                     degraded=degraded)
        finally:
            lock.release()
        self.structurals += 1
        self._version += 1
        return StructuralOutcome(op=str(op), ok=True, wrote=True, value=value,
                                 reason="written")

    async def add_intent(self, task_id: Any, payload: Any = None, *, priority: int = 0,
                         anchors: Any = None, origin: str = "runtime") -> StructuralOutcome:
        """追加意图节点（结构类：同 task 串行，跨 task 并行）；``intent_id`` = 新节点 id。"""
        def _call() -> Any:
            method = getattr(self.graph, "add_intent", None)
            if not callable(method):
                raise AttributeError("graph has no add_intent()")
            return method(payload or {}, priority=int(priority), anchors=anchors,
                          origin=str(origin))
        out = await self.structural("add_intent", _call, task_id=task_id)
        if out.wrote and out.value is not None:
            out.intent_id = str(out.value)
        return out

    async def claim(self, task_id: Any, intent_id: Any, worker: str, *,
                    lease_seconds: float | None = None) -> ClaimOutcome:
        """抢执行权（结构类）：抢到 = ``ok``；抢不到 = ``requeue``，**不写库**。

        为什么抢输的一方不调 ``release_lease``：那个节点现在属于赢家，
        替它释放等于把赢家的状态改回 ``queued`` —— 库里就会出现两次状态变化。
        所以"回队列"在这里的语义是"我这轮不去碰它"（``released=False``），
        意图留在赢家手里继续跑，这正是 ``release_lease(outcome="requeue")`` 想表达的
        那个结果，只是**不需要**再写一次。
        """
        if self.graph is None:
            return ClaimOutcome(ok=False, requeue=True, intent_id=str(intent_id),
                                owner=str(worker), reason="graph_unavailable",
                                degraded="graph_unavailable")
        out = await self.structural(
            "claim",
            lambda: self.graph.claim_intent(intent_id, worker,
                                            lease_seconds=lease_seconds),
            task_id=task_id)
        if out.wrote:
            result = out.value
            claimed = bool(getattr(result, "claimed", True))
            reason = str(getattr(result, "reason", "") or "")
            if claimed:
                return ClaimOutcome(ok=True, intent_id=str(intent_id), owner=str(worker),
                                    reason=reason or "claimed",
                                    fencing=int(getattr(result, "fencing_token", 0) or 0))
            self.requeues += 1
            released = await self.requeue(task_id, intent_id, worker, reason=reason)
            return ClaimOutcome(ok=False, requeue=True, intent_id=str(intent_id),
                                owner=str(worker), reason=reason or "lease_held",
                                released=bool(released.wrote))
        reason = str(out.degraded or out.reason or "claim_failed")
        self.requeues += 1
        return ClaimOutcome(ok=False, requeue=True, intent_id=str(intent_id),
                            owner=str(worker), reason=reason, degraded=out.degraded)

    async def requeue(self, task_id: Any, intent_id: Any, worker: str, *,
                      reason: str = "") -> StructuralOutcome:
        """把**自己持有**的意图放回队列；不是持有者就跳过（``skipped``，不写库）。

        ``release_lease(outcome="requeue")`` 是正式出口；``skipped`` 是它的等价路径：
        节点已经不在我手里（或已终局），再写一次只会多出一条矛盾迁移。
        """
        if self.graph is None:
            return StructuralOutcome(op="release", degraded="graph_unavailable")

        def _call() -> Any:
            node = self._peek(intent_id)
            if node is None or _state_text(node) != "running":
                raise _SkipWrite(f"not_running:{_state_text(node) or 'unknown'}")
            owner = str(getattr(node, "owner", "") or "")
            if owner != str(worker):
                raise _SkipWrite(f"not_owner:{owner or 'none'}")
            method = getattr(self.graph, "release_lease", None)
            if not callable(method):
                raise AttributeError("graph has no release_lease()")
            return method(intent_id, owner=str(worker), outcome="requeue")

        out = await self.structural("release", _call, task_id=task_id)
        if out.skipped or out.wrote:
            self.requeues += 1
        return out

    async def set_state(self, task_id: Any, intent_id: Any, state: Any, *,
                        reason: str = "") -> StructuralOutcome:
        """状态迁移（结构类）。"""
        def _call() -> Any:
            method = getattr(self.graph, "set_intent_state", None)
            if not callable(method):
                raise AttributeError("graph has no set_intent_state()")
            return method(intent_id, state, reason)
        return await self.structural("set_state", _call, task_id=task_id)

    async def delete(self, task_id: Any, intent_id: Any, *, reason: str = ""
                     ) -> StructuralOutcome:
        """删除/取消意图（结构类；``cancel_intent`` 是探索图的正式删除出口）。"""
        def _call() -> Any:
            method = getattr(self.graph, "cancel_intent", None)
            if not callable(method):
                raise AttributeError("graph has no cancel_intent()")
            return method(intent_id, reason)
        return await self.structural("delete", _call, task_id=task_id)

    def stats(self) -> Dict[str, Any]:
        """本写入器的账面：追加/结构成功次数、requeue 次数、结构版本、降级原因。"""
        held = getattr(self.locks, "held", None)
        try:
            locks_held = list(held()) if callable(held) else []
        except Exception:  # noqa: BLE001 锁表自述坏掉不该让 stats 抛
            locks_held = []
        return {"appends": int(self.appends), "structurals": int(self.structurals),
                "requeues": int(self.requeues), "version": int(self._version),
                "locks_held": locks_held,
                "degraded": self.degraded()}


# ---------------------------------------------------------------- 串行化图门面


class SerializedGraph:
    """给 ``FanOutRunner`` / ``fanout_merge`` 用的图门面：结构类串行、追加类重试。

    ``FanOutRunner`` 只碰两个结构方法（``claim_intent`` / ``release_lease``），
    ``merge_results`` 只碰两个追加方法（``token_spend`` / ``add_fact``）。
    这两类写入的区别（锁 vs 重试）在 ``IntentWriter`` 里，所以 runner/merge 拿到的
    不是裸图，而是这个门面 —— 否则"结构类串行"只是写在文档里的一句话。

    其余属性（``frontier`` / ``get_intent`` / ``stats`` …）走 ``__getattr__`` 原样转发，
    读路径不受影响。
    """

    def __init__(self, graph: Any, writer: IntentWriter, *, task_id: str = "") -> None:
        self.graph = graph
        self.writer = writer
        self.task_id = str(task_id or "")

    # -- 结构类（串行）
    async def claim_intent(self, intent_id: Any, owner: str,
                           lease_seconds: float | None = None, **_: Any) -> ClaimOutcome:
        return await self.writer.claim(self.task_id, intent_id, str(owner),
                                       lease_seconds=lease_seconds)

    async def release_lease(self, intent_id: Any, owner: str | None = None,
                            outcome: str = "requeue") -> StructuralOutcome:
        worker = str(owner or "")
        if str(outcome) == "requeue":
            return await self.writer.requeue(self.task_id, intent_id, worker,
                                             reason="release_lease:requeue")
        if str(outcome) not in ("done", "stale", "blocked"):
            return await self.writer.requeue(self.task_id, intent_id, worker,
                                             reason=str(outcome))

        def _call() -> Any:
            method = getattr(self.graph, "release_lease", None)
            if not callable(method):
                raise AttributeError("graph has no release_lease()")
            return method(intent_id, owner=(worker or None), outcome=str(outcome))

        return await self.writer.structural("release", _call, task_id=self.task_id)

    async def add_intent(self, payload: Any = None, priority: int = 0,
                         anchors: Any = None, origin: str = "planner"
                         ) -> StructuralOutcome:
        return await self.writer.add_intent(self.task_id, payload, priority=priority,
                                            anchors=anchors, origin=origin)

    # -- 追加类（并发 + CAS 重试）
    async def token_spend(self, usage: Any, intent_id: Any = None,
                          **kwargs: Any) -> AppendOutcome:
        return await self.writer.spend_tokens(usage, intent_id,
                                              task_id=self.task_id, **kwargs)

    async def add_fact(self, *args: Any, **kwargs: Any) -> AppendOutcome:
        return await self.writer.add_fact(*args, task_id=self.task_id, **kwargs)

    async def add_evidence(self, *args: Any, **kwargs: Any) -> AppendOutcome:
        """图证据（``add_evidence(attempt_id, payload)``）：追加类。"""
        payload = args[1] if len(args) > 1 else kwargs.get("payload")
        return await self.writer.add_graph_evidence(
            args[0] if args else kwargs.get("attempt_id"), payload)

    def __getattr__(self, name: str) -> Any:
        # 只读路径（frontier/get_intent/stats/...）原样转发；注意 __getattr__ 只在
        # 正常属性查找失败时触发，所以 graph/writer 不会打到这里。
        return getattr(self.graph, name)


# ---------------------------------------------------------------- 一轮的计划


@dataclass
class IntentPlan:
    """本 tick 的执行计划：串行还是并行、并行跑哪些意图、每人分多少、共享哪份意图。

    ``serial=True`` 的三种来源必须分清（决定调用方是否退化）：
    * ``reason`` 是配置/客观原因（``fanout_disabled`` / ``concurrency_1`` /
      ``frontier_empty`` / ``frontier_single``）→ 正常走旧单步；
    * ``degraded`` 非空（图不可用/前沿取不到/预算耗尽）→ **同一个**旧单步 +
      一条降级事件（需求 6：不抛、记事件、任务继续）。
    """

    task_id: str = ""
    serial: bool = True
    reason: str = ""
    degraded: str = ""
    limit: int = 1
    frontier: List[Any] = field(default_factory=list)
    user_intent: str = ""
    budget: Dict[str, Any] = field(default_factory=dict)
    shares: List[int] = field(default_factory=list)
    remaining_tokens: int = 0
    used_tokens: int = 0

    def as_dict(self) -> Dict[str, Any]:
        return {"task_id": self.task_id, "serial": bool(self.serial),
                "reason": self.reason, "degraded": self.degraded,
                "limit": int(self.limit), "intents": len(self.frontier),
                "shares": list(self.shares),
                "remaining_tokens": int(self.remaining_tokens),
                "used_tokens": int(self.used_tokens),
                "user_intent_shared": bool(self.user_intent)}


def build_plan(*, task_id: str, graph: Any, enabled: bool = True, concurrency: int = 1,
               user_intent: str = "", budget: Mapping[str, Any] | None = None,
               remaining_tokens: int = 0, used_tokens: int = 0) -> IntentPlan:
    """组一份执行计划：开关/并发度 → frontier（上限 = 并发度）→ 每人份额 B/N。

    ``N`` 取 ``min(并发度, len(frontier))``：只跑到真的有意图的那几条，
    不为空位切预算（空位分到的份额没人花，切了就是白扣）。
    """
    plan = IntentPlan(task_id=str(task_id), user_intent=str(user_intent or ""),
                      budget=dict(budget or {}),
                      remaining_tokens=max(0, int(remaining_tokens or 0)),
                      used_tokens=max(0, int(used_tokens or 0)))
    if not enabled:
        plan.reason = "fanout_disabled"
        return plan
    limit = max(1, int(concurrency or 1))
    if limit <= 1:
        plan.reason = "concurrency_1"
        return plan
    if graph is None:
        plan.reason = "graph_unavailable"
        plan.degraded = "graph_unavailable: no exploration graph for task"
        return plan
    try:
        frontier = list(graph.frontier(limit=limit))
    except Exception as exc:  # noqa: BLE001 前沿取不到 → 降级回旧单步
        plan.reason = "frontier_unavailable"
        plan.degraded = f"frontier_unavailable: {type(exc).__name__}: {exc}"[:300]
        return plan
    if len(frontier) < 2:
        plan.reason = "frontier_empty" if not frontier else "frontier_single"
        return plan
    if plan.remaining_tokens <= 0:
        plan.reason = "budget_exhausted"
        plan.degraded = f"budget_exhausted: remaining={plan.remaining_tokens}"
        return plan
    plan.serial = False
    plan.reason = ""
    plan.frontier = frontier
    plan.limit = len(frontier)
    plan.shares = budget_shares(plan.remaining_tokens, plan.limit)
    return plan


# ---------------------------------------------------------------- 结果聚合


def _evidence_ids_of(value: Mapping[str, Any]) -> List[str]:
    ids: List[str] = [str(item) for item in (value.get("evidence_ids") or []) if item]
    observation = value.get("observation")
    if isinstance(observation, Mapping):
        ids.extend(str(item) for item in (observation.get("evidence_ids") or []) if item)
    return ids


def aggregate_step_result(task_id: str, results: Sequence[Any], *,
                          limit: int = 8) -> Dict[str, Any]:
    """N 个意图的结局 → **一个** step 形态的结果（worker 下游只认这一种形状）。

    口径（每条都能数出来）：

    * ``usage.total_tokens`` = 各子自报 token 之和（含失败子已烧掉的那部分：
      账不能因为"这步没成"就假装没花）；
    * ``frame.decision``：只有**所有**成功的子都报同一个"停止"决定
      （``blocked`` / ``ready_to_report``）才上报，其余一律 ``continue`` ——
      一个子说"没手段"不代表整任务没手段，把并行的 4 条分支演成"任务要停"是更坏的错；
    * ``observation.ok`` = 至少一个子成功；``evidence_ids`` = 并集（去重保序，
      最多 50，避免回归时把整轮证据塞进 context）；
    * ``candidates`` = 每个子一份最小 observation 视图，给登录墙/验证码探测**逐条**过
      （聚合后的 summary 里没有 url/status，直接拿它探测会漏掉真实的登录墙）。
    """
    items = list(results or ())
    tokens = 0
    counts = {"done": 0, "failed": 0, "skipped": 0}
    decisions: List[str] = []
    observations: List[Dict[str, Any]] = []
    evidence: List[str] = []
    per_intent: List[Dict[str, Any]] = []
    any_ok = False
    for item in items:
        status = str(getattr(item, "status", "") or "").strip().lower()
        tokens += max(0, int(getattr(item, "tokens", 0) or 0))
        per_intent.append({"intent_id": str(getattr(item, "intent_id", "") or ""),
                           "status": status})
        if status == "done":
            counts["done"] += 1
        elif status in ("failed", "timeout", "lease_lost"):
            counts["failed"] += 1
        else:
            counts["skipped"] += 1
        value = getattr(item, "value", None)
        if not isinstance(value, Mapping):
            continue
        frame = value.get("frame")
        if isinstance(frame, Mapping):
            decision = str(frame.get("decision") or "").strip().lower()
            if decision:
                decisions.append(decision)
        observation = value.get("observation")
        if isinstance(observation, Mapping):
            body = {key: observation.get(key) for key in
                    ("ok", "error", "summary", "status", "url", "evidence_ids", "pause")
                    if key in observation}
            if body:
                observations.append(body)
            if observation.get("ok"):
                any_ok = True
        for evidence_id in _evidence_ids_of(value):
            if evidence_id not in evidence:
                evidence.append(evidence_id)
    stop = ""
    if decisions and len(set(decisions)) == 1 and decisions[0] in STOP_DECISIONS:
        stop = decisions[0]
    summary = (f"并行意图 {len(items)} 个：done={counts['done']} "
               f"failed={counts['failed']} skipped={counts['skipped']}")
    observation_out: Dict[str, Any] = {
        "ok": bool(any_ok or counts["done"]),
        "summary": summary,
        "evidence_ids": evidence[:50],
        "intents": per_intent[:32],
    }
    if observations:
        first_error = next((str(item.get("error") or "") for item in observations
                            if item.get("error")), "")
        if first_error:
            observation_out["error"] = first_error[:200]
    return {
        "task_id": str(task_id or ""),
        "frame": {"decision": stop} if stop else {"decision": "continue"},
        "usage": {"total_tokens": int(tokens)},
        "observation": observation_out,
        "intent_parallel": {
            "total": len(items),
            **counts,
            "tokens": int(tokens),
            "statuses": [item["status"] for item in per_intent[:32]],
        },
        "candidates": [{"task_id": str(task_id or ""), "observation": dict(item)}
                       for item in observations[:max(1, int(limit))]],
    }


def handoff_candidates(result: Any) -> List[Dict[str, Any]]:
    """交接探测用的候选：并行聚合结果 = 每个子一条；单步结果 = 它自己（旧行为不变）。"""
    if isinstance(result, Mapping):
        candidates = result.get("candidates")
        if isinstance(candidates, Sequence) and not isinstance(candidates, (str, bytes)) \
                and candidates:
            return [dict(item) for item in candidates if isinstance(item, Mapping)]
        return [dict(result)]
    return []


__all__ = [
    "APPEND",
    "APPEND_OPS",
    "AppendOutcome",
    "BACKOFF_CAP_S",
    "BudgetBook",
    "ClaimOutcome",
    "Clock",
    "DEFAULT_BACKOFF_BASE_S",
    "DEFAULT_CAS_RETRIES",
    "DEFAULT_LOCK_TIMEOUT_S",
    "DEFAULT_USER_INTENT",
    "IntentPlan",
    "IntentWriter",
    "OUTCOME_DEGRADED",
    "OUTCOME_OK",
    "OUTCOME_REQUEUE",
    "RecordingClock",
    "STRUCTURAL",
    "STRUCTURAL_OPS",
    "SerializedGraph",
    "StructuralOutcome",
    "TaskLockRegistry",
    "WorkerBudget",
    "aggregate_step_result",
    "budget_shares",
    "build_plan",
    "child_budget",
    "graph_version",
    "handoff_candidates",
    "shared_user_intent",
    "tokens_of",
    "write_kind",
]
