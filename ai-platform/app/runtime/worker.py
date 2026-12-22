"""P4.5：worker 预算与续跑（预算=询问用户，不是替用户停）。

背景（用户实测质疑）：worker 原来用进程内计数器 + 硬上限 6 步，到点直接
`finalize("runtime step budget reached")`——推理只跑 6 步就被掐断；计数器还不落库，
重启/换 worker 就重置，既太少又不可靠。

现在：
- 预算分三类：步数 / 秒数 / token，默认 400 步、7200 秒、4,000,000 token（可用环境变量覆盖）
- 计数落 backend task_context（GET/PUT /api/internal/v1/tasks/{id}/context），重启可续
- 只有预算耗尽、用户停止、或 LLM 明确 ready_to_report 才 finalize，且 reason 写明是哪一类
- 每 tick 仍只走 1 步（避免阻塞），但不再因为“步数=6”终止任务

S5（BYOK）：
- 每步先取 `GET .../tasks/{id}/ai-config`；configured=True 时把这套凭据放进
  `providers.context`（只包住这一次 step，结束即复位 use(None)），provider 层就会用用户的 key；
- configured=False 时走 env（原行为）；env 也没有 key → 任务转 `waiting_user` +
  事件 `llm_credentials_missing`（不 finalize、不重试），让用户去「设置 → AI 配置」填 Key；
- `RUNTIME_PAUSE_FILE`（默认 /tmp/runtime.pause）存在时 tick 直接返回，供真栈验收时
  让容器内 worker 让位给手工驱动。
"""
from __future__ import annotations

import asyncio
import importlib
import logging
import os
import socket
import time
from typing import Any, Mapping, Sequence

from app.kernel.context import task_context
from app.providers.context import UserCredentials, use as use_user_creds

from .client import TaskRuntimeClient
from .engine_control import (
    EngineControl,
    classify_worker_error,
    get_engine_control,
    is_retryable_model_error,
)
from .intent_lease import INTENT_PREFIX, IntentLease
from .agent_session import AgentSession
from .runtime_settings import get_runtime_settings
from .task_llm import TaskLLMError
from .task_orchestrator import TaskNotFound, get_task_orchestrator

logger = logging.getLogger(__name__)


def _legacy_runtime_module(name: str):
    """Load an archived legacy control-plane module only from an explicit old branch.

    The default AgentSession path never calls this helper, so production imports
    stay free of archived modules while historical tests can still exercise them.
    """
    return importlib.import_module("reference." + "legacy_runtime." + name)

LEASE_PREFIX = "runtime:lease:"
WAKE_KEY = "aias:runtime:wake"


def _engagement_of(task: dict) -> int | None:
    """任务 → 交战 id（P14 租户来源）；字段缺失/非法一律 None（= public 任务）。

    backend TaskView 的字段名是 camelCase 的 ``engagementId``；
    兼容一次 ``engagement_id``（内部/老版本分页接口）。
    """
    raw = task.get("engagementId", task.get("engagement_id"))
    if raw in (None, "", 0, "0"):
        return None
    try:
        value = int(float(str(raw)))
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None

# 验收开关：文件存在 → tick 什么都不做（容器内 worker 让位）
DEFAULT_PAUSE_FILE = "/tmp/runtime.pause"

# 预算默认值：宁可多花 token，也不偷工减料（用户明确要求）
DEFAULT_MAX_STEPS = 400
DEFAULT_MAX_SECONDS = 7200
DEFAULT_MAX_TOKENS = 4_000_000

# B2 任务级并发：一个 tick 里同时跑几个**任务**（不是意图）。
# 3 = 与 scheduler/fanout 的默认并发度对齐；上限 16 是因为每个任务内部还会
# 并发跑 intent（见 fanout.py），任务数 × 意图数才是真实压力。
DEFAULT_MAX_CONCURRENT_TASKS = 3
MAX_CONCURRENT_TASKS = 16

# ---------------------------------------------------------------- 成本墙（S1-07）
# 任务级 token 预算之外还有三道墙（对齐 ARTEX 语义）：
#   · daily pool      ← TokenDailyAll(days)：全进程按 UTC 日期累计，跨天自动重置
#   · intent quota    ← intentTokenRollup(intentID)：单个 intent 烧穿只停这个 intent
#   · max_extensions  ← auto_extend 原来没有上界，可以无限续命
#   · self.tokens     ← _load_state 的 tokens 本地兜底（steps 有本地缓存，tokens 原来没有）
DEFAULT_DAILY_TOKEN_POOL = 20_000_000
DEFAULT_INTENT_TOKEN_QUOTA = 1_000_000
DEFAULT_MAX_EXTENSIONS = 2
DAILY_TOKEN_PREFIX = "runtime:tokens:daily:"
DAILY_TOKEN_TTL = 2 * 86_400  # key 里已经带日期，TTL 只负责清理残留
INTENT_LABEL_MAX = 120


def utc_day(ts: float | None = None) -> str:
    """UTC 日期 key：日池按这个 key 分账，换一天就是新 key（自动重置）。"""
    return time.strftime("%Y-%m-%d", time.gmtime(float(ts) if ts is not None else time.time()))


def _env_int(name: str, default: int, *, minimum: int = 1) -> int:
    """环境变量 → 有下界的整数；写错/越界不静默接受（告警后回落默认值）。"""
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        logger.warning("%s=%r is not an integer, fall back to %s", name, raw, default)
        return default
    if value < minimum:
        logger.warning("%s=%r below minimum %s, fall back to %s", name, raw, minimum, default)
        return default
    return value


def _non_negative(amount: object, what: str = "token amount") -> int:
    """token 计数只接受非负整数；负值/非法值直接报错（不许把账目悄悄改小）。"""
    if isinstance(amount, bool):
        raise ValueError(f"{what} must be an int, got bool")
    try:
        value = int(amount)  # type: ignore[arg-type]
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{what} must be an int, got {amount!r}") from exc
    if value < 0:
        raise ValueError(f"{what} must be >= 0, got {value}")
    return value


class TokenDaily:
    """按 UTC 日期累计 token 的日池（ARTEX ``TokenDailyAll(days)`` 的单日实现）。

    - key 自带日期：``runtime:tokens:daily:2026-12-14`` → 次日读到的是新 key，
      跨天自动重置，不需要任何清零任务；
    - 计数走 worker 租约那同一个 redis 客户端（``RuntimeWorker._redis_client``），
      没有 redis / 客户端不支持 incrby 时退化为进程内计数，接口不变；
    - 进程内计数永远先记（redis 抖动不丢账），对外报告取 ``max(本地, 远端)``。
    """

    def __init__(self, pool: int | None = None, prefix: str = DAILY_TOKEN_PREFIX,
                 clock=None):
        raw = DEFAULT_DAILY_TOKEN_POOL if pool is None else pool
        value = _non_negative(raw, "daily token pool")
        if value <= 0:
            raise ValueError(f"daily token pool must be positive, got {raw!r}")
        self.pool = value
        self.prefix = str(prefix or DAILY_TOKEN_PREFIX)
        self._local: dict[str, int] = {}
        self._clock = clock or time.time

    # ------------------------------------------------------------ 本地（兜底）
    def today(self) -> str:
        return utc_day(self._clock())

    def key_for(self, day: str | None = None) -> str:
        return f"{self.prefix}{day or self.today()}"

    def local_spent(self, day: str | None = None) -> int:
        return int(self._local.get(str(day or self.today()), 0))

    def local_add(self, amount: object, day: str | None = None) -> int:
        value = _non_negative(amount)
        d = str(day or self.today())
        self._local[d] = self.local_spent(d) + value
        for stale in [k for k in self._local if k != d]:
            self._local.pop(stale, None)  # 只留当天：跨天即归零
        return self._local[d]

    # ------------------------------------------------------------ 远端（redis）
    async def remote_spent(self, redis, day: str | None = None) -> int | None:
        """远端当天已用量；None = 远端不可用（调用方要用本地值）。"""
        if redis is None:
            return None
        try:
            raw = await redis.get(self.key_for(day))
        except Exception as exc:  # noqa: BLE001 redis 抖动 → 用本地计数
            logger.warning("daily token pool get failed, fall back to local: %s", exc)
            return None
        if raw is None:
            return 0
        try:
            return max(0, int(raw))
        except (TypeError, ValueError):
            logger.warning("daily token pool value %r unparsable, fall back to local", raw)
            return None

    async def remote_add(self, redis, amount: object, day: str | None = None) -> int | None:
        if redis is None:
            return None
        value = _non_negative(amount)
        key = self.key_for(day)
        try:
            incrby = getattr(redis, "incrby", None)
            if callable(incrby):
                total = int(await incrby(key, value))
            else:  # 只实现 set/get 的客户端：读-加-写
                raw = await redis.get(key)
                total = max(0, int(raw or 0)) + value
                if not await redis.set(key, total):
                    return None
            expire = getattr(redis, "expire", None)
            if callable(expire):
                await expire(key, DAILY_TOKEN_TTL)
            return max(0, total)
        except Exception as exc:  # noqa: BLE001
            logger.warning("daily token pool incr failed, fall back to local: %s", exc)
            return None

    # ------------------------------------------------------------ 统一口径
    async def spent(self, redis, day: str | None = None) -> int:
        return max(self.local_spent(day), await self.remote_spent(redis, day) or 0)

    async def add(self, redis, amount: object, day: str | None = None) -> int:
        local_total = self.local_add(amount, day)  # 先记本地：redis 抖动也不丢账
        remote_total = await self.remote_add(redis, amount, day)
        return max(local_total, remote_total or 0)

    def exhausted(self, spent: object) -> bool:
        return _non_negative(spent, "daily spent") >= self.pool

    async def state(self, redis=None, day: str | None = None) -> dict:
        d = str(day or self.today())
        remote = await self.remote_spent(redis, d)
        spent = max(self.local_spent(d), remote or 0)
        return {
            "day": d,
            "key": self.key_for(d),
            "pool": self.pool,
            "spent": spent,
            "remaining": max(0, self.pool - spent),
            "exhausted": spent >= self.pool,
            "source": "redis" if remote is not None else "local",
        }

    async def detail(self, redis=None, day: str | None = None) -> str:
        """耗尽时返回明确的「今日额度耗尽」判定；否则空串。"""
        st = await self.state(redis, day)
        if not st["exhausted"]:
            return ""
        return f"daily_token_pool({st['spent']}/{st['pool']} day={st['day']})"


def enabled() -> bool:
    """RUNTIME_WORKER_ENABLED=1 时才在 ai 服务内跑 worker（默认 0，避免测试/演示意外起）。

    `app/main.py` 的 lifespan 直接 `from app.runtime.worker import enabled`：
    这个函数缺了，真栈里 worker 会因为 ImportError 被 except 吞掉而永远不启动
    （RUNTIME_WORKER_ENABLED=1 形同虚设），预算/续跑也就不可能生效。
    """
    raw = os.getenv("RUNTIME_WORKER_ENABLED", "0").strip().lower()
    return raw not in ("0", "", "false", "off", "no")


def pause_file() -> str:
    """验收用暂停文件路径（RUNTIME_PAUSE_FILE 可覆盖，默认 /tmp/runtime.pause）。"""
    return (os.getenv("RUNTIME_PAUSE_FILE", DEFAULT_PAUSE_FILE) or "").strip()


def paused() -> bool:
    """文件存在即暂停。路径为空视为不暂停（显式关掉这个开关）。"""
    path = pause_file()
    if not path:
        return False
    try:
        return os.path.exists(path)
    except OSError:  # 路径异常不阻塞推理
        return False


def _is_llm_auth_error(exc: BaseException) -> bool:
    """Is this exception an LLM credential problem (not a transient failure)?

    Why it matters: the tick's `except` used to log and retry forever, so a wrong
    key left the task in ``running`` while every step failed (BYOK-04). Only
    authentication/authorisation signals count as credential problems — network
    errors, 5xx and timeouts must keep retrying.

    2026-12-10：判据搬到 `app/runtime/llm_errors.py`，因为 reasoner 也要用同一套
    （provider 401 在 reasoner 里被吞掉，worker 根本看不到，这才是 BYOK-04 的真根因）。
    """
    from app.runtime.llm_errors import is_credentials_error

    return is_credentials_error(exc)


