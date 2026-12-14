"""S6-01 两级租约：leader lease（``runtime:leader``）+ intent lease（``runtime:intent:<id>``）。

判据（CAS 是语义，不是命名）：
1. 同一个 intent 两个 holder 只能一个成功（另一个拿到 ``held``）；
2. 过期后第二个 holder 可以抢占（并记下 previous_holder）；
3. ``renew`` 成功 → TTL 真的延长；过期后再 renew 必须失败（续租失败 = 租约丢失）；
4. ``release`` 之后立即可被别人抢到；holder 不符不许 renew/release；
5. leader 唯一性：``runtime:leader`` 同一时刻只有一个 leader。

时钟注入（``clock=``）→ 测试不靠 sleep 熬时间；存储用内存实现，不碰真 redis。
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.runtime.intent_lease import (  # noqa: E402
    INTENT_PREFIX,
    LEADER_KEY,
    InMemoryLeaseStore,
    IntentLease,
    intent_key,
)


class _Clock:
    """可推进的假时钟（秒）。"""

    def __init__(self, now: float = 1_000.0):
        self.now = float(now)

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> float:
        self.now += float(seconds)
        return self.now


def _lease(clock: _Clock | None = None, store: InMemoryLeaseStore | None = None,
           intent_ttl: float = 10.0, leader_ttl: float = 10.0) -> IntentLease:
    return IntentLease(store if store is not None else InMemoryLeaseStore(),
                       clock=clock or _Clock(),
                       intent_ttl=intent_ttl, leader_ttl=leader_ttl)


# ---------------------------------------------------------------- 键命名
def test_keys_are_the_two_level_names():
    assert intent_key("i-7") == "runtime:intent:i-7"
    assert intent_key("i-7").startswith(INTENT_PREFIX)
    assert LEADER_KEY == "runtime:leader"
    with pytest.raises(ValueError):
        intent_key("   ")


# ---------------------------------------------------------------- 1) 唯一 holder
def test_two_holders_on_one_intent_only_one_wins():
    async def scenario():
        lease = _lease()
        first = await lease.acquire_intent("i-1", "worker-a")
        second = await lease.acquire_intent("i-1", "worker-b")
        return first, second, await lease.lease_alive(intent_key("i-1"), "worker-a")

    first, second, alive = asyncio.run(scenario())
    assert first.ok is True and first.reason == "acquired"
    assert second.ok is False and second.reason == "held"
    assert second.previous_holder == "worker-a"
    assert alive is True


def test_concurrent_acquires_have_exactly_one_winner():
    async def scenario():
        lease = _lease()
        results = await asyncio.gather(
            *[lease.acquire_intent("i-9", f"w{n}") for n in range(5)])
        return [r for r in results if r.ok], results

    winners, results = asyncio.run(scenario())
    assert len(results) == 5
    assert len(winners) == 1, "同一 intent 只能有一个 holder（CAS）"
    assert {r.reason for r in results} >= {"acquired", "held"}


def test_same_holder_reentry_is_idempotent_not_a_second_holder():
    async def scenario():
        lease = _lease()
        first = await lease.acquire_intent("i-2", "worker-a")
        again = await lease.acquire_intent("i-2", "worker-a")
        return first, again

    first, again = asyncio.run(scenario())
    assert first.ok is True
    assert again.ok is True and again.reason == "reentrant"


# ---------------------------------------------------------------- 2) 过期抢占
def test_expired_lease_can_be_preempted():
    async def scenario():
        clock = _Clock()
        lease = _lease(clock)
        first = await lease.acquire_intent("i-3", "worker-a", ttl=10)
        clock.advance(11)                     # 租约过期
        dead = await lease.lease_alive(intent_key("i-3"))
        second = await lease.acquire_intent("i-3", "worker-b", ttl=10)
        return first, dead, second

    first, dead, second = asyncio.run(scenario())
    assert first.ok is True
    assert dead is False, "过期之后 lease_alive 必须为假"
    assert second.ok is True and second.reason == "preempted"
    assert second.previous_holder == "worker-a"


# ---------------------------------------------------------------- 3) 续租
def test_renew_extends_ttl_and_fails_after_expiry():
    async def scenario():
        clock = _Clock()
        lease = _lease(clock)
        acquired = await lease.acquire_intent("i-4", "worker-a", ttl=10)
        clock.advance(5)
        renew_at = clock.now
        renewed = await lease.renew_intent("i-4", "worker-a", ttl=10)
        clock.advance(100)                    # 放太久，租约已丢
        late = await lease.renew_intent("i-4", "worker-a", ttl=10)
        return acquired, renewed, renew_at, late

    acquired, renewed, renew_at, late = asyncio.run(scenario())
    assert acquired.ok is True
    assert renewed.ok is True and renewed.reason == "renewed"
    assert renewed.expires_at > acquired.expires_at, "续租成功必须真的延长 TTL"
    assert renewed.expires_at == pytest.approx(renew_at + 10.0), "TTL 从续租那一刻重新计时"
    assert renewed.ttl == pytest.approx(10.0)
    assert late.ok is False and late.reason == "lease_expired", "续租失败即视为丢失"


def test_holder_mismatch_cannot_renew_or_release():
    async def scenario():
        lease = _lease()
        await lease.acquire_intent("i-5", "worker-a")
        bad_renew = await lease.renew_intent("i-5", "worker-b")
        bad_release = await lease.release_intent("i-5", "worker-b")
        still_mine = await lease.lease_alive(intent_key("i-5"), "worker-a")
        return bad_renew, bad_release, still_mine

    bad_renew, bad_release, still_mine = asyncio.run(scenario())
    assert bad_renew.ok is False and bad_renew.reason == "holder_mismatch"
    assert bad_release.ok is False and bad_release.reason == "holder_mismatch"
    assert still_mine is True, "别人的续租/释放不能影响我的租约"


# ---------------------------------------------------------------- 4) 释放
def test_release_makes_key_immediately_available():
    async def scenario():
        lease = _lease()
        await lease.acquire_intent("i-6", "worker-a")
        released = await lease.release_intent("i-6", "worker-a")
        taken = await lease.acquire_intent("i-6", "worker-b")
        return released, taken

    released, taken = asyncio.run(scenario())
    assert released.ok is True and released.reason == "released"
    assert taken.ok is True and taken.reason == "acquired"


# ---------------------------------------------------------------- 5) leader 唯一
def test_leader_is_unique_and_readable_across_workers():
    async def scenario():
        store = InMemoryLeaseStore()
        clock = _Clock()
        lease = _lease(clock, store)
        first = await lease.acquire_leader("worker-a")
        second = await lease.acquire_leader("worker-b")
        third = await lease.acquire_intent("i-8", "worker-b")
        clock.advance(1000)                   # leader 租约过期 → 可以换人
        after = await lease.acquire_leader("worker-b")
        return store, first, second, third, after

    store, first, second, third, after = asyncio.run(scenario())
    assert first.ok is True and first.key == "runtime:leader"
    assert second.ok is False and second.reason == "held"
    assert third.ok is True, "leader 唯一不等于 intent 不能抢（两级互不阻塞）"
    assert after.ok is True and after.reason == "preempted"
    # 值是可跨进程读的 JSON：holder 与过期时间都在里面（redis 里也是这一份）
    payload = json.loads(store.data["runtime:leader"])
    assert payload["holder"] == "worker-b" and payload["expires_at"] > 0


# ---------------------------------------------------------------- 反例
def test_invalid_inputs_are_rejected():
    async def scenario():
        lease = _lease()
        with pytest.raises(ValueError):
            await lease.acquire_intent("i-x", "worker-a", ttl=0)
        with pytest.raises(ValueError):
            await lease.acquire_intent("i-x", "")
        with pytest.raises(ValueError):
            await lease.acquire_lease("runtime:intent:i-x", "worker-a", ttl=-5)
        return await lease.acquire_intent("i-x", "worker-a", ttl=10)

    result = asyncio.run(scenario())
    assert result.ok is True
