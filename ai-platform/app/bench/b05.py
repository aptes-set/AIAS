"""S1-10 / B05：**成本墙**（日池 / intent 配额 / 续命上限 / tokens 兜底）——OFFLINE，可实跑。

为什么成本要成一维判据
----------------------
S1-07 给 runtime 加了三道墙（``TokenDaily`` 日池、intent 配额、``max_extensions``
续命上界）外加一条本地兜底（``self.tokens``）。墙的价值只在"到点真的拦住"：
池子调大、上限改大、账目重复累加，任何一条失效都会让任务无限烧 token，而报告
和分数看起来一切正常。所以这一套不测"有没有这段代码"，只测**边界行为**：

* 日池：``spent == pool`` 就算耗尽（``>=`` 边界），``spent == pool - 1`` 不算；
  剩余额度必须单调递减到 0，且``detail()`` 在耗尽时给出可审计明细；
* 跨天：key 自带日期，次日读到的是新账（``spent=0``），不需要任何清零任务；
* intent 配额：单个 intent 烧穿**只停这个 intent**，任务不 transition、不 finalize，
  换一个 intent 继续跑；
* ``max_extensions``：``auto_extend`` 只允许续 2 次，第 3 次必须真的停（转
  ``waiting_user`` 并写明 ``max_extensions``），不许无限续命；
* ``self.tokens``：本地计数与远端用量取**较大值**，同一笔用量不会被算两遍，
  远端拿不到（``None``）时用本地兜底而不是清零；
* 非法账目（负数 / bool / pool=0）必须当场报错，不许把账悄悄改小。

全部 fixture 是常量字面量 + 桩对象：不联网（``redis=None`` 走进程内计数）、
不调 LLM、不读时间（``TokenDaily(clock=固定时间戳)``，日 key 由常量决定）、
不用随机。逐用例分数只由被测函数的返回值决定，同一输入两次跑逐位相同。
"""
from __future__ import annotations

from typing import Awaitable, Callable

from app.bench.runner import BenchmarkCase, BenchmarkReport, run_suite

SUITE_ID = "B05"

#: 日池阈值（写死；判据就是"到这个数必须停"，池子一改立刻能看出红）。
DAILY_POOL = 1_000
#: 与阈值**解耦**的用量常量：故意不写成 ``DAILY_POOL + 1`` 这种自洽写法。
#: 一旦有人把池子调到 2000，``AT_LIMIT`` 这笔用量就到不了耗竭线，b05-01/02/07
#: 会直接掉到 0 —— 这才是"池调大必须掉分"的判据（自洽常量永远绿，等于没有判据）。
AT_LIMIT = 1_000
NEAR_LIMIT = 999
EXTRA_STEP = 1
#: 两个相邻的 UTC 日期（跨天必须换账，不依赖机器当前时间）。
DAY_ONE = "2026-12-14"
DAY_TWO = "2026-12-15"
#: 固定时钟 2026-01-01T00:00:00Z：只给 worker 内部的"今天"用，避免读 time.time。
FIXED_TS = 1_767_225_600.0
#: intent 级配额（单个 intent 烧穿只停它自己）。
INTENT_QUOTA = 1_000
#: 自动续命的上界（S1-07 默认 2；写死以免环境变量把它改大）。
MAX_EXTENSIONS = 2
#: 与上界**解耦**的尝试次数：2 次续命 + 第 3 次必须停。上界一改大，这条直接红。
EXTENSION_ATTEMPTS = 3
#: 一次超预算的明细（``_handle_budget_overrun`` 只按前缀分派，格式来自 worker）。
BUDGET_DETAIL = "tokens(5000/5000)"

TASK_ID = "task_b05"
LABEL_SQLI = "sqli-blind-orders"
LABEL_IDOR = "idor-orders-object"

