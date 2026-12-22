"""
Sentinel-X AI Platform V4

LLM Gateway

统一管理:

- OpenAI Compatible API
- Local LLM
- Mock Server
- Retry
- Timeout
- JSON Parsing
- Health Check

所有 AI 服务禁止直接调用模型。
"""


import asyncio
import json
import logging
import os
import re
import time
from typing import Any


import httpx


from app.config import settings
from app.providers.retry_policy import (
    get_retry_policy,
    record_retry,
    retry_after_seconds,
)
from app.runtime.llm_config import get_llm_config_manager
from app.runtime.runtime_settings import get_runtime_settings


logger = logging.getLogger(__name__)


def _looks_like_api_key(value: str | None) -> bool:
    """env 全局 key 的合法性校验。

    历史上 .env 的 DEEPSEEK_API_KEY 被写成一段 JSON 报文（len=119），
    平台内部调用会拿它去请求导致 401。这里做 fail-closed：
    只有 `sk-` 前缀、无空白、长度合理的值才当成 key，其余按"未配置"处理。
    """
    v = (value or "").strip()
    if not (20 <= len(v) <= 200):
        return False
    if any(ch.isspace() for ch in v):
        return False
    if v.startswith("{") or v.startswith("["):
        return False
    return v.startswith("sk-")



from app.services.rate_limiter import get_llm_bucket

# ---------------------------------------------------------------------------
# 门禁 WIRING（第 60 项）：下面这两个模块不是"建了就算"的孤儿，它们在真实请求路径
# 上被调用 —— 接线本体见 ``LLMClient._completion()``：
#   * ``app.providers.provider_pool``：每次真发请求前 ``acquire(intent_id=...)`` 选
#     provider/key，选中的 base_url/api_key/model 就是本次请求实际用的；成功后
#     ``report_success(key, tokens)``，失败按状态码 ``report_failure()`` 并按 action
#     换 provider/key；池全尽（QUEUED+ETA）沿用既有重试/超时语义，不静默改路由。
#   * ``app.llmrec``：请求前 ``prompt_hash``，响应后落 ``LlmRecord``（provider/model/
#     tokens/latency/response）；回放开关打开时命中即不发请求。录制/回放全程旁路。
# 默认零行为变化：没 attach_pool()（或池里没注册 provider）/ 没 attach_recorder()
# 且没设 LLM_RECORD_DB 时，走的还是接线前的原路径。
# ---------------------------------------------------------------------------
from app.providers.provider_pool import (
    AcquireStatus,
    FailoverAction,
    ProviderKey,
    ProviderPool,
)
from app.llmrec.llm_record import LlmRecorder, MemoryStore, prompt_hash

def _fit_messages(messages: list[dict], max_chars: int = 180000) -> list[dict]:
    """Bound request size while preserving system + recent tool-call pairs."""
    out = []
    for m in messages or []:
        if not isinstance(m, dict):
            continue
        item = dict(m)
        content = item.get("content")
        if content is not None and not isinstance(content, str):
            item["content"] = json.dumps(content, ensure_ascii=False, default=str)
        if item.get("role") == "tool" and isinstance(item.get("content"), str):
            item["content"] = item["content"][:8000]
        elif item.get("role") == "assistant" and isinstance(item.get("content"), str):
            item["content"] = item["content"][:12000]
        out.append(item)
    system = [m for m in out if m.get("role") == "system"]
    rest = [m for m in out if m.get("role") != "system"]
    while len(rest) > 12 and len(json.dumps(system + rest, ensure_ascii=False,
                                             default=str)) > max_chars:
        drop = 1
        if rest[0].get("role") == "assistant" and rest[0].get("tool_calls"):
            while drop < len(rest) and rest[drop].get("role") == "tool":
                drop += 1
        rest = rest[drop:]
    while rest and rest[0].get("role") == "tool":
        rest.pop(0)
    return system + rest


def llm_temperature() -> float:
    """采样温度。

    默认 0.1（产品行为与改动前完全一致）。L6 ⑦ 稳定性验收时可以用 ``LLM_TEMPERATURE=0``
    把模型侧的随机性固定掉 —— 这样剩下的不稳定才归因到我们自己，而不是模型的采样噪声。
    生产默认值不变，只有显式设置该环境变量时才生效。
    """
    raw = (os.getenv("LLM_TEMPERATURE") or "").strip()
    if not raw:
        return 0.1
    try:
        value = float(raw)
    except ValueError:
        return 0.1
    return max(0.0, min(2.0, value))


