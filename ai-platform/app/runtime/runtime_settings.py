"""A1-04：manager 级运行设置与 LLM 策略（ARTEX ``manager.go`` / ``server_mgmt.go`` 对照）。

ARTEX 把一批"进程级开关"持久化在 settings 表里，并由 Manager / Server 实时读取：
流量捕获、LLM 录制、WebSearch 渠道与凭据、全局出口代理、任务并发上限、worker 数、
LLM 池开关/绑定回退、noa 压缩、LLM 重试策略。AIAS 之前这些散在环境变量与构造函数里，
运营改一个并发上限要重启，改全局代理没有入口，密钥也没有统一的脱敏视图。

本模块补的是**设置面**（不是第二个配置中心）：

* **强类型归一**：每个键有默认值、类型和范围；``workers`` / ``concurrency_limit``
  越界直接拒绝（不是静默夹到边界），代理必须是 http/https/socks5 URL。
* **密钥只写不回显**：``snapshot(redact=True)`` 对 ``*_api_key`` 做掩码；全局代理 URL
  里的 user:pass 也掩码。内部调用 ``get_secret()`` 才能拿明文。
* **持久化可选**：默认进程内；给 ``AIAS_RUNTIME_SETTINGS_DB`` 后用 SQLite 按 key 落盘，
  重启后仍然生效。
* **真正被读取**：worker 的任务并发读 ``task_concurrency_enabled/limit``；LLMClient 的
  provider 池 / 录制入口读 ``llm_pool_enabled`` / ``llm_record``；重试次数读
  ``llm_retry_policy.max_retries``（未设置时保留实例构造时的旧值）。

已知边界：``global_proxy`` 只提供 ``proxy_env()`` 供执行层注入，本模块不直接改
``os.environ``（避免污染进程内其它调用）；接线点由调用方显式使用。
"""
from __future__ import annotations

import copy
import json
import logging
import os
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol
from urllib.parse import urlsplit, urlunsplit

logger = logging.getLogger(__name__)

ENV_SETTINGS_DB = "AIAS_RUNTIME_SETTINGS_DB"
DEFAULT_WORKERS = 3
DEFAULT_CONCURRENCY_LIMIT = 5
VALID_WEB_SEARCH_BACKENDS = frozenset({"", "ddgs", "brave", "tavily", "deepseek"})
VALID_PROXY_SCHEMES = frozenset({"http", "https", "socks5", "socks5h"})
SECRET_KEYS = frozenset({"brave_search_api_key", "tavily_search_api_key"})
BOOL_KEYS = frozenset({
    "traffic_capture", "llm_record", "web_search_enabled", "llm_pool_enabled",
    "llm_pool_bind_fallback", "task_concurrency_enabled", "noa_compaction",
    "interactive_shell", "constraints_inject_planner", "constraints_inject_worker",
    "goals_inject_worker",
})
INT_RANGES = {
    "workers": (1, 64),
    "task_concurrency_limit": (1, 64),
}
STR_KEYS = frozenset({
    "web_search_backend", "web_search_proxy", "global_proxy",
    "brave_search_api_key", "tavily_search_api_key",
})
LLM_RETRY_KEYS = frozenset({"max_retries", "backoff_base", "backoff_cap", "retry_statuses"})

DEFAULTS: dict[str, Any] = {
    "traffic_capture": False,
    "llm_record": True,
    "web_search_enabled": False,
    "web_search_backend": "ddgs",
    "brave_search_api_key": "",
    "tavily_search_api_key": "",
    "web_search_proxy": "",
    "global_proxy": "",
    "workers": DEFAULT_WORKERS,
    "llm_pool_enabled": True,
    "llm_pool_bind_fallback": False,
    "task_concurrency_enabled": False,
    "task_concurrency_limit": DEFAULT_CONCURRENCY_LIMIT,
    "noa_compaction": False,
    "interactive_shell": False,
    "constraints_inject_planner": True,
    "constraints_inject_worker": True,
    "goals_inject_worker": True,
    "llm_retry_policy": {
        "max_retries": None,
        "backoff_base": 2.0,
        "backoff_cap": 300.0,
        "retry_statuses": [408, 409, 425, 429, 500, 502, 503, 504],
    },
}


class RuntimeSettingsError(ValueError):
    """设置键/类型/范围不合法。"""


def _deep_defaults() -> dict[str, Any]:
    return copy.deepcopy(DEFAULTS)


