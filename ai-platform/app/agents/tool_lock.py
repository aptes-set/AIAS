"""SP-01 分布式工具互斥锁。

为什么不能用进程内锁：browser 在 sentinel-ai、nuclei 在 sentinel-nuclei，
`asyncio.Lock` 管不住另一个容器的 RSS；swap=0 时两个浏览器同跑就是 OOM。

三条纪律（对应 SP-01 §1.6 的异常分支，缺一条上线就死锁）：
  E2 续期返回 0（锁已易主）→ 立刻置 cancel 让在飞工具收尾，且 **attempts 不递增**
  E3 Redis 连续失败 → 触发 pause，**不降级为本地锁**（降级=双跑=OOM）
  E8 释放必须 CAS → 裸 DEL 会删掉别人的锁
"""

from __future__ import annotations

import asyncio
import logging
import random
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Protocol, runtime_checkable

logger = logging.getLogger(__name__)

DEFAULT_TTL_MS = 900_000        # 必须 > 最长工具 timeout（nuclei 600s）
DEFAULT_RENEW_INTERVAL_S = 300  # ttl/3：允许连续两次续期失败仍持有
MAX_RENEW_FAILURES = 3          # 连续失败 3 次 ≈ 3s，判定后端不可用

#: 等待耐心即优先级：Exploit 等得久，Recon 抢不到就让位回队列
WAIT_EXPLOIT_S = 1800
WAIT_RECON_S = 300


class ToolLockTimeout(Exception):
    def __init__(self, resource: str, waited_s: float) -> None:
        super().__init__(f"lock timeout on {resource!r} after {waited_s:.1f}s")
        self.resource = resource
        self.waited_s = waited_s


class LeaseLost(RuntimeError):
    """持有期间锁被他人取得：必须立即中止在飞工具，否则双跑。"""


class LeaseBackendUnavailable(RuntimeError):
    """租约后端不可用：应 pause 整个任务，而不是降级为本地锁。"""


@runtime_checkable
class LeaseBackend(Protocol):
    """生产实现用 Redis + Lua；三者都必须是**原子**的（CAS 语义）。"""

    async def acquire(self, key: str, owner: str, ttl_ms: int) -> bool: ...

    async def renew(self, key: str, owner: str, ttl_ms: int) -> bool: ...

    async def release(self, key: str, owner: str) -> bool: ...


#: SET NX PX —— 只有 key 不存在时才算抢到
LUA_ACQUIRE = """
if redis.call('SET', KEYS[1], ARGV[1], 'NX', 'PX', ARGV[2]) then return 1 end
return 0
"""

#: 只有值等于 owner 才续期（防止给已过期的锁续命）
LUA_RENEW = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
  return redis.call('PEXPIRE', KEYS[1], ARGV[2])
