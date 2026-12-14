"""A1-10：runtime LLM 配置与模型列表（ARTEX ``getLLM``/``setLLM``/``pgListModels``）。

ARTEX 的 LLM 页可以在运行时改 provider/model/base_url/proxy/api_key/限速/上下文窗口/
thinking/reasoning_effort，``setLLM`` 会先校验 provider 构造再持久化，空 api_key 表示
保留旧 key；``pgListModels`` 用 OpenAI/Anthropic 两种协议拉模型列表（Anthropic 兼容
端点可回退 OpenAI 路径）。AIAS 之前只有静态 ``app.config.settings`` + env，运行期改不了。

本模块：

* **RuntimeLLMConfig**：纯字段 dataclass；api_key 只写不回显，``view()`` 把 key 变
  ``key_set`` 布尔、proxy URL 走 ``redact_url`` 脱敏；
* **LLMConfigManager**：JSON 原子持久化（``AIAS_LLM_CONFIG_PATH``，默认 data/llm_config.json）；
  ``set_config`` 校验 provider/model/rate/context_window（>1000 截到 1000，<=0 保留默认），
  空 api_key 保留旧值（没有旧值则拒绝）；只有保存成功后才替换内存快照；
* **fetch_models**：async 拉取；接受注入的 httpx 风格 client 便于离线测试；provider 为
  anthropic/claude 时按 x-api-key + anthropic-version 调 /v1/models，可回退 OpenAI 路径；
* **LLMClient 覆盖**：``LLMClient.apply_runtime_llm_config()`` 读取配置覆盖 base_url/
  api_key/model/available；worker 每步调用一次，做到运行期改完下一轮生效。

边界：provider 构造的完整 SDK 校验在 AIAS 侧没有对应物——这里校验非空/URL/代理/数值；
配置只影响新请求，已发出的请求不回滚。
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Mapping

import httpx

from app.runtime.runtime_settings import redact_url, validate_proxy

logger = logging.getLogger(__name__)

ENV_LLM_CONFIG_PATH = "AIAS_LLM_CONFIG_PATH"
DEFAULT_BASE_URLS = {
    "openai": "https://api.openai.com/v1",
    "openai-responses": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com",
    "claude": "https://api.anthropic.com",
    "deepseek": "https://api.deepseek.com/v1",
    "qwen": "https://dashscope.aliyuncs.com/compatible-mode/v1",
}
MAX_CONTEXT_WINDOW_K = 1000


class LLMConfigError(ValueError):
    code = "LLM_CONFIG_INVALID"


@dataclass
class RuntimeLLMConfig:
    provider: str = ""
    model: str = ""
    base_url: str = ""
    proxy: str = ""
    api_key: str = ""
    rate_per_second: float = 0.0
    rate_per_minute: float = 0.0
    context_window_k: int = 0
    thinking_type: str = ""
    reasoning_effort: str = ""

    @property
    def configured(self) -> bool:
        return bool(self.provider and self.model and self.base_url and self.api_key)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "RuntimeLLMConfig":
        known = set(cls.__dataclass_fields__)  # type: ignore[attr-defined]
        data = {k: v for k, v in dict(raw or {}).items() if k in known}
        cfg = cls(**data)
        cfg.provider = str(cfg.provider or "")
        cfg.model = str(cfg.model or "")
        cfg.base_url = str(cfg.base_url or "")
        cfg.proxy = str(cfg.proxy or "")
        cfg.api_key = str(cfg.api_key or "")
        try:
            cfg.rate_per_second = max(0.0, float(cfg.rate_per_second or 0.0))
            cfg.rate_per_minute = max(0.0, float(cfg.rate_per_minute or 0.0))
        except (TypeError, ValueError):
            cfg.rate_per_second = cfg.rate_per_minute = 0.0
        try:
            cfg.context_window_k = max(0, min(MAX_CONTEXT_WINDOW_K,
                                             int(cfg.context_window_k or 0)))
        except (TypeError, ValueError):
            cfg.context_window_k = 0
        cfg.thinking_type = str(cfg.thinking_type or "")
        cfg.reasoning_effort = str(cfg.reasoning_effort or "")
        return cfg


def _atomic_write(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".llm_config.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass


class LLMConfigManager:
    def __init__(self, *, path: str | os.PathLike[str] | None = None,
                 clock: Callable[[], float] | None = None) -> None:
        self._clock = clock or time.time
        self._path = Path(path).expanduser() if path else self._default_path()
        self._lock = threading.RLock()
        self._config = RuntimeLLMConfig()
        self._save = True
        self._load()

    @staticmethod
    def _default_path() -> Path:
        override = (os.getenv(ENV_LLM_CONFIG_PATH) or "").strip()
        if override:
            return Path(override).expanduser()
        return Path(__file__).resolve().parents[2] / "data" / "llm_config.json"

    def _load(self) -> None:
        if not self._path.exists():
            return
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            logger.warning("llm config %s unreadable: %s", self._path, exc)
            return
        if isinstance(raw, Mapping):
            self._config = RuntimeLLMConfig.from_dict(raw)

    def view(self) -> dict[str, Any]:
        with self._lock:
            cfg = self._config
        return {
            "configured": cfg.configured,
            "provider": cfg.provider,
            "model": cfg.model,
            "base_url": cfg.base_url,
            "proxy": redact_url(cfg.proxy),
            "key_set": bool(cfg.api_key),
            "rate_per_second": cfg.rate_per_second,
            "rate_per_minute": cfg.rate_per_minute,
            "context_window_k": cfg.context_window_k,
            "thinking_type": cfg.thinking_type,
            "reasoning_effort": cfg.reasoning_effort,
        }

    def raw(self) -> dict[str, Any]:
        with self._lock:
            return self._config.to_dict()

    def get(self) -> RuntimeLLMConfig:
        with self._lock:
            return RuntimeLLMConfig.from_dict(self._config.to_dict())

    def set_config(self, *, provider: str, model: str, base_url: str = "",
                   api_key: str = "", proxy: str = "",
                   rate_per_second: float = 0.0, rate_per_minute: float = 0.0,
                   context_window_k: int = 0, thinking_type: str = "",
                   reasoning_effort: str = "") -> dict[str, Any]:
        provider = str(provider or "").strip()
        model = str(model or "").strip()
        if not provider or not model:
            raise LLMConfigError("provider and model are required")
        base_url = str(base_url or "").strip().rstrip("/")
        if not base_url:
            base_url = DEFAULT_BASE_URLS.get(provider.lower(), "")
        if not base_url:
            raise LLMConfigError("base_url is required for this provider")
        try:
            normalized_proxy = validate_proxy(proxy)
        except Exception as exc:  # noqa: BLE001
            raise LLMConfigError(str(exc)) from exc
        try:
            rps = float(rate_per_second or 0.0)
            rpm = float(rate_per_minute or 0.0)
        except (TypeError, ValueError) as exc:
            raise LLMConfigError("rate_per_second/rate_per_minute must be numbers") from exc
        if rps < 0 or rpm < 0:
            raise LLMConfigError("rates must be >= 0")
        try:
            window = int(context_window_k or 0)
        except (TypeError, ValueError) as exc:
            raise LLMConfigError("context_window_k must be an integer") from exc
        if window < 0:
            raise LLMConfigError("context_window_k must be >= 0")
        if window > MAX_CONTEXT_WINDOW_K:
            window = MAX_CONTEXT_WINDOW_K

        with self._lock:
            key = str(api_key or "").strip()
            if not key:
                key = self._config.api_key
            if not key:
                raise LLMConfigError("api_key required")
            next_cfg = RuntimeLLMConfig(
                provider=provider, model=model, base_url=base_url,
                proxy=normalized_proxy, api_key=key,
                rate_per_second=rps, rate_per_minute=rpm,
                context_window_k=window,
                thinking_type=str(thinking_type or "").strip(),
                reasoning_effort=str(reasoning_effort or "").strip(),
            )
            try:
                _atomic_write(self._path, next_cfg.to_dict())
            except OSError as exc:
                raise LLMConfigError(f"persist llm config failed: {exc}") from exc
            self._config = next_cfg
        return self.view()


# ---------------------------------------------------------------- 模型列表
def _model_candidates(cfg: Mapping[str, Any]) -> list[tuple[str, dict[str, str]]]:
    provider = str(cfg.get("provider") or "openai").strip().lower()
    base = str(cfg.get("base_url") or "").strip().rstrip("/") or DEFAULT_BASE_URLS.get(
        provider, "https://api.openai.com/v1")
    key = str(cfg.get("api_key") or "").strip()
    bearer = {"Authorization": f"Bearer {key}"}
    if provider in ("anthropic", "claude"):
        anthropic = {"x-api-key": key, "anthropic-version": "2023-06-01"}
        b = base[:-len("/v1/messages")] if base.endswith("/v1/messages") else base
        candidates = [(b.rstrip("/") + "/v1/models", anthropic)]
        if b.endswith("/anthropic"):
            root = b[:-len("/anthropic")].rstrip("/")
            candidates.extend([(root + "/models", bearer), (root + "/v1/models", bearer)])
        return candidates
    for suffix in ("/chat/completions", "/responses"):
        if base.endswith(suffix):
            base = base[:-len(suffix)]
    return [(base.rstrip("/") + "/models", bearer)]


async def fetch_models(config: Mapping[str, Any] | None = None, *, timeout: float = 15.0,
                       client: Any | None = None) -> dict[str, Any]:
    """拉 provider 模型列表；失败返回 ``{"ok": False, "error": ..., "models": []}``。"""
    cfg = dict(config or {})
    if not cfg:
        cfg = get_llm_config_manager().raw()
    key = str(cfg.get("api_key") or "").strip()
    if not key:
        return {"ok": False, "error": "未提供 API Key", "models": []}
    candidates = _model_candidates(cfg)
    own_client = client is None
    if own_client:
        kwargs: dict[str, Any] = {"timeout": timeout, "trust_env": False}
        if cfg.get("proxy"):
            kwargs["proxy"] = str(cfg["proxy"])
        try:
            client = httpx.AsyncClient(**kwargs)
        except TypeError:  # pragma: no cover - 老 httpx 不接受 proxy 参数
            kwargs.pop("proxy", None)
            client = httpx.AsyncClient(**kwargs)
    errors: list[str] = []
    try:
        for url, headers in candidates:
            try:
                response = await client.get(url, headers=headers)
                status = int(getattr(response, "status_code", 0) or 0)
                if status >= 400:
                    errors.append(f"{url}: HTTP {status}")
                    continue
                data = response.json()
                rows = data.get("data") or data.get("models") or []
                models = []
                for row in rows or []:
                    if isinstance(row, Mapping):
                        name = str(row.get("id") or row.get("name") or "").strip()
                        if name:
                            models.append({"id": name, "name": str(row.get("name") or name)})
                    elif isinstance(row, str) and row.strip():
                        models.append({"id": row.strip(), "name": row.strip()})
                if models:
                    return {"ok": True, "models": models, "source": url,
                            "provider": str(cfg.get("provider") or ""), "error": ""}
                errors.append(f"{url}: empty model list")
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{url}: {type(exc).__name__}: {exc}")
    finally:
        if own_client:
            closer = getattr(client, "aclose", None)
            if callable(closer):
                await closer()
    return {"ok": False, "error": "; ".join(errors[-3:]), "models": [],
            "provider": str(cfg.get("provider") or "")}


# ---------------------------------------------------------------- 单例
_LOCK = threading.RLock()
_DEFAULT: LLMConfigManager | None = None


def get_llm_config_manager() -> LLMConfigManager:
    global _DEFAULT
    with _LOCK:
        if _DEFAULT is None:
            _DEFAULT = LLMConfigManager()
        return _DEFAULT


def set_llm_config_manager(manager: LLMConfigManager | None) -> LLMConfigManager | None:
    global _DEFAULT
    with _LOCK:
        old = _DEFAULT
        _DEFAULT = manager
        return old


def reset_llm_config_manager() -> None:
    global _DEFAULT
    with _LOCK:
        _DEFAULT = None


__all__ = [
    "DEFAULT_BASE_URLS", "ENV_LLM_CONFIG_PATH", "LLMConfigError", "LLMConfigManager",
    "MAX_CONTEXT_WINDOW_K", "RuntimeLLMConfig", "fetch_models", "get_llm_config_manager",
    "reset_llm_config_manager", "set_llm_config_manager",
]