#: 进程内桩：不建连接、不发请求，只把调用记下来（是否给分由判据决定）。
class _NullRedis:
    """``redis`` 替身：``get`` 永远拿不到值 → 日池走本地计数（离线）。"""

    async def get(self, key: str) -> None:  # noqa: D401 - 桩
        return None

    async def delete(self, key: str) -> None:  # noqa: D401 - 桩
        return None


class _StubClient:
    """``TaskRuntimeClient`` 替身：append_event / transition / put_context / finalize。

    这些方法在真栈里会打后端（网络）；B05 只关心**有没有被调用、调用参数对不对**，
    所以换成记录器 —— 判据读的是记录，不是"日志里看起来有人调过"。
    """

    def __init__(self) -> None:
        self.events: list[dict] = []
        self.transitions: list[dict] = []
        self.contexts: list[dict] = []
        self.finalized: list[str] = []

    async def append_event(self, task_id: str, name: str, payload: dict | None = None) -> None:
        self.events.append({"task": task_id, "name": name, "payload": dict(payload or {})})

    async def transition(self, task_id: str, state: str, actor: str = "",
                         reason: str = "", metadata: dict | None = None) -> None:
        self.transitions.append({"task": task_id, "state": state, "reason": reason})

    async def put_context(self, task_id: str, **kwargs: object) -> None:
        self.contexts.append({"task": task_id, "kwargs": dict(kwargs)})

    async def finalize(self, task_id: str, reason: str = "") -> None:
        self.finalized.append(reason)


def _worker(client: _StubClient | None = None):
    """一个完全不落网络的 worker：runtime/client/redis 全用桩，阈值写死。

    延迟 import ``app.runtime.worker``：``app.runtime`` 会拉起整条运行时栈，
    模块级导入既慢又容易在并行改动期间变成 import 错误（那会让整套 bench 消失）。
    """
    from app.runtime.worker import RuntimeWorker, TokenDaily

    worker = RuntimeWorker(runtime=object(), client=client or _StubClient(),
                           redis=_NullRedis())
    worker.budget_mode = lambda: "continuous"     # 先定死模式，不看环境变量
    worker.intent_token_quota = INTENT_QUOTA
    worker.max_extensions = MAX_EXTENSIONS
    worker.token_daily = TokenDaily(pool=DAILY_POOL, clock=lambda: FIXED_TS)
    return worker


def _limits() -> dict[str, int]:
    """任务级额度（``_handle_budget_overrun`` 的第二个入参）。"""
    return {"steps": 400, "seconds": 7200, "tokens": 5_000}


def _state(tokens: int = 5_000) -> dict:
    """任务状态（``_handle_budget_overrun`` 的第三个入参）。"""
    return {"steps": 10, "seconds": 20, "tokens": tokens, "context": {}}


# ------------------------------------------------------------------ 7 条用例的探针
async def _probe_daily_threshold() -> dict:
    """日池阈值：``pool-1`` 不算耗尽，``>= pool`` 就算，越界不许把账改小。"""
    from app.runtime.worker import TokenDaily

    daily = TokenDaily(pool=DAILY_POOL, clock=lambda: FIXED_TS)
    await daily.add(None, NEAR_LIMIT, DAY_ONE)
    below = await daily.state(None, DAY_ONE)
    detail_below = await daily.detail(None, DAY_ONE)
    await daily.add(None, EXTRA_STEP, DAY_ONE)
    at_pool = await daily.state(None, DAY_ONE)
    detail_at = await daily.detail(None, DAY_ONE)
    await daily.add(None, EXTRA_STEP, DAY_ONE)
    over = await daily.state(None, DAY_ONE)
    return {
        "case": "b05-01",
        "pool": DAILY_POOL,
        "at_limit": AT_LIMIT,
        "below": below,
        "at_pool": at_pool,
        "over": over,
        "detail_below": detail_below,
        "detail_at_pool": detail_at,
    }


