"""动态工具源的具体装配（custom 优先；MCP / skill 可在此追加）。

本模块只做「定义 -> ToolSpec + manifest」的适配，不改变 kernel.registry。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
from typing import Any, Callable

from app.kernel.catalog import ResolvedTool
from app.kernel.types import RISK_LEVELS, SIDE_EFFECTS, ToolSpec
from app.mcp import catalog as mcp_catalog
from app.mcp import client as mcp_client
from app.mcp import state as mcp_state
from app.mcp.discover import get_tool_cache
from app.mcp.preflight import preflight_entry
from app.mcp.policy import ToolPolicy
from app.runtime.tool_custom import (
    custom_tool_manifest,
    get_custom_tool,
    list_custom_tools,
    run_custom_tool,
)
from app.skillpkg import skill_service as skill_service_mod
from app.skillpkg.skill_zip import SKILL_MD, skill_rel_path

DEFAULT_RISK = "medium"
SKILL_READ_TOOL = "skill_read"
_SLUG_RE = re.compile(r"[^a-z0-9]+")


def _safe_risk(value: Any) -> str:
    risk = str(value or DEFAULT_RISK).strip().lower()
    return risk if risk in RISK_LEVELS else DEFAULT_RISK


def _safe_side_effects(value: Any, kind: str) -> str:
    side_effects = str(value or ("read" if kind == "http" else "exec")).strip().lower()
    return side_effects if side_effects in SIDE_EFFECTS else ("read" if kind == "http" else "exec")


def _custom_handler(name: str) -> Callable[[dict[str, Any]], Any]:
    async def _handler(args: dict[str, Any]) -> dict[str, Any]:
        raw = await asyncio.to_thread(run_custom_tool, name, args or {})
        out = dict(raw)
        output = str(out.get("output") or "")
        if not out.get("ok") and not out.get("error"):
            out["error"] = str(out.get("error_code") or "custom_tool_failed")
        # normalize() 只认 summary/body_preview 这对有界字段；这两个键让模型真正
        # 看到子进程输出，而不是只看到一串被截断的 JSON。
        out["summary"] = (output if out.get("ok") else str(out.get("error") or output))[:1200]
        out["body_preview"] = output[:4000]
        return out

    return _handler


def _slug(value: Any, limit: int) -> str:
    text = _SLUG_RE.sub("_", str(value or "").strip().lower()).strip("_")
    return text[:limit] or "x"


def _short_hash(*parts: Any) -> str:
    raw = "\0".join(str(part) for part in parts).encode("utf-8")
    return hashlib.sha1(raw).hexdigest()[:8]


def mcp_public_name(server: str, tool: str) -> str:
    """确定性、可直接作为工具名的 MCP 名字；同一 (server, tool) 永远同值。"""
    return f"mcp_{_slug(server, 16)}_{_slug(tool, 24)}_{_short_hash(server, tool)}"


def _mcp_tool_schema(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {}
    try:
        blob = json.dumps(raw, ensure_ascii=False, default=str)
    except Exception:  # noqa: BLE001
        return {}
    return raw if len(blob.encode("utf-8")) <= 16_000 else {}


def _mcp_manifest(entry: dict[str, Any], raw: dict[str, Any]) -> dict[str, Any]:
    server = str(entry.get("name") or "")
    tool = str(raw.get("name") or "")
    read_only = mcp_catalog.is_read_only(entry, tool)
    description = " ".join(str(raw.get("description") or "").split())[:400]
    return {
        "name": mcp_public_name(server, tool),
        "description": f"[MCP:{server}] {description or tool}",
        "risk": "low" if read_only else "high",
        "side_effects": "read" if read_only else "exec",
        "requires_approval": not read_only,
        "domains": ["any"],
        "primitives": ["mcp"],
        "input_schema": _mcp_tool_schema(raw.get("input_schema")),
        "output_schema": {
            "type": "object",
            "properties": {"ok": {"type": "boolean"}, "summary": {"type": "string"},
                           "error": {"type": "string"}, "body_preview": {"type": "string"}},
            "additionalProperties": True,
        },
        "evidence_types": ["tool_result"],
        "preconditions": {},
        "failure_modes": ["timeout", "blocked", "invalid_args", "target_error", "mcp_error"],
        "mcp": True,
        "mcp_server": server,
        "mcp_tool": tool,
    }


def _mcp_allowed(entry: dict[str, Any], tool: str) -> tuple[bool, str]:
    """发现缓存只负责候选；allow/deny 与危险名在这里再次 fail-closed。"""
    if not tool:
        return False, "mcp tool name missing"
    if tool in set(entry.get("deny") or []):
        return False, f"tool `{tool}` is denied"
    allow = set(entry.get("allow") or [])
    return ToolPolicy(allow=allow, allow_dangerous=False).check(tool, {})


def run_mcp_tool(server: str, tool: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    """同步执行一次已发现的 MCP 工具：先重读 catalog/state/allow/参数上限。"""
    server, tool = str(server or ""), str(tool or "")
    entry = (mcp_catalog.load_catalog().get("servers") or {}).get(server)
    if not isinstance(entry, dict):
        return {"ok": False, "error": "mcp_server_unknown", "reason": f"MCP server not in catalog: {server}"}
    if not mcp_state.is_enabled(server):
        return {"ok": False, "error": "mcp_disabled", "reason": f"MCP server is not enabled: {server}"}
    ok, reason = ToolPolicy(allow=set(entry.get("allow") or []),
                            allow_dangerous=False).check(tool, args or {})
    if ok and tool in set(entry.get("deny") or []):
        ok, reason = False, f"tool `{tool}` is denied"
    if not ok:
        return {"ok": False, "error": "mcp_policy_denied", "reason": reason}
    checked = preflight_entry(entry)
    if not checked["ok"]:
        return {"ok": False, "error": checked["error"], "reason": checked["reason"]}
    try:
        client = mcp_client.StdioMcpClient(
            list(entry.get("command") or []),
            env=dict(entry.get("env") or {}),
            timeout=float(entry.get("timeout") or 10.0),
            server=server,
        )
        with client as session:
            session.initialize()
            raw = session.call_tool(tool, dict(args or {}))
    except Exception as exc:  # noqa: BLE001 - 外部工具失败必须收敛成 observation
        return {"ok": False, "error": "mcp_error", "reason": f"{type(exc).__name__}: {exc}"}
    if not isinstance(raw, dict):
        raw = {"raw": raw}
    parts: list[str] = []
    for item in raw.get("content") or []:
        if isinstance(item, dict) and item.get("type") == "text" and item.get("text"):
            parts.append(str(item["text"]))
    text = "\n".join(parts) or json.dumps(raw, ensure_ascii=False, default=str)
    is_error = bool(raw.get("isError") or raw.get("is_error"))
    return {
        "ok": not is_error,
        "summary": text[:1200] if not is_error else (text[:1200] or "MCP tool returned isError=true"),
        "body_preview": text[:4000],
        "error": "mcp_tool_error" if is_error else "",
        "kind": "mcp",
        "mcp_server": server,
        "mcp_tool": tool,
    }


class McpToolSource:
    """已启用 MCP server 的发现缓存 → 可路由、可执行、经授权闸门的动态工具。"""

    id = "mcp"

    def _entries(self) -> list[tuple[dict[str, Any], dict[str, Any]]]:
        catalog_data = mcp_catalog.load_catalog()
        entries = catalog_data.get("servers") or {}
        enabled = set(mcp_state.enabled_names())
        cache = get_tool_cache()
        try:
            cache.refresh_from_disk()
        except Exception:  # noqa: BLE001 - 刷新失败沿用当前缓存
            pass
        out: list[tuple[dict[str, Any], dict[str, Any]]] = []
        for server in sorted(enabled):
            entry = entries.get(server)
            if not isinstance(entry, dict):
                continue
            snap = cache.get(server) or {}
            if not snap.get("ok"):
                continue
            for raw in snap.get("tools") or []:
                if not isinstance(raw, dict) or not raw.get("name"):
                    continue
                ok, _ = _mcp_allowed(entry, str(raw["name"]))
                if ok:
                    out.append((entry, raw))
        return out

    def manifests(self) -> list[dict[str, Any]]:
        return [_mcp_manifest(entry, raw) for entry, raw in self._entries()]

    def resolve(self, name: str) -> ResolvedTool | None:
        for entry, raw in self._entries():
            public = mcp_public_name(str(entry.get("name") or ""), str(raw.get("name") or ""))
            if public != name:
                continue
            manifest = _mcp_manifest(entry, raw)
            server, tool = str(entry["name"]), str(raw["name"])

            async def _handler(args: dict[str, Any], _server: str = server,
                               _tool: str = tool) -> dict[str, Any]:
                return await asyncio.to_thread(run_mcp_tool, _server, _tool, args or {})

            spec = ToolSpec(
                name=public,
                handler=_handler,
                risk=str(manifest["risk"]),
                side_effects=str(manifest["side_effects"]),
                requires_approval=bool(manifest["requires_approval"]),
                domains=("any",),
                description=str(manifest["description"]),
                source="mcp",
            )
            return ResolvedTool(spec=spec, manifest=manifest, source="mcp")
        return None


class CustomToolSource:
    """运行时数据定义的自定义工具（command / script / http）。"""

    id = "custom"

    def manifests(self) -> list[dict[str, Any]]:
        return [custom_tool_manifest(row) for row in list_custom_tools(enabled_only=True)]

    def resolve(self, name: str) -> ResolvedTool | None:
        definition = get_custom_tool(name)
        if definition is None:
            return None
        kind = str(definition.get("kind") or "")
        manifest = custom_tool_manifest(definition)
        spec = ToolSpec(
            name=str(definition.get("name") or name),
            handler=_custom_handler(str(definition.get("name") or name)),
            risk=_safe_risk(definition.get("risk")),
            side_effects=_safe_side_effects(definition.get("side_effects"), kind),
            requires_approval=bool(definition.get("requires_approval")),
            domains=tuple(str(d) for d in (definition.get("domains") or ())),
            description=str(definition.get("description") or ""),
            source="custom",
        )
        return ResolvedTool(spec=spec, manifest=manifest, source="custom")


def _skill_catalog_text(skills: list[Any]) -> str:
    parts = []
    for info in skills[:20]:
        desc = " ".join(str(getattr(info, "description", "") or "").split())[:80]
        parts.append(f"{info.name}" + (f" — {desc}" if desc else ""))
    return "; ".join(parts)


def _skill_manifest(skills: list[Any]) -> dict[str, Any]:
    description = ("Load the instruction pack for an installed skill by name. "
                   "Available: " + _skill_catalog_text(skills))[:1000]
    return {
        "name": SKILL_READ_TOOL,
        "description": description,
        "risk": "low",
        "side_effects": "read",
        "requires_approval": False,
        "domains": ["any"],
        "primitives": ["skill"],
        "input_schema": {
            "type": "object",
            "properties": {
                "skill": {"type": "string", "description": "installed skill name"},
                "offset": {"type": "integer", "minimum": 0, "default": 0},
                "limit": {"type": "integer", "minimum": 1, "maximum": 4000, "default": 4000},
            },
            "required": ["skill"],
            "additionalProperties": False,
        },
        "output_schema": {
            "type": "object",
            "properties": {"ok": {"type": "boolean"}, "summary": {"type": "string"},
                           "error": {"type": "string"}, "body_preview": {"type": "string"}},
            "additionalProperties": True,
        },
        "evidence_types": ["tool_result"],
        "preconditions": {},
        "failure_modes": ["not_found", "hidden", "invalid_args"],
        "skill": True,
    }


def load_skill(name: str, *, offset: int = 0, limit: int = 4000,
               task_id: str = "") -> dict[str, Any]:
    """只读加载一个可见 skill 的指令分页；不执行其中脚本，不授予权限。"""
    service = skill_service_mod.get_service()
    clean = str(name or "").strip()
    if not clean:
        return {"ok": False, "error": "skill_required", "reason": "skill name required"}
    try:
        info = service.get(clean)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": "skill_unavailable", "reason": f"{type(exc).__name__}: {exc}"}
    if not info.visible:
        return {"ok": False, "error": "skill_hidden", "reason": f"skill {clean} is not visible"}
    try:
        rel = skill_rel_path(info.entry or SKILL_MD)
        path = service.root / clean / rel
        with service.metered(clean, task_id=task_id, args_len=0):
            text = path.read_text(encoding="utf-8", errors="replace")
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": "skill_unreadable", "reason": f"{type(exc).__name__}: {exc}"}
    total = len(text)
    start = max(0, int(offset or 0))
    size = max(1, min(4000, int(limit or 4000)))
    chunk = text[start:start + size]
    end = start + len(chunk)
    return {
        "ok": True,
        "summary": chunk[:1200] or "(empty skill)",
        "body_preview": chunk,
        "skill": clean,
        "entry": rel,
        "offset": start,
        "next_offset": end if end < total else None,
        "total_chars": total,
        "permissions": list(info.permissions),
        "truncated": end < total,
        "kind": "skill",
    }


class SkillToolSource:
    """把“加载 skill 指令”暴露为一个只读 tools；不是把每个 skill 变成执行器。"""

    id = "skill"

    def _skills(self) -> list[Any]:
        try:
            return list(skill_service_mod.get_service().list_skills(
                include_hidden=False, with_usage=False))
        except Exception:  # noqa: BLE001 - skill 目录不可用时不阻塞工具路由
            return []

    def manifests(self) -> list[dict[str, Any]]:
        skills = self._skills()
        # The skill loader is always part of the public tool catalogue, even
        # when no skill package is currently installed; calling it then returns
        # a normal skill_not_found/skill_hidden tool result for the AI.
        return [_skill_manifest(skills)]

    def resolve(self, name: str) -> ResolvedTool | None:
        if name != SKILL_READ_TOOL:
            return None
        skills = self._skills()
        manifest = _skill_manifest(skills)

        async def _handler(args: dict[str, Any], task_id: str = "") -> dict[str, Any]:
            return await asyncio.to_thread(
                load_skill,
                str(args.get("skill") or ""),
                offset=int(args.get("offset") or 0),
                limit=int(args.get("limit") or 4000),
                task_id=task_id,
            )

        spec = ToolSpec(
            name=SKILL_READ_TOOL,
            handler=_handler,
            extra=("task_id",),
            risk="low",
            side_effects="read",
            requires_approval=False,
            domains=("any",),
            description=str(manifest["description"]),
            source="skill",
        )
        return ResolvedTool(spec=spec, manifest=manifest, source="skill")


def default_sources() -> list[Any]:
    # 固定顺序：跨源同名的优先级由 catalog 解析处理；custom 仍排在动态源末尾，
    # 保持既有「新注册 custom 追加在清单最后」的兼容预期。
    return [SkillToolSource(), McpToolSource(), CustomToolSource()]


__all__ = [
    "SKILL_READ_TOOL",
    "CustomToolSource",
    "McpToolSource",
    "SkillToolSource",
    "default_sources",
    "load_skill",
    "mcp_public_name",
    "run_mcp_tool",
]
