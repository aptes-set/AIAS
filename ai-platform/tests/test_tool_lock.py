"""SP-01 租约锁单测（8 例，全部在 FakeLeaseBackend 上跑状态机）。

异步用例用 asyncio.run 包在同步方法里：不依赖 pytest-asyncio，
`python -m unittest` 与 `pytest` 都能直接收集。
"""

from __future__ import annotations

import asyncio
import logging
import unittest

from app.agents.tool_lock import (
    FakeLeaseBackend,
    ToolLock,
    ToolLockTimeout,
)


def setUpModule() -> None:
    # 丢锁/后端不可用是**故意**触发的错误路径，日志会污染测试输出
    logging.getLogger("app.agents.tool_lock").setLevel(logging.CRITICAL)


def run(coro):
    return asyncio.run(coro)


class AcquireTest(unittest.TestCase):
    def test_acquire_ok(self) -> None:
        async def scenario():
            backend = FakeLeaseBackend()
            lock = ToolLock(backend, "global", wait_jitter_s=(0.001, 0.002))
            lease = await lock.acquire(1)
            self.assertIn("global", backend.held)
            self.assertEqual(backend.held["global"], lease.owner)
            await lease.release()
            self.assertNotIn("global", backend.held)

        run(scenario())

    def test_timeout_when_held(self) -> None:
        async def scenario():
            backend = FakeLeaseBackend()
            backend.held["global"] = "someone-else"
            lock = ToolLock(backend, "global", wait_jitter_s=(0.005, 0.01))
            with self.assertRaises(ToolLockTimeout):
                await lock.acquire(0.05)

        run(scenario())

    def test_contention_then_success(self) -> None:
        async def scenario():
            backend = FakeLeaseBackend()
            first = ToolLock(backend, "global", wait_jitter_s=(0.001, 0.002))
            second = ToolLock(backend, "global", wait_jitter_s=(0.005, 0.01))
            lease1 = await first.acquire(1)
            waiter = asyncio.create_task(second.acquire(2))
            await asyncio.sleep(0.03)
            self.assertFalse(waiter.done())  # 第一把没放，第二把只能等
            await lease1.release()
            lease2 = await asyncio.wait_for(waiter, timeout=2)
            self.assertNotEqual(lease1.owner, lease2.owner)
            await lease2.release()

        run(scenario())

    def test_owner_is_unique_per_acquire(self) -> None:
        async def scenario():
            backend = FakeLeaseBackend()
            lock = ToolLock(backend, "global", wait_jitter_s=(0.001, 0.002))
            a = await lock.acquire(1)
            oa = a.owner
            await a.release()
            b = await lock.acquire(1)
            self.assertNotEqual(oa, b.owner)
            await b.release()

        run(scenario())


class RenewTest(unittest.TestCase):
    def test_renew_keeps_lease(self) -> None:
        async def scenario():
            backend = FakeLeaseBackend()
            lock = ToolLock(backend, "global", renew_interval_s=0.01,
                            wait_jitter_s=(0.001, 0.002))
            lease = await lock.acquire(1)
            await asyncio.sleep(0.06)
            self.assertGreaterEqual(lease.renew_count, 2)
            self.assertFalse(lease.lost)
            self.assertFalse(lease.should_abort())
            await lease.release()

        run(scenario())

    def test_renew_false_triggers_lease_lost(self) -> None:
        async def scenario():
            lost = []
            backend = FakeLeaseBackend(fail_renew=True)
            lock = ToolLock(backend, "global", renew_interval_s=0.01,
                            wait_jitter_s=(0.001, 0.002),
                            on_lease_lost=lambda l: lost.append(l.owner))
            lease = await lock.acquire(1)
            await asyncio.sleep(0.06)
            self.assertTrue(lease.lost)
            self.assertTrue(lease.should_abort())   # 必须能立刻中止在飞工具
            self.assertEqual(lost, [lease.owner])
            await lease.release()

        run(scenario())

    def test_backend_unavailable_after_three_failures(self) -> None:
        async def scenario():
            events = []
            backend = FakeLeaseBackend(raise_on_renew=True)
            lock = ToolLock(backend, "global", renew_interval_s=0.01,
                            wait_jitter_s=(0.001, 0.002), max_renew_failures=3,
                            on_backend_unavailable=lambda l, e: events.append(type(e).__name__))
            lease = await lock.acquire(1)
            await asyncio.sleep(0.08)
            self.assertTrue(lease.unavailable)
            self.assertTrue(lease.should_abort())
            # 关键：不降级为本地锁 —— 必须上报，让上层 pause
            self.assertEqual(events, ["ConnectionError"])
            await lease.release()

        run(scenario())


class ReleaseTest(unittest.TestCase):
    def test_release_by_non_owner_is_noop(self) -> None:
        async def scenario():
            backend = FakeLeaseBackend()
            lock = ToolLock(backend, "global", wait_jitter_s=(0.001, 0.002))
            lease = await lock.acquire(1)
            # 模拟锁过期后被别人拿到：用错误 token 释放必须失败且不删别人的锁
            ok = await backend.release("global", "stale-owner")
            self.assertFalse(ok)
            self.assertEqual(backend.held["global"], lease.owner)
            await lease.release()
            self.assertNotIn("global", backend.held)

        run(scenario())

    def test_release_stops_renew_loop(self) -> None:
        async def scenario():
            backend = FakeLeaseBackend()
            lock = ToolLock(backend, "global", renew_interval_s=0.01,
                            wait_jitter_s=(0.001, 0.002))
            lease = await lock.acquire(1)
            await asyncio.sleep(0.03)
            await lease.release()
            calls = backend.renew_calls
            await asyncio.sleep(0.05)
            self.assertEqual(backend.renew_calls, calls)  # 释放后不得再续期

        run(scenario())


if __name__ == "__main__":
    unittest.main()
