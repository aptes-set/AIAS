"""AI 资产读取路径：UUID 任务 → TaskIdAlias → 进程 AssetGraph 统一视图。

覆盖：
- task_graph_key 逐字镜像 Java TaskIdAlias（UUID 取前 15 个 hex）；
- ``upsert_and_enrich`` / traffic / pivot 写入的资产在 ``asset_graph_get`` 可见；
- 另一个 UUID 任务看不到；
- 进程视图为空时回退后端旧 pivot 图并导入（只带 session 引用，不带 secret）；
- 返回的 credentials / params 不含明文 password / token。
"""
from __future__ import annotations

import json

import pytest

from app.agent.pivot_tools import PIVOT_HANDLERS
from app.runtime import asset_service, pivot
from app.runtime.asset_graph import AssetGraph
from app.runtime.task_identity import resolve_task_key, task_graph_key
from app.traffic.traffic_extract import EndpointCandidate
from app.traffic.traffic_extract import upsert_endpoint as traffic_upsert_endpoint

UUID_A = "123e4567-e89b-12d3-a456-426614174000"
UUID_B = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"


@pytest.fixture(autouse=True)
def _isolated_process_graph():
    previous = asset_service.set_asset_graph(AssetGraph())
    try:
        yield
    finally:
        asset_service.set_asset_graph(previous)


def _handler():
    return PIVOT_HANDLERS["asset_graph_get"]


# ------------------------------------------------------------------ 任务身份别名

def test_task_graph_key_mirrors_java_task_id_alias():
    # 纯数字字符串 → 十进制 Long
    assert task_graph_key("42") == 42
    assert task_graph_key("0") == 0
    assert task_graph_key(42) == 42
    assert task_graph_key("9223372036854775807") == 2**63 - 1
    assert task_graph_key("9223372036854775808") is None  # Long 溢出
    # Java rule：UUID 去掉 '-' 后取前 15 个 hex，按 16 进制解析（不是 UUID.int）
    assert task_graph_key(UUID_A) == int("123e4567e89b12d", 16)
    assert task_graph_key(UUID_A.upper()) == int("123E4567E89B12D", 16)
    assert task_graph_key("abcdef012345678") == int("abcdef012345678", 16)
    # 非法 / 长度不足 / 带空白（Java 侧不 trim）→ None
    assert task_graph_key("abcdef01234567") is None  # 仅 14 个 hex
    assert task_graph_key("task-a") is None
    assert task_graph_key(" 42 ") is None
    assert task_graph_key("") is None
    assert task_graph_key(None) is None
    # 显式整数键优先
    assert resolve_task_key("task-a", asset_key=7) == 7
    assert resolve_task_key("42") == 42
    assert resolve_task_key("task-a") is None


# ------------------------------------------------------------------ 统一视图可见性

@pytest.mark.asyncio
async def test_uuid_task_asset_from_upsert_and_enrich_is_visible(monkeypatch):
    alias = task_graph_key(UUID_A)
    created = asset_service.upsert_and_enrich(
        asset_type="http_service", url="http://api.alpha.test:8080/login",
        status_code=200, page_title="Login", task_id=alias, enrich=False)

    async def _must_not_read_backend(*args, **kwargs):
        raise AssertionError("进程任务视图非空时不应读后端旧图")

    monkeypatch.setattr(pivot, "read_asset_graph", _must_not_read_backend)
    result = await _handler()({}, user_id=1, task_id=UUID_A)

    assert result["ok"] is True
    assert result["source"] == "process"
    assert result["task_id"] == UUID_A
    for key in ("ok", "task_id", "version", "updated_at", "hosts", "edges",
                "host_count", "service_count", "credential_count"):
        assert key in result
    assert {host["host"] for host in result["hosts"]} >= {"api.alpha.test"}
    services = [service for host in result["hosts"] for service in host["services"]]
    assert any(service["port"] == 8080 and service["protocol"] == "http"
               and service["last_status"] == 200 for service in services)
    assert any(asset["type"] == "http_service"
               and asset["url"] == "http://api.alpha.test:8080/login"
               and asset["task_ids"] == [alias] for asset in result["assets"])
    assert created["asset_id"] in result["asset_ids"]
    assert result["host_count"] >= 1 and result["service_count"] >= 1


@pytest.mark.asyncio
async def test_other_uuid_task_cannot_see_assets(monkeypatch):
    alias_a = task_graph_key(UUID_A)
    asset_service.upsert_and_enrich(
        asset_type="http_service", url="http://only.alpha.test/",
        task_id=alias_a, enrich=False)

    async def _empty_legacy(task_id, user_id=0):
        return {"task_id": task_id, "version": 0, "updated_at": "", "hosts": [], "edges": []}

    monkeypatch.setattr(pivot, "read_asset_graph", _empty_legacy)
    result = await _handler()({}, task_id=UUID_B)

    assert result["ok"] is True
    assert result["hosts"] == [] and result["assets"] == []
    assert result["host_count"] == 0 and result["service_count"] == 0
    assert result["credential_count"] == 0
    assert "only.alpha.test" not in json.dumps(result, ensure_ascii=False)

    direct = asset_service.get_task_asset_view(UUID_B)
    assert direct["assets"] == [] and direct["task_key"] == task_graph_key(UUID_B)

    # 显式整数键可以定位旧数值任务命名空间里的同一批资产
    explicit = asset_service.get_task_asset_view("unmappable-task", asset_key=alias_a)
    assert any(asset["type"] == "http_service" and "only.alpha.test" in asset["url"]
               for asset in explicit["assets"])


