"""S6-01：两级租约（leader lease + intent lease）。

并行调度器（S2.5-03）起 N 个 worker 后，冲突有两种，混在一把锁里会互相顶掉：

1. **调度权（leader lease）**：谁决定"本轮扩哪些节点、投哪些意图"。所有 worker
   同时扩节点会把同一意图投 N 次，所以先抢进程级 leader，键 ``runtime:leader``。
2. **执行权（intent lease）**：谁执行某一个 intent。键 ``runtime:intent:<id>``，
   CAS 抢取，同一 intent 同一时刻只有一个 holder；过期可被抢占；**续租失败即
   视为丢失**（拿着丢掉的租约继续跑 = 两个 worker 同时写同一个 intent）。

纯逻辑：不 import redis、不打网络，只依赖"redis-like"存储（``get`` /
``set(key, value, nx=, ex=)`` / ``delete``），可注入内存实现；时钟可注入
（``clock=``），过期/续租测试不靠 sleep；值编码成 JSON 字符串，真 redis
（``decode_responses=True``）与内存实现共用一套。

键命名（gate S6-01 直接扫这两个字面量）：``runtime:leader`` / ``runtime:intent:<id>``
"""
from __future__ import annotations

import json
import logging
import math
import time
from dataclasses import dataclass
from typing import Any, Optional

logger = logging.getLogger(__name__)

LEADER_KEY = "runtime:leader"
INTENT_PREFIX = "runtime:intent:"
DEFAULT_LEASE_TTL = 90.0
DEFAULT_LEADER_TTL = 60.0
MIN_TTL = 0.001


def intent_key(intent_id: Any) -> str:
    """第二级租约的键：``runtime:intent:<id>``（一个 intent 一把锁）。"""
    text = str(intent_id).strip()
    if not text:
        raise ValueError("intent_id must be non-empty")
    return f"{INTENT_PREFIX}{text}"


def leader_key() -> str:
    """第一级租约的键：``runtime:leader``（决定谁是本轮调度者）。"""
    return LEADER_KEY


def _ttl(value: Any, name: str = "ttl") -> float:
    """TTL 只接受正数：0/负租约等于没有租约（会静默放行双写）。"""
    if isinstance(value, bool):
        raise TypeError(f"{name} must be a number, got bool")
    try:
        out = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a number, got {value!r}") from exc
    if out < MIN_TTL:
        raise ValueError(f"{name} must be >= {MIN_TTL}s, got {out}")
    return out


