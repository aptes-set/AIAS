"""Unified, unrestricted tool catalogue for the AI-native AgentSession.

The catalogue is intentionally just a view over what is already executable:
kernel registry tools, enabled/discovered MCP tools, custom tools and the
skill loader.  It never ranks, filters or hides a tool.  The compact native
function schema makes the complete tool surface addressable on every model
call; ``tool_schema`` exposes the unabridged schema on demand.
"""
from __future__ import annotations

import copy
import logging
from dataclasses import dataclass
from typing import Any, Mapping

from app.agent.manifest import manifest_for
from app.kernel import registry
from app.kernel.catalog import dynamic_manifests
from app.kernel.types import InvocationContext

logger = logging.getLogger(__name__)


def _object_schema(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        return {"type": "object", "additionalProperties": True}
    out = dict(value)
    if out.get("type") == "object" and not isinstance(out.get("properties"), Mapping):
        out["properties"] = {}
    return out


def compact_schema(schema: Any, *, depth: int = 0, max_props: int = 80) -> dict[str, Any]:
    """Keep every parameter name/type while bounding verbose prose in headers."""
    raw = _object_schema(schema)
    if depth > 4:
        return {"type": raw.get("type", "object"), "additionalProperties": True}
    out: dict[str, Any] = {}
    for key in ("type", "format", "enum", "default", "minimum", "maximum",
                "minItems", "maxItems", "additionalProperties"):
        if key in raw and key != "additionalProperties":
            out[key] = copy.deepcopy(raw[key])
    if raw.get("additionalProperties") is False:
        out["additionalProperties"] = False
    elif raw.get("additionalProperties") is True or raw.get("type") == "object":
        out["additionalProperties"] = True
    if isinstance(raw.get("required"), (list, tuple)) and raw["required"]:
        out["required"] = [str(item) for item in raw["required"]]
    if isinstance(raw.get("description"), str) and raw["description"].strip():
        out["description"] = raw["description"].strip()[:180]
    if isinstance(raw.get("properties"), Mapping):
        props: dict[str, Any] = {}
        for name, value in list(raw["properties"].items())[:max_props]:
            if not isinstance(value, Mapping):
                props[str(name)] = {"type": "string"}
                continue
            child = compact_schema(value, depth=depth + 1)
            # Parameter names are mandatory; descriptions are shortened, never
            # removed from the full schema accessible through tool_schema.
            if isinstance(value.get("description"), str) and value["description"].strip():
                child["description"] = value["description"].strip()[:180]
            props[str(name)] = child
        out["properties"] = props
    if isinstance(raw.get("items"), Mapping):
        out["items"] = compact_schema(raw["items"], depth=depth + 1)
    for key in ("anyOf", "oneOf"):
        if isinstance(raw.get(key), list):
            out[key] = [compact_schema(v, depth=depth + 1) for v in raw[key][:8]
                        if isinstance(v, Mapping)]
    return out


@dataclass(frozen=True)
class CatalogTool:
    name: str
    description: str
    parameters: dict[str, Any]
    source: str
    manifest: dict[str, Any]

    def native_definition(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": compact_schema(self.parameters),
            },
        }


def build_tool_catalog() -> list[CatalogTool]:
    """Return *every* registered/dynamic tool in a stable, unfiltered order."""
    rows: list[CatalogTool] = []
    seen: set[str] = set()

    specs = registry.all_specs()
    for name in sorted(specs):
        spec = specs[name]
        manifest = dict(manifest_for(name) or {})
        manifest.setdefault("name", name)
        manifest.setdefault("description", spec.description or "")
        manifest.setdefault("source", spec.source or "kernel")
        manifest["input_schema"] = _object_schema(manifest.get("input_schema"))
        description = (
            str(manifest.get("description") or spec.description or name).strip()
        )
        rows.append(CatalogTool(
            name=name,
            description=description,
            parameters=manifest["input_schema"],
            source=str(manifest.get("source") or spec.source or "kernel"),
            manifest=manifest,
        ))
        seen.add(name)

    for raw in dynamic_manifests():
        if not isinstance(raw, Mapping):
            continue
        name = str(raw.get("name") or "").strip()
        if not name or name in seen:
            continue
        manifest = dict(raw)
        if not manifest.get("source"):
            marker = str(manifest.get("description") or "")
            if manifest.get("mcp") or marker.startswith("[MCP:"):
                manifest["source"] = "mcp"
            elif manifest.get("skill"):
                manifest["source"] = "skill"
            else:
                manifest["source"] = "custom"
        manifest["input_schema"] = _object_schema(manifest.get("input_schema"))
        rows.append(CatalogTool(
            name=name,
            description=str(manifest.get("description") or name).strip(),
            parameters=manifest["input_schema"],
            source=str(manifest.get("source") or "dynamic"),
            manifest=manifest,
        ))
        seen.add(name)
    return rows


def native_tool_definitions() -> list[dict[str, Any]]:
    return [tool.native_definition() for tool in build_tool_catalog()]


def catalog_snapshot() -> dict[str, Any]:
    tools = build_tool_catalog()
    counts: dict[str, int] = {}
    for tool in tools:
        counts[tool.source] = counts.get(tool.source, 0) + 1
    return {
        "count": len(tools),
        "counts": counts,
        "tools": [tool.name for tool in tools],
    }


def full_tool_manifest(name: str) -> dict[str, Any] | None:
    for tool in build_tool_catalog():
        if tool.name == str(name or ""):
            return copy.deepcopy(tool.manifest)
    return None


def execution_policies() -> list[Any]:
    """Real execution policies only; model-behaviour approval is removed."""
    from app.kernel.invoke import current_policies

    out: list[Any] = []
    for policy in current_policies():
        label = (
            type(policy).__name__ + " " + str(getattr(policy, "name", ""))
        ).lower()
        if "approval" in label or "intercept" in label:
            continue
        out.append(policy)
    return out


async def execute_tool(
    name: str,
    args: Mapping[str, Any] | None,
    *,
    user_id: int = 0,
    task_id: str = "",
    extra: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Execute through the existing kernel resolver/executor, never raising."""
    from app.kernel.invoke import invoke_tool

    ctx = InvocationContext(
        user_id=int(user_id or 0),
        task_id=str(task_id or ""),
        extra=dict(extra or {}),
    )
    try:
        result = await invoke_tool(
            str(name or ""),
            dict(args or {}),
            ctx,
            policies=execution_policies(),
        )
        if isinstance(result, Mapping):
            return dict(result)
        return {"ok": True, "result": result}
    except Exception as exc:  # invoke_tool normally catches; this is last-resort visibility
        logger.exception("agent tool execution failed: %s", name)
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


__all__ = [
    "CatalogTool",
    "build_tool_catalog",
    "catalog_snapshot",
    "compact_schema",
    "execute_tool",
    "execution_policies",
    "full_tool_manifest",
    "native_tool_definitions",
]