end
return 0
"""

#: 只有值等于 owner 才删除（E8：裸 DEL 会删掉别人的锁）
LUA_RELEASE = """
if redis.call('GET', KEYS[1]) == ARGV[1] then return redis.call('DEL', KEYS[1]) end
return 0
"""


class RedisLeaseBackend:
    """基于 redis.asyncio 的实现。client 需提供 ``eval(script, numkeys, *args)``。"""

    def __init__(self, client: Any, prefix: str = "lock:") -> None:
        self._client = client
        self._prefix = prefix

    def _key(self, key: str) -> str:
        return f"{self._prefix}{key}"

    async def acquire(self, key: str, owner: str, ttl_ms: int) -> bool:
        result = await self._client.eval(LUA_ACQUIRE, 1, self._key(key), owner, ttl_ms)
        return int(result) == 1

    async def renew(self, key: str, owner: str, ttl_ms: int) -> bool:
        result = await self._client.eval(LUA_RENEW, 1, self._key(key), owner, ttl_ms)
        return int(result) == 1

    async def release(self, key: str, owner: str) -> bool:
        result = await self._client.eval(LUA_RELEASE, 1, self._key(key), owner)
        return int(result) == 1


class FakeLeaseBackend:
    """单测用：与 Redis 实现同语义（无 TTL 模拟），可注入故障。"""

    def __init__(self, *, fail_renew: bool = False, raise_on_renew: bool = False) -> None:
        self.held: dict[str, str] = {}
        self.fail_renew = fail_renew
        self.raise_on_renew = raise_on_renew
        self.acquire_calls = 0
        self.renew_calls = 0
        self.release_calls = 0

    async def acquire(self, key: str, owner: str, ttl_ms: int) -> bool:
        self.acquire_calls += 1
        if key in self.held:
            return False
        self.held[key] = owner
        return True

    async def renew(self, key: str, owner: str, ttl_ms: int) -> bool:
        self.renew_calls += 1
        if self.raise_on_renew:
            raise ConnectionError("redis down")
        if self.fail_renew:
            return False
        return self.held.get(key) == owner

    async def release(self, key: str, owner: str) -> bool:
        self.release_calls += 1
        if self.held.get(key) != owner:
            return False
        del self.held[key]
        return True


@dataclass(slots=True)
class Lease:
    """一次持有。``cancel`` 供工具循环检查：置位即必须收尾。"""

    key: str
    owner: str
    cancel: asyncio.Event = field(default_factory=asyncio.Event)
    lost: bool = False
    unavailable: bool = False
    renew_count: int = 0
    released: bool = False
    _lock: "ToolLock | None" = None
    _renew_task: asyncio.Task[None] | None = None

    @property
    def lost_or_unavailable(self) -> bool:
        return self.lost or self.unavailable

    def should_abort(self) -> bool:
        return self.cancel.is_set()

    async def release(self) -> bool:
        if self._lock is None:
            raise RuntimeError("lease not bound to a ToolLock")
        return await self._lock._release(self)


SleepFn = Callable[[float], Awaitable[None]]


class ToolLock:
    """一把锁一个资源（global / browser / nuclei / sqlmap）。

    用法：
        lock = ToolLock(backend, "global")
        lease = await lock.acquire(WAIT_EXPLOIT_S)
        try:
            while ...:
                if lease.should_abort():
                    break
                ...
        finally:
            await lease.release()
    """

    def __init__(
        self,
        backend: LeaseBackend,
        resource: str = "global",
        *,
        ttl_ms: int = DEFAULT_TTL_MS,
        renew_interval_s: float = DEFAULT_RENEW_INTERVAL_S,
        wait_jitter_s: tuple[float, float] = (1.0, 3.0),
        max_renew_failures: int = MAX_RENEW_FAILURES,
        sleep: SleepFn | None = None,
        clock: Callable[[], float] = time.monotonic,
        on_lease_lost: Callable[[Lease], None] | None = None,
        on_backend_unavailable: Callable[[Lease, BaseException | None], None] | None = None,
    ) -> None:
        self.backend = backend
        self.resource = resource
        self.key = resource
        self.ttl_ms = ttl_ms
        self.renew_interval_s = renew_interval_s
        self.wait_jitter_s = wait_jitter_s
        self.max_renew_failures = max_renew_failures
        self._sleep: SleepFn = sleep or asyncio.sleep
        self._clock = clock
        self._on_lease_lost = on_lease_lost
        self._on_backend_unavailable = on_backend_unavailable

    async def acquire(self, max_wait_s: float) -> Lease:
        owner = uuid.uuid4().hex  # 每次新 token：实例 id 复用会导致 A 释放掉 B 的锁
        deadline = self._clock() + max_wait_s
        attempts = 0
        while True:
            attempts += 1
            if await self.backend.acquire(self.key, owner, self.ttl_ms):
                lease = Lease(key=self.key, owner=owner, _lock=self)
                lease._renew_task = asyncio.create_task(self._renew_loop(lease))
                logger.debug("lock %s acquired by %s after %d attempt(s)", self.key, owner, attempts)
                return lease
            if self._clock() >= deadline:
                raise ToolLockTimeout(self.resource, max_wait_s)
            await self._sleep(random.uniform(*self.wait_jitter_s))

    async def _renew_loop(self, lease: Lease) -> None:
        failures = 0
        while not lease.released:
            await self._sleep(self.renew_interval_s)
            if lease.released:
                return
            try:
                ok = await self.backend.renew(lease.key, lease.owner, self.ttl_ms)
            except asyncio.CancelledError:
                raise
            except BaseException as exc:  # noqa: BLE001 - 任何后端错误都按不可用处理
                failures += 1
                if failures >= self.max_renew_failures:
                    lease.unavailable = True
                    lease.cancel.set()
                    logger.error("lease backend unavailable for %s: %r", lease.key, exc)
                    if self._on_backend_unavailable:
                        self._on_backend_unavailable(lease, exc)
                    return
                continue
            failures = 0
            if not ok:
                # E2：锁已易主。立刻置 cancel，让在飞工具收尾；attempts 不递增由调用方负责
                lease.lost = True
                lease.cancel.set()
                logger.error("lease LOST for %s (owner=%s)", lease.key, lease.owner)
                if self._on_lease_lost:
                    self._on_lease_lost(lease)
                return
            lease.renew_count += 1

    async def _release(self, lease: Lease) -> bool:
        lease.released = True
        if lease._renew_task is not None:
            lease._renew_task.cancel()
            try:
                await lease._renew_task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
            lease._renew_task = None
        ok = await self.backend.release(lease.key, lease.owner)
        if not ok:
            # E8：token 不匹配说明锁已过期或易主，不告警升级但必须留痕
            logger.warning("release no-op for %s (owner=%s no longer holds)", lease.key, lease.owner)
        return ok

    async def __aenter__(self) -> None:
        raise NotImplementedError("use `async with lock.hold(timeout)`")

    def hold(self, max_wait_s: float) -> "_HoldCtx":
        return _HoldCtx(self, max_wait_s)


class _HoldCtx:
    def __init__(self, lock: ToolLock, max_wait_s: float) -> None:
        self._lock = lock
        self._max_wait_s = max_wait_s
        self.lease: Lease | None = None

    async def __aenter__(self) -> Lease:
        self.lease = await self._lock.acquire(self._max_wait_s)
        return self.lease

    async def __aexit__(self, *exc: Any) -> None:
        if self.lease is not None:
            await self.lease.release()
