"""
0.5 真实 Redis 租约锁测试（5 例）

与 test_tool_lock.py 的 FakeLeaseBackend 不同，本文件连真实 Redis。
需要 sentinel-ai 容器内 REDIS_URL 可达（默认 redis://redis:6379/1）。

跑法：
    python -m pytest tests/test_tool_lock_redis.py -v
"""
from __future__ import annotations

import os
import asyncio
import logging
import uuid

import pytest

from app.agents.redis_factory import make_lease_backend
from app.agents.tool_lock import ToolLock, ToolLockTimeout


pytestmark = pytest.mark.skipif(
    not os.getenv("REDIS_URL"),
    reason="真实 Redis 契约测试：需设置 REDIS_URL（容器内默认 redis://redis:6379/1）",
)


def setUpModule() -> None:
    logging.getLogger("app.agents.tool_lock").setLevel(logging.CRITICAL)


def _uniq(suffix: str = "") -> str:
    return f"pytest:{uuid.uuid4().hex[:8]}:{suffix}"


@pytest.mark.asyncio
async def test_acquire_release_real_redis():
    backend = make_lease_backend()
    key = _uniq("acquire")
    lock = ToolLock(backend, key, wait_jitter_s=(0.001, 0.002))
    lease = await lock.acquire(2.0)
    try:
        assert lease.key == key
        assert lease.owner
        assert lease.lost_or_unavailable is False
    finally:
        ok = await lease.release()
        assert ok is True


@pytest.mark.asyncio
async def test_mutual_exclusion_real_redis():
    backend1 = make_lease_backend()
    backend2 = make_lease_backend()
    key = _uniq("mutex")
    lock1 = ToolLock(backend1, key, wait_jitter_s=(0.001, 0.002))
    lock2 = ToolLock(backend2, key, wait_jitter_s=(0.001, 0.002))

    lease1 = await lock1.acquire(2.0)
    try:
        with pytest.raises(ToolLockTimeout):
            await lock2.acquire(0.3)
    finally:
        await lease1.release()
    lease2 = await lock2.acquire(2.0)
    assert lease2.owner != lease1.owner
    await lease2.release()


@pytest.mark.asyncio
async def test_reacquire_after_release():
    backend = make_lease_backend()
    key = _uniq("reacquire")
    lock = ToolLock(backend, key, wait_jitter_s=(0.001, 0.002))

    l1 = await lock.acquire(2.0)
    owner1 = l1.owner
    await l1.release()

    l2 = await lock.acquire(2.0)
    try:
        assert l2.owner != owner1
    finally:
        await l2.release()


@pytest.mark.asyncio
async def test_ttl_expiry_allows_reacquire():
    backend = make_lease_backend()
    key = _uniq("ttl")
    lock1 = ToolLock(backend, key, ttl_ms=200, renew_interval_s=10.0,
                     wait_jitter_s=(0.001, 0.002))
    lease1 = await lock1.acquire(1.0)
    lease1._renew_task.cancel()
    try:
        await lease1._renew_task
    except (asyncio.CancelledError, Exception):
        pass

    await asyncio.sleep(0.4)

    lock2 = ToolLock(backend, key, wait_jitter_s=(0.001, 0.002))
    lease2 = await lock2.acquire(1.0)
    try:
        assert lease2.owner != lease1.owner
    finally:
        await lease2.release()


@pytest.mark.asyncio
async def test_renew_keeps_lease_alive():
    backend = make_lease_backend()
    key = _uniq("renew")
    lock = ToolLock(backend, key, ttl_ms=400, renew_interval_s=0.15,
                    wait_jitter_s=(0.001, 0.002))
    lease = await lock.acquire(1.0)
    try:
        await asyncio.sleep(0.6)
        assert lease.lost_or_unavailable is False
    finally:
        await lease.release()