@pytest.mark.asyncio
async def test_traffic_style_endpoint_upsert_is_visible(monkeypatch):
    alias = task_graph_key(UUID_A)
    candidate = EndpointCandidate(method="GET", scheme="http", host="traffic.alpha.test",
                                  port=80, path="/api/users/{id}")
    asset_id = traffic_upsert_endpoint(
        asset_service.get_asset_graph(), candidate, task_id=alias,
        enrich_callback=lambda *_a, **_k: None)
    assert asset_id > 0

    async def _must_not_read_backend(*args, **kwargs):
        raise AssertionError("traffic 端点写进程图后，asset_graph_get 不应回退后端")

    monkeypatch.setattr(pivot, "read_asset_graph", _must_not_read_backend)
    result = await _handler()({}, task_id=UUID_A)

    endpoints = [asset for asset in result["assets"] if asset["type"] == "endpoint"]
    assert endpoints
    endpoint = endpoints[0]
    assert endpoint["url"] == "http://traffic.alpha.test/api/users/{id}"
    assert endpoint["method"] == "GET"
    assert endpoint["src"]["tool"] == "traffic"
    assert asset_id in result["asset_ids"]
    assert any(host["host"] == "traffic.alpha.test" for host in result["hosts"])


# ------------------------------------------------------------------ 旧图导入 / 安全

@pytest.mark.asyncio
async def test_legacy_backend_graph_is_imported_without_secrets(monkeypatch):
    alias = task_graph_key(UUID_A)
    legacy = {
        "task_id": UUID_A, "version": 7, "updated_at": "2026-12-15T00:00:00",
        "hosts": [{
            "host": "legacy.internal", "first_seen": "2026-12-15T00:00:00",
            "last_seen": "2026-12-15T00:01:00",
            "services": [{
                "id": "8443/https", "port": 8443, "protocol": "https",
                "last_status": 204, "sample_url": "https://legacy.internal:8443/admin",
                "channel_id": "ch-legacy",
            }],
            "credentials": [{
                "session_id": "sess-legacy", "label": "admin", "role_tag": "admin",
                "active": True, "password": "leak-pass", "token": "leak-token",
                "cookie": "sid=leak-cookie",
            }],
        }],
        "edges": [{"from": "host:legacy.internal",
                   "to": "service:legacy.internal:8443/https", "type": "host_service"}],
    }
    calls = {"n": 0}

    async def _read(task_id, user_id=0):
        calls["n"] += 1
        return legacy

    monkeypatch.setattr(pivot, "read_asset_graph", _read)
    first = await _handler()({}, user_id=7, task_id=UUID_A)

    assert first["ok"] is True
    assert first["source"] == "process" and first["imported"] is True
    assert first["host_count"] == 1 and first["service_count"] == 1
    assert first["credential_count"] == 1
    host = first["hosts"][0]
    assert host["host"] == "legacy.internal"
    service = host["services"][0]
    assert service["id"] == "8443/https" and service["port"] == 8443
    assert service["protocol"] == "https" and service["last_status"] == 204
    assert service["sample_url"] == "https://legacy.internal:8443/admin"
    assert service["channel_id"] == "ch-legacy"
    cred = host["credentials"][0]
    assert cred["session_id"] == "sess-legacy"
    assert cred["label"] == "admin" and cred["role_tag"] == "admin"
    assert cred["active"] is True

    text = json.dumps(first, ensure_ascii=False)
    graph_text = json.dumps(asset_service.get_asset_graph().to_dict(), ensure_ascii=False)
    for secret in ("leak-pass", "leak-token", "sid=leak-cookie"):
        assert secret not in text, f"返回里泄漏了 {secret}"
        assert secret not in graph_text, f"导入进程图时写入了 {secret}"

    task_assets = [asset for asset in asset_service.get_asset_graph().iter_assets()
                   if alias in asset.task_ids]
    imported_services = [asset for asset in task_assets
                         if asset.type == "http_service"
                         and asset.src.get("tool") == "pivot"
                         and asset.src.get("legacy") is True]
    assert imported_services, "legacy 节点必须以 tool=pivot / legacy 来源进进程图"

    async def _must_not_reread(*args, **kwargs):
        raise AssertionError("导入后再次读取应命中进程图，而不是后端")

    monkeypatch.setattr(pivot, "read_asset_graph", _must_not_reread)
    second = await _handler()({}, task_id=UUID_A)
    assert second["ok"] is True and second["source"] == "process"
    assert second["imported"] is False
    assert second["hosts"][0]["host"] == "legacy.internal"
    assert calls["n"] == 1


