"""Canonical core tool names for the production runtime.

The legacy agent planner was archived to ``reference/legacy/planner.py``;
its ``CORE_TOOL_NAMES`` moved here so ``runtime/executor`` and ``tool_router``
no longer import a retired module.
"""
from __future__ import annotations

CORE_TOOL_NAMES: frozenset[str] = frozenset({
    "tool_search", "browser_capture", "crawl_website", "fetch_js_content",
    "http_request", "execute_code", "decode_js_strings", "decode_base64",
    "analyze_js", "analyze_crypto", "analyze_dataflow", "analyze_dev_mindset",
    "analyze_psychology", "evidence_get", "search_knowledge",
    "cve_search", "cve_get", "cpe_search", "kev_lookup", "epss_lookup",
    "web_search", "advisory_search", "exploit_search", "community_search",
    "tree_update",
    "attack_chain_build", "finding_create",
    "session_create", "session_switch", "mutate_compare",
    "ctf_login", "ctf_list_challenges", "ctf_download_attachment",
    "ctf_submit_flag", "ctf_dasctf_submit",
    "oob_probe", "oob_poll",
    "graphql_schema_dump", "jwt_inspect", "jwt_forge", "oauth_flow_map",
    "js_api_extract",
})

__all__ = ["CORE_TOOL_NAMES"]
