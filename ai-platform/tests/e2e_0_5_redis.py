"""0.5 端到端：多任务并发抢 Redis 租约锁（真实 Redis）"""
from __future__ import annotations

import asyncio
import sys
import time
import uuid

from app.kernel.redis_factory import make_lease_backend
from app.kernel.tool_lock import ToolLock, ToolLockTimeout

RESOURCE = f"e2e:{uuid.uuid4().hex[:8]}:global"


async def contender(idx: int, events: list, *, wait_s: float):
    backend = make_lease_backend()
    lock = ToolLock(backend, RESOURCE, wait_jitter_s=(0.001, 0.005))
    try:
        lease = await lock.acquire(wait_s)
    except ToolLockTimeout:
        events.append((idx, "TIMEOUT", None, None))
        print(f"[{idx}] TIMEOUT (预期)")
        return
    t0 = time.monotonic()
    try:
        print(f"[{idx}] ACQUIRED owner={lease.owner[:8]}")
        await asyncio.sleep(0.15)
    finally:
        t1 = time.monotonic()
        events.append((idx, "OK", t0, t1))
        await lease.release()
        print(f"[{idx}] RELEASED dur={t1-t0:.3f}s")


async def main():
    events: list = []
    await asyncio.gather(
        contender(1, events, wait_s=2.0),
        contender(2, events, wait_s=2.0),
        contender(3, events, wait_s=2.0),
    )

    ok = [e for e in events if e[1] == "OK"]
    print(f"\nacquired count: {len(ok)}/3")
    assert len(ok) == 3, f"expected 3 acquired, got {len(ok)}: {events}"

    ok.sort(key=lambda e: e[2])
    for i in range(len(ok) - 1):
        prev_end = ok[i][3]
        next_start = ok[i + 1][2]
        overlap = prev_end - next_start
        assert overlap <= 0.02, (
            f"锁未互斥： contender{ok[i][0]} 结束于 {prev_end:.3f}，"
            f"contender{ok[i+1][0]} 开始于 {next_start:.3f}，重叠 {overlap:.3f}s"
        )

    print("\n[PASS] 0.5 E2E PASSED — 3 contenders 串行互斥")


if __name__ == "__main__":
    asyncio.run(main())