class RuntimeWorker:
    def __init__(self, runtime: Any | None = None, client: TaskRuntimeClient | None = None,
                 interval: float | None = None, max_steps: int | None = None,
                 redis: object | None = None,
                 engine_control: EngineControl | None = None,
                 task_orchestrator=None, matrix_runtime=None):
        self.client = client or TaskRuntimeClient()
        # A1-01：与 reasoner / 控制路由共享同一份引擎控制面（暂停、删除屏障、心跳）。
        self.engine_control = engine_control or get_engine_control()
        # A1-02：worker 侧任务编排（暂停/排队过滤、首次运行盖章）；与 HTTP 控制路由同单例。
        self.task_orchestrator = task_orchestrator or get_task_orchestrator()
        if runtime is None:
            from app.llm import LLMClient
            # AI-native AgentSession is the only default driver. The legacy
            # ReasoningRuntime/Reasoner/ToolRouter/matrix loop is never built
            # here; historical tests may still inject it explicitly.
            runtime = AgentSession(llm=LLMClient(), client=self.client)
        self.runtime = runtime
        self.interval = float(interval if interval is not None else os.getenv("RUNTIME_WORKER_INTERVAL", "2"))
        # 兼容旧变量：显式传 max_steps 或旧的 RUNTIME_WORKER_MAX_STEPS 仍被尊重，
        # 但默认值从 6 提到 400（6 步会把推理掐死）。
        self.max_steps = int(
            max_steps
            if max_steps is not None
            else os.getenv("RUNTIME_MAX_STEPS_PER_TASK",
                           os.getenv("RUNTIME_WORKER_MAX_STEPS", str(DEFAULT_MAX_STEPS)))
        )
        self.max_seconds = int(os.getenv("RUNTIME_MAX_SECONDS_PER_TASK", str(DEFAULT_MAX_SECONDS)))
        self.max_tokens = int(os.getenv("RUNTIME_MAX_TOKENS_PER_TASK", str(DEFAULT_MAX_TOKENS)))
        # S1-07 成本墙：日池 / intent 配额 / 扩展次数上限 / tokens 本地兜底
        self.max_extensions = _env_int("RUNTIME_MAX_EXTENSIONS", DEFAULT_MAX_EXTENSIONS, minimum=0)
        self.intent_token_quota = _env_int(
            "RUNTIME_INTENT_TOKEN_QUOTA", DEFAULT_INTENT_TOKEN_QUOTA, minimum=1)
        self.token_daily = TokenDaily(
            _env_int("RUNTIME_DAILY_TOKEN_POOL", DEFAULT_DAILY_TOKEN_POOL, minimum=1))
        # task_id → 本地 token 计数（远端拿不到用量时的兜底，见 merge_tokens）
        self.tokens: dict[str, int] = {}
        # task_id → 已自动续额次数（auto_extend 的上界）
        self.extensions: dict[str, int] = {}
        # "task_id:intent" → token 累计（intent 级配额）
        self.intent_tokens: dict[str, int] = {}
        self._current_intent: dict[str, str] = {}
        self._intent_closed: dict[str, set[str]] = {}
        # (task_id, day) → 已因日池挂起过（避免每 tick 刷重复事件）
        self._daily_paused: set[tuple[str, str]] = set()
        self.steps: dict[str, int] = {}
        self.active: set[str] = set()
        self._agent_jobs: set[asyncio.Task] = set()
        self._scheduled_agent_tasks: set[str] = set()
        self.task: asyncio.Task | None = None
        self.worker_id = os.getenv("RUNTIME_WORKER_ID") or f"{socket.gethostname()}:{os.getpid()}"
        self.lease_seconds = int(os.getenv("RUNTIME_WORKER_LEASE_SECONDS", "30"))
        # S6-01 两级租约：第一级 leader lease（键 runtime:leader）、第二级 intent lease
        # （键 runtime:intent:<task>:<intent>）。默认开启；redis 不可用时整条 fail-open，
        # 单进程行为与以前完全一致（没有 redis 就没有跨进程竞争）。
        self.two_level_lease = (os.getenv("RUNTIME_TWO_LEVEL_LEASE", "1").strip().lower()
                                not in ("0", "", "false", "off", "no"))
        self.leader_ttl = _env_int("RUNTIME_LEADER_LEASE_SECONDS", 60, minimum=1)
        self.intent_lease_ttl = _env_int("RUNTIME_INTENT_LEASE_SECONDS", 120, minimum=1)
        # task_id → 本轮持有的 intent 租约键（释放时用，避免删别人的锁）
        self._intent_lease_key: dict[str, str] = {}
        # Injected (tests use an in-memory fake); None means "resolve on demand".
        self.redis = redis
        # 暂停日志只打一次，避免 2s 一行的刷屏
        self._pause_logged = False
        # 自动登录墙接管的失败计数（避免 helper 抖动时每个 tick 都重试）
        self._login_handoff_attempts: dict[str, int] = {}
        # 验证码转等待的尝试计数（避免每 tick 重复 transition/事件）
        self._captcha_attempts: dict[str, int] = {}
        # 已经因为缺 key 转过 waiting_user 的任务（后端 transition 抖动时防重复事件）
        self.credentials_pending: set[str] = set()
        # A2-03：任务 LLM 链额度耗尽后已转 waiting_user 的任务（防重复事件）
        self.llm_exhausted_pending: set[str] = set()
        # S5-02 矩阵运行时（可选注入；None = 按需取进程单例）。资产视图为空时完全不介入。
        self.matrix_runtime = matrix_runtime
        # worker 侧资产节点缓存（仅当 runtime 没有共享缓存时使用）：task_id → asset_key → node_id
        self._matrix_asset_nodes: dict[str, dict[str, int]] = {}

    def lease_key(self, task_id: str) -> str:
        return f"{LEASE_PREFIX}{task_id}"

    # ---------------------------------------------------------------- 预算/状态

    def budgets(self, context: dict | None = None) -> dict[str, int]:
        """额度优先取 task_context.context.budget（用户 resume 时会追加 chunk）。"""
        budget = (context or {}).get("budget") if isinstance((context or {}).get("budget"), dict) else {}
        return {
            "steps": int(budget.get("steps_limit") or self.max_steps),
            "seconds": int(budget.get("seconds_limit") or self.max_seconds),
            "tokens": int(budget.get("tokens_limit") or self.max_tokens),
        }

    def budget_mode(self) -> str:
        # Legacy explicit-runtime path only. The default AgentSession is never
        # auto-woken by a budget/frontier/matrix loop.
        return os.getenv("RUNTIME_BUDGET_MODE", "ask").strip().lower()

    @staticmethod
    def _remote_tokens(data: object) -> int | None:
        """远端用量；拿不到（没有 context API / 字段缺失 / 后端抖动）时返回 None。"""
        raw = data.get("tokens_spent") if isinstance(data, dict) else None
        if raw is None:
            return None
        try:
            return max(0, int(raw))
        except (TypeError, ValueError):
            return None

    def _restore_intent_state(self, task_id: str, context: dict | None) -> None:
        """把 intent 账与关停标记从 task_context 捞回来（配额不能靠重启重置）。"""
        ctx = context if isinstance(context, dict) else {}
        saved = ctx.get("intent_tokens")
        if isinstance(saved, dict):
            for key, value in list(saved.items())[:50]:
                try:
                    amount = max(0, int(value))
                except (TypeError, ValueError):
                    continue
                skey = str(key)[:200]
                self.intent_tokens[skey] = max(self.intent_tokens.get(skey, 0), amount)
        current = ctx.get("current_intent")
        if isinstance(current, str) and current.strip():
            self._current_intent[str(task_id)] = current.strip()[:INTENT_LABEL_MAX]
        closed = ctx.get("intent_closed")
        if isinstance(closed, list):
            bucket = self._intent_closed.setdefault(str(task_id), set())
            for item in closed[:50]:
                if isinstance(item, str) and item.strip():
                    bucket.add(item.strip()[:INTENT_LABEL_MAX])

    async def _load_state(self, task_id: str) -> dict[str, object]:
        """从 backend 读任务状态；没有 context API 的测试桩按 0 处理（不阻断）。"""
        data: dict = {}
        getter = getattr(self.client, "get_context", None)
        if getter is not None:
            try:
                data = await getter(task_id) or {}
            except Exception as exc:  # noqa: BLE001 后端抖动时按本地计数继续，不终止任务
                logger.warning("runtime get_context %s failed: %s", task_id, exc)
        context = data.get("context") if isinstance(data.get("context"), dict) else {}
        now = time.time()
        last_ts = float(context.get("last_ts") or 0) or now
        steps = int(data.get("steps") or self.steps.get(task_id, 0) or 0)
        seconds = int(data.get("seconds_spent") or 0) + max(0, int(now - last_ts))
        # tokens 与 steps 一样要有本地兜底：远端拿不到用量时不能当成 0（否则重启即无限额）
        tokens = self.merge_tokens(task_id, self._remote_tokens(data))
        self._restore_intent_state(task_id, context)
        return {"steps": steps, "seconds": seconds, "tokens": tokens,
                "context": context, "last_ts": now}

    def _budget_exhausted(self, state: dict[str, object], limits: dict[str, int]) -> str:
        tokens_over = int(state["tokens"]) >= limits["tokens"]
        if self.budget_mode() == "continuous":
            # 用户要求：目标没完成前一直跑；唯一硬资源是 token
            return f"tokens({state['tokens']}/{limits['tokens']})" if tokens_over else ""
        if int(state["steps"]) >= limits["steps"]:
            return f"steps({state['steps']}/{limits['steps']})"
        if int(state["seconds"]) >= limits["seconds"]:
            return f"seconds({state['seconds']}/{limits['seconds']})"
        if tokens_over:
            return f"tokens({state['tokens']}/{limits['tokens']})"
        return ""

    async def _save_state(self, task_id: str, state: dict[str, object]) -> None:
        setter = getattr(self.client, "put_context", None)
        if setter is None:
            return
        context = dict(state.get("context") or {})
        context["last_ts"] = time.time()
        # S1-07：intent 账也落库，否则重启就把配额重置了（等于没有配额）
        context.update(self._intent_context(task_id))
        state["context"] = context
        try:
            await setter(
                task_id,
                context=context,
                steps=int(state["steps"]),
                seconds_spent=int(state["seconds"]),
                tokens_spent=int(state["tokens"]),
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("runtime put_context %s failed: %s", task_id, exc)

    async def _refresh_context(self, task_id: str, state: dict[str, object]) -> None:
        """P4.5：service 一步内可能已写过 context（停滞计数/机制计数/证据摘要）。

        不刷新就保存，worker 会拿 tick 开始时的旧副本把它覆盖掉 —— 停滞计数
        重启后归零正是这么来的。这里只取 context（不动 steps/seconds/tokens，
        那是本进程的账）。
        """
        getter = getattr(self.client, "get_context", None)
        if getter is None:
            return
        try:
            data = await getter(task_id) or {}
        except Exception as exc:  # noqa: BLE001
            logger.warning("runtime refresh context %s failed: %s", task_id, exc)
            return
        context = data.get("context") if isinstance(data, dict) else None
        if isinstance(context, dict):
            state["context"] = dict(context)

    async def _apply_step_result(self, task_id: str, state: dict[str, object],
                                 result: dict | None) -> None:
        """P4.5：把 LLM usage 记进 token 预算，并把 decision 映射成状态/事件。

        - blocked            → 转 waiting_user（模型“没手段了”= 请用户介入，不是自行结束）
        - ready_to_report    → 记事件，由 P5 的 ReportFinalizer 收尾出报告
        - continue / need_*  → 继续跑
        """
        usage = (result or {}).get("usage") or {}
        try:
            spent = int(usage.get("total_tokens") or 0)
        except (TypeError, ValueError):
            spent = 0
        if spent < 0:
            # 负用量不是"省了一点"，是脏数据：明确告警并丢弃，不许把预算往回改
            logger.warning("runtime negative usage for %s: %s (ignored)", task_id, spent)
            spent = 0
        if spent > 0:
            state["tokens"] = int(state["tokens"]) + spent
            # S1-07：本地计数跟远端取较大值（这一步远端还没写回，累加会算两遍）
            self.tokens[str(task_id)] = max(self.local_tokens(task_id), int(state["tokens"]))
            try:
                await self.record_tokens(task_id, spent, self.intent_label(task_id, state, result))
            except Exception as exc:  # noqa: BLE001 记账失败不能拖死推理
                logger.warning("runtime cost wall record %s failed: %s", task_id, exc)
        frame = (result or {}).get("frame") or {}
        decision = str(frame.get("decision") or "").strip().lower()
        if decision == "blocked":
            try:
                await self.client.append_event(task_id, "decision_blocked", {
                    "claim": frame.get("claim"), "gap": frame.get("gap"),
                    "reason": frame.get("stop_condition"),
                })
                await self.client.transition(task_id, "waiting_user", actor="runtime",
                                             reason="decision_blocked: 模型判断当前无可用手段")
            except Exception as exc:  # noqa: BLE001
                logger.warning("runtime blocked handoff %s failed: %s", task_id, exc)
        elif decision == "ready_to_report":
            try:
                await self.client.append_event(task_id, "ready_to_report", {
                    "claim": frame.get("claim"), "stop_condition": frame.get("stop_condition"),
                })
            except Exception as exc:  # noqa: BLE001
                logger.warning("runtime ready_to_report event %s failed: %s", task_id, exc)

    async def _maybe_login_handoff(self, task_id: str, task: dict, result: dict) -> bool:
        """扫描时遇到登录墙 → 自动转人工登录。返 True 表示本 tick 不再推进。

        为什么放在 worker 而不是 executor：
          · 不改任何工具的行为，也不改 tool_router 的路由；
          · 只在"检测到登录墙"这一个事件上切换任务状态（waiting_login/waiting_captcha）；
          · 探测失败不阻塞扫描（只写一条事件，继续跑），避免 helper 抖动拖死任务。
        """
        from app.captcha.detect import detect_login_wall

        observation = result.get("observation") or {}
        wall = detect_login_wall(observation, str(task.get("target") or ""))
        if not wall:
            return False
        # 同一任务连续失败 2 次就不再试（helper 挂了别把 tick 刷爆）
        attempts = self._login_handoff_attempts.get(task_id, 0)
        if attempts >= 2:
            return False
        self._login_handoff_attempts[task_id] = attempts + 1

        url = wall.get("url") or str(task.get("target") or "")
        if not url.startswith("http"):
            return False
        try:
            from app.agent.login_handoff_tool import login_handoff

            out = await login_handoff(
                {"url": url, "label": "auto-detected login wall"}, task_id=task_id)
        except Exception as exc:  # noqa: BLE001 探测失败不能拖死扫描
            logger.warning("auto login handoff %s failed: %s", task_id, exc)
            out = {"ok": False, "error": type(exc).__name__, "reason": str(exc)[:200]}

        try:
            await self.client.append_event(task_id, "login_wall_detected", {
                "detected": wall,
                "handoff_ok": bool(out.get("ok")),
                "reason": str(out.get("reason") or "")[:300],
            })
        except Exception as exc:  # noqa: BLE001
            logger.warning("login_wall_detected event %s failed: %s", task_id, exc)

        if out.get("ok"):
            logger.info("auto login handoff %s -> %s (url=%s)",
                        task_id, out.get("task_state"), url)
            return True
        return False

    async def _maybe_captcha_wait(self, task_id: str, task: dict, result: dict) -> bool:
        """验证码拦截 → 转 waiting_captcha（返 True 表示本 tick 不再推进该任务）。

        背景（2026-12-10 审计 NEW-03）：`http_request` 命中验证码时只回一个
        `__pause__` 标记，新 runtime 没人认，于是被记成"成功但空"的证据。
        service 现在把它翻成 `error=captcha_required`；这里负责把状态机推过去，
        让人能接手（画面登录/人工填码），而不是让模型继续盲打。
        """
        observation = (result or {}).get("observation") or {}
        if str(observation.get("error") or "") != "captcha_required":
            return False
        if self._captcha_attempts.get(task_id, 0) >= 2:  # 已经在等人，别每 tick 刷事件
            return False
        self._captcha_attempts[task_id] = self._captcha_attempts.get(task_id, 0) + 1
        pause = observation.get("pause") or {}
        try:
            await self.client.transition(task_id, "waiting_captcha", actor="runtime",
                                         reason="captcha detected in http response")
        except Exception as exc:  # noqa: BLE001 状态已变/后端抖动都不该拖死任务
            logger.warning("captcha wait transition %s failed: %s", task_id, exc)
            return False
        try:
            await self.client.append_event(task_id, "captcha_pause", {
                "kind": pause.get("kind"),
                "reason": str(pause.get("reason") or "")[:300],
                "url": (observation.get("data") or {}).get("url"),
                "hint": observation.get("hint"),
            })
        except Exception as exc:  # noqa: BLE001
            logger.warning("captcha_pause event %s failed: %s", task_id, exc)
        return True

    async def _handle_budget_overrun(self, task_id: str, detail: str,
                                     state: dict[str, object], limits: dict[str, int]) -> bool:
        """超预算的处理。返回 True 表示本 tick 不再推进该任务。

        默认 ask：转 waiting_user 让用户决定（不 finalize、不拒绝工作）；
        auto_extend：把额度按 chunk 追加后继续；off：完全忽略；hard_stop：逃生阀。
        """
        mode = self.budget_mode()
        usage = {
            "steps": int(state["steps"]), "seconds": int(state["seconds"]),
            "tokens": int(state["tokens"]), "limits": limits, "detail": detail,
        }
        if mode == "off":
            return False
        # S1-07：intent 配额与日池各有自己的处置口径（不套用任务级预算的 4 种模式）
        if detail.startswith("intent_token_quota"):
            return await self._handle_intent_overrun(task_id, detail, usage)
        if detail.startswith("daily_token_pool"):
            return await self._handle_daily_overrun(task_id, detail, usage)
        if mode == "continuous":
            # 只有 token 耗尽才打扰用户；steps/seconds 只是长跑提示
            try:
                await self.client.append_event(task_id, "token_budget_exhausted", usage)
            except Exception as exc:  # noqa: BLE001
                logger.warning("runtime append token event %s failed: %s", task_id, exc)
            try:
                await self.client.transition(task_id, "waiting_user", actor="runtime",
                                             reason=f"token_budget_exhausted:{detail}", metadata=usage)
            except Exception as exc:  # noqa: BLE001
                logger.warning("runtime pause for tokens %s failed: %s", task_id, exc)
            await self._release(task_id)
            self.steps.pop(task_id, None)
            return True
        if mode == "auto_extend":
            # S1-07：续命必须有上界（原来 tokens_limit 每次耗尽都加一个 max_tokens，
            # 等于可以无限续）。到顶就真的停，不许无限续命。
            used = int(self.extensions.get(task_id, 0))
            if used >= self.max_extensions:
                payload = dict(usage)
                payload.update({"reason": "budget_extensions_exhausted",
                                "extensions": used, "max_extensions": self.max_extensions})
                try:
                    await self.client.append_event(task_id, "budget_extensions_exhausted", payload)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("runtime append extensions event %s failed: %s", task_id, exc)
                try:
                    await self.client.transition(
                        task_id, "waiting_user", actor="runtime",
                        reason=f"budget_extensions_exhausted:{detail}", metadata=payload)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("runtime pause for extensions %s failed: %s", task_id, exc)
                await self._release(task_id)
                self.steps.pop(task_id, None)
                logger.info("runtime budget extensions exhausted task=%s used=%s",
                            task_id, used)
                return True
            self.extensions[task_id] = used + 1
            budget = dict((state.get("context") or {}).get("budget") or {})
            budget["steps_limit"] = limits["steps"] + self.max_steps
            budget["seconds_limit"] = limits["seconds"] + self.max_seconds
            budget["tokens_limit"] = limits["tokens"] + self.max_tokens
            budget["extensions_used"] = self.extensions[task_id]
            context = dict(state.get("context") or {})
            context["budget"] = budget
            state["context"] = context
            await self._save_state(task_id, state)
            # 任务预算追加后显式 resize 矩阵账本；不重建 cell，只扩大可用额度。
            try:
                matrix = self._matrix_runtime()
                if matrix is not None and matrix.ledger(task_id) is not None:
                    matrix.resize_budget(
                        task_id, task_budget={"steps_limit": budget["steps_limit"]},
                        reason="runtime budget auto-extended",
                    )
            except Exception as exc:  # noqa: BLE001 - 矩阵 resize 失败不阻断预算追加
                logger.warning("matrix budget resize %s failed: %s", task_id, exc)
            logger.info("runtime budget auto-extended task=%s (%s/%s) -> %s",
                        task_id, self.extensions[task_id], self.max_extensions, budget)
            return False
        if os.getenv("RUNTIME_HARD_STOP", "0").strip() in ("1", "true", "True"):
            try:
                await self.client.finalize(task_id, f"budget_exhausted:{detail}")
            except Exception as exc:  # noqa: BLE001
                logger.warning("runtime finalize %s failed: %s", task_id, exc)
            await self._release(task_id)
            self.steps.pop(task_id, None)
            return True
        # ask（默认）：暂停等用户，不是替用户停止
        try:
            await self.client.append_event(task_id, "budget_exceeded", usage)
        except Exception as exc:  # noqa: BLE001
            logger.warning("runtime append budget event %s failed: %s", task_id, exc)
        try:
            await self.client.transition(task_id, "waiting_user", actor="runtime",
                                         reason=f"budget_exceeded:{detail}", metadata=usage)
        except Exception as exc:  # noqa: BLE001
            logger.warning("runtime pause for budget %s failed: %s", task_id, exc)
        await self._release(task_id)
        self.steps.pop(task_id, None)
        return True

    # ---------------------------------------------------------------- S1-07 成本墙

    def local_tokens(self, task_id: str) -> int:
        return int(self.tokens.get(str(task_id), 0))

    def merge_tokens(self, task_id: str, remote: int | None) -> int:
        """本地 token 计数 vs 远端用量：取较大值（绝不重复累加）。

        远端拿不到（None，例如没有 context API / 后端抖动 / 字段缺失）→ 用本地计数兜底
        （steps 本来就有本地缓存，tokens 原来没有，重启即无限额）。
        两边都只看得到一部分用量、且都只会低估，所以取大者不会把同一笔用量算两遍。
        """
        local = self.local_tokens(task_id)
        if remote is None:
            merged = local
        else:
            merged = max(local, _non_negative(remote, "remote token usage"))
        self.tokens[str(task_id)] = merged
        return merged

    def _clip_intent(self, label: object) -> str:
        text = str(label or "").strip()
        return text[:INTENT_LABEL_MAX] if text else ""

    def intent_label(self, task_id: str, state: dict[str, object] | None = None,
                     result: dict | None = None) -> str:
        """当前 intent 的标签：显式字段 > frame 的一步一分支 > 任务当前 intent。"""
        frame = (result or {}).get("frame") if isinstance(result, dict) else None
        sources = [
            result if isinstance(result, dict) else {},
            frame if isinstance(frame, dict) else {},
            (state or {}).get("context") if isinstance(state, dict) else {},
        ]
        for src in sources:
            if not isinstance(src, dict):
                continue
            for field in ("intent", "intentId", "intent_id", "intentName", "intent_name"):
                label = self._clip_intent(src.get(field))
                if label:
                    return label
        if isinstance(frame, dict):
            # 一步一分支：DecisionFrame 里的 hypothesis 就是"这个 intent"
            for field in ("current_hypothesis", "required_capability"):
                label = self._clip_intent(frame.get(field))
                if label:
                    return label
        return self._clip_intent(self._current_intent.get(str(task_id))) or "default"

    def intent_key(self, task_id: str, label: str | None = None) -> str:
        """intent 级计数的键：任务 + intent 标签（同一任务的不同分支各占各的额度）。"""
        return f"{str(task_id)}:{self._clip_intent(label) or 'default'}"

    def intent_spent(self, intent_key: str) -> int:
        return int(self.intent_tokens.get(str(intent_key), 0))

    def record_intent_tokens(self, task_id: str, amount: object,
                             label: str | None = None) -> int:
        """给某个 intent 记账（负值/非法值直接拒绝，不许把配额悄悄退回）。"""
        value = _non_negative(amount, "intent token amount")
        resolved = self._clip_intent(label) or self.intent_label(task_id)
        key = self.intent_key(task_id, resolved)
        if not value:
            return self.intent_spent(key)
        self.intent_tokens[key] = self.intent_spent(key) + value
        self._current_intent[str(task_id)] = resolved
        return self.intent_tokens[key]

    def close_intent(self, task_id: str, label: str) -> None:
        """停掉一个 intent（记录在案：后续 tick 不再为它推进，任务本身继续）。"""
        label = self._clip_intent(label)
        if label:
            self._intent_closed.setdefault(str(task_id), set()).add(label)

    def intent_closed(self, task_id: str, label: str) -> bool:
        return self._clip_intent(label) in self._intent_closed.get(str(task_id), set())

    def intent_over_quota(self, task_id: str, state: dict[str, object] | None = None,
                          result: dict | None = None, label: str | None = None) -> str:
        """单个 intent 是否烧穿自己的配额；返回明细（空串 = 没超）。"""
        resolved = self._clip_intent(label) or self.intent_label(task_id, state, result)
        if self.intent_closed(task_id, resolved):
            return ""  # 已经停掉的 intent 不再重复判定（任务继续跑别的 intent）
        spent = self.intent_spent(self.intent_key(task_id, resolved))
        if spent <= self.intent_token_quota:
            return ""
        return f"intent_token_quota|{resolved}|{spent}/{self.intent_token_quota}"

    def intent_quota_hint(self, task_id: str) -> str:
        """已经停掉的 intent 提示（拼进下一步的 user_intent，别让模型继续烧同一个 intent）。"""
        closed = sorted(self._intent_closed.get(str(task_id), ()))
        if not closed:
            return ""
        return ("已达 token 配额、必须停掉的 intent：" + "/".join(closed[:5])
                + "；不要再为它们花 token，换下一个 intent。")

    def _intent_context(self, task_id: str) -> dict:
        """要写进 task_context 的 intent 账（重启后配额不会被一键清零）。"""
        prefix = f"{str(task_id)}:"
        mine = {k: v for k, v in self.intent_tokens.items() if k.startswith(prefix)}
        out: dict = {}
        if mine:
            out["intent_tokens"] = dict(
                sorted(mine.items(), key=lambda kv: kv[1], reverse=True)[:10])
        current = self._clip_intent(self._current_intent.get(str(task_id)))
        if current:
            out["current_intent"] = current
        closed = sorted(self._intent_closed.get(str(task_id), ()))[:10]
        if closed:
            out["intent_closed"] = closed
        return out

    async def record_tokens(self, task_id: str, amount: object,
                            label: str | None = None) -> dict:
        """把一笔 LLM 用量同时记进日池与 intent 账（redis 优先，进程内兜底）。"""
        value = _non_negative(amount)
        intent_total = self.record_intent_tokens(task_id, value, label)
        redis = await self._redis_client()
        daily_total = await self.token_daily.add(redis, value)
        return {
            "tokens": value,
            "daily_total": daily_total,
            "daily_pool": self.token_daily.pool,
            "intent": self.intent_label(task_id),
            "intent_total": intent_total,
            "intent_quota": self.intent_token_quota,
        }

    async def daily_pool_state(self) -> dict:
        """今日日池状态（day/spent/pool/remaining/exhausted/source）。"""
        return await self.token_daily.state(await self._redis_client())

    async def daily_pool_detail(self) -> str:
        """今日额度耗尽 → 返回明细；还有额度 → 空串。"""
        return await self.token_daily.detail(await self._redis_client())

    async def _cost_wall_detail(self, task_id: str, state: dict[str, object]) -> str:
        """任务级 token 预算之外的两道墙：intent 配额（先）与日池。"""
        if self.budget_mode() == "off":
            return ""  # off = 完全不管预算（既有语义，别在这里偷偷开墙）
        intent_detail = self.intent_over_quota(task_id, state)
        if intent_detail:
            return intent_detail
        return await self.daily_pool_detail()

    async def _handle_intent_overrun(self, task_id: str, detail: str, usage: dict) -> bool:
        """单个 intent 烧穿配额：停该 intent，任务继续（不 transition、不 finalize）。"""
        parts = detail.split("|")
        label = self._clip_intent(parts[1]) if len(parts) > 1 else ""
        label = label or self.intent_label(task_id)
        self.close_intent(task_id, label)
        payload = dict(usage)
        payload.update({
            "reason": "intent_token_quota_exceeded",
            "intent": label,
            "intent_key": self.intent_key(task_id, label),
            "spent": self.intent_spent(self.intent_key(task_id, label)),
            "quota": self.intent_token_quota,
            "action": "skip_intent",
        })
        try:
            await self.client.append_event(task_id, "intent_token_quota_exceeded", payload)
        except Exception as exc:  # noqa: BLE001
            logger.warning("runtime intent quota event %s failed: %s", task_id, exc)
        logger.info("runtime intent quota exceeded task=%s intent=%s detail=%s",
                    task_id, label, detail)
        # 只跳过这个 intent：任务状态、租约、步数都不动，下个 tick 继续别的 intent
        return True

    async def _handle_daily_overrun(self, task_id: str, detail: str, usage: dict) -> bool:
        """日池烧穿：今日额度耗尽 → 任务转 waiting_user（次日/调额后 resume）。"""
        state = await self.daily_pool_state()
        payload = dict(usage)
        payload.update({
            "reason": "daily_token_pool_exhausted",
            "day": state.get("day"),
            "key": state.get("key"),
            "pool": state.get("pool"),
            "spent": state.get("spent"),
            "source": state.get("source"),
            "action": "resume_next_day_or_raise_pool",
        })
        first = (str(task_id), str(state.get("day"))) not in self._daily_paused
        self._daily_paused.add((str(task_id), str(state.get("day"))))
        if first:
            try:
                await self.client.append_event(task_id, "token_daily_pool_exhausted", payload)
            except Exception as exc:  # noqa: BLE001
                logger.warning("runtime daily pool event %s failed: %s", task_id, exc)
            try:
                await self.client.transition(
                    task_id, "waiting_user", actor="runtime",
                    reason=f"token_daily_pool_exhausted:{detail}", metadata=payload)
            except Exception as exc:  # noqa: BLE001
                logger.warning("runtime pause for daily pool %s failed: %s", task_id, exc)
        if os.getenv("RUNTIME_HARD_STOP", "0").strip() in ("1", "true", "True"):
            try:
                await self.client.finalize(task_id, f"token_daily_pool_exhausted:{detail}")
            except Exception as exc:  # noqa: BLE001
                logger.warning("runtime finalize daily pool %s failed: %s", task_id, exc)
        await self._release(task_id)
        self.steps.pop(task_id, None)
        logger.info("runtime daily token pool exhausted task=%s detail=%s", task_id, detail)
        return True

    # ---------------------------------------------------------------- S5 BYOK

    async def _get_ai_config(self, task_id: str) -> dict:
        """取任务的用户 AI 配置；客户端没实现/接口异常都按“未配置”处理。"""
        getter = getattr(self.client, "get_task_ai_config", None)
        if getter is None:
            return {"configured": False}
        try:
            data = await getter(task_id)
        except Exception as exc:  # noqa: BLE001 兜底：任何异常都不能让 tick 崩
            logger.warning("runtime ai-config %s failed: %s", task_id, exc)
            return {"configured": False}
        return data if isinstance(data, dict) else {"configured": False}

    @staticmethod
    def _user_credentials(ai_config: dict | None) -> UserCredentials | None:
        """configured=True 且真有 key 才构造 UserCredentials，否则 None（= 走 env）。"""
        cfg = ai_config or {}
        if not cfg.get("configured"):
            return None
        api_key = str(cfg.get("api_key") or "").strip()
        if not api_key:
            return None
        return UserCredentials(
            provider=str(cfg.get("provider") or "").strip() or None,
            api_key=api_key,
            base_url=str(cfg.get("base_url") or "").strip() or None,
            model=str(cfg.get("model") or "").strip() or None,
        )

    def _llm(self):
        """runtime → reasoner → LLMClient；测试桩可能没有这条链。"""
        runtime = getattr(self, "runtime", None)
        reasoner = getattr(runtime, "reasoner", None)
        llm = getattr(reasoner, "llm", None)
        if llm is None:
            llm = getattr(runtime, "llm", None)
        return llm

    def _env_credentials_available(self) -> bool:
        """env 里到底有没有可用的 LLM key（不猜：问 LLMClient 自己的解析器）。

        `_resolve_credentials()` 无 contextvar 时就是 env 解析口径：
        DEEPSEEK_API_KEY 合法 → 用 deepseek；否则看 self.api_key。
        解析器缺失（测试桩）或说不清时按“有”处理 —— 宁可让 step 自己报错，
        也不要在无法证明缺 key 的时候误把任务挂起。
        """
        llm = self._llm()
        if llm is None:
            return True
        resolver = getattr(llm, "_resolve_credentials", None)
        if callable(resolver):
            try:
                resolved = resolver()
                return bool(resolved and str(resolved[0] or "").strip())
            except Exception:  # noqa: BLE001 解析失败 = 没凭据
                pass
        api_key = str(getattr(llm, "api_key", "") or "").strip()
        if api_key:
            return True
        return bool((os.getenv("DEEPSEEK_API_KEY") or "").strip())

    async def _handoff_missing_credentials(self, task_id: str, ai_config: dict | None = None) -> None:
        """无 BYOK 且 env 无 key：转 waiting_user + 事件，不 finalize、不重试。"""
        cfg = ai_config or {}
        payload = {
            "reason": "llm_credentials_missing",
            "configured": False,
            "provider": str(cfg.get("provider") or ""),
            "model": str(cfg.get("model") or ""),
            "action": "open_ai_settings",
            "hint": "去「设置 → AI 配置」填写你的 API Key（BYOK，费用由你自行承担）",
            "retry": False,
        }
        task_id = str(task_id)
        if task_id in self.credentials_pending:
            return
        try:
            await self.client.append_event(task_id, "llm_credentials_missing", payload)
        except Exception as exc:  # noqa: BLE001
            logger.warning("runtime append llm_credentials_missing %s failed: %s", task_id, exc)
        try:
            await self.client.transition(
                task_id, "waiting_user", actor="runtime",
                reason="llm_credentials_missing: 未配置 AI Key，等待用户在「设置→AI 配置」填写",
                metadata=payload,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("runtime pause for missing credentials %s failed: %s", task_id, exc)
        self.credentials_pending.add(task_id)
        await self._release(task_id)
        self.steps.pop(task_id, None)
        logger.info("runtime paused task=%s reason=llm_credentials_missing", task_id)

    async def _handoff_invalid_credentials(self, task_id: str, exc: BaseException) -> None:
        """LLM 鉴权失败（401/403/无效 key）→ waiting_user + 事件，不 finalize、不空转。

        与"从未配置 key"区分：事件 reason=llm_credentials_invalid，前端文案要提示
        "Key 无效/无权限，请重新填写"，而不是"还没配置"。
        """
        payload = {
            "reason": "llm_credentials_invalid",
            "configured": True,
            "error": f"{type(exc).__name__}: {exc}"[:300],
            "action": "open_ai_settings",
            "hint": "AI Key 无效或无权限：去「设置 → AI 配置」重新填写后恢复任务",
            "retry": False,
        }
        task_id = str(task_id)
        if task_id in self.credentials_pending:
            return
        try:
            await self.client.append_event(task_id, "llm_credentials_invalid", payload)
        except Exception as append_exc:  # noqa: BLE001
            logger.warning("runtime append llm_credentials_invalid %s failed: %s",
                           task_id, append_exc)
        try:
            await self.client.transition(
                task_id, "waiting_user", actor="runtime",
                reason="llm_credentials_invalid: AI Key 无效或无权限，等待用户重新填写",
                metadata=payload,
            )
        except Exception as transition_exc:  # noqa: BLE001
            logger.warning("runtime pause for invalid credentials %s failed: %s",
                           task_id, transition_exc)
            # 状态机不允许 planning -> waiting_user（P2 合同：planning 阶段不许直接问用户）。
            # 但"错 key"如果发生在 planning，任务会永远停在 planning —— 比失败更糟：
            # 用户以为还在规划，其实一步都跑不动。这里退化成"明确失败"，并在事件里说清原因。
            try:
                await self.client.finalize(
                    task_id, "llm_credentials_invalid: AI Key 无效或无权限（请改 Key 后新建任务）")
                payload["fallback"] = "finalize"
            except Exception as finalize_exc:  # noqa: BLE001
                logger.warning("runtime finalize for invalid credentials %s failed: %s",
                               task_id, finalize_exc)
        self.credentials_pending.add(task_id)
        await self._release(task_id)
        self.steps.pop(task_id, None)
        logger.info("runtime paused task=%s reason=llm_credentials_invalid", task_id)

    async def _handoff_llm_exhausted(self, task_id: str, exc: BaseException) -> None:
        """A2-03：任务 LLM 配置链全部额度耗尽 → waiting_user + 事件，等人工换配置。"""
        payload = {
            "reason": "llm_chain_exhausted",
            "chain_exhausted": True,
            "configured": True,
            "error": f"{type(exc).__name__}: {exc}"[:300],
            "action": "open_ai_settings",
            "hint": "任务 LLM 配置链额度已耗尽：添加/切换 LLM 配置后重试",
            "retry": False,
        }
        task_id = str(task_id)
        if task_id in self.llm_exhausted_pending:
            return
        try:
            await self.client.append_event(task_id, "llm_chain_exhausted", payload)
        except Exception as append_exc:  # noqa: BLE001
            logger.warning("runtime append llm_chain_exhausted %s failed: %s",
                           task_id, append_exc)
        try:
            await self.client.transition(
                task_id, "waiting_user", actor="runtime",
                reason="llm_chain_exhausted: 任务 LLM 配置链额度耗尽，等待人工处理",
                metadata=payload,
            )
        except Exception as transition_exc:  # noqa: BLE001
            logger.warning("runtime pause for llm chain exhausted %s failed: %s",
                           task_id, transition_exc)
            try:
                await self.client.finalize(
                    task_id, "llm_chain_exhausted: 任务 LLM 配置链额度耗尽")
                payload["fallback"] = "finalize"
            except Exception as finalize_exc:  # noqa: BLE001
                logger.warning("runtime finalize for llm chain exhausted %s failed: %s",
                               task_id, finalize_exc)
        self.llm_exhausted_pending.add(task_id)
        await self._release(task_id)
        self.steps.pop(task_id, None)
        logger.info("runtime paused task=%s reason=llm_chain_exhausted", task_id)

    # ---------------------------------------------------------------- 主循环

    async def tick(self) -> None:
        """S6-01 第一级：leader lease（键 runtime:leader）。不是 leader 就跳过本轮。"""
        leader_ok, leader_reason = await self._acquire_leader()
        if not leader_ok:
            logger.info("runtime tick skipped: not leader (%s)", leader_reason)
            return
        try:
            await self._tick_tasks()
        finally:
            await self._release_leader()

    async def _tick_tasks(self) -> None:
        """一个 tick：列任务 → 引擎层排序/收尾 → **任务级并发**跑（默认 3，可用环境变量配）。

        与改动前的唯一区别在最后两行：原来这里是 `for task in tasks:` 串行跑，现在交给
        `_run_tasks_concurrently`（并发上限 1 时逐个 await，与旧行为逐字一致）。
        """
        if paused():
            if not self._pause_logged:
                logger.info("runtime worker paused: %s exists (tick returns immediately)", pause_file())
                self._pause_logged = True
            return
        self._pause_logged = False

        tasks = []
        for state in ("planning", "running"):
            try:
                tasks.extend(await self.client.list_tasks(state, 50))
            except Exception as exc:
                logger.warning("runtime worker list %s failed: %s", state, exc)
        # S8-07 接线（追加）：先把本 tick 的任务交给引擎层——墙钟到点的任务在这里
        # 收尾并从列表摘掉，其余任务按"优先级 + 租约 + 预算"的确定性顺序返回。
        # 开关 AIAS_ENGINE_TICK=0 时原样返回；引擎层出任何异常也原样返回（降级可见）。
        if not isinstance(self.runtime, AgentSession):
            # Explicit historical injection keeps the archived scheduler path;
            # the default AI-native path never lets engine scheduling decide
            # whether/how the model is called.
            tasks = await self._engine_tick(tasks)
        # A1-02：把本 tick 的视图同步进任务编排器，并过滤用户暂停/排队/终态任务。
        # 编排器故障不阻塞旧路径（降级为原列表，行为与接线前一致）。
        try:
            tasks = list(self.task_orchestrator.filter_runnable(tasks))
        except Exception as exc:  # noqa: BLE001
            logger.warning("task orchestrator filter failed, keep tasks: %s", exc)
        if isinstance(self.runtime, AgentSession):
            # Native AI sessions are long-lived turns.  Schedule each task as
            # its own supervised coroutine instead of awaiting a batch: one
            # slow model/tool call cannot hold the tick or other tasks.
            for task in tasks:
                task_id = str(task.get("taskId") or task.get("task_id") or "")
                if not task_id or task_id in self.active or task_id in self._scheduled_agent_tasks:
                    continue
                self._scheduled_agent_tasks.add(task_id)
                job = asyncio.create_task(self._process_task(task))
                self._agent_jobs.add(job)

                def _done(_job, tid=task_id):
                    self._scheduled_agent_tasks.discard(tid)
                    self._agent_jobs.discard(_job)

                job.add_done_callback(_done)
            return
        await self._run_tasks_concurrently(tasks)

    def _task_concurrency(self) -> int:
        """任务级并发度：``AIAS_RUNTIME_MAX_CONCURRENT_TASKS``（默认 3，clamp 1..16）。

        为什么 clamp 而不是抛：这是吞吐旋钮，配错（0/99/乱码）不该让 worker 起不来。
        与 ``FanOutConfig.max_concurrency`` 的区别：那个是**意图级**语义旋钮，
        错配会悄悄改变并行含义，所以越界就抛；这个只是"同时跑几个任务"，夹到边界即可。
        """
        # A1-04：manager 设置优先；未启用时保持旧环境变量/默认值路径。
        manager = get_runtime_settings()
        if manager.get_bool("task_concurrency_enabled", False):
            return max(1, min(MAX_CONCURRENT_TASKS,
                              manager.get_int("task_concurrency_limit",
                                              DEFAULT_MAX_CONCURRENT_TASKS)))
        raw = os.getenv("AIAS_RUNTIME_MAX_CONCURRENT_TASKS",
                        str(DEFAULT_MAX_CONCURRENT_TASKS))
        try:
            value = int(str(raw).strip())
        except (TypeError, ValueError):
            logger.warning("AIAS_RUNTIME_MAX_CONCURRENT_TASKS=%r is not an integer, "
                           "fall back to %s", raw, DEFAULT_MAX_CONCURRENT_TASKS)
            return DEFAULT_MAX_CONCURRENT_TASKS
        return max(1, min(MAX_CONCURRENT_TASKS, value))

    async def _run_tasks_concurrently(self, tasks: list[dict]) -> None:
        """N 个任务并发跑；N=1 时与改动前的串行循环**逐字**等价。

        为什么并发：每个任务的 step 都在等 LLM/网络，串行跑 M 个任务 = M 份等待叠加；
        任务之间除了 ``self.active`` 与本地账本外没有共享状态，天然能并行。

        为什么 N=1 走裸循环而不是 gather：``gather(return_exceptions=True)`` 会把异常
        变成"结果"吞掉，而旧行为是异常直接冒到 ``run_forever`` 那一层。要让"顺序与次数
        与改动前逐字一致"，串行路径就必须保留原来的 await 链（异常照旧往上抛）。
        并发路径才是"一个任务炸了丢掉它、记 exception、其余照跑"。
        """
        concurrency = self._task_concurrency()
        if concurrency <= 1 or len(tasks) <= 1:
            for task in tasks:
                await self._process_task(task)
            return
        semaphore = asyncio.Semaphore(concurrency)

        async def _guarded(task: dict) -> None:
            async with semaphore:
                await self._process_task(task)

        outcomes = await asyncio.gather(
            *(_guarded(task) for task in tasks), return_exceptions=True)
        for task, outcome in zip(tasks, outcomes):
            if not isinstance(outcome, BaseException):
                continue
            if isinstance(outcome, asyncio.CancelledError):
                continue          # 停机时的取消不算"任务失败"，不该刷 exception 栈
            logger.exception("runtime task failed: %s", str(task.get("taskId") or ""),
                             exc_info=outcome)

    async def _process_task(self, task: dict) -> None:
        """处理**一个**任务（原 ``_tick_tasks`` 循环体逐字搬移，只把 continue 换成 return）。

        为什么要拆出来：并发调度需要"一个任务 = 一个协程"，而循环体里那些 ``continue``
        的语义正好是"这个任务到此为止" —— 换成 ``return`` 后行为完全一样，``finally``
        照样维护 ``self.active``（并发下它是"同 tick 内不重复处理同一任务"的唯一护栏）。

        B2 意图级并行（需求 5）：中间那一段不再是"一次 ``self.runtime.step(...)``"，而是
        「取本任务 frontier（上限 = 并发度）→ ``step_many``（FanOutRunner 并发执行 + 归并）
        → 合并结果交给下面的落库链」。``AIAS_FANOUT=0`` 或并发度 1 时 ``plan.serial`` 为真，
        走的仍是**原来那一行** ``runtime.step``（budget/user_intent 逐字相同），
        所以"关掉并行 = 回到旧行为"是可断言的，而不是"看起来差不多"。
        """
        task_id = str(task.get("taskId") or "")
        task_scope = task.get("scope") if isinstance(task.get("scope"), dict) else {}
        task_intent = str(
            task.get("userIntent") or task.get("user_intent") or task.get("hint")
            or task_scope.get("user_intent") or ""
        ).strip()
        if task.get("mode") == "login":
            # Direct local-login tasks are human handoffs; never scan them.
            return
        if not task_id or task_id in self.active:
            return
        if isinstance(self.runtime, AgentSession):
            await self._process_agent_session(task, task_id)
            return
        # A1-01 引擎屏障：暂停/删除中的任务不开始新的 step（ARTEX IsPaused/IsDeleting）。
        if not self.engine_control.can_run(task_id):
            logger.info("runtime task %s skipped: engine paused/deleting", task_id)
            return
        if not self.task_orchestrator.is_runnable(task_id):
            logger.info("runtime task %s skipped: orchestrator paused/queued/terminal", task_id)
            return
        # A1-10：运行期改过 /api/v1/runtime/llm 后，下一步开始前刷新到当前 LLMClient。
        try:
            llm = self._llm()
            if llm is not None and hasattr(llm, "apply_runtime_llm_config"):
                llm.apply_runtime_llm_config()
        except Exception as exc:  # noqa: BLE001 - 配置读取失败沿用旧 client
            logger.warning("runtime llm config refresh failed for %s: %s", task_id, exc)
        self.engine_control.touch(task_id)
        if not await self._claim(task_id):
            return

        # S5：先决定这个任务用谁的凭据（BYOK 优先，env 兜底）。
        # 两者都没有就没必要往下走 —— 直接交还用户，不白烧一步、不 finalize。
        ai_config = await self._get_ai_config(task_id)
        user_creds = self._user_credentials(ai_config)
        if user_creds is None and not self._env_credentials_available():
            await self._handoff_missing_credentials(task_id, ai_config)
            return

        state = await self._load_state(task_id)
        limits = self.budgets(state.get("context") if isinstance(state.get("context"), dict) else None)
        over = self._budget_exhausted(state, limits)
        if not over:
            # S1-07：任务预算还剩，但 intent 配额/日池可能已经烧穿
            over = await self._cost_wall_detail(task_id, state)
        if over:
            handled = await self._handle_budget_overrun(task_id, over, state, limits)
            if handled:
                return

        # S6-01 第二级：intent lease（键 runtime:intent:<task>:<intent>）。
        # CAS 抢不到 = 这个 intent 已被别的 worker 持有 → 跳过本轮，不重试。
        intent_ok, intent_reason = await self._acquire_intent_lease(task_id)
        if not intent_ok:
            logger.info("runtime task %s skipped: intent lease not granted (%s)",
                        task_id, intent_reason)
            return

        self.active.add(task_id)
        # S5-02：本轮计划里矩阵意图占用的 cell（未落结论的在 finally 里兜底 blocked）
        matrix_cells: list[int] = []
        try:
            # A1-02：首次真正进入执行时盖 first_run_at/deadline_at（幂等，重启不重盖）。
            try:
                self.task_orchestrator.stamp_first_run(task_id)
            except TaskNotFound:
                pass
            # 只包住这一次推理轮：退出 with 就等价于 use(None)，不会漏给下一个任务。
            # user_creds=None → get_current() 为 None → provider 层走 env（原行为）。
            # P14：任务上下文决定检索租户（engagement:<id> / public），
            # 检索与机制查询都在这个上下文里工作，缺上下文才 fail-closed。
            with task_context(task_id, _engagement_of(task)):
                with use_user_creds(user_creds):
                    hint = self.intent_quota_hint(task_id)
                    plan = await self._intent_plan(
                        task_id, state, hint=hint, limits=limits,
                        task_intent=task_intent,
                    )
                    matrix_cells = self._matrix_cells_in_plan(plan)
                    # A1-01：plan 本身可能查图/扩前沿；从这里开始才计一次真实推理调用。
                    self.engine_control.begin_llm_call(task_id)
                    try:
                        if plan.serial:
                            # 逐字退回旧行为（需求 5）：一次 ``runtime.step``，同一份 budget、
                            # 同一份 user_intent。AIAS_FANOUT=0 / 并发度 1 / 前沿不够 / 图坏了
                            # 都走这条分支 —— 它与改动前逐字一致。
                            serial_intent_id = self._first_frontier_intent_id(plan)
                            if serial_intent_id is not None:
                                # 血缘：串行轮也复用 frontier 上的真实意图（step 负责 claim）。
                                result = await self.runtime.step(
                                    task_id, budget=plan.budget, user_intent=plan.user_intent,
                                    intent_id=serial_intent_id,
                                )
                            else:
                                # 没有可用 frontier 意图（图坏/前沿空）：逐字保持旧调用形状。
                                result = await self.runtime.step(
                                    task_id, budget=plan.budget, user_intent=plan.user_intent)
                            executed = 1
                            if plan.degraded:
                                # 需求 6：降级不抛，但要留事件（任务继续跑）。
                                await self._record_intent_parallel_event(task_id, {
                                    "degraded": plan.degraded,
                                    "reason": plan.reason,
                                    "fallback": "single_step",
                                })
                        else:
                            result, parallel_note = await self._parallel_step(task_id, plan)
                            executed = self._executed_steps(plan, parallel_note)
                    finally:
                        self.engine_control.end_llm_call(task_id)
            self.engine_control.touch(task_id)
            # 步数记账（2026-12-14 B2 修正）：**并行轮按实际执行的意图数收费**。
            # 原来这里不论 N 都 +1，等于「并发 3 只花 1 步」—— 成本墙
            # （``_budget_exhausted`` 的 steps 档 + ``self.steps`` 上报）对并行任务形同虚设。
            # 口径三条：
            #   1. 串行（含并发度 1 / 前沿不够 / 图坏）→ 恰好 1 步，与改动前逐字一致；
            #   2. 并行 → len(plan.frontier) 步：每个子意图各自跑了一次 LLM 决策，
            #      ``skipped_dup`` / ``lease_lost`` 的子意图也算（它们占过一次派发名额）；
            #   3. 并行层失败退化成本轮单步 → 只算 1 步：真正跑的只有那一次 ``step``，
            #      给 N 个子意图收费是凭空的账，会让成本墙提前把任务打死。
            state["steps"] = int(state["steps"]) + int(executed)
            # 登录墙：转人工（命中则本 tick 不再推进这个任务）
            # 2026-12-10 审计 NEW-08：这里原来是 `return`，会连带跳过本 tick 的其它任务。
            # B2：循环体搬进 _process_task 后 `continue` 换成 `return` —— 语义与那时一致。
            # B2 意图级并行：并行的每个子意图都会带回自己的 observation，登录墙/验证码
            # 必须**逐条**探测（聚合摘要里没有 url/status，只看聚合体一定会漏）。
            _legacy_intent_parallel = _legacy_runtime_module("intent_parallel")
            candidates = _legacy_intent_parallel.handoff_candidates(result)
            for candidate in candidates:
                if await self._maybe_login_handoff(task_id, task, candidate):
                    await self._save_state(task_id, state)
                    self.steps[task_id] = int(state["steps"])
                    return
            # 验证码：同样转人工（waiting_captcha），不再把"空证据"记成成功
            for candidate in candidates:
                if await self._maybe_captcha_wait(task_id, task, candidate):
                    await self._save_state(task_id, state)
                    self.steps[task_id] = int(state["steps"])
                    return
            await self._apply_step_result(task_id, state, result)
            # P4.5：先刷新 service 在这次 step 里写过的 context，再保存计数，
            # 否则旧副本会把停滞计数/机制计数覆盖掉（重启即失效）。
            await self._refresh_context(task_id, state)
            await self._save_state(task_id, state)
            self.steps[task_id] = int(state["steps"])
        except Exception as exc:
            # A1-01：错误先分类再决定路径；可重试的模型抖动只记日志等下个 tick，
            # 凭据错误仍走 BYOK 交还用户，其余保持原有重试语义。
            error_kind = classify_worker_error(exc)
            logger.warning("runtime step %s failed (%s retryable_model=%s): %s",
                           task_id, error_kind.value, is_retryable_model_error(exc), exc)
            # N-18 / BYOK-04：LLM 鉴权失败（错 key / 无权限）不能原地空转。
            # 之前这里只记日志，任务停在 running 且还在产出 evidence —— 用户看到"在跑"，
            # 其实每一步都用错 key。现在转 waiting_user + 事件，让用户去改 key；
            # 其余异常（网络抖动、后端 5xx）保持原行为（下个 tick 重试）。
            if isinstance(exc, TaskLLMError) and getattr(exc, "chain_exhausted", False):
                await self._handoff_llm_exhausted(task_id, exc)
                return
            if _is_llm_auth_error(exc):
                await self._handoff_invalid_credentials(task_id, exc)
        finally:
            # S8-07 接线（追加）：本步结果交引擎收尾链记账（收尾中照样记，
            # 收尾后丢弃并计数）。没有引擎对象时是空操作，行为与之前一致。
            self._engine_record_result(task_id, state)
            # S5-02：service 已为真正执行的步骤落结论；这里只处理本轮认领了却
            # 没执行/异常中断的矩阵 cell → blocked（可 requeue），避免 inflight 卡死。
            try:
                await self._release_matrix_pending(
                    task_id, matrix_cells,
                    reason="matrix cell not completed in this tick (failed or skipped)",
                )
            except Exception:  # noqa: BLE001 - 兜底失败不能影响收尾
                pass
            # S6-01：本轮结束就放掉 intent 租约（异常/登录墙/验证码路径都会走到）
            await self._release_intent_lease(task_id)
            self.active.discard(task_id)

    async def _process_agent_session(self, task: dict, task_id: str) -> None:
        """Run at most one on-demand AI turn; no frontier/matrix/budget planner."""
        if task.get("mode") == "login":
            return
        if not task_id or task_id in self.active:
            return
        self.active.add(task_id)
        if not self.engine_control.can_run(task_id):
            self.active.discard(task_id)
            return
        if not self.task_orchestrator.is_runnable(task_id):
            self.active.discard(task_id)
            return
        try:
            llm = self._llm()
            if llm is not None and hasattr(llm, "apply_runtime_llm_config"):
                llm.apply_runtime_llm_config()
        except Exception as exc:  # noqa: BLE001
            logger.warning("runtime llm config refresh failed for %s: %s", task_id, exc)
        self.engine_control.touch(task_id)
        if not await self._claim(task_id):
            self.active.discard(task_id)
            return
        try:
            ai_config = await self._get_ai_config(task_id)
            user_creds = self._user_credentials(ai_config)
            if user_creds is None and not self._env_credentials_available():
                await self._handoff_missing_credentials(task_id, ai_config)
                return
            with task_context(task_id, _engagement_of(task)):
                with use_user_creds(user_creds):
                    if str(task.get("state") or "") == "planning":
                        try:
                            await self.client.transition(
                                task_id, "running", actor="runtime",
                                reason="AI-native AgentSession started",
                            )
                        except Exception as transition_exc:  # noqa: BLE001
                            logger.warning(
                                "agent session planning->running transition failed %s: %s",
                                task_id, transition_exc,
                            )
                    result = await self.runtime.run_turn(
                        task_id, user_id=int(task.get("userId") or task.get("user_id") or 0))
            logger.info(
                "agent session task=%s status=%s reason=%s model_calls=%s tool_calls=%s",
                task_id, result.get("status"), result.get("reason"),
                result.get("model_calls"), result.get("tool_calls"),
            )
            # Expose the real runtime state in the event stream; never substitute
            # a deterministic planner if the session paused.
            if result.get("status") == "awaiting_user":
                self.steps.pop(task_id, None)
        except Exception as exc:  # noqa: BLE001 - surface real error, no rule fallback
            logger.exception("agent session failed task=%s: %s", task_id, exc)
            try:
                await self.client.append_event(task_id, "runtime_paused", {
                    "kind": "session_exception",
                    "reason": "runtime_exception",
                    "error": f"{type(exc).__name__}: {exc}",
                    "note": "AI session failed; runtime paused instead of substituting a rule planner.",
                })
            except Exception as append_exc:  # noqa: BLE001
                logger.warning("runtime_paused event failed: %s", append_exc)
        finally:
            await self._release(task_id)
            self.active.discard(task_id)

    # ---------------------------------------------------------------- B2 意图级并行

    def _step_budget(self, state: dict[str, object]) -> dict[str, int]:
        """一次推理轮的 ``budget`` 参数（**逐字**保留改动前的表达式）。

        串行路径必须与改动前完全一致，所以这行表达式原样留着：
        不"顺手"加字段、不改键序（它在 service 的 projection/projection_source 里
        会原样落进 context）。
        """
        return {**{k: int(state[k]) for k in ("steps", "seconds", "tokens")},
                **{f"max_{k}": v for k, v in self.budgets().items()}}

    def _shared_user_intent(self, hint: str = "", task_intent: str = "") -> str:
        """任务级 ``user_intent``：整个任务取**一次**，本轮所有意图共用这一份（需求 1）。

        优先级：任务自身的 ``userIntent`` → 显式 ``RUNTIME_USER_INTENT`` → 默认串，
        再拼 intent 配额提示。任务意图为空时才使用环境级默认值，避免把每个任务的
        prompt 都覆盖成同一个全局串。
        """
        base = str(task_intent or "").strip()
        _legacy_intent_parallel = _legacy_runtime_module("intent_parallel")
        if not base:
            base = (os.getenv("RUNTIME_USER_INTENT", "").strip()
                    or _legacy_intent_parallel.DEFAULT_USER_INTENT)
        return _legacy_intent_parallel.shared_user_intent(
            base, hint)

    def _fanout_config(self):
        """意图级并行的开关/并发度：``AIAS_FANOUT`` / ``AIAS_FANOUT_CONCURRENCY``。

        配置写错（例如并发度 99）不能把 worker 打瘸：``FanOutConfig`` 对越界值会抛
        （那是给服务层的严格校验），tick 这里接住并回落默认配置 + 记 warning ——
        本轮退化成串行单步，而不是整轮 tick 失败。
        """
        from .fanout import FanOutConfig

        try:
            return FanOutConfig.from_env()
        except Exception as exc:  # noqa: BLE001 配置坏了 = 本轮不并行，不是 tick 失败
            logger.warning("fanout config invalid, fall back to defaults: %s", exc)
            return FanOutConfig()

    # ------------------------------------------------- S5-02 矩阵运行时接线
    def _matrix_runtime(self):
        """取矩阵运行时（注入优先，否则进程单例；不可用返回 None）。"""
        if self.matrix_runtime is not None:
            return self.matrix_runtime
        try:
            from .matrix_runtime import get_matrix_runtime

            return get_matrix_runtime()
        except Exception as exc:  # noqa: BLE001 - 矩阵不可用=退化回旧规划
            logger.warning("matrix runtime unavailable: %s", exc)
            return None

    @staticmethod
    def _matrix_cell_of(node: object) -> dict | None:
        """取意图节点 payload 里的 ``matrix_cell``（没有返回 None）。"""
        payload = None
        if isinstance(node, dict):
            payload = node.get("payload") if isinstance(node.get("payload"), dict) else node
        else:
            payload = getattr(node, "payload", None)
        if not isinstance(payload, dict):
            return None
        cell = payload.get("matrix_cell")
        return dict(cell) if isinstance(cell, dict) and cell.get("cell_id") is not None else None

    def _matrix_cells_in_plan(self, plan: object) -> list[int]:
        """本次计划（frontier）里矩阵意图的 cell_id 列表（兜底释放用）。"""
        out: list[int] = []
        for node in (getattr(plan, "frontier", None) or ()):
            cell = self._matrix_cell_of(node)
            if cell is None:
                continue
            try:
                value = int(cell.get("cell_id"))
            except (TypeError, ValueError):
                continue
            if value not in out:
                out.append(value)
        return out

    def _matrix_asset_cache(self, task_id: str) -> dict[str, int]:
        """与 service 共享同一份资产节点索引（runtime 是真 ReasoningRuntime 时）。"""
        shared = getattr(self.runtime, "_exploration_asset_nodes", None)
        if isinstance(shared, dict):
            return shared.setdefault(str(task_id), {})
        return self._matrix_asset_nodes.setdefault(str(task_id), {})

    def _matrix_anchor_asset(self, task_id: str, graph: object, intent_id: int,
                             cell: Mapping[str, Any],
                             assets: Sequence[Mapping[str, Any]]) -> int | None:
        """把 cell 的资产建/复用为 ExplorationGraph 的 ASSET 节点并 anchor 到意图。"""
        target_ref = str(cell.get("asset_ref") or cell.get("asset_key") or "")
        if not target_ref:
            return None
        asset = next((item for item in assets
                      if isinstance(item, Mapping)
                      and str(item.get("ref") or item.get("asset_ref") or "") == target_ref),
                     None)
        if asset is None:
            return None
        key = str(asset.get("natural_key") or asset.get("ref") or asset.get("asset_id") or "")
        if not key:
            return None
        cache = self._matrix_asset_cache(str(task_id))
        node_id = cache.get(key)
        if node_id is None:
            payload = {
                field: asset.get(field)
                for field in ("asset_id", "ref", "type", "domain", "ip", "url", "method",
                              "port", "service_name", "technologies", "last_seen")
                if asset.get(field) not in (None, "", [], {})
            }
            payload["asset_key"] = key
            add_asset = getattr(graph, "add_asset", None)
            if not callable(add_asset):
                return None
            node_id = int(add_asset(payload, origin="runtime"))
            cache[key] = node_id
        try:
            graph.anchor(int(intent_id), int(node_id))
        except Exception as exc:  # noqa: BLE001 - 血缘写失败不拖垮规划
            logger.warning("matrix asset anchor %s failed: %s", task_id, exc)
            return None
        return int(node_id)

    async def _matrix_plan(self, task_id: str, graph: object, *,
                           limits: dict[str, int] | None = None,
                           limit: int = 3) -> dict:
        """前沿不足时，从任务资产视图长出的矩阵 cell 补成真实意图。

        只在「图可用 + 有任务资产 + 前沿 < 2 且前沿里没有待跑的矩阵意图」时介入；
        每条新意图带 ``matrix_cell`` payload（service 据此把指派写进当步 prompt），
        资产节点经 ``graph.add_asset``/``graph.anchor`` 挂到意图上。无资产时
        一个意图都不加，旧规划逐字不变。
        """
        if graph is None:
            return {}
        try:
            runtime = self._matrix_runtime()
            if runtime is None or not bool(getattr(runtime, "enabled", False)):
                return {}
            assets = runtime.task_assets(str(task_id))
            if not assets:
                return {}
            concurrency = max(1, int(limit or 1))
            try:
                frontier = list(graph.frontier(limit=concurrency))
            except Exception:  # noqa: BLE001 - 前沿读不到=不补，交给旧降级链
                return {}
            if any(self._matrix_cell_of(node) for node in frontier):
                return {}
            slots = min(concurrency, 2) - len(frontier)
            if slots <= 0:
                return {}
            task_budget = None
            if isinstance(limits, Mapping) and int(limits.get("steps") or 0) > 0:
                task_budget = {"steps_limit": int(limits["steps"])}
            added: list[dict] = []
            for index in range(slots):
                assignment = runtime.claim_next(
                    str(task_id), assets=assets, task_budget=task_budget,
                    requeue_blocked=(index == 0),
                )
                if not assignment:
                    break
                cell = dict(assignment)
                try:
                    node_id = int(graph.add_intent({
                        "summary": str(cell.get("summary") or "")[:240],
                        "task_id": str(task_id),
                        "origin": "matrix",
                        "user_intent": str(cell.get("summary") or "")[:200],
                        "matrix_cell": cell,
                    }, priority=0, origin="matrix"))
                except Exception as exc:  # noqa: BLE001
                    logger.warning("matrix intent add %s failed: %s", task_id, exc)
                    try:
                        runtime.record_outcome(
                            str(task_id), cell.get("cell_id"), ok=False,
                            reason=f"intent_create_failed: {type(exc).__name__}",
                        )
                    except Exception:  # noqa: BLE001
                        pass
                    break
                asset_node = self._matrix_anchor_asset(
                    str(task_id), graph, node_id, cell, assets)
                added.append({
                    "intent_id": int(node_id),
                    "cell_id": int(cell.get("cell_id") or 0),
                    "asset_node_id": asset_node,
                })
            return {"added": added} if added else {}
        except Exception as exc:  # noqa: BLE001 - 矩阵规划失败只降级，不影响旧轮次
            logger.warning("matrix plan %s degraded: %s", task_id, exc)
            return {"degraded": f"matrix_plan_failed: {type(exc).__name__}: {exc}"[:300]}

    async def _release_matrix_pending(self, task_id: str, cell_ids: list[int],
                                      reason: str = "matrix cell not completed in this tick") -> int:
        """本轮认领但 service 未落结论的 cell（仍 inflight）→ blocked（可 requeue）。"""
        if not cell_ids:
            return 0
        runtime = self._matrix_runtime()
        if runtime is None or not bool(getattr(runtime, "enabled", False)):
            return 0
        try:
            return int(runtime.release_pending(str(task_id), cell_ids, reason=reason))
        except Exception as exc:  # noqa: BLE001
            logger.warning("matrix release pending %s failed: %s", task_id, exc)
            return 0

    async def _intent_plan(self, task_id: str, state: dict[str, object], *,
                           hint: str = "",
                           limits: dict[str, int] | None = None,
                           task_intent: str = "",
                           ) -> "intent_parallel.IntentPlan":
        """本 tick 的意图级并行计划：串行还是并行、并行哪些意图、每人分多少。

        串行判定的三条正常来源：``AIAS_FANOUT=0``、并发度 1、前沿不足 2 条；
        图不可用 / 前沿取不到 / 预算耗尽 → 同样是串行但带 ``degraded``（需求 6：
        不抛、记事件、任务继续）。
        """
        config = self._fanout_config()
        graph = None
        graph_note = ""
        try:
            graph_for = getattr(self.runtime, "graph_for", None)
            if callable(graph_for):
                graph = await graph_for(task_id)
        except Exception as exc:  # noqa: BLE001 图坏了 → 降级回旧单步
            graph = None
            graph_note = f"graph_unavailable: {type(exc).__name__}: {exc}"[:300]
        # ``limits`` 由调用方（_process_task）已经算好：预算口径在这里只解析一次，
        # 免得"本步预算"和"剩余预算 B"来自两次不同的解析。
        resolved = limits
        if resolved is None:
            context = state.get("context") if isinstance(state.get("context"), dict) else None
            resolved = self.budgets(context)
        used = int(state.get("tokens") or 0)
        remaining = max(0, int(resolved.get("tokens") or 0) - used)
        # B2 拓扑扩展（最后一块）：并行轮只取前沿上限 N，而前沿常常撑不起一轮并行（< 2 条）。
        # 先按「剩余槽位」补意图，再让 build_plan 看补过的前沿 —— 否则"并行"永远只有 1 条，
        # 等于把 N 写进了文档却没写进图里。关掉/图坏/前沿已够/深度到顶/预算不足都在 topology
        # 或 _expand_frontier 里各自退化成"不扩"或"只扩 1 条"，这里不解释、不抛。
        # S5-02：前沿不足时先让攻击矩阵从任务资产长出真实意图（带 matrix_cell
        # payload）。无资产/总开关关闭时返回 {}，下面拓扑扩展与旧行为逐字一致。
        matrix_note = await self._matrix_plan(
            task_id, graph, limits=resolved, limit=int(config.limit))
        if not matrix_note.get("added"):
            await self._expand_frontier(task_id, graph, config=config,
                                        limit=int(config.limit), remaining=remaining)
        _legacy_intent_parallel = _legacy_runtime_module("intent_parallel")
        plan = _legacy_intent_parallel.build_plan(
            task_id=task_id,
            graph=graph,
            enabled=bool(config.enabled),
            concurrency=int(config.limit),
            user_intent=self._shared_user_intent(hint, task_intent),
            budget=self._step_budget(state),
            remaining_tokens=remaining,
            used_tokens=used,
        )
        # 串行计划也可能有真实 frontier 意图（并发度 1 / 前沿不足 / 预算耗尽）。
        # 把第一条带进 plan.frontier，交给 _process_task 串行分支作为 step(intent_id=...)
        # 复用；取不到就维持空 frontier，调用形状与旧行为一致。
        # ``AIAS_FANOUT=0`` 是显式退回旧行为的开关：保持旧的 step 调用形状（不传
        # intent_id），与既有契约测试 ``test_fanout_disabled_keeps_the_legacy...`` 一致。
        if plan.serial and not plan.frontier and graph is not None \
                and plan.reason != "fanout_disabled":
            try:
                first = list(graph.frontier(limit=1))
            except Exception as exc:  # noqa: BLE001 - 前沿取不到就退回旧单步
                first = []
                logger.warning("runtime serial frontier %s degraded: %s", task_id, exc)
            if first:
                plan.frontier = first
        # AIAS_FANOUT=0 是显式旧行为开关；但矩阵 cell 是本轮刚认领的真实指派，
        # 不把它交进 serial 分支就等于白扣预算/永远不执行。只在首条意图确为
        # 矩阵意图时附加，无资产场景调用形状仍逐字不变。
        if plan.serial and not plan.frontier and graph is not None \
                and plan.reason == "fanout_disabled":
            try:
                first = list(graph.frontier(limit=1))
            except Exception:  # noqa: BLE001
                first = []
            if first and self._matrix_cell_of(first[0]) is not None:
                plan.frontier = first
        if graph_note:
            # 具体异常比 build_plan 的通用原因更有排障价值（"图坏了" + 到底为什么）。
            plan.degraded = graph_note
            plan.reason = plan.reason or "graph_unavailable"
        return plan

    async def _expand_frontier(self, task_id: str, graph: object, *, config: object,
                               limit: int, remaining: int) -> dict:
        """并行轮开跑前补前沿（B2 拓扑扩展）：只在**前沿撑不起一轮并行**时补。

        不扩的四条来源（都不是失败）：``AIAS_FANOUT=0``、并发度 1、前沿已经有 ≥2 条
        （``build_plan`` 已经能进并行轮，再塞意图只会把同一份 B 切得更碎，而且与
        「按真正派发出去的意图数收费」的既有口径冲突，见 ``tests/test_worker_step_cost.py``）、
        预算已耗尽；一条降级来源：拓扑层自己抛了 → 记 warning 继续跑本轮的旧单步。
        返回拓扑结局的 dict（供测试/审计读），不扩时返回空 dict。
        """
        if graph is None or not bool(getattr(config, "enabled", True)) or int(limit) <= 1:
            return {}
        if int(remaining) <= 0:
            # 没预算了：build_plan 自己会退化成本轮单步，再往图里塞意图是白占前沿。
            return {}
        try:
            frontier = list(graph.frontier(limit=int(limit)))
            if len(frontier) >= 2:
                return {}
            from app.runtime import topology

            decision = await topology.expand(
                graph=graph, task_id=task_id, concurrency=int(limit),
                slots=max(0, int(limit) - len(frontier)),
                remaining_budget=int(remaining), client=self.client,
                origin="planner_topology",
            )
            return decision.as_dict()
        except Exception as exc:  # noqa: BLE001 扩展失败只是"这轮不扩"，不是任务失败
            logger.warning("runtime planner topology %s degraded: %s", task_id, exc)
            return {"degraded": f"topology_failed: {type(exc).__name__}: {exc}"[:300]}

    @staticmethod
    def _executed_steps(plan: "intent_parallel.IntentPlan", note: dict) -> int:
        """并行轮实际花掉的步数（成本墙口径，见 ``_process_task`` 里的注释）。

        ``note["fallback"] == "single_step"`` 时说明并行层炸了、退化成一次
        ``runtime.step`` —— 那时只花 1 步。其余情况按派发出去的意图数收。
        """
        if str(note.get("fallback") or "") == "single_step":
            return 1
        intents = note.get("intents")
        if intents is None:
            intents = len(getattr(plan, "frontier", ()) or ())
        try:
            value = int(intents)
        except (TypeError, ValueError):  # pragma: no cover - 桩件乱传
            value = 0
        return max(1, value)

    @staticmethod
    def _first_frontier_intent_id(plan: "intent_parallel.IntentPlan") -> int | None:
        """First planned frontier intent as an int graph id (None when none/invalid)."""
        for item in (getattr(plan, "frontier", None) or ()):
            raw = item if isinstance(item, (int, str)) else getattr(item, "id", None)
            if raw is None and isinstance(item, dict):
                raw = item.get("intent_id", item.get("id"))
            if raw is None:
                continue
            try:
                return int(str(raw).strip())
            except (TypeError, ValueError):
                continue
        return None

    async def _parallel_step(self, task_id: str, plan: "intent_parallel.IntentPlan"
                             ) -> tuple[dict, dict]:
        """意图级并行跑一轮：frontier → ``step_many``（FanOutRunner）→ 归并 → 交给下游落库。

        任何失败（runtime 没有 ``step_many`` / ``step_many`` 自己抛 / 归并炸了）都
        **不往上抛**：记一条 ``intent_parallel`` 事件 + 退化成本轮单步
        （``runtime.step`` 一次，与旧行为一致），任务继续（需求 6）。
        """
        started = time.time()
        try:
            step_many = getattr(self.runtime, "step_many", None)
            if not callable(step_many):
                raise RuntimeError("runtime has no step_many")
            out = await step_many(
                task_id,
                intents=list(plan.frontier),
                concurrency=int(plan.limit),
                user_intent=plan.user_intent,
                budget=plan.budget,
                budget_shares=list(plan.shares),
            )
            data = out if isinstance(out, dict) else {}
            merged = data.get("merged") if isinstance(data.get("merged"), dict) else {}
            budget_report = data.get("budget") if isinstance(data.get("budget"), dict) else {}
            parallel = data.get("parallel") if isinstance(data.get("parallel"), dict) else {}
            note = {
                "intents": len(plan.frontier),
                "concurrency": int(plan.limit),
                "shares": list(plan.shares),
                "done": int(merged.get("done") or 0),
                "failed": int(merged.get("failed") or 0),
                "skipped": int(merged.get("skipped") or 0),
                "tokens": int(merged.get("tokens") or 0),
                "evidence_written": int(merged.get("evidence_written") or 0),
                "over_budget": list(budget_report.get("over") or []),
                "requeues": int(parallel.get("requeues") or 0),
                "degraded": str(data.get("degraded") or plan.degraded or "")[:300],
                "elapsed": round(time.time() - started, 3),
            }
            await self._record_intent_parallel_event(task_id, note)
            aggregate = data.get("aggregate")
            return (aggregate if isinstance(aggregate, dict) else {}), note
        except Exception as exc:  # noqa: BLE001 并行这一层永远不许把任务打停
            reason = f"parallel_failed: {type(exc).__name__}: {exc}"[:300]
            logger.warning("runtime intent parallel %s degraded, fall back to single step: %s",
                           task_id, reason)
            note = {"degraded": reason, "fallback": "single_step",
                    "intents": len(plan.frontier), "concurrency": int(plan.limit),
                    "elapsed": round(time.time() - started, 3)}
            await self._record_intent_parallel_event(task_id, note)
            serial_intent_id = self._first_frontier_intent_id(plan)
            if serial_intent_id is not None:
                result = await self.runtime.step(
                    task_id, budget=plan.budget, user_intent=plan.user_intent,
                    intent_id=serial_intent_id,
                )
            else:
                result = await self.runtime.step(task_id, budget=plan.budget,
                                                 user_intent=plan.user_intent)
            return result, note

    async def _record_intent_parallel_event(self, task_id: str, note: dict) -> None:
        """一轮意图级并行的收口事件（尽力而为：审计写失败只告警，不影响推理）。"""
        try:
            await self.client.append_event(str(task_id), "intent_parallel", dict(note))
        except Exception as exc:  # noqa: BLE001
            logger.warning("runtime intent_parallel event %s failed: %s", task_id, exc)

    async def _redis_client(self):
        """Resolve a Redis client; None means "no cross-instance lease"."""
        if self.redis is not None:
            return self.redis
        url = os.getenv("REDIS_URL")
        if not url:
            return None
        try:
            import redis.asyncio as redis

            self.redis = redis.from_url(url, decode_responses=True)
        except Exception as exc:
            logger.warning("runtime lease unavailable, fail-open (no redis client): %s", exc)
            return None
        return self.redis

    async def _claim(self, task_id: str) -> bool:
        """Cross-instance lease; fail-open only when Redis is unreachable."""
        client = await self._redis_client()
        if client is None:
            return True
        key = self.lease_key(task_id)
        try:
            if await client.set(key, self.worker_id, nx=True, ex=self.lease_seconds):
                return True
            return (await client.get(key)) == self.worker_id
        except Exception as exc:
            logger.warning(
                "runtime lease claim failed for %s, fail-open: %s", task_id, exc
            )
            return True

    async def _release(self, task_id: str) -> None:
        client = await self._redis_client()
        if client is None:
            return
        key = self.lease_key(task_id)
        try:
            if (await client.get(key)) == self.worker_id:
                await client.delete(key)
        except Exception as exc:
            logger.warning("runtime lease release failed for %s: %s", task_id, exc)

    async def _lease_handle(self):
        """两级租约用的 lease 句柄；没有 redis → None（fail-open，单进程行为不变）。"""
        store = await self._redis_client()
        if store is None or not getattr(self, "two_level_lease", True):
            return None
        return IntentLease(store)

    async def _acquire_leader(self) -> tuple[bool, str]:
        """第一级 leader lease：键 ``runtime:leader``，只有 holder 才调度本轮。

        S6-01：N 个 worker 同时扫任务/同时扩节点会把同一个意图投 N 次，所以先抢
        进程级 leader。抢不到 = 本轮不是调度者 → 直接跳过（别的实例在调度）。
        租约是"少做事"的开关，不是可用性开关：redis 抖动一律 fail-open 放行。
        """
        lease = await self._lease_handle()
        if lease is None:
            return True, "no_redis"
        try:
            result = await lease.acquire_leader(self.worker_id, ttl=self.leader_ttl)
        except Exception as exc:  # noqa: BLE001 租约故障不许拖垮推理
            logger.warning("runtime leader lease failed for %s, fail-open: %s",
                           self.worker_id, exc)
            return True, "fail_open"
        return bool(result.ok), result.reason

    async def _release_leader(self) -> None:
        """放掉 leader lease（键 runtime:leader）：下一轮重新抢选，别长期霸占。"""
        lease = await self._lease_handle()
        if lease is None:
            return
        try:
            await lease.release_leader(self.worker_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning("runtime leader lease release failed: %s", exc)

    async def _acquire_intent_lease(self, task_id: str,
                                    intent_label: str | None = None) -> tuple[bool, str]:
        """第二级 intent lease：键 ``runtime:intent:<task>:<intent>``，CAS 只有一个 holder。

        S6-01：同一 intent 同一时刻只能有一个 worker 在跑。抢不到 = 别人拿着 →
        返回 False，调用方跳过本轮（不重试、不自旋，避免两边同时写证据）。
        """
        lease = await self._lease_handle()
        if lease is None:
            return True, "no_redis"
        label = self._clip_intent(intent_label) or self.intent_label(task_id)
        key = f"{INTENT_PREFIX}{task_id}:{label}"
        try:
            result = await lease.acquire_lease(key, self.worker_id,
                                               ttl=self.intent_lease_ttl)
        except Exception as exc:  # noqa: BLE001
            logger.warning("runtime intent lease %s failed, fail-open: %s", key, exc)
            return True, "fail_open"
        if result.ok:
            self._intent_lease_key[str(task_id)] = key
        return bool(result.ok), result.reason

    async def _release_intent_lease(self, task_id: str) -> None:
        """放掉本轮的 intent 租约（只删自己持有的键，别人的锁不碰）。"""
        key = self._intent_lease_key.pop(str(task_id), "")
        if not key:
            return
        lease = await self._lease_handle()
        if lease is None:
            return
        try:
            await lease.release_lease(key, self.worker_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning("runtime intent lease release %s failed: %s", key, exc)

    async def run_forever(self) -> None:
        logger.info(
            "ReasoningRuntime worker started interval=%s budgets=%s",
            self.interval, self.budgets(),
        )
        while True:
            try:
                await self.tick()
            except Exception:
                logger.exception("runtime worker tick failed")
            await self._wait_next_wake()

    async def _wait_next_wake(self) -> None:
        """Block on the Redis wake list (instant message wake) with poll fallback."""
        if not isinstance(self.runtime, AgentSession):
            await asyncio.sleep(self.interval)
            return
        try:
            client = await self._redis_client()
            blpop = getattr(client, "blpop", None) if client is not None else None
            if callable(blpop):
                await blpop(WAKE_KEY, timeout=max(1, int(self.interval)))
                return
        except Exception as exc:  # noqa: BLE001 - polling remains the safety net
            logger.debug("runtime wake wait fallback: %s", exc)
        await asyncio.sleep(self.interval)

    def start(self) -> None:
        if self.task is None or self.task.done():
            self.task = asyncio.create_task(self.run_forever())

    async def stop(self) -> None:
        if self.task is not None:
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass
            self.task = None

    # ---------------------------------------------------------------- S8-07 引擎接线

    async def _engine_tick(self, tasks: list[dict]) -> list[dict]:
        """S8-07：本 tick 的任务列表过一遍引擎调度器（统一派发 + 墙钟收尾）。

        入口是 ``runtime/dispatch.py`` 的 ``engine_tick(worker, tasks)``，它做三件事：
        1. 给带墙钟预算（``AIAS_TASK_WALL_CLOCK_SEC`` / 任务自带 ``timeoutSeconds``）
           的任务登记截止点；到点的走 settling → drain → 终局判定 → 定终态四阶段
           （真的调 ``client.finalize`` 写回），并从本 tick 的列表里摘掉；
        2. 心跳打拍 + 用任务自带的 ``updatedAt`` 判"有没有进展"，连续 k 次没有进展
           → 标记 stagnation 交给超时链（不在引擎层直接终止任务）；
        3. 按「优先级降序 → 先来 → 按 id」的确定性顺序返回本 tick 的处理顺序。

        开关与降级：``AIAS_ENGINE_TICK=0`` 直接原样返回；引擎层任何异常都降级成
        "原顺序返回"并打 warning —— 新通道不许让既有推理 tick 停摆。
        """
        try:
            from .dispatch import engine_tick

            ordered = await engine_tick(self, tasks)
        except Exception as exc:  # noqa: BLE001 引擎层故障 → 回退旧顺序
            logger.warning("engine tick unavailable, keep legacy order: %s: %s",
                           type(exc).__name__, exc)
            return tasks
        return ordered if isinstance(ordered, list) else tasks

    def _engine_record_result(self, task_id: str, state: dict | None = None) -> None:
        """S8-07：把一步结果交给引擎收尾链记账（同步、不阻塞、无引擎时空操作）。

        「超时不是崩溃」的全部要求落在这里：drain 期间到达的结果必须照样记账，
        收尾之后才到的结果必须丢弃并计数。两者都由 ``TimeoutChain.record_result``
        裁决，worker 只负责把"这一步发生了"这件事送过去。
        """
        engine = getattr(self, "_s8_07_engine", None)
        if engine is None:
            return
        try:
            engine.record_result(
                str(task_id),
                intent_id=self.intent_label(str(task_id)),
                outcome="step",
                detail={"steps": int((state or {}).get("steps") or 0),
                        "tokens": int((state or {}).get("tokens") or 0)},
            )
        except Exception as exc:  # noqa: BLE001 记账失败不许影响推理
            logger.warning("engine result accounting failed for %s: %s", task_id, exc)