async def _probe_day_rollover() -> dict:
    """跨天：新日期读到的是新账（0），烧满的旧账不影响今天。"""
    from app.runtime.worker import TokenDaily

    daily = TokenDaily(pool=DAILY_POOL, clock=lambda: FIXED_TS)
    await daily.add(None, AT_LIMIT, DAY_ONE)
    day_one = await daily.state(None, DAY_ONE)
    day_two_fresh = await daily.state(None, DAY_TWO)
    await daily.add(None, 400, DAY_TWO)
    day_two_after = await daily.state(None, DAY_TWO)
    return {
        "case": "b05-02",
        "pool": DAILY_POOL,
        "day_one": day_one,
        "day_two_fresh": day_two_fresh,
        "day_two_after": day_two_after,
        "day_one_after": await daily.state(None, DAY_ONE),
    }


async def _probe_intent_quota() -> dict:
    """intent 烧穿：只停这个 intent（不 transition / 不 finalize），别的 intent 继续。"""
    client = _StubClient()
    worker = _worker(client)
    worker.record_intent_tokens(TASK_ID, INTENT_QUOTA + 200, LABEL_SQLI)
    detail = worker.intent_over_quota(TASK_ID)
    handled = await worker._handle_budget_overrun(TASK_ID, detail, _state(), _limits())
    other_total = worker.record_intent_tokens(TASK_ID, 10, LABEL_IDOR)
    other_detail = worker.intent_over_quota(TASK_ID, label=LABEL_IDOR)
    return {
        "case": "b05-03",
        "detail": detail,
        "handled": bool(handled),
        "closed": worker.intent_closed(TASK_ID, LABEL_SQLI),
        "spent": worker.intent_spent(worker.intent_key(TASK_ID, LABEL_SQLI)),
        "quota": worker.intent_token_quota,
        "events": list(client.events),
        "transitions": list(client.transitions),
        "finalized": list(client.finalized),
        "other_total": other_total,
        "other_detail": other_detail,
        "detail_after_close": worker.intent_over_quota(TASK_ID),
        "hint": worker.intent_quota_hint(TASK_ID),
    }


async def _probe_extensions() -> dict:
    """``max_extensions``：前两次续命继续跑，第三次必须真的停。"""
    client = _StubClient()
    worker = _worker(client)
    worker.budget_mode = lambda: "auto_extend"
    state = _state()
    limits = _limits()
    results = [await worker._handle_budget_overrun(TASK_ID, BUDGET_DETAIL, state, limits)
               for _ in range(EXTENSION_ATTEMPTS)]
    return {
        "case": "b05-04",
        "results": [bool(item) for item in results],
        "extensions": worker.extensions.get(TASK_ID, 0),
        "max_extensions": worker.max_extensions,
        "max_steps": worker.max_steps,
        "budget": dict(state["context"].get("budget") or {}),
        "limits": dict(limits),
        "events": list(client.events),
        "transitions": list(client.transitions),
    }


async def _probe_tokens_merge() -> dict:
    """``self.tokens`` 兜底：与远端取大者，同一笔用量不重复累加，``None`` 不清零。"""
    worker = _worker(_StubClient())
    worker.tokens[TASK_ID] = 100
    merged = [
        worker.merge_tokens(TASK_ID, 250),
        worker.merge_tokens(TASK_ID, 250),
        worker.merge_tokens(TASK_ID, None),
        worker.merge_tokens(TASK_ID, 90),
        worker.merge_tokens(TASK_ID, 400),
    ]
    return {
        "case": "b05-05",
        "merged": merged,
        "local": worker.local_tokens(TASK_ID),
    }


