"""动态工具源：让自定义 / 外部工具与内置工具走同一套路由和执行契约。

``kernel.registry`` 仍只保存内置 ``ToolSpec``；动态工具由数据定义（自定义工具、
MCP 发现缓存等）在运行时解析。解析结果同时带 ``ToolSpec`` 与 manifest，保证
路由看到的工具和 ``invoke_tool`` 能执行的工具是同一个事实源。
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Protocol

from app.kernel.types import ToolSpec

logger = logging.getLogger(__name__)


class ToolResolutionError(RuntimeError):
    """动态工具定义损坏或配置不一致。调用方转成结构化错误，不冒充 unknown。"""

    def __init__(self, code: str, message: str = "") -> None:
        self.code = str(code or "tool_resolution_failed")
        self.message = str(message or self.code)
        super().__init__(f"{self.code}: {self.message}")


@dataclass(frozen=True)
class ResolvedTool:
    spec: ToolSpec
    manifest: Mapping[str, Any]
    source: str = ""


class ToolSource(Protocol):
    id: str

    def manifests(self) -> list[dict[str, Any]]: ...

    def resolve(self, name: str) -> ResolvedTool | None: ...


_SOURCES: tuple[ToolSource, ...] | None = None


def _default_sources() -> tuple[ToolSource, ...]:
    from app.runtime.tool_sources import default_sources

    return tuple(default_sources())


def get_sources() -> tuple[ToolSource, ...]:
    global _SOURCES
    if _SOURCES is None:
        _SOURCES = _default_sources()
    return _SOURCES


def set_sources(sources: Iterable[ToolSource] | None) -> None:
    """测试/灰度注入动态源；传 None 下次访问时恢复默认。"""
    global _SOURCES
    _SOURCES = tuple(sources) if sources is not None else None


def reset_sources() -> None:
    global _SOURCES
    _SOURCES = None


def resolve_dynamic(name: str) -> ResolvedTool | None:
    key = str(name or "")
    for source in get_sources():
        resolved = source.resolve(key)
        if resolved is not None:
            return resolved
    return None


def dynamic_manifests() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for source in get_sources():
        try:
            rows = source.manifests()
        except Exception as exc:  # noqa: BLE001 - 一个动态源坏了不拖垮内置路由
            logger.warning("dynamic tool source %s manifests failed: %s",
                           getattr(source, "id", "?"), exc)
            continue
        for manifest in rows or []:
            if not isinstance(manifest, Mapping):
                continue
            name = str(manifest.get("name") or "").strip()
            if not name or name in seen:
                continue
            seen.add(name)
            out.append(dict(manifest))
    return out


__all__ = [
    "ResolvedTool",
    "ToolResolutionError",
    "ToolSource",
    "dynamic_manifests",
    "get_sources",
    "reset_sources",
    "resolve_dynamic",
    "set_sources",
]
