"""P6 OOB：token / callback 存储。

设计要点（与 docs/contracts/v8/P5-P6-P12A-CONTRACT.md §5 一致）：
- Redis 优先（REDIS_URL），键：``oob:token:<token>`` / ``oob:cb:<token>`` / ``oob:index:<task_id>``；
  TTL 用 Redis 原生 EXPIRE，过期后 token 与 callback 都查不到。
- Redis 不可用时降级到进程内存储（离线单测、Redis 抖动时不至于让工具直接崩）；
  降级会写 warning，行为语义保持一致（同样带过期判断）。
- callback 正文一律当**数据**处理：只原样存储 + 截断，绝不解析成指令。
"""
from __future__ import annotations

import json
import logging
import os
import secrets
import time
from typing import Any

logger = logging.getLogger(__name__)

TOKEN_TTL_DEFAULT = 3600
MAX_CALLBACKS = 200
MAX_BODY_BYTES = 8192


def new_token() -> str:
    """32 位十六进制：足够熵，且能直接当 DNS label / URL path。"""
    return secrets.token_hex(16)


def _key_token(token: str) -> str:
    return f"oob:token:{token}"


def _key_callbacks(token: str) -> str:
    return f"oob:cb:{token}"


def _key_index(task_id: str) -> str:
    return f"oob:index:{task_id}"


def _truncate(value: str, limit: int = MAX_BODY_BYTES) -> str:
    text = value or ""
    if len(text) <= limit:
        return text
    return text[:limit] + f"...[truncated {len(text) - limit} bytes]"


