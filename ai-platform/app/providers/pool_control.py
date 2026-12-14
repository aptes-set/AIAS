"""A1-06：LLM provider 池状态/重置控制（ARTEX ``pgLLMPoolStatus``/``pgLLMPoolReset``）。

ARTEX 把"轮询开关、解析出的 profile 顺序、每个 profile 的熔断状态"暴露给 LLM 页，
并允许运营一键"立即恢复"被熔断的 profile。AIAS 的 :class:`ProviderPool` 已有完整的
健康/冷却/配额状态，但只活在 ``LLMClient`` 实例里，没有进程级视图与重置入口。

本模块补一个**进程级池注册表**：

* ``LLMClient.attach_pool()`` 自动 ``register_pool(pool, owner)``，替换/卸载时
  ``unregister_pool``；池对象被强引用，避免 id 复用。
* ``pool_status()`` 输出每个池的 provider/key 健康、冷却剩余、配额用量、可用 ETA、
  隔离状态与按 key/intent 的 token 用量；没有 key 的池也能列出（空 arrays）。
* ``reset_pool_health(target, pool_id)`` 只清"熔断/冷却/隔离/连续失败"这一层：
  ``health`` 回 HEALTHY、``cooldown_until=0``、``auth_failure/quarantined_until`` 清零、
  ``consecutive_failures=0``；**不清 token/request 配额**，若配额仍打穿则 health 仍是
  EXHAUSTED（与 ARTEX 的 health Reset 语义一致，配额窗口到期后才恢复）。

API 只读快照，不包含真实 api_key（池里本来也只存 key_id）。
"""
from __future__ import annotations

import logging
import math
import threading
from typing import Any

from app.providers.provider_pool import KeyHealth, ProviderKey, ProviderPool

logger = logging.getLogger(__name__)


class PoolControlError(RuntimeError):
    pass