def validate_proxy(value: Any) -> str:
    """校验并归一化出口代理 URL；空串表示直连。"""
    text = str(value or "").strip()
    if not text:
        return ""
    if any(ch.isspace() for ch in text):
        raise RuntimeSettingsError("proxy URL must not contain whitespace")
    parsed = urlsplit(text)
    if parsed.scheme.lower() not in VALID_PROXY_SCHEMES:
        raise RuntimeSettingsError(
            f"proxy scheme must be one of {sorted(VALID_PROXY_SCHEMES)}, got {parsed.scheme!r}")
    if not parsed.hostname:
        raise RuntimeSettingsError("proxy URL needs a host")
    if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        raise RuntimeSettingsError("proxy URL must not contain path/query/fragment")
    try:
        port = parsed.port
    except ValueError as exc:
        raise RuntimeSettingsError(f"proxy port invalid: {exc}") from exc
    if port is not None and not (1 <= port <= 65535):
        raise RuntimeSettingsError("proxy port must be within 1..65535")
    return urlunsplit((parsed.scheme.lower(), parsed.netloc, "", "", ""))


def redact_url(value: str) -> str:
    """把 URL 中的 user:pass 掩码；不改变其它部分。"""
    text = str(value or "")
    if not text:
        return ""
    parsed = urlsplit(text)
    if parsed.password is None:
        return text
    host = parsed.hostname or ""
    if parsed.port:
        host = f"{host}:{parsed.port}"
    user = parsed.username or ""
    netloc = f"{user}:***@{host}" if user else f"***@{host}"
    return urlunsplit((parsed.scheme, netloc, parsed.path, parsed.query, parsed.fragment))


def redact_secrets(snapshot: Mapping[str, Any]) -> dict[str, Any]:
    """返回脱敏副本：密钥掩码、代理 URL 的密码掩码。"""
    out: dict[str, Any] = {}
    for key, value in dict(snapshot or {}).items():
        if key in SECRET_KEYS:
            text = str(value or "")
            out[key] = (text[:4] + "***") if text else ""
        elif key in ("global_proxy", "web_search_proxy"):
            out[key] = redact_url(str(value or ""))
        else:
            out[key] = copy.deepcopy(value)
    return out