class OobStore:
    """token + callback 的读写边界。所有异常在内部消化，不把 Redis 故障抛给工具层。"""

    def __init__(self, client: Any | None = None, *, memory_only: bool = False,
                 max_callbacks: int = MAX_CALLBACKS) -> None:
        self._client = client
        self._memory_only = memory_only or os.getenv("OOB_STORE", "redis").lower() == "memory"
        self._mem_tokens: dict[str, dict[str, Any]] = {}
        self._mem_callbacks: dict[str, list[dict[str, Any]]] = {}
        self._mem_index: dict[str, set[str]] = {}
        self.max_callbacks = max_callbacks

    # ------------------------------------------------------------------ 连接
    async def redis(self) -> Any | None:
        if self._memory_only:
            return None
        if self._client is not None:
            return self._client
        url = os.getenv("REDIS_URL", "").strip()
        if not url:
            self._memory_only = True
            return None
        try:
            import redis.asyncio as aioredis  # 局部 import：离线单测不装 redis 也能跑

            client = aioredis.from_url(url, encoding="utf-8", decode_responses=True,
                                       socket_connect_timeout=3, socket_timeout=5)
            await client.ping()
            self._client = client
            return client
        except Exception as exc:  # noqa: BLE001 降级而不是报错
            logger.warning("OOB store: redis unavailable (%s), falling back to memory", exc)
            self._memory_only = True
            return None

    # ------------------------------------------------------------------ token
    async def create_token(self, task_id: str, *, kind: str = "http",
                           ttl: int | None = None, note: str = "") -> dict[str, Any]:
        token = new_token()
        ttl_value = int(ttl or os.getenv("OOB_TOKEN_TTL", TOKEN_TTL_DEFAULT))
        ttl_value = max(30, min(ttl_value, 24 * 3600))
        now = time.time()
        record = {
            "token": token,
            "task_id": str(task_id or ""),
            "kind": kind,
            "note": _truncate(note, 500),
            "created_at": now,
            "expires_at": now + ttl_value,
            "ttl": ttl_value,
        }
        client = await self.redis()
        if client is not None:
            try:
                async with client.pipeline(transaction=True) as pipe:
                    pipe.set(_key_token(token), json.dumps(record, ensure_ascii=False), ex=ttl_value)
                    pipe.sadd(_key_index(record["task_id"] or "unknown"), token)
                    pipe.expire(_key_index(record["task_id"] or "unknown"), ttl_value)
                    await pipe.execute()
            except Exception as exc:  # noqa: BLE001
                logger.warning("OOB create_token redis failed: %s", exc)
                self._memory_only = True
        if self._memory_only:
            self._mem_tokens[token] = record
            self._mem_index.setdefault(record["task_id"] or "unknown", set()).add(token)
        return record

    async def get_token(self, token: str) -> dict[str, Any] | None:
        if not token:
            return None
        client = await self.redis()
        if client is not None:
            try:
                raw = await client.get(_key_token(token))
                if raw:
                    return json.loads(raw)
                return None
            except Exception as exc:  # noqa: BLE001
                logger.warning("OOB get_token redis failed: %s", exc)
        record = self._mem_tokens.get(token)
        if record and record["expires_at"] > time.time():
            return record
        return None

    async def delete_token(self, token: str) -> None:
        client = await self.redis()
        if client is not None:
            try:
                await client.delete(_key_token(token), _key_callbacks(token))
            except Exception as exc:  # noqa: BLE001
                logger.warning("OOB delete_token redis failed: %s", exc)
        self._mem_tokens.pop(token, None)
        self._mem_callbacks.pop(token, None)

    # --------------------------------------------------------------- callback
    async def add_callback(self, token: str, record: dict[str, Any]) -> dict[str, Any] | None:
        """记录一次回连。token 不存在/过期 → None（不落任何数据）。"""
        info = await self.get_token(token)
        if not info:
            return None
        entry = dict(record)
        entry["token"] = token
        entry["task_id"] = info.get("task_id", "")
        entry["kind"] = info.get("kind", "")
        entry["received_at"] = time.time()
        entry["body"] = _truncate(str(entry.get("body") or ""))
        client = await self.redis()
        if client is not None:
            try:
                remaining = max(30, int(info["expires_at"] - time.time()))
                async with client.pipeline(transaction=True) as pipe:
                    pipe.lpush(_key_callbacks(token), json.dumps(entry, ensure_ascii=False, default=str))
                    pipe.ltrim(_key_callbacks(token), 0, self.max_callbacks - 1)
                    pipe.expire(_key_callbacks(token), remaining)
                    await pipe.execute()
                return entry
            except Exception as exc:  # noqa: BLE001
                logger.warning("OOB add_callback redis failed: %s", exc)
        bucket = self._mem_callbacks.setdefault(token, [])
        bucket.insert(0, entry)
        del bucket[self.max_callbacks:]
        return entry

    async def list_callbacks(self, token: str, *, limit: int = 100) -> list[dict[str, Any]]:
        client = await self.redis()
        if client is not None:
            try:
                raw = await client.lrange(_key_callbacks(token), 0, max(0, limit - 1))
                return [json.loads(item) for item in raw]
            except Exception as exc:  # noqa: BLE001
                logger.warning("OOB list_callbacks redis failed: %s", exc)
        return list(self._mem_callbacks.get(token, []))[:limit]

    async def count_callbacks(self, token: str) -> int:
        client = await self.redis()
        if client is not None:
            try:
                return int(await client.llen(_key_callbacks(token)))
            except Exception as exc:  # noqa: BLE001
                logger.warning("OOB count_callbacks redis failed: %s", exc)
        return len(self._mem_callbacks.get(token, []))

    async def tokens_for_task(self, task_id: str) -> list[str]:
        client = await self.redis()
        if client is not None:
            try:
                members = await client.smembers(_key_index(task_id))
                alive: list[str] = []
                for member in members or []:
                    if await self.get_token(member):
                        alive.append(member)
                return sorted(alive)
            except Exception as exc:  # noqa: BLE001
                logger.warning("OOB tokens_for_task redis failed: %s", exc)
        return sorted(t for t in self._mem_index.get(task_id, set())
                      if (self._mem_tokens.get(t) or {}).get("expires_at", 0) > time.time())

    # ------------------------------------------------------------------ 健康
    async def health(self) -> dict[str, Any]:
        client = await self.redis()
        return {
            "ok": True,
            "backend": "memory" if client is None else "redis",
            "tokens": len(self._mem_tokens) if client is None else None,
            "dns_port": int(os.getenv("OOB_DNS_PORT", "5353")),
            "domain": os.getenv("OOB_DOMAIN", "oob.local"),
        }


_default_store: OobStore | None = None


def get_store() -> OobStore:
    global _default_store
    if _default_store is None:
        _default_store = OobStore()
    return _default_store


def set_store(store: OobStore | None) -> None:
    """测试注入用。"""
    global _default_store
    _default_store = store