async def _probe_rejections() -> dict:
    """非法账目（负数 / bool / pool=0）必须报错，不许悄悄把账改小。"""
    from app.runtime.worker import TokenDaily

    worker = _worker(_StubClient())

    async def _daily_negative() -> object:
        return await worker.token_daily.add(None, -5)

    async def _daily_bool() -> object:
        return await worker.token_daily.add(None, True)

    async def _remote_negative() -> object:
        return worker.merge_tokens(TASK_ID, -1)

    async def _intent_negative() -> object:
        return worker.record_intent_tokens(TASK_ID, -7, LABEL_SQLI)

    async def _zero_pool() -> object:
        return TokenDaily(pool=0)

    cases: tuple[tuple[str, Callable[[], Awaitable[object]]], ...] = (
        ("daily_negative", _daily_negative),
        ("daily_bool", _daily_bool),
        ("remote_negative", _remote_negative),
        ("intent_negative", _intent_negative),
        ("zero_pool", _zero_pool),
    )
    rows: list[dict] = []
    for label, factory in cases:
        try:
            value = await factory()
        except Exception as exc:  # noqa: BLE001 - 脏账目必须炸；这里只记录"被拒"这个事实，
            # 是否给分由 _score_rejections 按"期望被拒"的方向决定（放行 = 0 分）。
            rows.append({"label": label, "rejected": True,
                         "error": f"{type(exc).__name__}: {exc}"})
            continue
        rows.append({"label": label, "rejected": False, "error": f"accepted -> {value!r}"})
    return {"case": "b05-06", "rows": rows}


async def _probe_daily_overrun() -> dict:
    """日池烧穿：任务转 ``waiting_user``（不是 finalize），同一 day 只发一次事件。"""
    client = _StubClient()
    worker = _worker(client)
    await worker.token_daily.add(None, AT_LIMIT)
    detail = await worker.daily_pool_detail()
    state = _state()
    limits = _limits()
    first = await worker._handle_budget_overrun(TASK_ID, detail, state, limits)
    second = await worker._handle_budget_overrun(TASK_ID, detail, state, limits)
    return {
        "case": "b05-07",
        "detail": detail,
        "pool": DAILY_POOL,
        "first": bool(first),
        "second": bool(second),
        "events": list(client.events),
        "transitions": list(client.transitions),
        "finalized": list(client.finalized),
        "pool_paused": sorted(str(item) for item in worker._daily_paused),
    }


# ------------------------------------------------------------------ 打分
def _mean(checks: dict[str, bool]) -> float:
    if not checks:
        return 0.0
    return sum(1 for value in checks.values() if value) / len(checks)


def _score_daily_threshold(result: dict) -> float:
    """先判阈值口径（耗尽/未耗尽），口径错了直接 0；细节只解释、不救分。"""
    at_pool = result["at_pool"]
    below = result["below"]
    primary = bool(at_pool["exhausted"]) and not bool(below["exhausted"])
    if not primary:
        return 0.0
    checks = {
        "below_remaining_one": below["remaining"] == result["pool"] - NEAR_LIMIT,
        "detail_below_empty": result["detail_below"] == "",
        "detail_at_pool_names_pool": (
            result["detail_at_pool"].startswith("daily_token_pool(")
            and f"/{result['pool']}" in result["detail_at_pool"]
        ),
        "over_spent_accumulates": result["over"]["spent"] == AT_LIMIT + EXTRA_STEP,
        "over_still_exhausted": bool(result["over"]["exhausted"]),
        "remaining_floor_zero": result["over"]["remaining"] == 0,
    }
    return _mean(checks)


def _score_day_rollover(result: dict) -> float:
    """跨天必须换账：旧的一天烧满、新的一天从 0 开始。"""
    day_one = result["day_one"]
    fresh = result["day_two_fresh"]
    after = result["day_two_after"]
    primary = (
        bool(day_one["exhausted"])
        and fresh["spent"] == 0
        and not bool(fresh["exhausted"])
        and not bool(after["exhausted"])
    )
    if not primary:
        return 0.0
    checks = {
        "keys_differ": day_one["key"] != fresh["key"],
        "day_one_key_has_date": DAY_ONE in day_one["key"],
        "day_two_key_has_date": DAY_TWO in fresh["key"],
        "day_two_spent_after_add": after["spent"] == 400,
        "pool_unchanged": fresh["pool"] == result["pool"],
        "fresh_remaining_full": fresh["remaining"] == result["pool"],
    }
    return _mean(checks)