def _coerce_bool(key: str, value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        text = value.strip().lower()
        if text in ("1", "true", "yes", "on"):
            return True
        if text in ("0", "false", "no", "off", ""):
            return False
    raise RuntimeSettingsError(f"{key} must be a boolean, got {value!r}")


def _coerce_int(key: str, value: Any, low: int, high: int) -> int:
    if isinstance(value, bool):
        raise RuntimeSettingsError(f"{key} must be an integer, got bool")
    try:
        out = int(value)
    except (TypeError, ValueError) as exc:
        raise RuntimeSettingsError(f"{key} must be an integer, got {value!r}") from exc
    if not (low <= out <= high):
        raise RuntimeSettingsError(f"{key} must be within [{low}, {high}], got {out}")
    return out


def _coerce_retry_policy(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise RuntimeSettingsError("llm_retry_policy must be an object")
    unknown = set(value) - LLM_RETRY_KEYS
    if unknown:
        raise RuntimeSettingsError(f"unknown llm_retry_policy keys: {sorted(unknown)}")
    out = copy.deepcopy(DEFAULTS["llm_retry_policy"])
    if "max_retries" in value:
        raw = value["max_retries"]
        if raw is None or raw == "":
            out["max_retries"] = None
        else:
            out["max_retries"] = _coerce_int("llm_retry_policy.max_retries", raw, 0, 10)
    if "backoff_base" in value:
        try:
            out["backoff_base"] = float(value["backoff_base"])
        except (TypeError, ValueError) as exc:
            raise RuntimeSettingsError("llm_retry_policy.backoff_base must be a number") from exc
        if not (0.0 <= out["backoff_base"] <= 60.0):
            raise RuntimeSettingsError("llm_retry_policy.backoff_base must be within 0..60")
    if "backoff_cap" in value:
        try:
            out["backoff_cap"] = float(value["backoff_cap"])
        except (TypeError, ValueError) as exc:
            raise RuntimeSettingsError("llm_retry_policy.backoff_cap must be a number") from exc
        if out["backoff_cap"] < out["backoff_base"]:
            raise RuntimeSettingsError("llm_retry_policy.backoff_cap must be >= backoff_base")
    if "retry_statuses" in value:
        raw = value["retry_statuses"]
        if not isinstance(raw, (list, tuple)):
            raise RuntimeSettingsError("llm_retry_policy.retry_statuses must be a list")
        statuses = []
        for item in raw:
            status = _coerce_int("retry status", item, 100, 599)
            if status not in statuses:
                statuses.append(status)
        out["retry_statuses"] = statuses
    return out


def coerce_setting(key: str, value: Any) -> Any:
    if key not in DEFAULTS:
        raise RuntimeSettingsError(f"unknown setting: {key!r}")
    if key in BOOL_KEYS:
        return _coerce_bool(key, value)
    if key in INT_RANGES:
        low, high = INT_RANGES[key]
        return _coerce_int(key, value, low, high)
    if key == "llm_retry_policy":
        return _coerce_retry_policy(value)
    if key in ("global_proxy", "web_search_proxy"):
        return validate_proxy(value)
    if key == "web_search_backend":
        text = str(value or "").strip().lower()
        if text not in VALID_WEB_SEARCH_BACKENDS:
            raise RuntimeSettingsError(
                f"web_search_backend must be one of {sorted(VALID_WEB_SEARCH_BACKENDS)}")
        return text
    if key in SECRET_KEYS:
        return str(value or "")
    if key in STR_KEYS:
        return str(value or "")
    raise RuntimeSettingsError(f"setting {key!r} has no coercion rule")


# ---------------------------------------------------------------- 存储
class RuntimeSettingsStore(Protocol):
    def load(self) -> dict[str, Any]: ...
    def save(self, values: Mapping[str, Any]) -> None: ...
    def clear(self) -> None: ...


class MemorySettingsStore:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._values: dict[str, Any] = {}

    def load(self) -> dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._values)

    def save(self, values: Mapping[str, Any]) -> None:
        with self._lock:
            self._values.update(copy.deepcopy(dict(values)))

    def clear(self) -> None:
        with self._lock:
            self._values.clear()


class SQLiteSettingsStore:
    """按 key 落 SQLite；值为 JSON，schema 版本由表名隔离。"""

    def __init__(self, path: str | os.PathLike[str]) -> None:
        raw = str(path or "").strip()
        if not raw:
            raise ValueError("settings db path must be non-empty")
        self.path = Path(raw)
        if self.path.parent and str(self.path.parent) not in ("", "."):
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS runtime_settings ("
            "key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at REAL NOT NULL)")
        self._conn.commit()

    def load(self) -> dict[str, Any]:
        with self._lock:
            rows = self._conn.execute("SELECT key, value FROM runtime_settings").fetchall()
        out: dict[str, Any] = {}
        for key, raw in rows:
            try:
                out[key] = json.loads(raw)
            except Exception as exc:  # noqa: BLE001
                logger.warning("skip malformed runtime setting %s: %s", key, exc)
        return out

    def save(self, values: Mapping[str, Any]) -> None:
        with self._lock:
            now = time.time()
            for key, value in values.items():
                self._conn.execute(
                    "INSERT INTO runtime_settings(key, value, updated_at) VALUES (?,?,?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value, "
                    "updated_at=excluded.updated_at",
                    (str(key), json.dumps(value, ensure_ascii=False), now))
            self._conn.commit()

    def clear(self) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM runtime_settings")
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()


# ---------------------------------------------------------------- 设置对象
class RuntimeSettings:
    """强类型设置视图；每次读取都先看内存（写入即时生效）。"""

    def __init__(self, *, store: RuntimeSettingsStore | None = None,
                 clock: Callable[[], float] | None = None,
                 initial: Mapping[str, Any] | None = None) -> None:
        self._lock = threading.RLock()
        self._store = store or MemorySettingsStore()
        self._clock = clock or time.time
        self._values = _deep_defaults()
        loaded = self._store.load()
        if initial:
            loaded = {**loaded, **dict(initial)}
        for key, value in loaded.items():
            try:
                self._values[key] = coerce_setting(key, value)
            except Exception as exc:  # noqa: BLE001 - 坏值跳过，保留默认
                logger.warning("ignore invalid stored setting %s=%r: %s", key, value, exc)

    # ------------------------------------------------------------ 读
    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            return copy.deepcopy(self._values.get(key, default))

    def get_bool(self, key: str, default: bool = False) -> bool:
        value = self.get(key, default)
        return bool(value)

    def get_int(self, key: str, default: int = 0) -> int:
        try:
            return int(self.get(key, default))
        except (TypeError, ValueError):
            return int(default)

    def get_secret(self, key: str) -> str:
        if key not in SECRET_KEYS:
            raise RuntimeSettingsError(f"{key!r} is not a secret setting")
        return str(self.get(key, "") or "")

    def snapshot(self, *, redact: bool = True) -> dict[str, Any]:
        with self._lock:
            raw = copy.deepcopy(self._values)
        return redact_secrets(raw) if redact else raw

    # ------------------------------------------------------------ 写
    def update(self, patch: Mapping[str, Any]) -> dict[str, Any]:
        if not isinstance(patch, Mapping) or not patch:
            raise RuntimeSettingsError("settings patch must be a non-empty object")
        normalized: dict[str, Any] = {}
        for key, value in patch.items():
            normalized[str(key)] = coerce_setting(str(key), value)
        with self._lock:
            self._values.update(normalized)
            self._store.save(normalized)
            return self.snapshot(redact=True)

    def set(self, key: str, value: Any) -> dict[str, Any]:
        return self.update({key: value})

    def reset(self, keys: list[str] | None = None) -> dict[str, Any]:
        with self._lock:
            if keys is None:
                self._values = _deep_defaults()
                self._store.clear()
            else:
                normalized = {str(k): copy.deepcopy(DEFAULTS[str(k)]) for k in keys
                              if str(k) in DEFAULTS}
                self._values.update(normalized)
                self._store.save(normalized)
            return self.snapshot(redact=True)

    # ------------------------------------------------------------ 派生视图
    def concurrency(self) -> dict[str, Any]:
        with self._lock:
            enabled = bool(self._values.get("task_concurrency_enabled"))
            limit = int(self._values.get("task_concurrency_limit") or DEFAULT_CONCURRENCY_LIMIT)
            workers = int(self._values.get("workers") or DEFAULT_WORKERS)
        return {"enabled": enabled, "limit": max(1, limit), "workers": max(1, workers)}

    def retry_policy(self) -> dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._values["llm_retry_policy"])

    def retry_max(self, fallback: int) -> int:
        policy = self.retry_policy()
        limit = policy.get("max_retries")
        if limit is None:
            return max(1, int(fallback))
        return max(0, int(limit))

    def proxy_env(self) -> dict[str, str]:
        proxy = str(self.get("global_proxy", "") or "")
        if not proxy:
            return {}
        no_proxy = "127.0.0.1,localhost"
        return {
            "HTTP_PROXY": proxy, "HTTPS_PROXY": proxy, "ALL_PROXY": proxy,
            "http_proxy": proxy, "https_proxy": proxy, "all_proxy": proxy,
            "NO_PROXY": no_proxy, "no_proxy": no_proxy,
        }

    def as_dict(self) -> dict[str, Any]:
        return {
            "settings": self.snapshot(redact=True),
            "concurrency": self.concurrency(),
            "retry_policy": self.retry_policy(),
            "proxy_configured": bool(self.get("global_proxy", "")),
        }


