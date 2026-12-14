"""A1-05：agent / LLM profile / tool / MCP 管理面（ARTEX ``server_mgmt.go`` 对照）。

ARTEX 的 ``server_mgmt.go`` 有一整组"运营管理"接口：agent 的增删改/运行参数/可见性、
LLM profile 的 CRUD 与激活、task 的角色 LLM 解析、内置工具目录、MCP server 启停。
AIAS 之前这些大多散在代码常量/环境变量里，没有统一的管理入口与一致性校验。

本模块把它们收进一个进程级注册表（JSON 原子落盘，``AIAS_AGENT_REGISTRY_PATH`` 可配）：

* **agent**：内置 planner/worker/mainagent/reasoner 只读名字与描述、可改运行参数；
  自定义 agent 可按 key 创建/更新/删除；``llm_profile_id`` 是三态（缺省不动 / null
  解绑 / 数字绑定）；可见性保存 mcp/skills/tools 名单。
* **LLM profile**：id 单调、名称唯一、可激活默认；API key 只在存储里，所有对外视图
  都走 ``redact`` 掩码（``api_key_set`` 只给布尔值）。
* **角色解析**：agent 绑定 → 任务 LLM 链（active/额度耗尽）→ 全局激活 profile →
  环境变量，和 ARTEX ``resolveTaskRoleLLM`` 的优先级一致；返回结构化 source/reason，
  不把密钥带出去。
* **工具目录**：以 ``app.agent.manifest.all_manifests()`` 为事实源；``set_tool_enabled``
  写入禁用集合，``ToolRouter.manifests()`` 读取该集合过滤（真实生效，不是展示开关）。
* **MCP**：以 ``app.mcp.catalog`` 为内置清单、``app.mcp.state`` 为用户级启停状态；
  列表合并 enabled，启停复用既有 state 实现（不另起第二份状态）。

边界：LLM profile 的 api_key 以明文保存在 JSON 文件里（与本地配置文件同级的本机
密钥），对外 API 一律脱敏；若部署需要 KMS，可替换 store 层而不改调用接口。
"""
from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from app.runtime.runtime_settings import redact_url

logger = logging.getLogger(__name__)

ENV_REGISTRY_PATH = "AIAS_AGENT_REGISTRY_PATH"
AGENT_KEY_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
MAX_AGENT_NAME = 120
MAX_PROFILE_NAME = 120
BUILTIN_AGENT_KEYS = ("planner", "worker", "mainagent", "reasoner")

_BUILTIN_DEFAULTS: dict[str, dict[str, Any]] = {
    "planner": {"name": "Planner", "description": "任务规划与意图下发", "role": "planner"},
    "worker": {"name": "Worker", "description": "意图执行与证据采集", "role": "worker"},
    "mainagent": {"name": "MainAgent", "description": "总览对话与人工协同", "role": "main-agent"},
    "reasoner": {"name": "Reasoner", "description": "推理决策帧生成", "role": "reasoner"},
}

_AGENT_PATCH_FIELDS = frozenset({
    "max_turns", "run_seconds", "web_search", "interactive_shell", "llm_profile_id",
    "trigger_run_mode", "trigger_merge_mode", "trigger_max_parallel",
})
_PROFILE_PATCH_FIELDS = frozenset({"name", "provider", "model", "base_url", "api_key", "is_default"})


class AgentRegistryError(RuntimeError):
    """管理面错误基类；HTTP 层按 ``status_code`` 映射。"""

    status_code = 400
    code = "AGENT_REGISTRY_ERROR"

    def __init__(self, detail: str, *, code: str | None = None, status_code: int | None = None):
        self.detail = str(detail)
        if code:
            self.code = code
        if status_code is not None:
            self.status_code = int(status_code)
        super().__init__(f"{self.code}: {self.detail}")


class AgentNotFound(AgentRegistryError, LookupError):
    status_code = 404
    code = "AGENT_NOT_FOUND"


class AgentConflict(AgentRegistryError):
    status_code = 409
    code = "AGENT_CONFLICT"


class AgentValidationError(AgentRegistryError, ValueError):
    code = "AGENT_INVALID"


class ProfileNotFound(AgentRegistryError, LookupError):
    status_code = 404
    code = "LLM_PROFILE_NOT_FOUND"


class ProfileConflict(AgentRegistryError):
    status_code = 409
    code = "LLM_PROFILE_CONFLICT"