@pytest.mark.asyncio
async def test_process_credentials_and_params_never_return_raw_secrets(monkeypatch):
    alias = task_graph_key(UUID_A)
    graph = asset_service.get_asset_graph()
    graph.upsert_http_service(
        "http://auth.alpha.test/login",
        auth=[{"type": "form", "username": "alice", "password": "TopSecretPass!",
               "token": "raw-token-xyz", "description": "login form"}],
        task_id=alias, src={"tool": "enrich", "stage": "test"})
    graph.upsert_endpoint(
        "http://auth.alpha.test/login", "POST",
        params=[{"location": "body-form", "name": "password", "value": "ParamSecret!"},
                {"location": "query", "name": "next", "value": "/home"}],
        task_id=alias, src={"tool": "traffic"})

    async def _must_not_read_backend(*args, **kwargs):
        raise AssertionError("进程任务视图非空")

    monkeypatch.setattr(pivot, "read_asset_graph", _must_not_read_backend)
    result = await _handler()({}, task_id=UUID_A)
    text = json.dumps(result, ensure_ascii=False)
    for secret in ("TopSecretPass!", "raw-token-xyz", "ParamSecret!"):
        assert secret not in text, f"返回里泄漏了 {secret}"

    host = next(host for host in result["hosts"] if host["host"] == "auth.alpha.test")
    cred = next(item for item in host["credentials"] if item.get("type") == "form")
    assert cred["username"] == "alice"
    assert cred["has_password"] is True and cred["has_token"] is True
    assert "password" not in cred and "token" not in cred

    endpoint = next(asset for asset in result["assets"] if asset["type"] == "endpoint")
    password_param = next(param for param in endpoint["params"]
                          if param["name"] == "password")
    assert password_param["value"] == "***REDACTED***"


# ------------------------------------------------------------------ pivot 成功写路径

@pytest.mark.asyncio
async def test_pivot_success_syncs_node_into_process_graph(monkeypatch):
    alias = task_graph_key(UUID_A)

    async def fake_session(task_id, session_id, user_id=0):
        return {"id": session_id, "label": "reader", "role_tag": "user",
                "cookies": {"labsess": "abc"}, "headers": {}}

    async def fake_scope(task_id, user_id=0):
        return {"allow_hosts": ["edge", "inner"], "allow_ports": [18080, 18081],
                "roe": {"active": True, "code": "active", "engagement_id": 1,
                        "status": "active", "reason": "ok"}}

    written: list[tuple] = []

    async def fake_write(task_id, node, user_id=0):
        written.append((task_id, dict(node)))
        return {"task_id": task_id, "hosts": [{"host": node["host"]}]}

    class _Response:
        status_code = 200
        text = json.dumps({"ok": True, "target": "http://inner:18081", "status": 200,
                           "length": 2, "body": "ok"})

        def json(self):
            return json.loads(self.text)

    class _Client:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def request(self, method, url, headers=None, cookies=None, **kwargs):
            return _Response()

    monkeypatch.setattr(pivot, "fetch_auth_session", fake_session)
    monkeypatch.setattr(pivot, "fetch_task_scope", fake_scope)
    monkeypatch.setattr(pivot, "write_asset_node", fake_write)
    monkeypatch.setattr(pivot.httpx, "AsyncClient", _Client)
    monkeypatch.setenv("ALLOW_INTERNAL_TARGETS", "1")
    try:
        opened = await pivot.open_channel(
            task_id=UUID_A, session_id="s1",
            entry_url="http://edge:18080/proxy", target="http://inner:18081")
        assert opened["ok"] is True
        ran = await pivot.exec_channel(task_id=UUID_A,
                                       channel_id=opened["channel_id"], path="/internal")
    finally:
        pivot.reset_channels()

    assert ran["ok"] is True
    assert written and written[0][1]["host"] == "inner"
    assert written[0][1]["port"] == 18081
    assert written[0][1]["sessionId"] == "s1"

    async def _must_not_read_backend(*args, **kwargs):
        raise AssertionError("pivot 节点已同步进进程图，不应再读后端")

    monkeypatch.setattr(pivot, "read_asset_graph", _must_not_read_backend)
    result = await _handler()({}, task_id=UUID_A)
    assert result["ok"] is True and result["source"] == "process"
    host = next(host for host in result["hosts"] if host["host"] == "inner")
    service = host["services"][0]
    assert service["port"] == 18081 and service["protocol"] == "http"
    assert service["sample_url"] == "http://inner:18081/internal"
    assert any(cred.get("session_id") == "s1" for cred in host["credentials"])
    task_assets = [asset for asset in asset_service.get_asset_graph().iter_assets()
                   if alias in asset.task_ids]
    assert any(asset.type == "http_service" and asset.src.get("tool") == "pivot"
               for asset in task_assets)
