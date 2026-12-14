"""A1-03：prompt 版本管理与收尾提示词覆盖（ARTEX ``server_mgmt.go`` 对照）。

ARTEX 的 agent 提示词是"可编辑 + 版本化 + 变量白名单 + 可预览 + 可恢复内置默认"的：
``pgSavePrompt`` / ``pgResetPrompt`` / ``pgListPromptVersions`` / ``pgPromptVars`` /
``pgPreviewPrompt``，以及三组收尾词（普通 wrapup、任务级 timeout wrapup）的保存/重置。
AIAS 之前只有代码里的 ``SYSTEM_PROMPT`` 常量，运营改不了、改坏也回不去。

本模块提供与 ARTEX 对齐的完整生命周期：

* **版本化**：每次保存/恢复默认都追加一条 ``PromptVersion``，永不原地覆盖历史；当前版本
  永远是最新一条。版本号单调递增，重复保存同类内容也会留痕（谁在什么时候改过）。
* **变量白名单**：模板只允许使用 ``{{Var}}`` / ``{{.Var}}``（兼容 Go template 点号写法）；
  未闭合占位符、未知变量直接拒绝，避免服务器把 ``{{.Typos}}`` 原样发给模型。
* **预览**：用变量的示例值（可被 sample 覆盖）渲染，返回 ``{"rendered": ..., "error": ...}``，
  与 ARTEX 一样不在预览阶段抛 500。
* **收尾词**：普通 wrapup 与任务级超时 wrapup 各有独立的 prompt / max_turns；空 prompt
  与 0 轮表示清空覆盖、回落到内置默认。
* **持久化**：可选 JSON 文件（``AIAS_PROMPT_STATE``）；没有路径时进程内保存。写入采用
  "临时文件 + os.replace"，避免写到一半的 JSON 让下一次启动读崩。

内置默认由各模块在 import 时登记（reasoner 登记 ``reasoner`` 的 ``SYSTEM_PROMPT``）。
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Optional

logger = logging.getLogger(__name__)

_PLACEHOLDER_RE = re.compile(r"\{\{\s*\.?([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")
ENV_PROMPT_STATE = "AIAS_PROMPT_STATE"
DEFAULT_WRAPUP_MAX_TURNS = 2
DEFAULT_TASK_TIMEOUT_WRAPUP_MAX_TURNS = 1


# ---------------------------------------------------------------- 异常
class PromptError(RuntimeError):
    """prompt 管理错误基类。"""

    code = "PROMPT_ERROR"

    def __init__(self, detail: str, *, code: str | None = None):
        self.detail = str(detail)
        if code:
            self.code = code
        super().__init__(f"{self.code}: {self.detail}")


class PromptNotFound(PromptError, KeyError):
    code = "PROMPT_AGENT_NOT_FOUND"


class PromptValidationError(PromptError, ValueError):
    code = "PROMPT_TEMPLATE_INVALID"


class PromptNoBuiltin(PromptError, ValueError):
    code = "PROMPT_NO_BUILTIN_DEFAULT"


class PromptRenderError(PromptError, ValueError):
    code = "PROMPT_RENDER_FAILED"


# ---------------------------------------------------------------- 数据模型
@dataclass(frozen=True)
class PromptVariable:
    name: str
    description: str = ""
    example: str = ""
    source: str = "agent"

    def to_dict(self) -> dict[str, str]:
        return {"name": self.name, "description": self.description,
                "example": self.example, "source": self.source}


@dataclass
class PromptVersion:
    agent_key: str
    version: int
    template: str
    note: str = ""
    author: str = "ui"
    created_at: float = 0.0
    source: str = "ui"

    def to_dict(self) -> dict[str, Any]:
        return {
            "agent_key": self.agent_key, "version": self.version,
            "template": self.template, "note": self.note, "author": self.author,
            "created_at": self.created_at, "source": self.source,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "PromptVersion":
        return cls(
            agent_key=str(raw.get("agent_key") or ""),
            version=max(0, int(raw.get("version") or 0)),
            template=str(raw.get("template") or ""),
            note=str(raw.get("note") or ""),
            author=str(raw.get("author") or "ui"),
            created_at=float(raw.get("created_at") or 0.0),
            source=str(raw.get("source") or "ui"),
        )


@dataclass
class _AgentState:
    agent_key: str
    builtin_default: str
    variables: dict[str, PromptVariable] = field(default_factory=dict)
    versions: list[PromptVersion] = field(default_factory=list)
    wrapup_default: str = ""
    wrapup_max_turns_default: int = DEFAULT_WRAPUP_MAX_TURNS
    wrapup_prompt: str = ""
    wrapup_max_turns: int = 0
    timeout_wrapup_default: str = ""
    timeout_wrapup_max_turns_default: int = DEFAULT_TASK_TIMEOUT_WRAPUP_MAX_TURNS
    timeout_wrapup_prompt: str = ""
    timeout_wrapup_max_turns: int = 0


# ---------------------------------------------------------------- 默认值
def _default_global_vars() -> tuple[PromptVariable, ...]:
    return (
        PromptVariable("Now", "服务端当前时间（每次渲染实时刷新）",
                       datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "runtime"),
        PromptVariable("DataDir", "服务端数据根目录", "data", "runtime"),
        PromptVariable("TaskId", "当前任务 ID（渲染时注入）", "task-001", "runtime"),
    )


_BUILTIN_WRAPUPS: dict[str, dict[str, str]] = {
    "reasoner": {
        "wrapup": ("收尾：停止发起新的动作，只根据已有证据给出最终结论；"
                   "没有证据支持的结论必须标注为未验证。"),
        "task_timeout": ("任务已到墙钟上限：立即停止新动作，按已采集证据给出最终结论与未完成项。"),
    }
}


# ---------------------------------------------------------------- 注册表
class PromptRegistry:
    """Agent prompt 版本库（线程安全；可选 JSON 持久化）。"""

    def __init__(self, *, path: str | os.PathLike[str] | None = None,
                 clock: Callable[[], float] | None = None) -> None:
        self._clock = clock or time.time
        self._lock = threading.RLock()
        self._agents: dict[str, _AgentState] = {}
        self._path = Path(path).expanduser() if path else None
        if self._path is not None:
            self._load()

    # ------------------------------------------------------------ 持久化
    def _load(self) -> None:
        if self._path is None or not self._path.exists():
            return
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001 - 坏状态不阻止服务启动
            logger.warning("prompt state %s unreadable: %s", self._path, exc)
            return
        for key, item in (raw.get("agents") or {}).items():
            if not isinstance(item, Mapping):
                continue
            state = _AgentState(agent_key=str(key), builtin_default="")
            versions = [PromptVersion.from_dict(v) for v in item.get("versions") or []
                        if isinstance(v, Mapping)]
            state.versions = sorted(
                [v for v in versions if v.agent_key == key and v.template is not None],
                key=lambda v: v.version)
            state.wrapup_prompt = str(item.get("wrapup_prompt") or "")
            state.wrapup_max_turns = max(0, int(item.get("wrapup_max_turns") or 0))
            state.timeout_wrapup_prompt = str(item.get("timeout_wrapup_prompt") or "")
            state.timeout_wrapup_max_turns = max(
                0, int(item.get("timeout_wrapup_max_turns") or 0))
            self._agents[str(key)] = state

    def _save(self) -> None:
        if self._path is None:
            return
        payload = {
            "schema": 1,
            "agents": {
                key: {
                    "versions": [v.to_dict() for v in state.versions],
                    "wrapup_prompt": state.wrapup_prompt,
                    "wrapup_max_turns": state.wrapup_max_turns,
                    "timeout_wrapup_prompt": state.timeout_wrapup_prompt,
                    "timeout_wrapup_max_turns": state.timeout_wrapup_max_turns,
                }
                for key, state in self._agents.items()
            },
        }
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_name(self._path.name + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self._path)

    # ------------------------------------------------------------ 注册/查询
    def register_agent(self, agent_key: str, default_template: str, *,
                       variables: Iterable[PromptVariable] = (),
                       wrapup_default: str | None = None,
                       wrapup_max_turns: int = DEFAULT_WRAPUP_MAX_TURNS,
                       task_timeout_wrapup_default: str | None = None,
                       task_timeout_wrapup_max_turns: int = DEFAULT_TASK_TIMEOUT_WRAPUP_MAX_TURNS
                       ) -> bool:
        """登记内置默认（幂等）。返回 True 表示本次新建了 agent 状态。

        已从磁盘加载的版本/覆盖不会被 default 覆盖；内置默认永远以代码当前值为准。
        """
        key = str(agent_key or "").strip()
        if not key:
            raise PromptValidationError("agent_key must be non-empty")
        if not isinstance(default_template, str) or not default_template.strip():
            raise PromptValidationError("builtin default template must be non-empty")
        builtin_wrap = _BUILTIN_WRAPUPS.get(key, {})
        with self._lock:
            state = self._agents.get(key)
            created = state is None
            if created:
                state = _AgentState(agent_key=key, builtin_default=default_template)
                self._agents[key] = state
            state.builtin_default = default_template
            state.variables = {v.name: v for v in variables}
            state.wrapup_default = (text if (text := (wrapup_default if wrapup_default is not None
                                                       else builtin_wrap.get("wrapup"))) is not None else "")
            state.wrapup_max_turns_default = max(0, int(wrapup_max_turns))
            state.timeout_wrapup_default = (
                text if (text := (task_timeout_wrapup_default if task_timeout_wrapup_default
                                  is not None else builtin_wrap.get("task_timeout"))) is not None else "")
            state.timeout_wrapup_max_turns_default = max(0, int(task_timeout_wrapup_max_turns))
            if not state.versions:
                state.versions.append(PromptVersion(
                    agent_key=key, version=1, template=default_template,
                    note="builtin default", author="system",
                    created_at=float(self._clock()), source="builtin"))
            self._save()
            return created

    def _require(self, agent_key: str) -> _AgentState:
        key = str(agent_key or "").strip()
        state = self._agents.get(key)
        if state is None:
            raise PromptNotFound(f"unknown prompt agent: {key!r}")
        return state

    def has_agent(self, agent_key: str) -> bool:
        with self._lock:
            return str(agent_key or "") in self._agents

    def agent_keys(self) -> list[str]:
        with self._lock:
            return sorted(self._agents)

    def list_agents(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = []
            for key in sorted(self._agents):
                state = self._agents[key]
                latest = state.versions[-1] if state.versions else None
                rows.append({
                    "agent_key": key,
                    "current_version": latest.version if latest else 0,
                    "versions": len(state.versions),
                    "wrapup": self._wrapup_view(state, timeout=False),
                    "task_timeout_wrapup": self._wrapup_view(state, timeout=True),
                })
            return rows

    # ------------------------------------------------------------ 变量/校验/渲染
    def prompt_vars(self, agent_key: str) -> list[PromptVariable]:
        """agent 变量 + 全局变量；同名时全局变量权威（去重，避免 UI 看到重复键）。"""
        with self._lock:
            state = self._require(agent_key)
            globals_ = _default_global_vars()
            global_names = {v.name for v in globals_}
            own = [v for name, v in state.variables.items() if name not in global_names]
            return own + list(globals_)

    def validate_template(self, agent_key: str, template: str) -> str | None:
        """返回错误文本；None 表示合法（与 ARTEX validateTemplate 返回 "" 等价）。"""
        with self._lock:
            state = self._require(agent_key)
            if not isinstance(template, str) or not template.strip():
                return "模板不能为空"
            allowed = set(state.variables) | {v.name for v in _default_global_vars()}
        # 去掉合法占位符后仍残留 {{ / }} → 语法错误（未闭合/非法表达式）。
        leftover = _PLACEHOLDER_RE.sub("", template)
        if "{{" in leftover or "}}" in leftover:
            return "模板语法错误: 存在未闭合或非法的 {{ }} 占位符"
        for match in _PLACEHOLDER_RE.finditer(template):
            name = match.group(1)
            if name not in allowed:
                return f"变量 {{{{.{name}}}}} 不在该 agent 允许列表"
        return None

    def render(self, agent_key: str, template: str | None = None,
               sample: Mapping[str, Any] | None = None) -> str:
        with self._lock:
            state = self._require(agent_key)
            body = state.versions[-1].template if template is None else template
            bad = self.validate_template(agent_key, body)
            if bad is not None:
                raise PromptValidationError(bad)
            data = {v.name: v.example for v in self.prompt_vars(agent_key)}
        for key, value in (sample or {}).items():
            if key in data:
                data[key] = str(value)
        missing: list[str] = []

        def _replace(match: re.Match[str]) -> str:
            name = match.group(1)
            if name not in data:
                missing.append(name)
                return match.group(0)
            return data[name]

        rendered = _PLACEHOLDER_RE.sub(_replace, body)
        if missing:
            raise PromptRenderError(f"missing values for variables: {sorted(set(missing))}")
        return rendered

    def preview(self, agent_key: str, template: str | None = None,
                sample: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """与 ARTEX pgPreviewPrompt 对齐：失败返回 error，不抛 HTTP 500。"""
        try:
            return {"rendered": self.render(agent_key, template, sample), "error": ""}
        except PromptError as exc:
            return {"rendered": "", "error": exc.detail}
        except Exception as exc:  # noqa: BLE001 - 预览接口只报错不崩
            return {"rendered": "", "error": f"{type(exc).__name__}: {exc}"}

    def render_current(self, agent_key: str, sample: Mapping[str, Any] | None = None) -> str:
        return self.render(agent_key, None, sample)

    # ------------------------------------------------------------ 版本
    def current_prompt(self, agent_key: str) -> str:
        with self._lock:
            state = self._require(agent_key)
            return state.versions[-1].template if state.versions else state.builtin_default

    def current_version(self, agent_key: str) -> int:
        with self._lock:
            state = self._require(agent_key)
            return state.versions[-1].version if state.versions else 0

    def list_versions(self, agent_key: str) -> list[PromptVersion]:
        with self._lock:
            state = self._require(agent_key)
            return sorted((PromptVersion(**v.to_dict()) for v in state.versions),
                          key=lambda v: v.version, reverse=True)

    def get_agent_snapshot(self, agent_key: str) -> dict[str, Any]:
        with self._lock:
            state = self._require(agent_key)
            versions = sorted((PromptVersion(**v.to_dict()) for v in state.versions),
                              key=lambda v: v.version, reverse=True)
            current = versions[0] if versions else None
            return {
                "agent_key": state.agent_key,
                "prompt": current.template if current else state.builtin_default,
                "current_version": current.version if current else 0,
                "builtin_default": state.builtin_default,
                "variables": [v.to_dict() for v in self.prompt_vars(agent_key)],
                "versions": [v.to_dict() for v in versions],
                "wrapup": self._wrapup_view(state, timeout=False),
                "task_timeout_wrapup": self._wrapup_view(state, timeout=True),
            }

    def save_prompt(self, agent_key: str, template: str, note: str = "",
                    author: str = "ui") -> int:
        with self._lock:
            state = self._require(agent_key)
            bad = self.validate_template(agent_key, template)
            if bad is not None:
                raise PromptValidationError(bad)
            version = self._append_version(state, template, note=note, author=author,
                                           source="ui")
            self._save()
            return version

    def reset_prompt(self, agent_key: str) -> int:
        with self._lock:
            state = self._require(agent_key)
            if not state.builtin_default:
                raise PromptNoBuiltin(f"agent {agent_key!r} has no builtin default")
            version = self._append_version(
                state, state.builtin_default, note="reset to builtin default",
                author="system", source="reset")
            self._save()
            return version

    def _append_version(self, state: _AgentState, template: str, *, note: str,
                        author: str, source: str) -> int:
        next_version = (state.versions[-1].version if state.versions else 0) + 1
        state.versions.append(PromptVersion(
            agent_key=state.agent_key, version=next_version, template=template,
            note=str(note or ""), author=str(author or "ui"),
            created_at=float(self._clock()), source=source))
        return next_version

    # ------------------------------------------------------------ 收尾词
    @staticmethod
    def _wrapup_view(state: _AgentState, *, timeout: bool) -> dict[str, Any]:
        if timeout:
            override_prompt = state.timeout_wrapup_prompt
            override_turns = state.timeout_wrapup_max_turns
            default_prompt = state.timeout_wrapup_default
            default_turns = state.timeout_wrapup_max_turns_default
        else:
            override_prompt = state.wrapup_prompt
            override_turns = state.wrapup_max_turns
            default_prompt = state.wrapup_default
            default_turns = state.wrapup_max_turns_default
        effective_prompt = override_prompt or default_prompt
        effective_turns = override_turns if override_turns > 0 else default_turns
        return {
            "prompt": override_prompt,
            "default": default_prompt,
            "max_turns": override_turns,
            "max_turns_default": default_turns,
            "effective_prompt": effective_prompt,
            "effective_max_turns": effective_turns,
            "is_override": bool(override_prompt or override_turns > 0),
        }

    def get_wrapup(self, agent_key: str) -> dict[str, Any]:
        with self._lock:
            return self._wrapup_view(self._require(agent_key), timeout=False)

    def get_task_timeout_wrapup(self, agent_key: str) -> dict[str, Any]:
        with self._lock:
            return self._wrapup_view(self._require(agent_key), timeout=True)

    @staticmethod
    def _clean_turns(max_turns: Any) -> int:
        if max_turns is None:
            return 0
        if isinstance(max_turns, bool):
            raise ValueError("max_turns must be an int")
        value = int(max_turns)
        return max(0, value)  # 负数按 ARTEX 归一为 0（回落内置默认）

    def save_wrapup(self, agent_key: str, prompt: str, max_turns: int | None = None) -> dict[str, Any]:
        with self._lock:
            state = self._require(agent_key)
            state.wrapup_prompt = str(prompt or "")
            if max_turns is not None:
                state.wrapup_max_turns = self._clean_turns(max_turns)
            self._save()
            return self._wrapup_view(state, timeout=False)

    def reset_wrapup(self, agent_key: str) -> dict[str, Any]:
        with self._lock:
            state = self._require(agent_key)
            state.wrapup_prompt = ""
            state.wrapup_max_turns = 0
            self._save()
            return self._wrapup_view(state, timeout=False)

    def save_task_timeout_wrapup(self, agent_key: str, prompt: str,
                                 max_turns: int | None = None) -> dict[str, Any]:
        with self._lock:
            state = self._require(agent_key)
            state.timeout_wrapup_prompt = str(prompt or "")
            if max_turns is not None:
                state.timeout_wrapup_max_turns = self._clean_turns(max_turns)
            self._save()
            return self._wrapup_view(state, timeout=True)

    def reset_task_timeout_wrapup(self, agent_key: str) -> dict[str, Any]:
        with self._lock:
            state = self._require(agent_key)
            state.timeout_wrapup_prompt = ""
            state.timeout_wrapup_max_turns = 0
            self._save()
            return self._wrapup_view(state, timeout=True)


# ---------------------------------------------------------------- 单例
_LOCK = threading.RLock()
_DEFAULT: PromptRegistry | None = None


def get_prompt_registry() -> PromptRegistry:
    global _DEFAULT
    with _LOCK:
        if _DEFAULT is None:
            _DEFAULT = PromptRegistry(path=(os.getenv(ENV_PROMPT_STATE, "") or "").strip() or None)
        return _DEFAULT


def set_prompt_registry(registry: PromptRegistry | None) -> PromptRegistry | None:
    global _DEFAULT
    with _LOCK:
        old = _DEFAULT
        _DEFAULT = registry
        return old


def reset_prompt_registry() -> None:
    global _DEFAULT
    with _LOCK:
        _DEFAULT = None


__all__ = [
    "DEFAULT_TASK_TIMEOUT_WRAPUP_MAX_TURNS", "DEFAULT_WRAPUP_MAX_TURNS",
    "ENV_PROMPT_STATE", "PromptError", "PromptNoBuiltin", "PromptNotFound",
    "PromptRegistry", "PromptRenderError", "PromptValidationError", "PromptVariable",
    "PromptVersion", "get_prompt_registry", "reset_prompt_registry", "set_prompt_registry",
]