class ProfileValidationError(AgentRegistryError, ValueError):
    code = "LLM_PROFILE_INVALID"


class ToolNotFound(AgentRegistryError, LookupError):
    status_code = 404
    code = "TOOL_NOT_FOUND"


class McpServerNotFound(AgentRegistryError, LookupError):
    status_code = 404
    code = "MCP_SERVER_NOT_FOUND"


@dataclass
class AgentProfile:
    key: str
    name: str
    description: str = ""
    role: str = "assistant"
    builtin: bool = False
    max_turns: int = 0
    run_seconds: int = 0
    web_search: bool = False
    interactive_shell: bool = False
    llm_profile_id: int | None = None
    trigger_run_mode: str = ""
    trigger_merge_mode: str = ""
    trigger_max_parallel: int = 0
    visibility: dict[str, list[str]] = field(
        default_factory=lambda: {"mcp": [], "skills": [], "tools": []})
    created_at: float = 0.0
    updated_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "AgentProfile":
        known = set(cls.__dataclass_fields__)  # type: ignore[attr-defined]
        data = {k: v for k, v in dict(raw).items() if k in known}
        rec = cls(**data)
        rec.visibility = {
            "mcp": list((rec.visibility or {}).get("mcp") or []),
            "skills": list((rec.visibility or {}).get("skills") or []),
            "tools": list((rec.visibility or {}).get("tools") or []),
        }
        rec.max_turns = max(0, int(rec.max_turns or 0))
        rec.run_seconds = max(0, int(rec.run_seconds or 0))
        rec.trigger_max_parallel = max(0, int(rec.trigger_max_parallel or 0))
        rec.llm_profile_id = int(rec.llm_profile_id) if rec.llm_profile_id is not None else None
        return rec


@dataclass
class LLMProfile:
    id: int
    name: str
    provider: str
    model: str
    base_url: str = ""
    api_key: str = ""
    is_default: bool = False
    created_at: float = 0.0
    updated_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "LLMProfile":
        known = set(cls.__dataclass_fields__)  # type: ignore[attr-defined]
        data = {k: v for k, v in dict(raw).items() if k in known}
        rec = cls(**data)
        rec.id = int(rec.id)
        return rec


def normalize_agent_key(key: Any) -> str:
    text = str(key or "").strip()
    if not AGENT_KEY_RE.match(text):
        raise AgentValidationError(
            "agent key 需小写字母开头，仅含小写字母/数字/下划线，长度 1..64")
    return text


def _normalize_name(value: Any, *, field_name: str, limit: int,
                    error_cls: type[AgentRegistryError] = AgentValidationError) -> str:
    text = " ".join(str(value or "").split()).strip()
    if not text:
        raise error_cls(f"{field_name} 不能为空")
    if len(text) > limit:
        raise error_cls(f"{field_name} 最多 {limit} 个字符")
    return text


def _atomic_write(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".agent_registry.", dir=str(path.parent))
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


