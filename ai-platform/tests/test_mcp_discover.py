"""A1-11 regression suite: MCP tool discovery/cache + HTTP routes."""
from __future__ import annotations

import importlib

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.mcp.discover import (
    MCPToolCache,
    discover_server_tools,
    get_tool_cache,
    list_cached_tools,
    set_tool_cache,
)

ENTRY = {"name": "demo", "command": ["python", "-m", "demo_mcp"], "env": {},
         "timeout": 5.0}


class _FakeClient:
    def __init__(self, tools, calls, fail=False):
        self.tools = tools
        self.calls = calls
        self.fail = fail

    def __enter__(self):
        self.calls.append("enter")
        return self

    def __exit__(self, *args):
        return False

    def initialize(self):
        self.calls.append("initialize")
        return {"protocolVersion": "x"}

    def list_tools(self):
        self.calls.append("list_tools")
        if self.fail:
            raise RuntimeError("server exploded")
        return self.tools


def _cache(tmp_path, now):
    return MCPToolCache(path=tmp_path / "tools.json", clock=lambda: now[0])


def test_discover_normalizes_and_caches(tmp_path):
    now = [1000.0]
    cache = _cache(tmp_path, now)
    calls = []

    def factory(_entry):
        return _FakeClient([
            {"name": "scan", "description": "SCAN", "inputSchema": {"type": "object"}},
            {"name": "", "description": "skip"},
            "bad",
        ], calls)

    first = discover_server_tools("demo", cache=cache, catalog_entry=ENTRY,
                                  client_factory=factory, now=1000.0)
    assert first["ok"] is True and first["cached"] is False
    assert first["count"] == 1 and first["tools"][0] == {
        "name": "scan", "description": "SCAN", "input_schema": {"type": "object"}}
    assert calls == ["enter", "initialize", "list_tools"]

    # 缓存命中：不再调用 client_factory
    def boom(_entry):
        raise AssertionError("cache hit should not connect")

    second = discover_server_tools("demo", cache=cache, catalog_entry=ENTRY,
                                   client_factory=boom)
    assert second["cached"] is True and second["tools"][0]["name"] == "scan"
    # 强制刷新会重新连接
    third = discover_server_tools("demo", cache=cache, catalog_entry=ENTRY,
                                  client_factory=factory, force=True)
    assert third["cached"] is False and len(calls) == 6
    rows = list_cached_tools(cache=cache)
    assert len(rows) == 1 and rows[0]["server"] == "demo" and rows[0]["ok"] is True


def test_discover_error_is_cached_with_short_ttl(tmp_path):
    now = [1000.0]
    cache = _cache(tmp_path, now)
    calls = []

    def factory(_entry):
        return _FakeClient([], calls, fail=True)

    bad = discover_server_tools("demo", cache=cache, catalog_entry=ENTRY,
                                client_factory=factory, now=1000.0)
    assert bad["ok"] is False and "RuntimeError" in bad["error"] and bad["count"] == 0
    assert bad["cached"] is False
    cached = discover_server_tools("demo", cache=cache, catalog_entry=ENTRY,
                                   client_factory=factory, now=1030.0)
    assert cached["cached"] is True and cached["ok"] is False
    # 超过 60s 错误 TTL 后会重试
    retried = discover_server_tools("demo", cache=cache, catalog_entry=ENTRY,
                                    client_factory=factory, now=1061.0)
    assert retried["cached"] is False and len(calls) == 6


def test_unknown_server_not_cached(tmp_path):
    cache = _cache(tmp_path, [1000.0])
    res = discover_server_tools("nope", cache=cache, catalog_entry=None)
    assert res["ok"] is False and res["error"] == "unknown MCP server"
    assert cache.get("nope") is None


def test_http_mcp_tools_routes(monkeypatch):
    api = importlib.import_module("app.routers.mcp_tools_api")
    seen = []

    def fake_discover(server, *, force=False):
        seen.append((server, force))
        if server == "nope":
            return {"server": server, "ok": False, "error": "unknown MCP server",
                    "tools": [], "count": 0, "cached": False}
        return {"server": server, "ok": True, "error": "", "tools": [{"name": "scan"}],
                "count": 1, "cached": not force, "fetched_at": 1.0}

    monkeypatch.setattr(api, "discover_server_tools", fake_discover)
    monkeypatch.setattr(api, "list_cached_tools", lambda: [
        {"server": "demo", "tools": [{"name": "scan"}], "count": 1, "ok": True,
         "error": "", "fetched_at": 1.0}])
    app = FastAPI()
    app.include_router(api.router)
    client = TestClient(app)
    got = client.get("/api/v1/mcp/demo/tools")
    assert got.status_code == 200 and got.json()["tools"][0]["name"] == "scan"
    refreshed = client.post("/api/v1/mcp/demo/refresh")
    assert refreshed.status_code == 200 and refreshed.json()["cached"] is False
    assert seen == [("demo", False), ("demo", True)]
    assert client.get("/api/v1/mcp/nope/tools").status_code == 404
    cache_view = client.get("/api/v1/mcp/tools-cache")
    assert cache_view.status_code == 200 and cache_view.json()["count"] == 1


def test_singleton_cache_injection(tmp_path):
    cache = _cache(tmp_path, [1000.0])
    old = set_tool_cache(cache)
    try:
        assert get_tool_cache() is cache
    finally:
        set_tool_cache(old)
