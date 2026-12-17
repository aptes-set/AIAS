"""ToolManifest: one typed contract for every tool.

The LLM should choose tools by capability/preconditions/evidence, not by name.
"""
from __future__ import annotations

from typing import Any

# Machine-checkable preconditions. The router drops tools whose preconditions
# are not met instead of asking the model to notice it in prose (P3-08).
PRECONDITIONS: dict[str, dict[str, Any]] = {
    # 需要已有会话才能构造对照/切换（匿名请求无法证明越权）
    "session_switch": {"requires_session": True},
    "mutate_compare": {"requires_session": True},
    "credential_use": {"requires_session": True},
    "captcha_submit": {"requires_session": True},
    # 证据类动作必须建立在已有证据上，禁止凭空造 finding/chain
    "finding_create": {"requires_evidence": True},
    "attack_chain_build": {"requires_evidence": True},
    "evidence_get": {"requires_evidence": True},
}


def manifest_for(name: str) -> dict[str, Any]:
    from app.kernel.registry import get_spec

    spec = get_spec(name)
    if spec is None:
        try:
            from app.kernel.catalog import resolve_dynamic

            resolved = resolve_dynamic(name)
        except Exception:  # noqa: BLE001 - 动态源坏了不拖垮内置清单
            return {}
        if resolved is None:
            return {}
        return dict(resolved.manifest)
    return {
        "name": spec.name,
        "description": spec.description,
        "risk": spec.risk,
        "side_effects": spec.side_effects,
        "requires_approval": bool(spec.requires_approval),
        "domains": list(spec.domains),
        "primitives": list(spec.primitives),
        "input_schema": _input_schema(spec.name),
        "output_schema": _output_schema(spec.name),
        "evidence_types": _evidence_types(spec.domains, spec.name),
        "preconditions": dict(PRECONDITIONS.get(spec.name) or {}),
        "failure_modes": ["timeout", "blocked", "invalid_args", "target_error"],
    }


def all_manifests() -> list[dict[str, Any]]:
    from app.kernel.registry import registered_names

    builtin = [m for m in (manifest_for(n) for n in registered_names()) if m]
    # 自定义 / MCP / skill 等运行时工具由 kernel.catalog 动态解析；内置仍排在最前，
    # 同名项不进入清单（注册期已阻止 custom 覆盖内置）。
    from app.kernel.catalog import dynamic_manifests

    out = list(builtin)
    seen = {str(m.get("name") or "") for m in out}
    for manifest in dynamic_manifests():
        name = str(manifest.get("name") or "")
        if not name or name in seen:
            continue
        seen.add(name)
        out.append(manifest)
    return out


def search_manifests(query: str, limit: int = 40) -> list[dict[str, Any]]:
    q = (query or "").lower().strip()
    try:
        from app.runtime.agent_registry import get_agent_registry

        disabled = get_agent_registry().disabled_tools()
    except Exception:  # noqa: BLE001 - 管理面故障不阻塞搜索
        disabled = set()
    hits = []
    for m in all_manifests():
        if str(m.get("name") or "") in disabled:
            continue
        blob = f"{m['name']} {m['description']} {' '.join(m['domains'])}".lower()
        if not q or q in blob:
            hits.append(m)
    return hits[:limit]


def _input_schema(name: str) -> dict[str, Any]:
    # Task/session facilities registered by the AI-native runtime keep their
    # full schema here so both native tool definitions and tool_schema agree.
    try:
        from app.runtime.agent_builtin_tools import AGENT_BUILTIN_SCHEMAS

        if name in AGENT_BUILTIN_SCHEMAS:
            return AGENT_BUILTIN_SCHEMAS[name]
    except Exception:  # noqa: BLE001 - optional during partial imports
        pass
    from app.agent.tool_schemas import input_schema

    schema = input_schema(name)
    if schema.get("properties"):
        return schema
    if name in ("http_request", "sandbox_http", "browser_capture"):
        return {
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "absolute http(s) URL"},
                "method": {"type": "string", "enum": ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"]},
                "headers": {"type": "object", "additionalProperties": {"type": "string"}},
                "body": {"type": "string"},
                "timeout": {"type": "number", "minimum": 1, "maximum": 120},
            },
            "required": ["url"],
            "additionalProperties": True,
        }
    if name in ("dns_lookup", "port_scan"):
        return {
            "type": "object",
            "properties": {
                "host": {"type": "string"},
                "ports": {"type": "array", "items": {"type": "integer"}},
            },
            "required": ["host"],
            "additionalProperties": True,
        }
    if name in ("crawl_website", "fetch_js_content", "security_headers_check"):
        return {
            "type": "object",
            "properties": {"url": {"type": "string"}, "max_pages": {"type": "integer"}},
            "required": ["url"],
            "additionalProperties": True,
        }
    return schema


def _output_schema(name: str) -> dict[str, Any]:
    common = {
        "ok": {"type": "boolean"},
        "summary": {"type": "string"},
        "error": {"type": "string"},
        "evidence_ids": {"type": "array", "items": {"type": "string"}},
    }
    if name in ("http_request", "sandbox_http", "raw_http", "crawl_website"):
        props = {**common, "status": {"type": "integer"},
                 "headers": {"type": "object"}, "body_preview": {"type": "string"},
                 "url": {"type": "string"}}
    elif name in ("session_create", "session_switch", "credential_use"):
        props = {**common, "session_id": {"type": "string"},
                 "cookies": {"type": "object"}}
    elif name in ("finding_create", "attack_chain_build"):
        props = {**common, "finding_id": {"type": "string"}}
    elif name in ("decode_jwt", "decode_base64", "decode_html", "decode_js_strings",
                  "url_decode", "url_encode", "hash_text", "hash_file"):
        props = {**common, "value": {"type": "string"}}
    else:
        props = common
    return {"type": "object", "properties": props, "additionalProperties": True}


def _evidence_types(domains: tuple[str, ...], name: str) -> list[str]:
    if name.startswith("browser") or "browser" in name:
        return ["har", "js", "console", "screenshot", "dom"]
    if "http" in name or "web" in domains:
        return ["http_exchange"]
    if "ctf" in domains:
        return ["ctf_attachment", "ctf_submit"]
    if "binary" in domains or "forensics" in domains:
        return ["file", "hash", "timeline"]
    if "crypto" in domains:
        return ["computation"]
    return ["tool_result"]