class AgentRegistry:
    """进程级管理注册表；所有公开方法线程安全。"""

    def __init__(self, *, path: str | os.PathLike[str] | None = None,
                 clock: Callable[[], float] | None = None) -> None:
        self._clock = clock or time.time
        self._lock = threading.RLock()
        self._path = Path(path).expanduser() if path else self._default_path()
        self._agents: dict[str, AgentProfile] = {}
        self._profiles: dict[int, LLMProfile] = {}
        self._next_profile_id = 1
        self._disabled_tools: set[str] = set()
        self._load()
        self._seed_builtin_agents()

    @staticmethod
    def _default_path() -> Path:
        override = (os.getenv(ENV_REGISTRY_PATH) or "").strip()
        if override:
            return Path(override).expanduser()
        return Path(__file__).resolve().parents[2] / "data" / "agent_registry.json"

    # ------------------------------------------------------------ 持久化
    def _load(self) -> None:
        if not self._path.exists():
            return
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001 - 坏文件按空库启动
            logger.warning("agent registry %s unreadable: %s", self._path, exc)
            return
        if not isinstance(raw, dict):
            return
        for key, value in (raw.get("agents") or {}).items():
            try:
                rec = AgentProfile.from_dict(value)
                rec.key = str(key)
                self._agents[rec.key] = rec
            except Exception as exc:  # noqa: BLE001
                logger.warning("skip bad agent row %s: %s", key, exc)
        for key, value in (raw.get("profiles") or {}).items():
            try:
                rec = LLMProfile.from_dict(value)
                self._profiles[int(rec.id)] = rec
            except Exception as exc:  # noqa: BLE001
                logger.warning("skip bad llm profile %s: %s", key, exc)
        try:
            self._next_profile_id = max(
                int(raw.get("next_profile_id") or 1),
                max(self._profiles, default=0) + 1,
            )
        except (TypeError, ValueError):
            self._next_profile_id = max(self._profiles, default=0) + 1
        self._disabled_tools = {str(x) for x in (raw.get("disabled_tools") or []) if x}

    def _save_locked(self) -> None:
        try:
            _atomic_write(self._path, {
                "version": 1,
                "agents": {k: v.to_dict() for k, v in self._agents.items()},
                "profiles": {str(k): v.to_dict() for k, v in self._profiles.items()},
                "next_profile_id": self._next_profile_id,
                "disabled_tools": sorted(self._disabled_tools),
            })
        except OSError as exc:
            logger.warning("agent registry save failed: %s", exc)

    def _seed_builtin_agents(self) -> None:
        changed = False
        for key in BUILTIN_AGENT_KEYS:
            if key in self._agents:
                self._agents[key].builtin = True
                continue
            meta = _BUILTIN_DEFAULTS[key]
            now = float(self._clock())
            self._agents[key] = AgentProfile(
                key=key, name=meta["name"], description=meta["description"],
                role=meta["role"], builtin=True, created_at=now, updated_at=now)
            changed = True
        if changed:
            with self._lock:
                self._save_locked()

    # ------------------------------------------------------------ agent CRUD
    def _agent(self, key: str) -> AgentProfile:
        rec = self._agents.get(str(key or ""))
        if rec is None:
            raise AgentNotFound(f"agent {key!r} not found")
        return rec

    def list_agents(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = sorted(self._agents.values(),
                          key=lambda a: (0 if a.builtin else 1, BUILTIN_AGENT_KEYS.index(a.key)
                                         if a.key in BUILTIN_AGENT_KEYS else 99, a.key))
            return [a.to_dict() for a in rows]

    def get_agent(self, key: str) -> dict[str, Any]:
        with self._lock:
            return self._agent(key).to_dict()

    def create_agent(self, key: str, name: str, description: str = "") -> dict[str, Any]:
        normalized = normalize_agent_key(key)
        clean_name = _normalize_name(name, field_name="name", limit=MAX_AGENT_NAME)
        description = str(description or "").strip()
        with self._lock:
            if normalized in self._agents:
                raise AgentConflict(f"agent {normalized!r} already exists")
            now = float(self._clock())
            rec = AgentProfile(
                key=normalized, name=clean_name, description=description,
                role="assistant", builtin=False, created_at=now, updated_at=now)
            self._agents[normalized] = rec
            self._save_locked()
            return rec.to_dict()

    def update_agent(self, key: str, *, name: str | None = None,
                     description: str | None = None) -> dict[str, Any]:
        with self._lock:
            rec = self._agent(key)
            if rec.builtin:
                raise AgentValidationError("内置 agent 不可修改名称/描述")
            if name is not None:
                rec.name = _normalize_name(name, field_name="name", limit=MAX_AGENT_NAME)
            if description is not None:
                rec.description = str(description).strip()
            rec.updated_at = float(self._clock())
            self._save_locked()
            return rec.to_dict()

    def delete_agent(self, key: str) -> dict[str, Any]:
        with self._lock:
            rec = self._agent(key)
            if rec.builtin:
                raise AgentValidationError("内置 agent 不可删除")
            self._agents.pop(rec.key, None)
            self._save_locked()
            return {"deleted": rec.key}

    def update_agent_config(self, key: str, patch: Mapping[str, Any]) -> dict[str, Any]:
        if not isinstance(patch, Mapping):
            raise AgentValidationError("config patch must be an object")
        unknown = set(patch) - _AGENT_PATCH_FIELDS
        if unknown:
            raise AgentValidationError(f"unknown agent config fields: {sorted(unknown)}")
        with self._lock:
            rec = self._agent(key)
            for field_name, value in patch.items():
                if field_name in ("max_turns", "run_seconds", "trigger_max_parallel"):
                    if isinstance(value, bool):
                        raise AgentValidationError(f"{field_name} must be an int")
                    try:
                        number = int(value)
                    except (TypeError, ValueError) as exc:
                        raise AgentValidationError(f"{field_name} must be an int") from exc
                    if number < 0:
                        number = 0  # ARTEX 归一：负数视为 0
                    if number > 1_000_000:
                        raise AgentValidationError(f"{field_name} is too large")
                    setattr(rec, field_name, number)
                elif field_name in ("web_search", "interactive_shell"):
                    if not isinstance(value, bool):
                        raise AgentValidationError(f"{field_name} must be bool")
                    setattr(rec, field_name, value)
                elif field_name == "llm_profile_id":
                    if value is None or value == "":
                        rec.llm_profile_id = None
                    else:
                        try:
                            pid = int(value)
                        except (TypeError, ValueError) as exc:
                            raise AgentValidationError("llm_profile_id must be int or null") from exc
                        if pid not in self._profiles:
                            raise AgentValidationError(f"LLM profile {pid} not found")
                        rec.llm_profile_id = pid
                else:
                    text = str(value or "").strip()
                    if len(text) > 32:
                        raise AgentValidationError(f"{field_name} too long")
                    setattr(rec, field_name, text)
            rec.updated_at = float(self._clock())
            self._save_locked()
            return rec.to_dict()

    def set_agent_visibility(self, key: str, *, mcp: Iterable[str] | None = None,
                             skills: Iterable[str] | None = None,
                             tools: Iterable[str] | None = None) -> dict[str, Any]:
        with self._lock:
            rec = self._agent(key)
            if mcp is not None:
                rec.visibility["mcp"] = sorted({str(x) for x in mcp if str(x).strip()})
            if skills is not None:
                rec.visibility["skills"] = sorted({str(x) for x in skills if str(x).strip()})
            if tools is not None:
                rec.visibility["tools"] = sorted({str(x) for x in tools if str(x).strip()})
            rec.updated_at = float(self._clock())
            self._save_locked()
            return {"key": rec.key, "visibility": rec.visibility}

    # ------------------------------------------------------------ LLM profiles
    def _profile_view(self, profile: LLMProfile) -> dict[str, Any]:
        # redact：api_key 永不回显；只给 api_key_set 布尔与脱敏 base_url。
        data = profile.to_dict()
        data["api_key"] = ""
        data["api_key_set"] = bool(profile.api_key)
        data["base_url"] = redact_url(profile.base_url)
        data["available"] = bool(profile.provider and profile.model and profile.api_key)
        return data

    def list_profiles(self, *, redact: bool = True) -> list[dict[str, Any]]:
        with self._lock:
            rows = sorted(self._profiles.values(), key=lambda p: p.id)
            return [self._profile_view(p) for p in rows] if redact else [p.to_dict() for p in rows]

    def get_profile(self, profile_id: int, *, redact: bool = True) -> dict[str, Any]:
        with self._lock:
            profile = self._profiles.get(int(profile_id))
            if profile is None:
                raise ProfileNotFound(f"LLM profile {profile_id} not found")
            return self._profile_view(profile) if redact else profile.to_dict()

    def get_profile_raw(self, profile_id: int) -> LLMProfile | None:
        with self._lock:
            return self._profiles.get(int(profile_id))

    def create_profile(self, name: str, provider: str, model: str, *,
                       base_url: str = "", api_key: str = "",
                       is_default: bool = False) -> dict[str, Any]:
        clean_name = _normalize_name(name, field_name="name", limit=MAX_PROFILE_NAME,
                                     error_cls=ProfileValidationError)
        provider = str(provider or "").strip()
        model = str(model or "").strip()
        if not provider or not model:
            raise ProfileValidationError("provider and model are required")
        with self._lock:
            if any(p.name.casefold() == clean_name.casefold() for p in self._profiles.values()):
                raise ProfileConflict(f"LLM profile {clean_name!r} already exists")
            now = float(self._clock())
            profile = LLMProfile(
                id=self._next_profile_id, name=clean_name, provider=provider, model=model,
                base_url=str(base_url or "").strip(), api_key=str(api_key or ""),
                is_default=bool(is_default), created_at=now, updated_at=now)
            if profile.is_default:
                for other in self._profiles.values():
                    other.is_default = False
            self._profiles[profile.id] = profile
            self._next_profile_id += 1
            self._save_locked()
            return self._profile_view(profile)

    def update_profile(self, profile_id: int, patch: Mapping[str, Any]) -> dict[str, Any]:
        if not isinstance(patch, Mapping):
            raise ProfileValidationError("profile patch must be an object")
        unknown = set(patch) - _PROFILE_PATCH_FIELDS
        if unknown:
            raise ProfileValidationError(f"unknown profile fields: {sorted(unknown)}")
        with self._lock:
            profile = self._profiles.get(int(profile_id))
            if profile is None:
                raise ProfileNotFound(f"LLM profile {profile_id} not found")
            if "name" in patch:
                clean = _normalize_name(patch["name"], field_name="name",
                                        limit=MAX_PROFILE_NAME,
                                        error_cls=ProfileValidationError)
                if any(p.id != profile.id and p.name.casefold() == clean.casefold()
                       for p in self._profiles.values()):
                    raise ProfileConflict(f"LLM profile {clean!r} already exists")
                profile.name = clean
            for field_name in ("provider", "model", "base_url", "api_key"):
                if field_name in patch:
                    value = str(patch[field_name] or "").strip()
                    if field_name in ("provider", "model") and not value:
                        raise ProfileValidationError(f"{field_name} must be non-empty")
                    setattr(profile, field_name, value)
            if "is_default" in patch:
                profile.is_default = bool(patch["is_default"])
                if profile.is_default:
                    for other in self._profiles.values():
                        if other.id != profile.id:
                            other.is_default = False
            profile.updated_at = float(self._clock())
            self._save_locked()
            return self._profile_view(profile)

    def delete_profile(self, profile_id: int) -> dict[str, Any]:
        with self._lock:
            profile = self._profiles.pop(int(profile_id), None)
            if profile is None:
                raise ProfileNotFound(f"LLM profile {profile_id} not found")
            # 清理 agent 绑定，避免悬空 id；任务的故障转移链由上层重解析。
            cleared = []
            for agent in self._agents.values():
                if agent.llm_profile_id == profile.id:
                    agent.llm_profile_id = None
                    agent.updated_at = float(self._clock())
                    cleared.append(agent.key)
            self._save_locked()
            return {"deleted": profile.id, "cleared_agents": cleared}

    def active_profile(self) -> dict[str, Any] | None:
        with self._lock:
            for profile in sorted(self._profiles.values(), key=lambda p: p.id):
                if profile.is_default:
                    return self._profile_view(profile)
            return None

    def activate_profile(self, profile_id: int) -> dict[str, Any]:
        with self._lock:
            profile = self._profiles.get(int(profile_id))
            if profile is None:
                raise ProfileNotFound(f"LLM profile {profile_id} not found")
            for other in self._profiles.values():
                other.is_default = other.id == profile.id
            profile.updated_at = float(self._clock())
            self._save_locked()
            return self._profile_view(profile)

    # ------------------------------------------------------------ 角色解析
    @staticmethod
    def _resolution(profile: LLMProfile | None, source: str,
                    *, reason: str = "") -> dict[str, Any]:
        if profile is None:
            return {"profile_id": None, "name": "", "provider": "", "model": "",
                    "source": source, "available": False, "reason": reason or "LLM 配置不存在"}
        available = bool(profile.provider and profile.model and profile.api_key)
        return {
            "profile_id": profile.id, "name": profile.name, "provider": profile.provider,
            "model": profile.model, "source": source, "available": available,
            "reason": "" if available else (reason or "LLM 配置未设置 API Key"),
        }

    def resolve_task_role_llm(self, task: Mapping[str, Any] | None,
                              agent_key: str) -> dict[str, Any]:
        """优先级与 ARTEX ``resolveTaskRoleLLM`` 一致：agent 绑定 → 任务链 → 全局 profile → 环境。"""
        task = task or {}
        with self._lock:
            agent = self._agents.get(str(agent_key or ""))
            if agent is not None and agent.llm_profile_id is not None:
                bound = self._profiles.get(agent.llm_profile_id)
                resolved = self._resolution(bound, "agent_binding")
                if resolved["available"]:
                    return resolved
            ids = task.get("llmProfileIds", task.get("llm_profile_ids")) or []
            try:
                ids = [int(x) for x in ids]
            except (TypeError, ValueError):
                ids = []
            if ids:
                active = task.get("activeLlmProfileId", task.get("active_llm_profile_id"))
                if active is None or active == "":
                    return {"profile_id": None, "name": "", "provider": "", "model": "",
                            "source": "task_chain", "available": False,
                            "reason": "任务 LLM 配置链额度已耗尽"}
                try:
                    active_id = int(active)
                except (TypeError, ValueError):
                    active_id = 0
                return self._resolution(self._profiles.get(active_id), "task_chain")
            active_profile = None
            for profile in sorted(self._profiles.values(), key=lambda p: p.id):
                if profile.is_default:
                    active_profile = profile
                    break
            if active_profile is not None:
                return self._resolution(active_profile, "global_profile")

        # 环境变量兜底：不返回 key，只给 provider/model/available。
        env_provider = "openai"
        env_model = os.getenv("OPENAI_MODEL", "") or "gpt-4o-mini"
        key = os.getenv("OPENAI_API_KEY", "").strip()
        if os.getenv("DEEPSEEK_API_KEY", "").strip():
            env_provider = "deepseek"
            env_model = os.getenv("DEEPSEEK_MODEL", "") or "deepseek-chat"
            key = os.getenv("DEEPSEEK_API_KEY", "").strip()
        if key:
            return {"profile_id": None, "name": "环境配置", "provider": env_provider,
                    "model": env_model, "source": "environment", "available": True, "reason": ""}
        return {"profile_id": None, "name": "", "provider": "", "model": "",
                "source": "global", "available": False, "reason": "没有可用的 LLM 配置"}

    # ------------------------------------------------------------ 工具 / MCP
    def disabled_tools(self) -> set[str]:
        with self._lock:
            return set(self._disabled_tools)

    def list_tools(self) -> list[dict[str, Any]]:
        from app.agent.manifest import all_manifests

        disabled = self.disabled_tools()
        rows = []
        for manifest in all_manifests():
            name = str(manifest.get("name") or "")
            if not name:
                continue
            row = dict(manifest)
            row["enabled"] = name not in disabled
            rows.append(row)
        return rows

    def set_tool_enabled(self, name: str, enabled: bool) -> dict[str, Any]:
        tool = str(name or "").strip()
        if not tool:
            raise AgentValidationError("tool name is required")
        from app.agent.manifest import all_manifests

        known = {str(m.get("name")) for m in all_manifests()}
        if tool not in known:
            raise ToolNotFound(f"tool {tool!r} not found")
        with self._lock:
            if enabled:
                self._disabled_tools.discard(tool)
            else:
                self._disabled_tools.add(tool)
            self._save_locked()
        return {"name": tool, "enabled": bool(enabled)}

    def reset_tool(self, name: str) -> dict[str, Any]:
        tool = str(name or "").strip()
        with self._lock:
            self._disabled_tools.discard(tool)
            self._save_locked()
        return {"name": tool, "enabled": True, "reset": True}

    def list_mcp_servers(self) -> list[dict[str, Any]]:
        from app.mcp import catalog, state

        rows = []
        for entry in catalog.entries():
            row = dict(entry)
            row["enabled"] = bool(state.is_enabled(row.get("name", "")))
            rows.append(row)
        return rows

    def set_mcp_enabled(self, name: str, enabled: bool) -> dict[str, Any]:
        from app.mcp import catalog, state

        server = str(name or "").strip()
        if catalog.entry(server) is None:
            raise McpServerNotFound(f"MCP server {server!r} not found")
        if enabled:
            state.enable(server)
        else:
            state.disable(server)
        return {"name": server, "enabled": bool(enabled)}


# ---------------------------------------------------------------- 单例
_LOCK = threading.RLock()
_DEFAULT: AgentRegistry | None = None


def get_agent_registry() -> AgentRegistry:
    global _DEFAULT
    with _LOCK:
        if _DEFAULT is None:
            _DEFAULT = AgentRegistry()
        return _DEFAULT


def set_agent_registry(registry: AgentRegistry | None) -> AgentRegistry | None:
    global _DEFAULT
    with _LOCK:
        old = _DEFAULT
        _DEFAULT = registry
        return old


def reset_agent_registry() -> None:
    global _DEFAULT
    with _LOCK:
        _DEFAULT = None


__all__ = [
    "AGENT_KEY_RE", "AgentConflict", "AgentNotFound", "AgentProfile", "AgentRegistry",
    "AgentRegistryError", "AgentValidationError", "BUILTIN_AGENT_KEYS", "ENV_REGISTRY_PATH",
    "LLMProfile", "McpServerNotFound", "ProfileConflict", "ProfileNotFound",
    "ProfileValidationError", "ToolNotFound", "get_agent_registry", "normalize_agent_key",
    "reset_agent_registry", "set_agent_registry",
]