# ---------------------------------------------------------------- 单例
_LOCK = threading.RLock()
_DEFAULT: RuntimeSettings | None = None


def _default_store() -> RuntimeSettingsStore:
    path = (os.getenv(ENV_SETTINGS_DB, "") or "").strip()
    return SQLiteSettingsStore(path) if path else MemorySettingsStore()


def get_runtime_settings() -> RuntimeSettings:
    global _DEFAULT
    with _LOCK:
        if _DEFAULT is None:
            _DEFAULT = RuntimeSettings(store=_default_store())
        return _DEFAULT


def set_runtime_settings(settings: RuntimeSettings | None) -> RuntimeSettings | None:
    global _DEFAULT
    with _LOCK:
        old = _DEFAULT
        _DEFAULT = settings
        return old


def reset_runtime_settings() -> None:
    global _DEFAULT
    with _LOCK:
        _DEFAULT = None


__all__ = [
    "DEFAULT_CONCURRENCY_LIMIT", "DEFAULT_WORKERS", "DEFAULTS", "ENV_SETTINGS_DB",
    "MemorySettingsStore", "RuntimeSettings", "RuntimeSettingsError",
    "RuntimeSettingsStore", "SECRET_KEYS", "SQLiteSettingsStore", "coerce_setting",
    "get_runtime_settings", "redact_secrets", "redact_url", "reset_runtime_settings",
    "set_runtime_settings", "validate_proxy",
]
