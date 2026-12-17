"""Canonical JSON schemas for every registered tool.

The tool modules already own their function schemas. This module aggregates
them once and gives ToolManifest a stable lookup instead of forcing every
caller to know which domain module owns a tool.
"""
from __future__ import annotations

from functools import lru_cache
from typing import Any


@lru_cache(maxsize=1)
def schema_map() -> dict[str, dict[str, Any]]:
    from app.agent.utility_tools import UTILITY_TOOL_SCHEMAS
    from app.agent.ctf_tools import CTF_TOOL_SCHEMAS
    from app.agent.web_tools import WEB_TOOL_SCHEMAS
    from app.agent.binary_tools import BINARY_TOOL_SCHEMAS
    from app.agent.forensics_tools import FORENSICS_TOOL_SCHEMAS
    from app.agent.cloud_tools import CLOUD_TOOL_SCHEMAS
    from app.agent.crypto_tools import CRYPTO_TOOL_SCHEMAS
    from app.agent.network_tools import NETWORK_TOOL_SCHEMAS
    from app.agent.web3_tools import WEB3_TOOL_SCHEMAS
    from app.agent.ics_tools import ICS_TOOL_SCHEMAS
    from app.agent.ad_endpoint_tools import AD_TOOL_SCHEMAS, ENDPOINT_TOOL_SCHEMAS
    from app.agent.privacy_tools import PRIVACY_TOOL_SCHEMAS
    from app.agent.tools import ALL_TOOLS

    groups = (
        UTILITY_TOOL_SCHEMAS, CTF_TOOL_SCHEMAS, WEB_TOOL_SCHEMAS,
        BINARY_TOOL_SCHEMAS, FORENSICS_TOOL_SCHEMAS, CLOUD_TOOL_SCHEMAS,
        CRYPTO_TOOL_SCHEMAS, NETWORK_TOOL_SCHEMAS, WEB3_TOOL_SCHEMAS,
        ICS_TOOL_SCHEMAS, AD_TOOL_SCHEMAS, ENDPOINT_TOOL_SCHEMAS,
        PRIVACY_TOOL_SCHEMAS, ALL_TOOLS,
    )
    out: dict[str, dict[str, Any]] = {}
    for group in groups:
        for item in group:
            fn = item.get("function") if isinstance(item, dict) else None
            if not fn or not fn.get("name"):
                continue
            params = fn.get("parameters") or {"type": "object", "additionalProperties": True}
            out[str(fn["name"])] = params
    # AI-native task/session facilities are part of the same kernel catalogue.
    from app.runtime.agent_builtin_tools import AGENT_BUILTIN_SCHEMAS

    for name, params in AGENT_BUILTIN_SCHEMAS.items():
        out.setdefault(name, params)
    return out


def input_schema(name: str) -> dict[str, Any]:
    return schema_map().get(name) or {"type": "object", "additionalProperties": True}