def _holder(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        raise ValueError("holder must be non-empty")
    return text


@dataclass(frozen=True)
class LeaseRecord:
    """一个 key 上当前存着的租约：holder + 过期时刻。"""

    holder: str
    expires_at: float
    ttl: float = 0.0

    def alive(self, now: float) -> bool:
        return bool(self.holder) and float(now) < float(self.expires_at)

    def remaining(self, now: float) -> float:
        return max(0.0, float(self.expires_at) - float(now))


def encode_lease(record: LeaseRecord) -> str:
    """租约 → redis 值（JSON：holder/expires_at/ttl 都在值里，抢占时能读到前 holder）。"""
    return json.dumps({"holder": str(record.holder),
                       "expires_at": round(float(record.expires_at), 3),
                       "ttl": round(float(record.ttl), 3)},
                      ensure_ascii=False, separators=(",", ":"))


def decode_lease(raw: Any) -> Optional[LeaseRecord]:
    """redis 值 → 租约；坏数据/别人的格式一律当"没有租约"（可抢占）。"""
    if raw is None:
        return None
    data = raw
    if isinstance(raw, (bytes, bytearray)):
        try:
            data = raw.decode("utf-8")
        except UnicodeDecodeError:
            return None
    if isinstance(data, str):
        try:
            data = json.loads(data.strip())
        except (TypeError, ValueError):
            return None
    if not isinstance(data, dict):
        return None
    holder = str(data.get("holder") or "").strip()
    if not holder:
        return None
    try:
        return LeaseRecord(holder, float(data.get("expires_at") or 0.0),
                           float(data.get("ttl") or 0.0))
    except (TypeError, ValueError):
        return None


@dataclass
class LeaseResult:
    """一次租约操作的结果；``ok`` 为真（``if result:``）才代表真的持有。"""

    ok: bool
    key: str
    holder: str = ""
    ttl: float = 0.0
    expires_at: float = 0.0
    reason: str = ""
    previous_holder: str = ""

    def __bool__(self) -> bool:
        return bool(self.ok)

    @property
    def granted(self) -> bool:
        return bool(self.ok)


class InMemoryLeaseStore:
    """进程内 redis-like 实现（测试 / 无 redis 时），接口与 redis 对齐。

    ``expires`` 只对齐 redis 的 ``EX``；真正的过期判定在 ``IntentLease`` 里用注入
    时钟做，测试因此可以"凭空过 100 秒"而不 sleep。
    """

    def __init__(self) -> None:
        self.data: dict[str, str] = {}
        self.expires: dict[str, float] = {}

    async def get(self, key: str) -> Optional[str]:
        return self.data.get(key)

    async def set(self, key: str, value: Any, nx: bool = False,
                  ex: Optional[int] = None) -> Any:
        if nx and key in self.data:
            return None  # 与 redis SET NX 一致：已存在 → 不写
        self.data[key] = value if isinstance(value, str) else str(value)
        if ex is not None:
            self.expires[key] = time.time() + float(ex)
        return True

    async def delete(self, key: str) -> int:
        self.expires.pop(key, None)
        return 1 if self.data.pop(key, None) is not None else 0


class IntentLease:
    """两级租约的纯逻辑：CAS 抢取 / 续租 / 释放 / 存活判定。

    用法::

        lease = IntentLease(store)                        # store = redis / 内存实现
        await lease.acquire_leader("worker-a")            # 第一级 runtime:leader
        await lease.acquire_intent("i-1", "worker-a")     # 第二级 runtime:intent:i-1
        await lease.renew_intent("i-1", "worker-a")       # ok=False → 租约已丢
        await lease.release_intent("i-1", "worker-a")
    """

    def __init__(self, store: Any = None, *, clock=None,
                 leader_ttl: float = DEFAULT_LEADER_TTL,
                 intent_ttl: float = DEFAULT_LEASE_TTL) -> None:
        self.store = store if store is not None else InMemoryLeaseStore()
        self._clock = clock or time.time
        self.leader_ttl = _ttl(leader_ttl, "leader_ttl")
        self.intent_ttl = _ttl(intent_ttl, "intent_ttl")

    def now(self) -> float:
        return float(self._clock())

    # ------------------------------------------------------------ 底层读写
    async def _read(self, key: str) -> Optional[LeaseRecord]:
        return decode_lease(await self.store.get(key))

    async def _write(self, key: str, record: LeaseRecord, ttl: float) -> bool:
        payload = encode_lease(record)
        try:
            await self.store.set(key, payload, ex=int(math.ceil(float(ttl))))
        except TypeError:  # 只实现 set(key, value) 的客户端
            await self.store.set(key, payload)
        return True

    async def _set_nx(self, key: str, record: LeaseRecord, ttl: float) -> bool:
        """SET NX：抢空位，只有一个调用者能拿到（CAS 的第一种情形）。"""
        try:
            out = await self.store.set(key, encode_lease(record), nx=True,
                                       ex=int(math.ceil(float(ttl))))
        except TypeError:  # 不支持 nx/ex 关键字：老实返回抢不到，交给上层裁决
            logger.warning("lease store has no SET NX support; acquire degraded")
            return False
        return bool(out)

    async def _delete(self, key: str) -> bool:
        try:
            return bool(await self.store.delete(key))
        except Exception as exc:  # noqa: BLE001 删除失败不该炸掉调用方
            logger.warning("lease delete %s failed: %s", key, exc)
            return False

    def _default_ttl(self, key: str) -> float:
        return self.leader_ttl if key == LEADER_KEY else self.intent_ttl

    # ------------------------------------------------------------ 四个动作
    async def acquire_lease(self, key: str, holder: str,
                            ttl: Optional[float] = None) -> LeaseResult:
        """CAS 抢取：空位/已过期可抢；有人在用且没到期 → ok=False。

        ``reason``：``acquired``（抢到空位）/ ``reentrant``（同一 holder 重入，顺带
        续租）/ ``preempted``（上一个 holder 已过期，记下 previous_holder）/
        ``held``（别人还活着，输掉竞争）。
        """
        key, holder = str(key), _holder(holder)
        ttl = _ttl(ttl if ttl is not None else self._default_ttl(key))
        current = await self._read(key)
        if current is not None and current.alive(self.now()):
            if current.holder == holder:
                # 同一 holder 重入：顺手续租，但不产生第二个 holder
                renewed = await self.renew_lease(key, holder, ttl)
                renewed.reason = "reentrant"
                return renewed
            return LeaseResult(False, key, holder, ttl, current.expires_at,
                               "held", current.holder)
        previous = current.holder if current is not None else ""
        record = LeaseRecord(holder, self.now() + ttl, ttl)
        if await self._set_nx(key, record, ttl):
            return LeaseResult(True, key, holder, ttl, record.expires_at, "acquired", previous)
        # NX 失败：可能刚被人抢到，也可能只是过期残留没被清掉
        fresh = await self._read(key)
        if fresh is not None and fresh.alive(self.now()):
            if fresh.holder == holder:
                return LeaseResult(True, key, holder, fresh.ttl or ttl,
                                   fresh.expires_at, "reentrant", holder)
            return LeaseResult(False, key, holder, ttl, fresh.expires_at, "held", fresh.holder)
        await self._write(key, record, ttl)   # 抢占过期租约（读-校验-写）
        return LeaseResult(True, key, holder, ttl, record.expires_at, "preempted", previous)

    async def renew_lease(self, key: str, holder: str,
                          ttl: Optional[float] = None) -> LeaseResult:
        """续租：**失败就是租约丢了**（owner 不符 / 已过期 / 已被删）。"""
        key, holder = str(key), _holder(holder)
        current = await self._read(key)
        if current is None:
            return LeaseResult(False, key, holder, 0.0, 0.0, "lease_missing")
        if current.holder != holder:
            return LeaseResult(False, key, holder, ttl or 0.0, current.expires_at,
                               "holder_mismatch", current.holder)
        if not current.alive(self.now()):
            return LeaseResult(False, key, holder, ttl or 0.0, current.expires_at,
                               "lease_expired", current.holder)
        real_ttl = _ttl(ttl if ttl is not None else (current.ttl or self._default_ttl(key)))
        record = LeaseRecord(holder, self.now() + real_ttl, real_ttl)
        await self._write(key, record, real_ttl)
        return LeaseResult(True, key, holder, real_ttl, record.expires_at, "renewed", holder)

    async def release_lease(self, key: str, holder: Optional[str] = None) -> LeaseResult:
        """释放：给了 holder 就必须是当前 holder（别人的锁不能替你删）。"""
        key = str(key)
        want = _holder(holder) if holder is not None else ""
        current = await self._read(key)
        if current is None:
            return LeaseResult(False, key, want, 0.0, 0.0, "lease_missing")
        if want and current.holder != want:
            return LeaseResult(False, key, want, 0.0, current.expires_at,
                               "holder_mismatch", current.holder)
        await self._delete(key)
        return LeaseResult(True, key, current.holder, 0.0, 0.0, "released", current.holder)

    async def lease_alive(self, key: str, holder: Optional[str] = None) -> bool:
        """这个 key 是否还有活租约（给了 holder 就要求是它）。"""
        current = await self._read(str(key))
        if current is None or not current.alive(self.now()):
            return False
        return not holder or current.holder == _holder(holder)

    async def lease_holder(self, key: str) -> Optional[str]:
        """当前 holder；没有/已过期 → None。"""
        current = await self._read(str(key))
        if current is None or not current.alive(self.now()):
            return None
        return current.holder

    # ------------------------------------------------------------ 两级入口
    async def acquire_intent(self, intent_id: Any, holder: str,
                             ttl: Optional[float] = None) -> LeaseResult:
        """第二级：``runtime:intent:<id>`` 抢取（同一 intent 只有一个 holder）。"""
        return await self.acquire_lease(intent_key(intent_id), holder, ttl=ttl)

    async def renew_intent(self, intent_id: Any, holder: str,
                           ttl: Optional[float] = None) -> LeaseResult:
        return await self.renew_lease(intent_key(intent_id), holder, ttl=ttl)

    async def release_intent(self, intent_id: Any, holder: Optional[str] = None) -> LeaseResult:
        return await self.release_lease(intent_key(intent_id), holder)

    async def acquire_leader(self, holder: str, ttl: Optional[float] = None) -> LeaseResult:
        """第一级：``runtime:leader`` 抢选（只有 leader 才调度本轮）。"""
        return await self.acquire_lease(LEADER_KEY, holder, ttl=ttl or self.leader_ttl)

    async def release_leader(self, holder: Optional[str] = None) -> LeaseResult:
        return await self.release_lease(LEADER_KEY, holder)

    async def is_leader(self, holder: str) -> bool:
        return await self.lease_alive(LEADER_KEY, holder)
