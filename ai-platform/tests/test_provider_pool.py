"""S2.6-01 LLM 池：权重轮转 / 故障转移 / 配额排队 / intent 记账的行为断言。

这里断言的不是「门禁正则变绿」，而是池子的真实语义：

1. 权重：SWRR 在 400 次选点里按权重分配（1:3 → 100/300），等权重则严格交替；
2. 冷却：429 退货后该 key 在冷却期内**不再被选中**，``acquire()`` 返回排队 + ETA，
   推进注入时钟（不 sleep）过冷却点后自动恢复；
3. 退避：连续失败 2s → 4s → 8s，到上限就封顶；
4. 故障转移：401/403 立刻 ``SWITCH_PROVIDER``，下一个 key 来自别的 provider，
   失效 provider 整机隔离；
5. 配额轮转：单 key 用尽 → 下一个 key；全部用尽 → 排队（含 ETA）而**不抛异常**；
   窗口到期用量归零后重新可用；
6. 热加：运行中新增 key / provider 立刻参与轮转；
7. 记账：token 挂 intent 维度，两个 intent 互不污染；
8. 快照：``to_dict()`` / ``from_dict()`` 往返保住冷却、权重、配额窗口与用量。

全部用注入时钟，测试里没有真实 sleep；全流程不发任何网络请求。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.providers.provider_pool import (  # noqa: E402
    AcquireStatus,
    FailoverAction,
    KeyHealth,
    ProviderConflict,
    ProviderPool,
)


# ---------------------------------------------------------------- 测试夹具
class FakeClock:
    """可推进的假时钟：池子只比较 ``clock()``，所以退避/冷却能在测试里瞬间走完。"""

    def __init__(self, start: float = 1000.0) -> None:
        self.t = float(start)

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> float:
        self.t += float(seconds)
        return self.t


def make_pool(**kwargs) -> tuple[ProviderPool, FakeClock]:
    clock = FakeClock()
    return ProviderPool(clock=clock, **kwargs), clock


def press(pool: ProviderPool, intent_id: str, times: int) -> list[str]:
    """连续 pick ``times`` 次（不做 success/failure 回报），返回 key_id 序列。"""
    picks = []
    for _ in range(times):
        got = pool.acquire(intent_id)
        assert got.ok, f"预期拿到 key，实际 {got.status}"
        picks.append(got.key.key_id)
    return picks


# ------------------------------------------------------------------ 注册
def test_register_provider_batch_and_pick():
    """配置期批量注册：一个 provider 多 key，pick 拿到的是本池里的 key。"""
    pool, _ = make_pool()
    pool.register_provider("openai", ["k1", "k2"])
    pool.register_provider("deepseek", ["d1"], weight=2.0)

    got = pool.acquire("intent-1")
    assert got.ok and got.status is AcquireStatus.READY
    assert got.key.provider in {"openai", "deepseek"}
    assert got.key.key_id in {"k1", "k2", "d1"}
    assert len(pool.keys()) == 3


def test_duplicate_key_id_is_idempotent():
    """同一 provider 内重复注册同一 key_id 幂等：不复制第二份，返回同一个对象。"""
    pool, _ = make_pool()
    first = pool.add_key("openai", "k1", weight=1.0)
    again = pool.add_key("openai", "k1", weight=9.0)

    assert again is first
    assert first.weight == 1.0, "幂等路径不应被第二次调用的权重覆盖"
    assert len(pool.keys()) == 1
    pool.register_provider("openai", ["k1"])
    assert len(pool.keys()) == 1, "register_provider 也不该产生副本"


def test_key_id_on_two_providers_is_explicit_conflict():
    """同一 key_id 挂到另一个 provider 是显式冲突，不能静默覆盖。"""
    pool, _ = make_pool()
    pool.register_provider("openai", ["shared"])
    try:
        pool.add_key("deepseek", "shared")
    except ProviderConflict as exc:
        assert "shared" in str(exc)
    else:  # pragma: no cover - 冲突必须抛出
        raise AssertionError("跨 provider 复用 key_id 应当抛 ProviderConflict")


# -------------------------------------------------------------- 权重轮转
def test_equal_weight_is_strict_round_robin():
    """等权重 → 严格交替，不会出现一个 key 连打两次。"""
    pool, _ = make_pool()
    pool.register_provider("openai", ["k1", "k2"])

    picks = press(pool, "intent-1", 6)
    assert picks == ["k1", "k2", "k1", "k2", "k1", "k2"]


def test_weighted_rotation_matches_ratio():
    """权重 1:3 → 400 次选点正好 100:300（SWRR 的确定性分布）。"""
    pool, _ = make_pool()
    pool.add_key("openai", "light", weight=1.0)
    pool.add_key("openai", "heavy", weight=3.0)

    picks = press(pool, "intent-1", 400)
    assert picks.count("heavy") == 300
    assert picks.count("light") == 100


def test_consecutive_failures_demote_weight():
    """连续失败降权：3 次失败后有效权重 1/4，选点占比明显低于健康 key。"""
    pool, _ = make_pool()
    sick = pool.add_key("openai", "sick")
    pool.add_key("openai", "fine")
    for _ in range(3):
        decision = pool.report_failure(sick, 400, "bad request")
        assert decision.action is FailoverAction.NO_RETRY

    assert sick.effective_weight == 0.25
    picks = press(pool, "intent-1", 100)
    assert picks.count("sick") <= 30
    assert picks.count("fine") >= 70


# ------------------------------------------------------------ 冷却与退避
def test_429_hides_key_until_cooldown_ends():
    """429 → 冷却期内不再被选中（排队），时钟推过冷却点后恢复。"""
    pool, clock = make_pool()
    key = pool.add_key("openai", "k1")

    decision = pool.report_failure(key, 429, "rate limited")
    assert decision.action is FailoverAction.ROTATE_KEY
    assert decision.cooldown_seconds == 2.0
    assert key.health is KeyHealth.COOLING

    queued = pool.acquire("intent-1")
    assert queued.status is AcquireStatus.QUEUED
    assert queued.eta_seconds == 2.0
    assert "cooling" in " ".join(queued.skipped)

    clock.advance(1.0)
    assert pool.acquire("intent-1").status is AcquireStatus.QUEUED, "还没到点就不能放出来"

    clock.advance(1.05)
    back = pool.acquire("intent-1")
    assert back.ok and back.key.key_id == "k1"
    assert back.key.health is KeyHealth.DEGRADED, "失败过但出冷却 → 降权态"


def test_backoff_doubles_then_caps():
    """指数退避：2s → 4s → 8s，超过上限就封顶（cap=8s）。"""
    pool, clock = make_pool(backoff_cap=8.0)
    key = pool.add_key("openai", "k1")

    seen = []
    for _ in range(5):
        decision = pool.report_failure(key, 500, "server error")
        seen.append(decision.cooldown_seconds)
        clock.advance(decision.cooldown_seconds + 0.01)
    assert seen == [2.0, 4.0, 8.0, 8.0, 8.0]


def test_5xx_is_failover_not_fatal():
    """5xx 同样是 rotate（换 key）+ 冷却，不是把 key 判死。"""
    pool, clock = make_pool()
    pool.register_provider("openai", ["k1", "k2"])
    first = pool.acquire("intent-1").key
    decision = pool.report_failure(first, 503, "unavailable")

    assert decision.action is FailoverAction.ROTATE_KEY
    assert decision.retryable is True
    other = pool.acquire("intent-1")
    assert other.ok and other.key.key_id != first.key_id
    assert clock() < first.cooldown_until


def test_success_clears_failure_penalty():
    """一次成功回报把连续失败清零，权重恢复原值。"""
    pool, _ = make_pool()
    key = pool.add_key("openai", "k1", weight=2.0)
    pool.report_failure(key, 400)
    assert key.consecutive_failures == 1
    pool.report_success(key, tokens=0)
    assert key.consecutive_failures == 0
    assert key.effective_weight == 2.0


# ------------------------------------------------------------ 故障转移
def test_401_switches_provider_immediately():
    """401 → 整个 provider 隔离，下一次 acquire 落到别的 provider。"""
    pool, _ = make_pool()
    pool.register_provider("openai", ["o1"])
    pool.register_provider("deepseek", ["d1"])

    victim = pool.acquire("intent-1").key
    decision = pool.report_failure(victim, 401, "invalid api key")

    assert decision.action is FailoverAction.SWITCH_PROVIDER
    assert decision.next_provider == "deepseek"
    assert decision.retryable is True
    assert victim.health is KeyHealth.INVALID

    nxt = pool.acquire("intent-1")
    assert nxt.ok and nxt.key.provider == "deepseek"
    assert "quarantined" in " ".join(nxt.skipped)


def test_all_providers_auth_failed_queues_with_quarantine_eta():
    """所有 provider 都认证失效 → 排队（隔离期 ETA），不是抛异常。"""
    pool, _ = make_pool(auth_quarantine=300.0)
    pool.register_provider("openai", ["o1"])
    pool.register_provider("deepseek", ["d1"])
    for key in pool.keys():
        decision = pool.report_failure(key, 401, "invalid api key")
        assert decision.action is FailoverAction.SWITCH_PROVIDER

    queued = pool.acquire("intent-1")
    assert queued.status is AcquireStatus.QUEUED
    assert queued.eta_seconds == 300.0
    assert "quarantined" in " ".join(queued.skipped)


# -------------------------------------------------------------- 配额轮转
def test_token_quota_rotates_to_next_key():
    """单 key token 配额用尽 → 自动 rotate 到下一个 key。"""
    pool, _ = make_pool()
    k1 = pool.add_key("openai", "k1", token_quota=100)
    pool.add_key("openai", "k2", token_quota=100)

    got = pool.acquire("intent-1")
    assert got.key is k1
    pool.report_success(k1, 100)
    assert k1.health is KeyHealth.EXHAUSTED

    nxt = pool.acquire("intent-1")
    assert nxt.ok and nxt.key.key_id == "k2"


def test_all_quota_exhausted_returns_queue_result_with_eta():
    """全部 key 配额用尽 → 返回排队结果（带 ETA），绝不抛异常。"""
    pool, clock = make_pool(token_period=100.0)
    for kid in ("k1", "k2"):
        pool.add_key("openai", kid, token_quota=50)

    for _ in range(2):
        got = pool.acquire("intent-1")
        assert got.ok
        pool.report_success(got.key, 50)
        assert got.key.health is KeyHealth.EXHAUSTED

    clock.advance(10.0)
    queued = pool.acquire("intent-1")
    assert queued.status is AcquireStatus.QUEUED
    assert queued.eta_seconds == 90.0, "ETA 应等于最早到期窗口的剩余时间"
    assert queued.ok is False and queued.key is None

    clock.advance(90.5)
    recovered = pool.acquire("intent-1")
    assert recovered.ok and recovered.key.tokens_used == 0


def test_rpm_quota_rotates_then_resets():
    """rpm 配额：单 key 打满就换 key，窗口到期后用量归零。"""
    pool, clock = make_pool(rpm_period=60.0)
    for kid in ("k1", "k2"):
        pool.add_key("openai", kid, rpm_quota=2)

    assert press(pool, "intent-1", 4) == ["k1", "k2", "k1", "k2"]
    queued = pool.acquire("intent-1")
    assert queued.status is AcquireStatus.QUEUED
    assert queued.eta_seconds == 60.0

    clock.advance(60.5)
    again = pool.acquire("intent-1")
    assert again.ok and again.key.requests_used == 1


def test_queue_eta_picks_earliest_recovery():
    """混合不可用：ETA 取最早恢复的那条（2s 冷却 vs 100s 配额窗口）。"""
    pool, clock = make_pool(token_period=100.0)
    cooling = pool.add_key("openai", "cooling")
    spender = pool.add_key("openai", "spender", token_quota=10)
    pool.report_failure(cooling, 429)
    pool.report_success(spender, 10)
    clock.advance(0.5)
    assert pool.queue_eta() == 1.5


# ------------------------------------------------------------------ 热加
def test_hot_added_key_takes_part_in_rotation():
    """运行时热加 key：立刻参与轮转，不用重建池子。"""
    pool, _ = make_pool()
    pool.register_provider("openai", ["k1"])
    assert press(pool, "intent-1", 3) == ["k1", "k1", "k1"]

    pool.add_key("openai", "k2")
    assert "k2" in press(pool, "intent-1", 4)


def test_hot_added_provider_is_immediately_selectable():
    """运行时热加整个 provider（含权重规格），下一轮就能被选中。"""
    pool, _ = make_pool()
    pool.register_provider("openai", ["k1"])
    pool.register_provider("qwen", [{"key_id": "q1", "weight": 2.0}])

    picks = press(pool, "intent-2", 30)
    assert "q1" in picks
    assert picks.count("q1") > picks.count("k1"), "权重 2:1 应偏向 q1"


# -------------------------------------------------------------- intent 记账
def test_usage_is_accounted_per_intent():
    """两个 intent 各用各的 key：用量分别记录，互不污染。"""
    pool, _ = make_pool()
    pool.register_provider("openai", ["k1"])
    pool.register_provider("deepseek", ["d1"])

    first = pool.acquire("intent-a")
    pool.report_success(first.key, 120)
    second = pool.acquire("intent-b")
    pool.report_success(second.key, 30)
    pool.report_success(first.key, 80, intent_id="intent-a")

    assert pool.usage_by_intent("intent-a") == {first.key.provider: 200}
    assert pool.usage_by_intent("intent-b") == {second.key.provider: 30}
    assert pool.usage_by_intent("intent-c") == {}
    assert pool.total_usage() == 230


def test_usage_follows_the_leased_intent():
    """省掉 intent_id 时记到 pick 时挂上的那个 intent；租约保持到下一次 pick。"""
    pool, _ = make_pool()
    key = pool.add_key("openai", "k1")
    pool.acquire("intent-x")
    pool.report_success(key, 25)
    assert key.leased_intent == "intent-x", "租约不做「回报即清空」，避免 follow-up 记丢"

    pool.acquire("intent-y")
    pool.report_success(key, 5)
    assert pool.usage_by_intent("intent-x") == {"openai": 25}
    assert pool.usage_by_intent("intent-y") == {"openai": 5}
    assert pool.total_usage() == 30


def test_negative_tokens_rejected():
    """负 token 等于偷偷退配额，必须报错而不是静默接受。"""
    pool, _ = make_pool()
    key = pool.add_key("openai", "k1")
    try:
        pool.report_success(key, -5)
    except ValueError:
        pass
    else:  # pragma: no cover
        raise AssertionError("负 token 应当抛 ValueError")
    assert pool.total_usage() == 0


# ------------------------------------------------------------------ 快照
def test_snapshot_roundtrip_keeps_state():
    """to_dict / from_dict 往返：冷却、权重、配额用量、隔离期全部保留。"""
    pool, clock = make_pool()
    pool.register_provider("openai", ["k1"], weight=2.0)
    key = pool.add_key("openai", "k2", token_quota=100, weight=3.0)
    pool.add_key("deepseek", "d1")
    pool.report_failure(key, 429)
    pool.report_success(pool.add_key("openai", "k3"), 40, intent_id="intent-z")

    raw = pool.to_dict()
    assert json.loads(json.dumps(raw)), "快照必须 JSON 可序列化"

    restored = ProviderPool.from_dict(raw, clock=clock)
    assert len(restored.keys()) == len(pool.keys())
    assert restored.total_usage() == pool.total_usage() == 40
    assert restored.usage_by_intent("intent-z") == {"openai": 40}
    assert restored._providers["openai"].weight == 2.0

    revived = [k for k in restored.keys() if k.key_id == "k2"][0]
    assert revived.health is KeyHealth.COOLING
    assert revived.cooldown_until == key.cooldown_until
    assert revived.weight == 3.0
    only_cooling = restored.acquire("intent-z", exclude=["k1", "k3", "d1"])
    assert only_cooling.ok is False, "冷却被快照带回来，仍然不该发 key"

    clock.advance(2.5)
    after = restored.acquire("intent-z", exclude=["k1", "k3", "d1"])
    assert after.ok and after.key.key_id == "k2"


def test_snapshot_restores_auth_quarantine():
    """快照要能带回 provider 级隔离，重启后不能立刻把失效 provider 又拎出来打。"""
    pool, clock = make_pool(auth_quarantine=120.0)
    pool.register_provider("openai", ["o1"])
    pool.register_provider("deepseek", ["d1"])
    pool.report_failure(pool.acquire("i").key, 401)

    restored = ProviderPool.from_dict(pool.to_dict(), clock=clock)
    assert restored.acquire("i").key.provider == "deepseek"
    assert "openai:quarantined" in " ".join(restored.acquire("i").skipped)


# ---------------------------------------------------------------- 边界
def test_exclude_prevents_retrying_same_key():
    """调用方自带 exclude：本轮打过的 key 不再给第二次。"""
    pool, _ = make_pool()
    pool.register_provider("openai", ["k1", "k2"])
    first = pool.acquire("i").key.key_id
    second = pool.acquire("i", exclude=[first])
    assert second.ok and second.key.key_id != first

    both = pool.acquire("i", exclude=["k1", "k2"])
    assert both.status is AcquireStatus.QUEUED
    assert "excluded" in " ".join(both.skipped)


def test_empty_pool_returns_queue_not_exception():
    """空池：没有任何 key 可发，返回排队结果（ETA=inf），调用方自己决定等或退。"""
    pool, _ = make_pool()
    queued = pool.acquire("i")
    assert queued.status is AcquireStatus.QUEUED
    assert queued.eta_seconds == float("inf")
    assert pool.total_usage() == 0


def test_pick_is_the_same_rotation_entry():
    """pick() 与 acquire() 是同一条轮转路径（构建单要求 pick(intent_id)）。"""
    pool, _ = make_pool()
    pool.register_provider("openai", ["k1", "k2"])
    assert pool.pick("i").key.key_id == "k1"
    assert pool.acquire("i").key.key_id == "k2"