class PoolControl:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._entries: dict[int, dict[str, Any]] = {}

    # ------------------------------------------------------------ 注册
    def register_pool(self, pool: ProviderPool, owner: str = "") -> int:
        if not isinstance(pool, ProviderPool):
            raise TypeError("pool must be a ProviderPool")
        key = id(pool)
        with self._lock:
            entry = self._entries.get(key)
            if entry is None or entry["pool"] is not pool:
                entry = {"pool": pool, "owners": set()}
                self._entries[key] = entry
            entry["owners"].add(str(owner or "anonymous"))
        return key

    def unregister_pool(self, pool: ProviderPool, owner: str = "") -> bool:
        key = id(pool)
        with self._lock:
            entry = self._entries.get(key)
            if entry is None or entry["pool"] is not pool:
                return False
            if owner:
                entry["owners"].discard(str(owner))
            if not owner or not entry["owners"]:
                self._entries.pop(key, None)
                return True
            return False

    def reset_registry(self) -> None:
        with self._lock:
            self._entries.clear()

    def pool_ids(self) -> list[int]:
        with self._lock:
            return sorted(self._entries)

    # ------------------------------------------------------------ 快照
    @staticmethod
    def _key_view(key: ProviderKey, now: float) -> dict[str, Any]:
        key.refresh(now)
        eta = key.availability_eta(now)
        return {
            "provider": key.provider,
            "key_id": key.key_id,
            "label": key.label,
            "health": key.health.value,
            "available": key.is_available(now),
            "quota_exhausted": key.quota_exhausted(),
            "weight": key.weight,
            "effective_weight": round(float(key.effective_weight), 6),
            "cooldown_until": key.cooldown_until,
            "cooldown_remaining": round(max(0.0, key.cooldown_until - now), 3),
            "consecutive_failures": key.consecutive_failures,
            "last_status": key.last_status,
            "last_error": key.last_error,
            "tokens_used": key.tokens_used,
            "requests_used": key.requests_used,
            "token_quota": key.token_quota,
            "rpm_quota": key.rpm_quota,
            "eta_seconds": None if math.isinf(eta) else round(float(eta), 3),
            "leased_intent": key.leased_intent,
        }

    def _snapshot_one(self, pool: ProviderPool, owners: set[str]) -> dict[str, Any]:
        now = pool.now()
        providers: list[dict[str, Any]] = []
        flat_keys: list[dict[str, Any]] = []
        for entry in pool._providers.values():  # noqa: SLF001 - 同模块只读快照
            keys = []
            for key in entry.keys.values():
                view = self._key_view(key, now)
                keys.append(view)
                flat_keys.append(view)
            providers.append({
                "name": entry.name,
                "weight": entry.weight,
                "auth_failure": entry.auth_failure,
                "quarantined": entry.is_quarantined(now),
                "quarantined_until": entry.quarantined_until,
                "quarantine_remaining": round(max(0.0, entry.quarantined_until - now), 3),
                "keys": keys,
                "available_keys": len(entry.available_keys(now)),
            })
        eta = pool.queue_eta(now)
        return {
            "pool_id": id(pool),
            "owners": sorted(owners),
            "key_count": len(flat_keys),
            "available_keys": sum(1 for k in flat_keys if k["available"]),
            "providers": providers,
            "keys": flat_keys,
            "queue_eta_seconds": None if math.isinf(eta) else round(float(eta), 3),
            "picks": int(getattr(pool, "_picks", 0)),
            "usage_total": pool.total_usage(),
            "key_usage": pool.key_usage(),
            "healthy": sum(1 for k in flat_keys if k["health"] == KeyHealth.HEALTHY.value),
            "degraded": sum(1 for k in flat_keys if k["health"] == KeyHealth.DEGRADED.value),
            "cooling": sum(1 for k in flat_keys if k["health"] == KeyHealth.COOLING.value),
            "invalid": sum(1 for k in flat_keys if k["health"] == KeyHealth.INVALID.value),
            "exhausted": sum(1 for k in flat_keys if k["health"] == KeyHealth.EXHAUSTED.value),
        }

    def pool_status(self, pool_id: int | None = None) -> dict[str, Any]:
        with self._lock:
            entries = [(k, v["pool"], v["owners"]) for k, v in self._entries.items()
                       if pool_id is None or int(k) == int(pool_id)]
        pools = [self._snapshot_one(pool, set(owners)) for _, pool, owners in entries]
        summary = {
            "pools": len(pools),
            "keys": sum(p["key_count"] for p in pools),
            "available_keys": sum(p["available_keys"] for p in pools),
        }
        for state in ("healthy", "degraded", "cooling", "invalid", "exhausted"):
            summary[state] = sum(p[state] for p in pools)
        return {"pools": pools, "summary": summary}

    # ------------------------------------------------------------ 重置
    def reset_pool_health(self, target: str = "", pool_id: int | None = None) -> dict[str, Any]:
        """清除熔断/冷却/隔离；target 可为空(全部)、provider 名或 key label/key_id。"""
        needle = str(target or "").strip()
        reset_keys = 0
        reset_providers = 0
        with self._lock:
            entries = [(k, v["pool"]) for k, v in self._entries.items()
                       if pool_id is None or int(k) == int(pool_id)]
            if pool_id is not None and not entries:
                raise PoolControlError(f"pool {pool_id} is not registered")
            for _, pool in entries:
                now = pool.now()
                for entry in pool._providers.values():  # noqa: SLF001
                    key_hits = [key for key in entry.keys.values()
                                if not needle or needle in (key.label, key.key_id)]
                    entry_hit = (not needle or needle == entry.name)
                    if not entry_hit and not key_hits:
                        continue
                    if entry_hit or key_hits:
                        if entry.auth_failure or entry.quarantined_until > 0:
                            reset_providers += 1
                        entry.auth_failure = False
                        entry.quarantined_until = 0.0
                    for key in (entry.keys.values() if entry_hit else key_hits):
                        key.health = KeyHealth.HEALTHY
                        key.cooldown_until = 0.0
                        key.consecutive_failures = 0
                        key.last_status = 0
                        key.last_error = ""
                        key.swrr = 0.0
                        if key.quota_exhausted():
                            key.health = KeyHealth.EXHAUSTED
                        key.refresh(now)
                        reset_keys += 1
        return {
            "target": needle,
            "pool_id": pool_id,
            "reset_keys": reset_keys,
            "reset_providers": reset_providers,
            "status": self.pool_status(pool_id=pool_id),
        }


# ---------------------------------------------------------------- 单例
_LOCK = threading.RLock()
_DEFAULT: PoolControl | None = None


def get_pool_control() -> PoolControl:
    global _DEFAULT
    with _LOCK:
        if _DEFAULT is None:
            _DEFAULT = PoolControl()
        return _DEFAULT


def set_pool_control(control: PoolControl | None) -> PoolControl | None:
    global _DEFAULT
    with _LOCK:
        old = _DEFAULT
        _DEFAULT = control
        return old


def reset_pool_registry() -> None:
    global _DEFAULT
    with _LOCK:
        _DEFAULT = None


def register_pool(pool: ProviderPool, owner: str = "") -> int:
    return get_pool_control().register_pool(pool, owner)


def unregister_pool(pool: ProviderPool, owner: str = "") -> bool:
    return get_pool_control().unregister_pool(pool, owner)


def pool_status(pool_id: int | None = None) -> dict[str, Any]:
    return get_pool_control().pool_status(pool_id=pool_id)


def reset_pool_health(target: str = "", pool_id: int | None = None) -> dict[str, Any]:
    return get_pool_control().reset_pool_health(target=target, pool_id=pool_id)


__all__ = [
    "PoolControl", "PoolControlError", "get_pool_control", "pool_status",
    "register_pool", "reset_pool_health", "reset_pool_registry", "set_pool_control",
    "unregister_pool",
]
