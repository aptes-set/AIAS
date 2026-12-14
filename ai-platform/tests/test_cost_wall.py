"""S1-07 成本墙：日池 / intent 配额 / max_extensions / `self.tokens` 本地兜底。

四件事都得真的拦住 token，而不是只让门禁的正则变绿：

1. 日池（``TokenDaily``）：按 UTC 日期分账（key 里带日期），同一天累计到阈值 → 判定
   「今日额度耗尽」并把任务转 waiting_user；换一天读到的就是新 key（自动重置）。
   计数优先用 worker 租约那同一个 redis 客户端，没有 redis 时回落进程内计数。
2. intent 配额：单个 intent 烧穿自己的上限 → 只停这个 intent（事件 + 关停标记），
   任务本身继续跑（不 transition、不 finalize）。
3. ``max_extensions``：``auto_extend`` 原来每次 token 耗尽都追加一个 chunk，等于无限续命；
   现在有上界，到顶就真的停（断言扩展次数，不只看布尔）。
4. ``self.tokens``：远端拿不到用量时用本地计数；远端能拿到时取较大值，不重复累加。

反例断言在最后：负值/非法值不许被静默接受（否则"负用量"等于把配额偷偷退回去）。
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.runtime.worker import (  # noqa: E402
    DEFAULT_DAILY_TOKEN_POOL,
    DEFAULT_INTENT_TOKEN_QUOTA,
    DEFAULT_MAX_EXTENSIONS,
    RuntimeWorker,
    TokenDaily,
)


# ---------------------------------------------------------------- 测试桩


class _FakeRedis:
    """GET / SET / INCRBY / EXPIRE / DEL 的内存实现（就是 Daily 池用到的那几个）。"""

    def __init__(self, fail: bool = False):
        self.store: dict[str, int] = {}
        self.ttl: dict[str, int] = {}
        self.fail = fail

    async def get(self, key):
        if self.fail:
            raise RuntimeError("redis down")
        return self.store.get(key)

    async def set(self, key, value, nx: bool = False, ex: int | None = None):
        if self.fail:
            raise RuntimeError("redis down")
        if nx and key in self.store:
            return None
        self.store[key] = int(value)
        return True

    async def incrby(self, key, amount):
        if self.fail:
            raise RuntimeError("redis down")
        self.store[key] = int(self.store.get(key, 0)) + int(amount)
        return self.store[key]

    async def expire(self, key, ttl):
        if self.fail:
            raise RuntimeError("redis down")
        self.ttl[key] = int(ttl)
        return True

    async def delete(self, key):
        if self.fail:
            raise RuntimeError("redis down")
        return 1 if self.store.pop(key, None) is not None else 0

    async def aclose(self):
        return None


class _FakeClient:
    """backend TaskRuntime 的最小桩；``remote=False`` 模拟"远端拿不到用量"。"""

    def __init__(self, task_id: str = "t1", state: dict | None = None,
                 remote: bool = True):
        self.task_id = task_id
        self.state = state or {"steps": 0, "seconds_spent": 0,
                               "tokens_spent": 0, "context": {}}
        self.remote = remote
        self.finalized: list[tuple[str, str]] = []
        self.transitions: list[tuple[str, str, str]] = []
        self.events: list[tuple[str, str, dict]] = []
        self.put_calls: list[dict] = []

    async def list_tasks(self, state: str, limit: int = 50):
        if state != "running":
            return []
        return [{"taskId": self.task_id, "mode": "recon", "state": state}]

    async def finalize(self, task_id: str, reason: str):
        self.finalized.append((task_id, reason))
        return {"taskId": task_id}

    async def transition(self, task_id: str, to_state: str, *, actor="runtime",
                         reason="", metadata=None):
        self.transitions.append((task_id, to_state, reason))
        return {"taskId": task_id, "state": to_state}

    async def append_event(self, task_id: str, event_type: str, payload):
        self.events.append((task_id, event_type,
                            payload if isinstance(payload, dict) else {"payload": payload}))
        return {"type": event_type}

    async def get_context(self, task_id: str):
        if not self.remote:
            raise RuntimeError("context api unavailable")
        return dict(self.state)

    async def put_context(self, task_id: str, *, context=None, steps=None,
                          seconds_spent=None, tokens_spent=None):
        self.put_calls.append({"context": context, "steps": steps,
                               "seconds_spent": seconds_spent, "tokens_spent": tokens_spent})
        if steps is not None:
            self.state["steps"] = steps
        if seconds_spent is not None:
            self.state["seconds_spent"] = seconds_spent
        if tokens_spent is not None:
            self.state["tokens_spent"] = tokens_spent
        if context is not None:
            self.state["context"] = context
        return dict(self.state)


class _FakeRuntime:
    def __init__(self, usage: dict | None = None, frame: dict | None = None):
        self.steps: list[dict] = []
        self.usage = usage or {}
        self.frame = frame or {"decision": "continue"}

    async def step(self, task_id: str, budget: dict | None = None, user_intent: str = ""):
        self.steps.append({"task_id": task_id, **(budget or {}), "user_intent": user_intent})
        return {"ok": True, "usage": dict(self.usage), "frame": dict(self.frame)}


def _worker(client, runtime, **kwargs) -> RuntimeWorker:
    worker = RuntimeWorker(client=client, runtime=runtime, interval=0, **kwargs)
    worker._claim = lambda task_id: asyncio.sleep(0, result=True)  # type: ignore[assignment]
    worker._release = lambda task_id: asyncio.sleep(0, result=None)  # type: ignore[assignment]
    return worker


@pytest.fixture(autouse=True)
def _no_redis_url(monkeypatch):
    """默认不连真 redis：日池走进程内回落（需要 redis 的用例自己注入 _FakeRedis）。"""
    monkeypatch.delenv("REDIS_URL", raising=False)


# ---------------------------------------------------------------- 1) 日池


def test_daily_pool_accumulates_then_flags_today_exhausted():
    day = "2026-12-14"
    pool = TokenDaily(pool=1000)

    assert asyncio.run(pool.add(None, 600, day=day)) == 600
    assert pool.exhausted(asyncio.run(pool.spent(None, day=day))) is False
    assert asyncio.run(pool.detail(None, day=day)) == ""

    assert asyncio.run(pool.add(None, 600, day=day)) == 1200  # 同一天继续累计
    assert asyncio.run(pool.spent(None, day=day)) == 1200
    assert pool.exhausted(asyncio.run(pool.spent(None, day=day))) is True
    detail = asyncio.run(pool.detail(None, day=day))
    assert detail.startswith("daily_token_pool(1200/1000")
    assert day in detail, "判定里必须带上是哪一天，否则跨天/调额时说不清"


def test_daily_pool_key_carries_the_date_so_next_day_resets():
    day1, day2 = "2026-12-14", "2026-12-15"
    pool = TokenDaily(pool=1000)

    asyncio.run(pool.add(None, 1200, day=day1))
    assert pool.exhausted(asyncio.run(pool.spent(None, day=day1))) is True
    assert pool.key_for(day1).endswith(day1)

    # 伪造次日：同一个对象、同一份代码路径，读到的是新 key → 额度回到 0
    assert pool.key_for(day2) != pool.key_for(day1)
    assert asyncio.run(pool.spent(None, day=day2)) == 0
    assert asyncio.run(pool.detail(None, day=day2)) == ""
    assert pool.exhausted(asyncio.run(pool.spent(None, day=day2))) is False


def test_daily_pool_uses_the_worker_redis_client_when_available():
    redis = _FakeRedis()
    pool = TokenDaily(pool=1000)

    asyncio.run(pool.add(redis, 400, day="2026-12-14"))
    key = "runtime:tokens:daily:2026-12-14"
    assert redis.store[key] == 400, "日池计数要走 redis（与租约同一套客户端）"
    assert redis.ttl[key] > 0, "key 必须带 TTL，别在 redis 里留一辈子的垃圾"

    state = asyncio.run(pool.state(redis, day="2026-12-14"))
    assert state["source"] == "redis" and state["spent"] == 400

    # 另一个 worker 实例（跨进程场景）读到同一份计数，并在此基础上累加
    other = TokenDaily(pool=1000)
    assert asyncio.run(other.spent(redis, day="2026-12-14")) == 400
    assert asyncio.run(other.add(redis, 700, day="2026-12-14")) == 1100
    assert asyncio.run(other.state(redis, day="2026-12-14"))["exhausted"] is True


def test_daily_pool_falls_back_to_process_local_when_redis_breaks():
    redis = _FakeRedis(fail=True)
    pool = TokenDaily(pool=1000)

    assert asyncio.run(pool.add(redis, 900, day="2026-12-14")) == 900, \
        "redis 挂了也要记账（进程内兜底），不能当没花过"
    assert asyncio.run(pool.state(redis, day="2026-12-14"))["source"] == "local"
    assert pool.exhausted(asyncio.run(pool.spent(redis, day="2026-12-14"))) is False
    asyncio.run(pool.add(redis, 200, day="2026-12-14"))
    assert pool.exhausted(asyncio.run(pool.spent(redis, day="2026-12-14"))) is True


def test_worker_parks_the_task_when_today_pool_is_gone(monkeypatch):
    import time

    monkeypatch.setenv("RUNTIME_DAILY_TOKEN_POOL", "1000")
    redis = _FakeRedis()
    client = _FakeClient()
    runtime = _FakeRuntime(usage={"total_tokens": 1200})
    worker = _worker(client, runtime, max_steps=50)
    worker.redis = redis

    asyncio.run(worker.tick())  # 一步就烧掉 1200 > 池 1000
    daily = asyncio.run(worker.daily_pool_state())
    assert daily["pool"] == 1000 and daily["spent"] == 1200
    assert daily["exhausted"] is True and daily["source"] == "redis"

    asyncio.run(worker.tick())  # 第二 tick：日池判定耗尽 → 不再烧 fuel
    assert len(runtime.steps) == 1, "今日额度耗尽后不许继续调模型"
    assert client.finalized == [], "日池耗尽只是暂停，不是替用户结束任务"
    assert client.transitions and client.transitions[0][1] == "waiting_user"
    assert "token_daily_pool_exhausted" in client.transitions[0][2]
    event = [e for e in client.events if e[1] == "token_daily_pool_exhausted"]
    assert event, "必须留下证据事件（否则用户不知道为什么停了）"
    assert event[0][2]["day"] and event[0][2]["spent"] == 1200

    # 次日：key 换成新日期 → 额度恢复，任务继续推进（不需要任何手工清零）
    worker.token_daily = TokenDaily(pool=1000, clock=lambda: time.time() + 86_400)
    asyncio.run(worker.tick())
    assert len(runtime.steps) == 2, "跨天后日池自动重置，任务应恢复推进"


# ---------------------------------------------------------------- 2) intent 配额


def test_intent_quota_stops_that_intent_without_killing_the_task(monkeypatch):
    monkeypatch.setenv("RUNTIME_INTENT_TOKEN_QUOTA", "500")
    client = _FakeClient()
    runtime = _FakeRuntime(usage={"total_tokens": 800},
                           frame={"decision": "continue", "current_hypothesis": "h-xss"})
    worker = _worker(client, runtime, max_steps=50)

    asyncio.run(worker.tick())  # step1：h-xss 记 800 > 配额 500
    assert worker.intent_spent(worker.intent_key("t1", "h-xss")) == 800
    assert worker.intent_token_quota == 500

    asyncio.run(worker.tick())  # step2：配额命中 → 只跳过这个 intent
    assert len(runtime.steps) == 1
    assert client.finalized == [], "intent 超限不能 finalize（任务本身还有余量）"
    assert client.transitions == [], "intent 超限不能把整个任务挂起"
    assert [e[1] for e in client.events].count("intent_token_quota_exceeded") == 1
    payload = [e for e in client.events if e[1] == "intent_token_quota_exceeded"][0][2]
    assert payload["intent"] == "h-xss" and payload["quota"] == 500
    assert worker.intent_closed("t1", "h-xss") is True

    asyncio.run(worker.tick())  # step3：该 intent 已停 → 任务继续跑（换 intent）
    assert len(runtime.steps) == 2, "任务必须继续跑，不能被一句配额杀成死任务"
    assert client.transitions == [] and client.finalized == []

    # 别的 intent 不共享额度：另一个分支从 0 开始计
    assert worker.intent_spent(worker.intent_key("t1", "h-idor")) == 0
    assert worker.intent_over_quota("t1", label="h-idor") == ""


def test_intent_quota_is_persisted_so_a_restart_does_not_reset_it(monkeypatch):
    monkeypatch.setenv("RUNTIME_INTENT_TOKEN_QUOTA", "500")
    client = _FakeClient()
    runtime = _FakeRuntime(usage={"total_tokens": 900},
                           frame={"decision": "continue", "current_hypothesis": "h-sqli"})
    worker = _worker(client, runtime, max_steps=50)
    asyncio.run(worker.tick())

    saved = client.state["context"]
    assert saved.get("current_intent") == "h-sqli"
    assert saved.get("intent_tokens", {}).get("t1:h-sqli") == 900

    # 换一个 worker（= 进程重启）：从 task_context 把账捞回来，配额仍然算数
    fresh = _worker(_FakeClient(state=dict(client.state)),
                    _FakeRuntime(frame={"current_hypothesis": "h-sqli"}), max_steps=50)
    asyncio.run(fresh._load_state("t1"))
    assert fresh.intent_spent(fresh.intent_key("t1", "h-sqli")) == 900
    assert fresh.intent_over_quota("t1")


# ---------------------------------------------------------------- 3) max_extensions


def test_max_extensions_caps_auto_extend(monkeypatch):
    monkeypatch.setenv("RUNTIME_BUDGET_MODE", "auto_extend")
    monkeypatch.setenv("RUNTIME_MAX_EXTENSIONS", "2")
    client = _FakeClient()
    runtime = _FakeRuntime()
    worker = _worker(client, runtime, max_steps=1)

    for _ in range(6):
        asyncio.run(worker.tick())

    assert worker.max_extensions == 2
    assert worker.extensions.get("t1") == 2, "续命次数必须被 max_extensions 卡住"
    assert len(runtime.steps) == 3, "1 步 + 2 次续命 = 3 步；多一步都算无限续命"
    assert client.finalized == []
    assert client.transitions and client.transitions[0][1] == "waiting_user"
    assert "budget_extensions_exhausted" in client.transitions[0][2]
    payload = [e for e in client.events if e[1] == "budget_extensions_exhausted"]
    assert payload and payload[0][2]["extensions"] == 2
    assert payload[0][2]["max_extensions"] == 2


def test_max_extensions_zero_means_no_extension_at_all(monkeypatch):
    monkeypatch.setenv("RUNTIME_BUDGET_MODE", "auto_extend")
    monkeypatch.setenv("RUNTIME_MAX_EXTENSIONS", "0")
    client = _FakeClient()
    runtime = _FakeRuntime()
    worker = _worker(client, runtime, max_steps=1)

    for _ in range(3):
        asyncio.run(worker.tick())

    assert worker.extensions.get("t1", 0) == 0, "0 次就是不续"
    assert len(runtime.steps) == 1
    assert "budget_extensions_exhausted" in client.transitions[0][2]


def test_extension_counter_is_per_task():
    client = _FakeClient()
    worker = _worker(client, _FakeRuntime(), max_steps=10)
    worker.extensions["t1"] = 1
    assert worker.extensions.get("t2", 0) == 0, "续命次数按任务计，不能互相借"


# ---------------------------------------------------------------- 4) self.tokens 兜底


def test_tokens_local_fallback_when_remote_usage_is_unavailable():
    client = _FakeClient(remote=False)  # get_context 抛错 → 远端拿不到用量
    worker = _worker(client, _FakeRuntime(), max_steps=50)
    worker.tokens["t1"] = 700

    state = asyncio.run(worker._load_state("t1"))
    assert state["tokens"] == 700, "远端拿不到用量时必须用本地计数，不能当成 0"


def test_tokens_merge_takes_max_and_never_double_counts():
    client = _FakeClient(state={"steps": 0, "seconds_spent": 0,
                               "tokens_spent": 1200, "context": {}})
    worker = _worker(client, _FakeRuntime(), max_steps=50)
    worker.tokens["t1"] = 700

    assert asyncio.run(worker._load_state("t1"))["tokens"] == 1200, "取较大值，不是 700+1200"
    assert worker.tokens["t1"] == 1200

    client.state["tokens_spent"] = 300
    assert asyncio.run(worker._load_state("t1"))["tokens"] == 1200, \
        "远端落后（还没写回）时不能把本地账覆盖成小值"


def test_tokens_step_usage_is_added_once(monkeypatch):
    monkeypatch.setenv("RUNTIME_BUDGET_MODE", "continuous")
    client = _FakeClient(state={"steps": 0, "seconds_spent": 0,
                               "tokens_spent": 1200, "context": {}})
    runtime = _FakeRuntime(usage={"total_tokens": 100})
    worker = _worker(client, runtime, max_steps=50)
    worker.tokens["t1"] = 1200

    asyncio.run(worker.tick())  # 走一站真实路径：_load_state → step → _apply_step_result
    assert client.state["tokens_spent"] == 1300
    assert worker.tokens["t1"] == 1300, "本地计数不能重复累加成 2400"
    assert asyncio.run(worker._load_state("t1"))["tokens"] == 1300


def test_worker_records_usage_into_daily_pool_and_intent():
    redis = _FakeRedis()
    worker = _worker(_FakeClient(), _FakeRuntime(), max_steps=50)
    worker.redis = redis

    out = asyncio.run(worker.record_tokens("t1", 250, "h-1"))
    assert out["tokens"] == 250 and out["intent_total"] == 250
    assert redis.store[worker.token_daily.key_for()] == 250, "日池必须真的累加（redis 路径）"
    assert asyncio.run(worker.daily_pool_state())["spent"] == 250


# ---------------------------------------------------------------- 反例（不许静默接受）


def test_negative_and_invalid_inputs_are_rejected_not_silently_accepted():
    with pytest.raises(ValueError):
        TokenDaily(pool=-1)
    with pytest.raises(ValueError):
        TokenDaily(pool=0)

    pool = TokenDaily(pool=1000)
    with pytest.raises(ValueError):
        asyncio.run(pool.add(None, -5))
    with pytest.raises(ValueError):
        pool.local_add(-1)
    assert asyncio.run(pool.spent(None)) == 0, "被拒的负值不能把账目改小"

    worker = _worker(_FakeClient(), _FakeRuntime(), max_steps=5)
    with pytest.raises(ValueError):
        asyncio.run(worker.record_tokens("t1", -100))
    with pytest.raises(ValueError):
        worker.record_intent_tokens("t1", -100, "h1")
    assert asyncio.run(worker.daily_pool_state())["spent"] == 0
    assert worker.intent_spent(worker.intent_key("t1", "h1")) == 0


def test_env_typos_cannot_quietly_disable_the_wall(monkeypatch):
    """配置写错要回落默认值（并告警），而不是把 0/负数当成"无限预算"。"""
    monkeypatch.setenv("RUNTIME_DAILY_TOKEN_POOL", "not-a-number")
    monkeypatch.setenv("RUNTIME_INTENT_TOKEN_QUOTA", "-5")
    monkeypatch.setenv("RUNTIME_MAX_EXTENSIONS", "-3")
    worker = _worker(_FakeClient(), _FakeRuntime(), max_steps=5)

    assert worker.token_daily.pool == DEFAULT_DAILY_TOKEN_POOL
    assert worker.intent_token_quota == DEFAULT_INTENT_TOKEN_QUOTA
    assert worker.max_extensions == DEFAULT_MAX_EXTENSIONS


def test_negative_provider_usage_does_not_rewind_the_budget(monkeypatch):
    monkeypatch.setenv("RUNTIME_BUDGET_MODE", "continuous")
    client = _FakeClient(state={"steps": 0, "seconds_spent": 0,
                               "tokens_spent": 500, "context": {}})
    runtime = _FakeRuntime(usage={"total_tokens": -900})
    worker = _worker(client, runtime, max_steps=50)

    asyncio.run(worker.tick())
    assert client.state["tokens_spent"] == 500, "负用量是脏数据，不能把预算往回改"
    assert asyncio.run(worker.daily_pool_state())["spent"] == 0