class LLMClient:


    def __init__(self):

        self.base_url = (
            settings.openai_base_url
        )

        self.api_key = (
            settings.openai_api_key
        )

        self.model = (
            settings.openai_model
            if hasattr(
                settings,
                "openai_model"
            )
            else "gpt-4o-mini"
        )


        self.timeout = (
            getattr(
                settings,
                "llm_timeout",
                60
            )
        )


        self.retry = (
            getattr(
                settings,
                "llm_retry",
                3
            )
        )


        # P3 real-provider path: DEEPSEEK_API_KEY is a first-class env provider.
        # The old code only looked at OPENAI_* here, so a correctly configured
        # DeepSeek deployment silently reported available=False and always fell
        # back to the deterministic Reasoner.
        _deepseek = (os.getenv("DEEPSEEK_API_KEY") or "").strip()
        if _looks_like_api_key(_deepseek):
            self.base_url = (os.getenv("DEEPSEEK_BASE_URL") or "https://api.deepseek.com/v1").rstrip("/")
            self.api_key = _deepseek
            self.model = os.getenv("DEEPSEEK_MODEL") or "deepseek-chat"

        # api_key + base_url 已配置即可用；
        # 实例属性，允许测试 monkeypatch，不阻塞测试。
        self.available = (
            bool(self.api_key)
            and bool(self.base_url)
        )
        # A1-10：运行时 LLM 配置（/api/v1/runtime/llm）优先于 env；未配置则保持原值。
        self.apply_runtime_llm_config()


        # 最近一次调用的真实 token 用量与模型（计费/监控口径，
        # 由响应中间件注入 API 响应的 usage 字段）
        self.last_usage = {
            "prompt_tokens": 0,
            "completion_tokens": 0,
        }

        self.last_model = self.model
        # A2-03：任务上下文/任务链解析注入点（默认从 kernel contextvar 取 task_id）。
        self.task_context_provider = None

        # ---------------- 门禁 WIRING 接线状态（默认全关 = 行为不变） ----------------
        # provider 池：注册了 provider 才会参与路由（见 attach_pool / _pool_active）。
        self.pool: ProviderPool | None = None
        self.provider_credentials: dict[str, dict[str, str]] = {}
        self._cred_resolver = None
        # 录制/回放：attach_recorder() 或 LLM_RECORD_DB 才开启；LLM_REPLAY=1 打开回放。
        self.recorder: LlmRecorder | None = None
        self.replay_enabled = (os.getenv("LLM_REPLAY") or "").strip().lower() in (
            "1", "true", "yes", "on")
        _record_db = (os.getenv("LLM_RECORD_DB") or "").strip()
        if _record_db:
            try:
                self.recorder = LlmRecorder(db_path=_record_db)
            except Exception:  # 录制是旁路：打不开库也不该拖死 LLM 客户端
                logger.warning("LLM_RECORD_DB 打不开，录制关闭: %s", _record_db,
                               exc_info=True)
                self.recorder = None
        # 最近一次被池子选中的 key（"provider/key_id"）与是否走了回放，便于观测。
        self.last_pool_key = ""
        self.last_replayed = False
        # token 记账维度：显式 intent_id > LLM_INTENT_ID > "platform"。
        self.default_intent_id = ((os.getenv("LLM_INTENT_ID") or "").strip() or "platform")



    def apply_runtime_llm_config(self) -> bool:
        """读取并覆盖运行时 LLM 配置（A1-10）；未配置/读取失败返回 False，不抛。"""
        try:
            cfg = get_llm_config_manager().raw()
        except Exception as exc:  # noqa: BLE001
            logger.warning("runtime llm config unavailable: %s", exc)
            return False
        if not (str(cfg.get("provider") or "").strip()
                and str(cfg.get("model") or "").strip()
                and str(cfg.get("base_url") or "").strip()
                and str(cfg.get("api_key") or "").strip()):
            return False
        self.api_key = str(cfg["api_key"]).strip()
        self.base_url = str(cfg["base_url"]).strip().rstrip("/")
        self.model = str(cfg["model"]).strip()
        self.available = True
        return True

    async def health_check(self):

        """
        LLM健康检查。

        不要求一定可用。
        """

        if not self.base_url:

            raise RuntimeError(
                "LLM not configured"
            )


        headers = {}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        async with httpx.AsyncClient(
            timeout=5
        ) as client:


            response = await client.get(

                self.base_url.rstrip("/")
                + "/models",

                headers=headers,

            )


            response.raise_for_status()



    def _resolve_credentials(self) -> tuple:
        """
        解析本次调用的 API 凭据，返回 (api_key, base_url, model)。

        严格 BYOK（纵深防御）：
        - 有 contextvar 用户凭据（= 用户请求上下文）→ 必须用用户的 api_key
        - 用户的 api_key 为空 → 抛异常（禁止 fallback 到 env，避免越权）
        - 无 contextvar（= 平台内部调用，如 KB 索引 / health）→ 走 env
        """
        try:
            from app.providers.context import get_current
            creds = get_current()
        except Exception:
            creds = None

        # 用户请求上下文（无论 creds 内容是否为空）
        if creds is not None:
            if not creds.api_key:
                raise RuntimeError(
                    "未配置 API Key，请到「AI 设置」添加你的 Key（BYOK，费用由你自行承担）"
                )
            
            # 根据 provider 补齐 base_url
            resolved_base_url = creds.base_url
            if not resolved_base_url:
                if creds.provider == "deepseek":
                    resolved_base_url = "https://api.deepseek.com/v1"
                elif creds.provider == "qwen":
                    resolved_base_url = "https://dashscope.aliyuncs.com/compatible-mode/v1"
                elif creds.provider == "claude":
                    resolved_base_url = "https://api.anthropic.com/v1"
                elif creds.provider == "local":
                    resolved_base_url = "http://127.0.0.1:11434/v1"
                else:
                    resolved_base_url = self.base_url  # 默认 openai

            return (
                creds.api_key,
                resolved_base_url,
                creds.model or self.model,
            )

        # 平台内部调用：走 env（P0-1b DeepSeek 优先）
        import os as _os
        _ds = (_os.getenv("DEEPSEEK_API_KEY") or "").strip()
        if _ds and not _looks_like_api_key(_ds):
            logger.warning(
                "DEEPSEEK_API_KEY 非法（len=%d，非 sk- 前缀），按未配置处理；请改用用户 BYOK 或修正 .env",
                len(_ds),
            )
            _ds = ""
        if _ds:
            return (
                _ds,
                _os.getenv("DEEPSEEK_BASE_URL") or "https://api.deepseek.com/v1",
                _os.getenv("DEEPSEEK_MODEL") or "deepseek-chat",
            )
        if not self.api_key:
            raise RuntimeError("No LLM key: set DEEPSEEK_API_KEY or OPENAI_API_KEY")
        return (self.api_key, self.base_url, self.model)

    # =========================================================== WIRING 接线
    # 下面这些方法就是"接线"本体：池子选路由 + 录制/回放，全部落在 _completion()
    # 这条唯一的真实请求路径上。任一环节没配置就退化成接线前的行为。

    def attach_pool(self, pool: ProviderPool | None, credentials: Any = None) -> "LLMClient":
        """挂上 provider 池：本次请求的 base_url/api_key/model 由 acquire() 选出的 key 决定。

        ``credentials`` 是"池里的 key → 真实凭据"的绑定（池子只存 key_id，不落密钥）：

        * ``{"alpha": {"api_key": ..., "base_url": ..., "model": ...}}`` —— 按 provider 名；
        * ``{"k-alpha": {...}}`` —— 按 key_id（优先于 provider 名）；
        * ``callable(key) -> dict | (api_key, base_url, model) | None`` —— 动态解析。

        没绑定的 provider 回落 ``_resolve_credentials()``，并留一条 warning
        （回落是显式的，不是静默换路由）。
        """
        # A1-06：进程级池注册表（状态/重置端点读它）；替换/卸载时解绑旧池。
        from app.providers.pool_control import register_pool, unregister_pool

        owner = f"llm:{id(self)}"
        previous = getattr(self, "pool", None)
        if previous is not None and previous is not pool:
            unregister_pool(previous, owner)
        self.pool = pool
        if pool is not None:
            register_pool(pool, owner)
        self.provider_credentials = {}
        self._cred_resolver = None
        if callable(credentials):
            self._cred_resolver = credentials
        elif credentials:
            self.provider_credentials = {str(k): dict(v) for k, v in dict(credentials).items()}
        return self

    def attach_recorder(self, recorder: LlmRecorder | None, *,
                        replay: bool | None = None) -> "LLMClient":
        """挂上录制器；``replay=True`` 打开回放（命中即零网络）。录制异常一律旁路。"""
        self.recorder = recorder
        if replay is not None:
            self.replay_enabled = bool(replay)
        return self

    @staticmethod
    def _byok_active() -> bool:
        """当前是否处于"用户自己的 key"上下文（BYOK）。

        有用户凭据时**不**走池：池里的 key 是平台账，不能拿来顶替用户请求。
        """
        try:
            from app.providers.context import get_current
            return get_current() is not None
        except Exception:
            return False

    def _pool_active(self) -> bool:
        """池子是否真的参与本次路由：开关、池、provider、BYOK 四道闸。"""
        # A1-04：manager 级开关；默认 True，关掉后回到"单 provider"旧路径。
        if not get_runtime_settings().get_bool("llm_pool_enabled", True):
            return False
        if self.pool is None or len(self.pool) == 0:
            return False
        if self._byok_active():
            logger.debug("BYOK 上下文存在：本次请求不走 provider 池，用户 key 优先")
            return False
        return True

    def _binding_for(self, key: ProviderKey) -> tuple[str, str, str] | None:
        """把池里选中的 key 翻译成 (api_key, base_url, model)；没有绑定返回 None。"""
        raw: Any = None
        if self._cred_resolver is not None:
            try:
                raw = self._cred_resolver(key)
            except Exception:
                logger.warning("provider 凭据解析器异常 key=%s", key.label, exc_info=True)
                raw = None
        if raw is None:
            raw = (self.provider_credentials.get(key.key_id)
                   or self.provider_credentials.get(key.provider))
        if not raw:
            return None
        if isinstance(raw, dict):
            api_key = str(raw.get("api_key") or "")
            base_url = str(raw.get("base_url") or "")
            model = str(raw.get("model") or "")
        elif isinstance(raw, (tuple, list)) and len(raw) >= 2:
            api_key, base_url = str(raw[0] or ""), str(raw[1] or "")
            model = str(raw[2]) if len(raw) > 2 and raw[2] else ""
        else:
            return None
        if not api_key or not base_url:
            return None
        return api_key, base_url.rstrip("/"), model or self.model

    def _intent_id(self, intent_id: str | None = None) -> str:
        """记账维度：显式参数 > LLM_INTENT_ID > "platform"（token 永远挂 intent）。"""
        return (str(intent_id).strip() if intent_id else "") or self.default_intent_id

    def _active_recorder(self) -> LlmRecorder | None:
        # 录制开关默认 True；关掉只停"落库"，不影响已有的 replay 路径。
        if not get_runtime_settings().get_bool("llm_record", True) and not self.replay_enabled:
            return None
        if self.recorder is not None:
            return self.recorder
        if self.replay_enabled:
            # 只开回放没给 store：给一个进程内 store，避免"开关打开却静默不生效"。
            self.recorder = LlmRecorder(store=MemoryStore())
        return self.recorder

    @staticmethod
    def _provider_name(base_url: str) -> str:
        """从 base_url 猜 provider 名（只用于录制行的展示维度，不影响路由）。"""
        url = (base_url or "").lower()
        if "deepseek" in url:
            return "deepseek"
        if "dashscope" in url or "qwen" in url:
            return "qwen"
        if "anthropic" in url:
            return "claude"
        if "openai" in url:
            return "openai"
        if "11434" in url or "ollama" in url:
            return "local"
        return "custom"

    def _replay_hit(self, payload: dict, model: str):
        """回放查询：命中返回录制行，未命中/异常返回 None（异常一律旁路）。"""
        recorder = self._active_recorder()
        if recorder is None or not self.replay_enabled:
            return None
        try:
            return recorder.lookup(prompt_hash(payload.get("messages") or [], model))
        except Exception:
            logger.warning("LLM 回放查询失败（旁路忽略）", exc_info=True)
            return None

    def _data_from_record(self, record) -> dict:
        """把录制行还原成 OpenAI 形状的响应：chat/chat_with_tools 的返回契约不变。"""
        self.last_usage = {
            "prompt_tokens": int(getattr(record, "tokens_in", 0) or 0),
            "completion_tokens": int(getattr(record, "tokens_out", 0) or 0),
        }
        self.last_model = getattr(record, "model", "") or self.model
        return {
            "id": f"llmrec-replay-{getattr(record, 'record_id', '')}",
            "model": self.last_model,
            "choices": [{
                "index": 0,
                "message": {"role": "assistant", "content": getattr(record, "response", "")},
                "finish_reason": "stop",
            }],
            "usage": dict(self.last_usage),
            "llmrec_replay": True,
        }

    def _persist_record(self, payload: dict, data: dict, *, provider: str, model: str,
                        tokens_in: int, tokens_out: int, latency_ms: float,
                        intent_id: str) -> None:
        """落一条 LlmRecord。旁路：任何异常只记 warning，绝不影响本次对话。"""
        recorder = self._active_recorder()
        if recorder is None:
            return
        try:
            choice = (data.get("choices") or [{}])[0] or {}
            content = (choice.get("message") or {}).get("content") or ""
            recorder.record(
                provider=provider, model=model,
                messages=payload.get("messages") or [],
                response=content,
                params={"temperature": payload.get("temperature"),
                        "tools": len(payload.get("tools") or [])},
                tokens_in=tokens_in, tokens_out=tokens_out,
                latency_ms=latency_ms, intent_id=intent_id,
            )
        except Exception:
            logger.warning("LLM 录制失败（已旁路，不影响主流程）", exc_info=True)

    def set_task_context_provider(self, provider: Any) -> None:
        """A2-03：注入返回 task_id 的回调（测试/自定义运行器用；None 回到 kernel context）。"""
        self.task_context_provider = provider

    def _current_task_id(self) -> str:
        provider = self.task_context_provider
        if callable(provider):
            try:
                value = provider()
                return str(value or "").strip()
            except Exception:  # noqa: BLE001
                logger.warning("task context provider failed", exc_info=True)
                return ""
        try:
            from app.kernel.context import get_task_context

            return str(get_task_context()[0] or "").strip()
        except Exception:  # noqa: BLE001
            return ""

    def _task_chain_credentials(self, task_id: str) -> dict | None:
        """A2-03：按任务 active profile 解析凭据；无链返回 None，链耗尽抛 TaskLLMError。"""
        if not task_id:
            return None
        try:
            from app.runtime.agent_registry import get_agent_registry
            from app.runtime.task_llm import TaskLLMError
            from app.runtime.task_orchestrator import get_task_orchestrator

            record = get_task_orchestrator().require(task_id)
        except Exception:  # noqa: BLE001 - 任务不在编排器里/无链即走旧路径
            return None
        ids = list(getattr(record, "llm_profile_ids", None) or [])
        if not ids:
            return None
        if getattr(record, "llm_failover_state", "") == "exhausted":
            raise TaskLLMError(f"task {task_id} LLM chain exhausted", chain_exhausted=True)
        active = getattr(record, "active_llm_profile_id", None)
        if active is None:
            active = getattr(record, "llm_profile_id", None)
        if active is None:
            raise TaskLLMError(f"task {task_id} has no active LLM profile",
                               chain_exhausted=True)
        try:
            profile = get_agent_registry().get_profile_raw(int(active))
        except Exception:  # noqa: BLE001
            profile = None
        if profile is None:
            return None
        key = str(getattr(profile, "api_key", "") or "").strip()
        model = str(getattr(profile, "model", "") or "").strip()
        if not key or not model:
            return None
        base_url = str(getattr(profile, "base_url", "") or "").strip() or self.base_url
        return {"profile_id": int(active), "api_key": key, "base_url": base_url,
                "model": model}

    def _advance_task_chain_after_quota(self, task_id: str, failed_profile_id: int | None,
                                        error: BaseException, detail: str = "") -> dict | None:
        """A2-03：明确 quota 错误后推进任务链；返回新凭据/None；链耗尽抛 TaskLLMError。"""
        if not task_id or failed_profile_id is None:
            return None
        try:
            from app.runtime.task_llm import (
                NonQuotaFailoverError,
                TaskLLMError,
                advance_task_llm_failover,
                is_quota_exhausted_error,
            )
            from app.runtime.agent_registry import get_agent_registry
            from app.runtime.task_orchestrator import get_task_orchestrator

            if not (is_quota_exhausted_error(error)
                    or (detail and is_quota_exhausted_error(detail))):
                return None
            orchestrator = get_task_orchestrator()
            record = orchestrator.require(task_id)
            if not list(getattr(record, "llm_profile_ids", None) or []):
                return None
            reason = f"{type(error).__name__}: {error} {detail}"[:1000]
            audit = advance_task_llm_failover(
                orchestrator, task_id, int(failed_profile_id), reason)
        except TaskLLMError as exc:
            if getattr(exc, "chain_exhausted", False):
                raise
            return None
        except NonQuotaFailoverError:
            return None
        except Exception as exc:  # noqa: BLE001 - 编排器不可用不改变原重试语义
            logger.warning("task LLM failover %s failed: %s", task_id, exc)
            return None
        if getattr(audit, "chain_exhausted", False) or getattr(audit, "next", None) is None:
            raise TaskLLMError(
                f"task {task_id} LLM chain exhausted after {failed_profile_id}", chain_exhausted=True)
        if not getattr(audit, "changed", False):
            return None
        next_id = getattr(audit.next, "get", lambda *_: None)("id")
        if next_id is None:
            raise TaskLLMError(f"task {task_id} LLM chain next profile missing",
                               chain_exhausted=True)
        try:
            profile = get_agent_registry().get_profile_raw(int(next_id))
        except Exception:  # noqa: BLE001
            profile = None
        if profile is None:
            return None
        key = str(getattr(profile, "api_key", "") or "").strip()
        model = str(getattr(profile, "model", "") or "").strip()
        if not key or not model:
            return None
        base_url = str(getattr(profile, "base_url", "") or "").strip() or self.base_url
        return {"profile_id": int(next_id), "api_key": key, "base_url": base_url,
                "model": model}

    async def _completion(self, payload: dict, *, intent_id: str | None = None,
                          label: str = "LLM request", on_http_error: Any = None) -> dict:
        """唯一的真实请求路径：池子选路由 → 回放/发请求 → 池记账 → 录制。

        返回 OpenAI 兼容的响应 dict（回放命中时由录制行合成）。重试次数、指数退避、
        异常语义与接线前一致：最终失败仍然是 ``RuntimeError("LLM unavailable: ...")``。
        """
        intent = self._intent_id(intent_id)
        # A2-03：任务链 active profile 优先于 pool/env；无链时保持原路径。
        task_id = self._current_task_id()
        task_creds = None
        task_profile_id = None
        if task_id:
            task_creds = self._task_chain_credentials(task_id)
            if task_creds is not None:
                task_profile_id = int(task_creds["profile_id"])
        use_pool = self._pool_active() and task_creds is None
        base_creds = None
        if task_creds is not None:
            base_creds = (task_creds["api_key"], task_creds["base_url"], task_creds["model"])
        elif use_pool:
            try:
                base_creds = self._resolve_credentials()  # 池 key 无绑定时的兜底
            except RuntimeError:
                base_creds = None  # 池自带凭据，不依赖 env
        else:
            base_creds = self._resolve_credentials()  # 原路径：strict BYOK 抛错语义不变
        api_key, base_url, model = (base_creds or ("", "", self.model))
        payload["model"] = model

        last_error = None
        tried: set[str] = set()
        self.last_replayed = False
        # A1-04/A7-01：重试次数与退避来自持久化策略；未设置时保留构造时的 self.retry。
        retry_policy = get_retry_policy()
        retry_limit = retry_policy.max_retries(self.retry)

        for attempt in range(retry_limit):
            route = None
            if task_creds is not None:
                api_key = task_creds["api_key"]
                base_url = task_creds["base_url"]
                model = task_creds["model"]
                payload["model"] = model
            if use_pool:
                acquired = self.pool.acquire(intent, exclude=tried)
                if acquired.status is AcquireStatus.QUEUED:
                    # 池全尽 ≠ 立即失败：拿到 ETA 后按既有重试/超时语义等一轮再试；
                    # 所有轮次都排不上，才抛既有形式的 "LLM unavailable"（不静默改路由）。
                    last_error = RuntimeError(
                        f"LLM pool queued: eta={float(acquired.eta_seconds):.0f}s "
                        f"reason={acquired.reason}")
                    logger.warning("LLM pool QUEUED intent=%s attempt=%s/%s eta=%.0fs",
                                   intent, attempt + 1, retry_limit,
                                   float(acquired.eta_seconds))
                    wait = min(max(float(acquired.eta_seconds or 0.0), 0.0),
                               float(self.timeout))
                    await asyncio.sleep(
                        min(wait, retry_policy.delay_for(attempt))
                        if wait else retry_policy.delay_for(attempt))
                    continue
                route = acquired.key
                self.last_pool_key = route.label
                bound = self._binding_for(route)
                if bound is None:
                    logger.warning(
                        "provider 池选中 %s 但无凭据绑定：本次沿用默认凭据（回落是显式的）",
                        route.label)
                else:
                    api_key, base_url, model = bound
                    payload["model"] = model

            # 1) 回放：命中即不发请求（零网络，返回录制响应）
            if self.replay_enabled:
                hit = self._replay_hit(payload, model)
                if hit is not None:
                    self.last_replayed = True
                    if route is not None:
                        self.pool.report_success(route, 0, intent_id=intent)
                    logger.info("LLM 回放命中 hash=%s：本次零请求", hit.prompt_hash)
                    return self._data_from_record(hit)

            try:
                started = time.perf_counter()
                async with httpx.AsyncClient(timeout=self.timeout) as client:
                    response = await client.post(
                        base_url.rstrip("/") + "/chat/completions",
                        headers={
                            "Authorization": f"Bearer {api_key}",
                            "Content-Type": "application/json",
                        },
                        json=payload,
                    )
                    response.raise_for_status()
                    data = response.json()
                latency_ms = (time.perf_counter() - started) * 1000.0
                usage = data.get("usage") or {}
                self.last_usage = {
                    "prompt_tokens": int(usage.get("prompt_tokens") or 0),
                    "completion_tokens": int(usage.get("completion_tokens") or 0),
                }
                self.last_model = data.get("model") or payload["model"]
                tokens_in = int(self.last_usage["prompt_tokens"])
                tokens_out = int(self.last_usage["completion_tokens"])
                # 2) 池记账：成功 → report_success(key, tokens)，token 挂 intent 维度
                if route is not None:
                    self.pool.report_success(route, tokens_in + tokens_out,
                                            intent_id=intent)
                # 3) 录制：prompt hash + provider/model/tokens/latency/response 落库
                self._persist_record(
                    payload, data,
                    provider=(route.provider if route is not None
                              else self._provider_name(base_url)),
                    model=self.last_model, tokens_in=tokens_in, tokens_out=tokens_out,
                    latency_ms=latency_ms, intent_id=intent)
                return data
            except Exception as e:
                last_error = e
                detail = ""
                status = None
                if isinstance(e, httpx.HTTPStatusError):
                    status = int(e.response.status_code)
                    try:
                        detail = e.response.text[:1000]
                    except Exception:  # noqa: BLE001
                        detail = ""
                    logger.error("LLM HTTP %s body=%s payload_msgs=%s tools=%s",
                                 status, detail, len(payload.get("messages") or []),
                                 len(payload.get("tools") or []))
                    if on_http_error is not None:  # 400 激进裁剪等既有补丁钩子
                        try:
                            on_http_error(e, attempt)
                        except Exception:
                            logger.warning("LLM on_http_error 回调异常", exc_info=True)
                    # 4) 池记账：失败按状态码 report_failure，并按返回的 action 换 key/provider
                    if route is not None:
                        decision = self.pool.report_failure(route, status, detail)
                        logger.warning(
                            "LLM pool failover key=%s status=%s action=%s next=%s/%s",
                            route.label, status, decision.action.value,
                            decision.next_provider, decision.next_key)
                        if decision.action in (FailoverAction.ROTATE_KEY,
                                               FailoverAction.SWITCH_PROVIDER):
                            tried.add(route.label)
                            tried.add(route.key_id)
                logger.warning("%s failed attempt=%s/%s error=%s detail=%s",
                               label, attempt + 1, retry_limit, e, detail[:500])
                # A2-03：只有明确 quota 错误才推进任务 LLM 链；成功换到 next 后立刻重试。
                if task_id and task_profile_id is not None:
                    new_creds = self._advance_task_chain_after_quota(
                        task_id, task_profile_id, e, detail)
                    if new_creds is not None:
                        task_creds = new_creds
                        task_profile_id = int(new_creds["profile_id"])
                        payload["model"] = new_creds["model"]
                        logger.warning("task %s LLM quota failover -> profile %s",
                                       task_id, task_profile_id)
                        continue
                retry_after = retry_after_seconds(e)
                delay = retry_policy.delay_for(
                    attempt, status=status, retry_after=retry_after)
                record_retry(
                    status=status, delay=delay,
                    retry_after=retry_after is not None,
                    exhausted=(attempt + 1 >= retry_limit))
                await asyncio.sleep(delay)

        raise RuntimeError(f"LLM unavailable: {last_error}")


    async def chat_json(
            self,
            system_prompt: str,
            user_payload: Any,
            *,
            intent_id: str | None = None,
    ) -> dict:

        # 接线：chat_json 只做解析，请求/池子/录制全在 chat() -> _completion() 上。
        result = await self.chat(system_prompt, user_payload, intent_id=intent_id)

        return self.parse_json(result)



    async def chat(
            self,
            system_prompt: str,
            user_payload: Any,
            *,
            intent_id: str | None = None,
    ) -> str:
        await get_llm_bucket().acquire(timeout=30.0)

        payload = {
            "model": self.model,
            "messages": [
                {
                    "role": "system",
                    "content": system_prompt,
                },
                {
                    "role": "user",
                    "content": json.dumps(user_payload, ensure_ascii=False),
                },
            ],
            "temperature": llm_temperature(),
        }

        # 接线：唯一请求路径（池子选 provider/key → 回放/发请求 → 记账 → 录制）
        data = await self._completion(payload, intent_id=intent_id,
                                     label="LLM request")

        return (
            data["choices"][0]["message"]["content"]
        )



    async def chat_text(
            self,
            system_prompt: str,
            user_text: str,
            *,
            intent_id: str | None = None,
    ) -> str:


        """
        纯文本对话：沿用 chat() 的请求/重试路径，
        但 user 内容按原始文本发送，不做 json.dumps。
        接线（provider 池 / 录制回放）与 chat() 共用 _completion()。
        """


        payload = {
            "model": self.model,
            "messages": [
                {
                    "role": "system",
                    "content": system_prompt
                },
                {
                    "role": "user",
                    "content": user_text
                }
            ],
            "temperature": llm_temperature()
        }

        # 接线：唯一请求路径（池子选 provider/key → 回放/发请求 → 记账 → 录制）
        data = await self._completion(payload, intent_id=intent_id,
                                     label="LLM request")

        return (
            data["choices"][0]["message"]["content"]
        )


    @staticmethod
    def parse_json(
            content: str
    ) -> dict:


        """
        LLM输出JSON解析。

        支持:

        1. 原始JSON
        2. ```json
        3. 混合文本
        """


        if not content:

            return {}



        content = content.strip()



        try:

            return json.loads(
                content
            )


        except Exception:

            pass



        match = re.search(

            r"```json\s*(.*?)```",

            content,

            re.S

        )


        if match:


            try:

                return json.loads(

                    match.group(1)

                )


            except Exception:

                pass



        match = re.search(

            r"\{.*\}",

            content,

            re.S

        )


        if match:


            try:

                return json.loads(

                    match.group()

                )


            except Exception:

                pass



        logger.warning(

            "LLM JSON parse failed: %s",

            content[:200]

        )


        return {

            "reasoning":

                content,

            "adjustment":

                0

        }




    async def chat_with_tools(
        self,
        messages: list[dict],
        tools: list[dict] | None = None,
        tool_choice: str = "auto",
        intent_id: str | None = None,
        *,
        preserve_context: bool = True,
    ) -> dict:
        """
        支持 Function Calling 的对话（Agent 主循环用）。

        BYOK：优先用请求级凭据（X-User-*，通过 contextvar 传递），没有才回落到 env。

        messages: 完整消息历史，含 system/user/assistant/tool 四种 role；
                  assistant 带 tool_calls 时需保留结构：
                  {"role": "assistant", "content": null, "tool_calls": [...]}
                  tool 结果回填：
                  {"role": "tool", "tool_call_id": "...", "content": "..."}
        tools: OpenAI 兼容的 tool schema 数组；None 时不启用 FC
        tool_choice: "auto" | "none" | {"type": "function", "function": {"name": "..."}}

        返回统一格式：
            {
                "content": str | None,             # LLM 文本回复（仅调工具时为 None）
                "tool_calls": [...] | None,        # OpenAI 格式的 tool_calls
                "finish_reason": "stop" | "tool_calls",
                "usage": {"prompt_tokens": int, "completion_tokens": int},
            }
        """
        # 严格 BYOK：解析凭据（用户请求必须有用户的 key，内部调用走 env）
        api_key, base_url, model = self._resolve_credentials()

        # AgentSession owns context management and only compacts near the model
        # window. Silently dropping/truncating tool results here used to hide
        # evidence from the AI before it ever got a chance to reason about it.
        # Legacy callers may still opt into the old bounded fitting explicitly.
        fitted_messages = (
            _fit_messages(messages) if not preserve_context else list(messages or [])
        )
        if len(fitted_messages) < len(messages or []):
            logger.warning("LLM context trimmed by legacy opt-in messages=%s -> %s",
                           len(messages or []), len(fitted_messages))
        payload = {
            "model": model,
            "messages": fitted_messages,
            "temperature": llm_temperature(),
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = tool_choice

        def _on_http_error(exc: httpx.HTTPStatusError, attempt: int) -> None:
            """400 时按既有策略激进裁剪 messages 再重试（与接线前一致）。"""
            if (not preserve_context
                    and exc.response.status_code == 400
                    and attempt + 1 < get_retry_policy().max_retries(self.retry)):
                payload["messages"] = _fit_messages(messages, max_chars=90000)
                logger.warning("LLM 400: retry with aggressive trim msgs=%s",
                               len(payload["messages"]))

        # 接线：唯一请求路径（池子选 provider/key → 回放/发请求 → 记账 → 录制）
        data = await self._completion(payload, intent_id=intent_id,
                                      label="LLM chat_with_tools",
                                      on_http_error=_on_http_error)
        choice = data["choices"][0]
        msg = choice["message"]
        return {
            "content": msg.get("content"),
            "tool_calls": msg.get("tool_calls"),
            "reasoning_content": (
                msg.get("reasoning_content")
                or msg.get("reasoning")
                or msg.get("thinking")
            ),
            "finish_reason": choice.get("finish_reason", "stop"),
            "usage": self.last_usage,
        }

    async def chat_with_tools_stream(
        self,
        messages: list[dict],
        tools: list[dict] | None = None,
        tool_choice: str = "auto",
        *,
        preserve_context: bool = True,
        on_delta: Any = None,
    ) -> dict:
        """OpenAI-compatible streaming tool call aggregation.

        Content/reasoning deltas are forwarded to ``on_delta(kind, text)`` as
        soon as the provider sends them.  Tool-call fragments are accumulated by
        streaming index and only returned as the same final structure as
        :meth:`chat_with_tools`.
        """
        api_key, base_url, model = self._resolve_credentials()
        payload = {
            "model": model,
            "messages": list(messages or []) if preserve_context else _fit_messages(messages),
            "temperature": llm_temperature(),
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = tool_choice
        content_parts: list[str] = []
        reasoning_parts: list[str] = []
        calls: dict[int, dict[str, Any]] = {}
        finish_reason = "stop"
        usage: dict[str, Any] = {}
        url = base_url.rstrip("/") + "/chat/completions"
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
        }
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            async with client.stream("POST", url, headers=headers, json=payload) as response:
                response.raise_for_status()
                ctype = (response.headers.get("content-type") or "").lower()
                if "application/json" in ctype:
                    data = json.loads((await response.aread()).decode("utf-8"))
                    choice = (data.get("choices") or [{}])[0]
                    msg = choice.get("message") or {}
                    usage = data.get("usage") or {}
                    self.last_usage = {
                        "prompt_tokens": int(usage.get("prompt_tokens") or 0),
                        "completion_tokens": int(usage.get("completion_tokens") or 0),
                    }
                    return {
                        "content": msg.get("content"), "tool_calls": msg.get("tool_calls"),
                        "reasoning_content": msg.get("reasoning_content"),
                        "finish_reason": choice.get("finish_reason", "stop"),
                        "usage": self.last_usage,
                    }
                async for raw_line in response.aiter_lines():
                    line = (raw_line or "").strip()
                    if not line or line.startswith(":") or not line.startswith("data:"):
                        continue
                    chunk = line[5:].strip()
                    if chunk == "[DONE]":
                        break
                    try:
                        obj = json.loads(chunk)
                    except ValueError:
                        continue
                    if isinstance(obj.get("usage"), dict):
                        usage = obj["usage"]
                    choices = obj.get("choices") or []
                    if not choices:
                        continue
                    choice = choices[0] or {}
                    if choice.get("finish_reason"):
                        finish_reason = str(choice["finish_reason"])
                    delta = choice.get("delta") or {}
                    text_value = delta.get("content")
                    if isinstance(text_value, str) and text_value:
                        content_parts.append(text_value)
                        if on_delta is not None:
                            await on_delta("content", text_value)
                    reasoning_value = delta.get("reasoning_content") or delta.get("reasoning") or delta.get("thinking")
                    if isinstance(reasoning_value, str) and reasoning_value:
                        reasoning_parts.append(reasoning_value)
                        if on_delta is not None:
                            await on_delta("reasoning", reasoning_value)
                    for tc in delta.get("tool_calls") or []:
                        if not isinstance(tc, dict):
                            continue
                        idx = int(tc.get("index") or 0)
                        cur = calls.setdefault(idx, {"id": "", "type": "function",
                                                     "function": {"name": "", "arguments": ""}})
                        if tc.get("id"):
                            cur["id"] = str(tc["id"])
                        fn = tc.get("function") or {}
                        if fn.get("name"):
                            cur["function"]["name"] += str(fn["name"])
                        if fn.get("arguments"):
                            cur["function"]["arguments"] += str(fn["arguments"])
        self.last_usage = {
            "prompt_tokens": int(usage.get("prompt_tokens") or 0),
            "completion_tokens": int(usage.get("completion_tokens") or 0),
        }
        tool_list = [calls[i] for i in sorted(calls)] or None
        for i, call in enumerate(tool_list or []):
            if not call.get("id"):
                call["id"] = f"call_stream_{int(time.time() * 1000)}_{i}"
        return {
            "content": "".join(content_parts) if content_parts else None,
            "tool_calls": tool_list,
            "reasoning_content": "".join(reasoning_parts) if reasoning_parts else None,
            "finish_reason": finish_reason,
            "usage": self.last_usage,
        }


llm = LLMClient()



async def chat_json(
        system_prompt: str,
        user_payload: Any,
        *,
        intent_id: str | None = None,
):

    """
    兼容旧代码调用。
    """

    return await llm.chat_json(

        system_prompt,

        user_payload,

        intent_id=intent_id,

    )



async def chat(
        system_prompt: str,
        user_payload: Any,
        *,
        intent_id: str | None = None,
):

    return await llm.chat(

        system_prompt,

        user_payload,

        intent_id=intent_id,

    )