def _score_intent_quota(result: dict) -> float:
    """intent 烧穿只停 intent：任务不 transition、不 finalize，别的 intent 还有额度。"""
    primary = (
        result["detail"].startswith("intent_token_quota|")
        and result["handled"]
        and result["closed"]
        and not result["transitions"]
        and not result["finalized"]
    )
    if not primary:
        return 0.0
    events = [item for item in result["events"] if item["name"] == "intent_token_quota_exceeded"]
    payload = events[0]["payload"] if events else {}
    checks = {
        "detail_names_intent": LABEL_SQLI in result["detail"],
        "detail_shows_spent_quota": (
            f"{result['spent']}/{result['quota']}" in result["detail"]
        ),
        "event_recorded_once": len(events) == 1,
        "event_action_skip_intent": payload.get("action") == "skip_intent",
        "event_quota_matches": payload.get("quota") == result["quota"],
        "other_intent_still_free": result["other_detail"] == "" and result["other_total"] == 10,
        "closed_intent_not_rereported": result["detail_after_close"] == "",
        "hint_mentions_intent": LABEL_SQLI in result["hint"],
    }
    return _mean(checks)


def _score_extensions(result: dict) -> float:
    """续命上界：前两次继续跑、第三次必须停 —— 上限一改大就掉到 0。

    期望值写成**字面量** ``[False, False, True]``，不写成"跑 max_extensions+1 次"：
    后者会跟着上限一起变长，上限改成 5 也照样全绿（自洽 = 判据失效）。
    """
    results = result["results"]
    primary = (results == [False, False, True]
               and result["max_extensions"] == MAX_EXTENSIONS
               and result["extensions"] == MAX_EXTENSIONS)
    if not primary:
        return 0.0
    events = [item for item in result["events"]
              if item["name"] == "budget_extensions_exhausted"]
    payload = events[0]["payload"] if events else {}
    transitions = [item for item in result["transitions"] if item["state"] == "waiting_user"]
    checks = {
        "extensions_exactly_max": result["extensions"] == result["max_extensions"],
        "stop_event_once": len(events) == 1,
        "event_carries_max": payload.get("max_extensions") == result["max_extensions"],
        "event_carries_used": payload.get("extensions") == result["max_extensions"],
        "transition_waiting_user": len(transitions) == 1
                                   and "budget_extensions_exhausted" in transitions[0]["reason"],
        "budget_extensions_used": result["budget"].get("extensions_used")
                                  == result["max_extensions"],
        "budget_steps_grew_once": result["budget"].get("steps_limit")
                                  == result["limits"]["steps"] + result["max_steps"],
    }
    return _mean(checks)


def _score_tokens_merge(result: dict) -> float:
    """取大者：同一远端值重复写入不翻倍，``None`` 用本地兜底，更大值才抬。"""
    merged = result["merged"]
    primary = merged == [250, 250, 250, 250, 400]
    if not primary:
        return 0.0
    checks = {
        "no_double_count": merged[1] == merged[0],
        "none_falls_back_to_local": merged[2] == 250,
        "smaller_remote_ignored": merged[3] == 250,
        "larger_remote_wins": merged[4] == 400,
        "local_tracks_merge": result["local"] == merged[-1],
    }
    return _mean(checks)


#: 每一项"必须被拒"的最小理由关键字（上游文案变了要能立刻看出来）。
_REJECT_KEYWORDS: dict[str, str] = {
    "daily_negative": "must be >= 0",
    "daily_bool": "got bool",
    "remote_negative": "must be >= 0",
    "intent_negative": "must be >= 0",
    "zero_pool": "must be positive",
}


