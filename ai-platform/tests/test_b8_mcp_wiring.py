"""B8-01 regression suite: MCP layers/routes wiring audit."""
from __future__ import annotations

from app.mcp import catalog, gate, policy, state
from app.mcp.client import StdioMcpClient
from app.mcp.discover import MCPToolCache
from app.routers import mcp_tools_api


def test_mcp_layer_public_api():
    assert callable(catalog.load_catalog)
    assert callable(catalog.as_servers)
    assert callable(gate.decide_start)
    assert callable(gate.decide_call)
    assert gate.Decision is not None
    assert policy.ToolPolicy is not None
    assert callable(state.enable) and callable(state.disable)
    assert StdioMcpClient is not None
    assert MCPToolCache is not None


def test_mcp_http_routes_present():
    paths = {getattr(route, "path", "") for route in mcp_tools_api.router.routes}
    assert any("/api/v1/mcp" in path for path in paths)
    assert any("tools" in path for path in paths)
