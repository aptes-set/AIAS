"""A1-11：MCP server tool 发现/缓存 HTTP 面（ARTEX ``pgMCPTools`` / refresh）。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from app.mcp.discover import discover_server_tools, list_cached_tools

router = APIRouter(prefix="/api/v1", tags=["mcp-tools"])


def _discover(server_name: str, *, force: bool) -> dict[str, Any]:
    result = discover_server_tools(server_name, force=force)
    if result.get("error") == "unknown MCP server":
        raise HTTPException(status_code=404, detail=f"MCP server not found: {server_name}")
    return result


@router.get("/mcp/{server_name}/tools", summary="读取 MCP server 的 tools（可 ?refresh=true）")
def get_mcp_tools(server_name: str, refresh: bool = False) -> dict[str, Any]:
    return _discover(server_name, force=bool(refresh))


@router.post("/mcp/{server_name}/refresh", summary="强制刷新 MCP server tools 缓存")
def refresh_mcp_tools(server_name: str) -> dict[str, Any]:
    return _discover(server_name, force=True)


@router.get("/mcp/tools-cache", summary="所有已缓存 MCP server 的 tools")
def get_mcp_tool_cache() -> dict[str, Any]:
    rows = list_cached_tools()
    return {"servers": rows, "count": len(rows)}


__all__ = ["router"]