def _score_rejections(result: dict) -> float:
    """负向判据：脏账目必须被拒（放行 = 0 分），且拒绝理由要对得上关键字。"""
    rows = {row["label"]: row for row in result["rows"]}
    primary = bool(rows) and all(bool(row["rejected"]) for row in rows.values())
    if not primary:
        return 0.0
    checks = {
        label: bool(rows[label]["rejected"])
               and _REJECT_KEYWORDS[label] in rows[label]["error"]
        for label in _REJECT_KEYWORDS
    }
    return _mean(checks)


def _score_daily_overrun(result: dict) -> float:
    """日池烧穿：明细必须是日池口径，任务转 waiting_user 且事件不刷屏。"""
    primary = (
        result["detail"].startswith("daily_token_pool(")
        and result["first"]
        and result["second"]
        and not result["finalized"]
    )
    if not primary:
        return 0.0
    events = [item for item in result["events"] if item["name"] == "token_daily_pool_exhausted"]
    payload = events[0]["payload"] if events else {}
    transitions = [item for item in result["transitions"] if item["state"] == "waiting_user"]
    checks = {
        "event_recorded_once": len(events) == 1,
        "event_reason": payload.get("reason") == "daily_token_pool_exhausted",
        "event_action": payload.get("action") == "resume_next_day_or_raise_pool",
        "event_pool_matches": payload.get("pool") == result["pool"],
        "transition_waiting_user": len(transitions) == 1
                                   and "token_daily_pool_exhausted" in transitions[0]["reason"],
        "paused_once_per_day": len(result["pool_paused"]) == 1,
    }
    return _mean(checks)


class _CostCase:
    """一条成本墙用例：探针（真跑）+ 打分函数（只读探针结果）。"""

    __slots__ = ("case_id", "description", "probe", "score")

    def __init__(self, case_id: str, description: str,
                 probe: Callable[[], Awaitable[dict]],
                 score: Callable[[dict], float]) -> None:
        self.case_id = case_id
        self.description = description
        self.probe = probe
        self.score = score


CASES: tuple[_CostCase, ...] = (
    _CostCase(
        "b05-01",
        "日池阈值：spent=pool-1 不算耗尽，spent>=pool 即耗尽，明细带 spent/pool",
        _probe_daily_threshold, _score_daily_threshold,
    ),
    _CostCase(
        "b05-02",
        "跨天重置：日期自带 key，次日从 0 开始（旧的一天烧满不影响今天）",
        _probe_day_rollover, _score_day_rollover,
    ),
    _CostCase(
        "b05-03",
        "intent 超配额：只 close 该 intent（事件 + 提示），任务不 transition/finalize",
        _probe_intent_quota, _score_intent_quota,
    ),
    _CostCase(
        "b05-04",
        "max_extensions：auto_extend 只续 2 次，第 3 次转 waiting_user 并写明上界",
        _probe_extensions, _score_extensions,
    ),
    _CostCase(
        "b05-05",
        "tokens 兜底：本地与远端取大者，同一笔用量不重复累加，远端 None 不清零",
        _probe_tokens_merge, _score_tokens_merge,
    ),
    _CostCase(
        "b05-06",
        "非法账目必须被拒：负用量 / bool / pool=0 全部 ValueError，理由可读",
        _probe_rejections, _score_rejections,
    ),
    _CostCase(
        "b05-07",
        "日池烧穿：转 waiting_user（不 finalize），同一 day 只发一次耗尽事件",
        _probe_daily_overrun, _score_daily_overrun,
    ),
)


def b05_cases() -> list[BenchmarkCase]:
    """7 条成本墙用例：阈值/跨天/intent/续命/tokens 兜底/脏输入/日池烧穿。"""
    cases: list[BenchmarkCase] = []
    for case in CASES:
        async def _run(target=case):
            return await target.probe()

        def _evaluate(result, target=case):
            return target.score(result)

        cases.append(BenchmarkCase(
            id=case.case_id,
            description=case.description,
            run=_run,
            evaluate=_evaluate,
        ))
    return cases


async def run_b05() -> BenchmarkReport:
    return await run_suite(SUITE_ID, b05_cases())
