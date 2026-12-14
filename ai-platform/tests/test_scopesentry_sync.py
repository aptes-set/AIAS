"""A9 ScopeSentry 同步（``app.scopesentry`` + ``app.routers.scopesentry_api``）真实行为测试。

**不 mock 被测对象本身**：

* 客户端用 ``httpx.MockTransport`` 打真实 ``ScopeSentryClient``——真的发 JSON-RPC、
  真的拼 ``content[].text``、真的处理 ``isError`` / SSE / HTTP 错误；
* 服务只替换**外部依赖**（假 MCP 客户端 + 记录型资产 sink），分页、去重、
  ``MAX_PER_TYPE`` 截断、字段映射、错误隔离、公司创建全部走真实代码；
* 路由用 FastAPI + TestClient，注入的仍是同一个真服务，只是外部依赖是假的。

断言对应用务书：分页到短页停（两次 ``list_assets``）、同次同步去重、subdomain /
app / service 映射、单类型上限截断写 warning、company 创建与失败降级、单条资产
失败进 errors 不中断、status 脱敏与探活、datasource 保存保留旧值、projects/tasks
解析、5 条路由的 200/400/502。
"""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import scopesentry as ss
from app.routers import scopesentry_api as api
from app.scopesentry import (
    MAX_PER_TYPE,
    DataSourceStore,
    JsonDataSourceStore,
    MemoryDataSourceStore,
    ScopeSentryClient,
    ScopeSentryConfigError,
    ScopeSentryError,
    ScopeSentryProtocolError,
    ScopeSentryRequestError,
    ScopeSentryRpcError,
    ScopeSentryService,
    ScopeSentryToolError,
    ScopeSentryTransportError,
    SyncRequest,
)

BASE_URL = "http://scopesentry.test/mcp"
API_KEY = "ssk_a9_fixture_key"


# --------------------------------------------------------------------------- 工具


def run(coro):
    """同步测试里跑一个协程（不依赖 pytest-asyncio 的 mode 配置）。"""
    return asyncio.run(coro)


async def _with_client(handler, fn, *, api_key: str = API_KEY):
    """用 MockTransport 起一个真客户端，跑完 fn 后关掉。"""
    client = ScopeSentryClient(BASE_URL, api_key,
                               transport=httpx.MockTransport(handler), timeout=5)
    try:
        return await fn(client)
    finally:
        await client.aclose()


class FakeScopeSentry:
    """假 MCP 客户端：只实现 service 用到的三件事（call_tool_json / list_tools / aclose）。

    分页数据按 ``assets[asset_type] = [第1页, 第2页, ...]`` 给；越界页返回空 list
    （正好模拟"拉到空页停"）。
    """

    def __init__(self, *, assets=None, projects=None, tasks=None, tools=None,
                 project_meta=None, fail_types=None, fail_tools=None):
        self.assets = {key: [list(page) for page in pages]
                       for key, pages in (assets or {}).items()}
        self.projects = {"result": {"All": []}, "tag": {}} if projects is None else projects
        self.tasks = {"list": []} if tasks is None else tasks
        self.tools = list(tools or ["list_assets", "get_project", "list_tasks"])
        self.project_meta = dict(project_meta or {})
        self.fail_types = dict(fail_types or {})   # asset_type -> 异常
        self.fail_tools = dict(fail_tools or {})   # tool -> 异常
        self.calls: list[tuple[str, dict]] = []
        self.closed = 0

    def calls_of(self, tool: str) -> list[dict]:
        return [args for name, args in self.calls if name == tool]

    async def call_tool_json(self, name: str, arguments=None):
        args = dict(arguments or {})
        self.calls.append((name, args))
        if name in self.fail_tools:
            raise self.fail_tools[name]
        if name == "list_assets":
            asset_type = args.get("asset_type")
            if asset_type in self.fail_types:
                raise self.fail_types[asset_type]
            pages = self.assets.get(asset_type) or []
            index = int(args.get("pageIndex") or 1) - 1
            rows = pages[index] if 0 <= index < len(pages) else []
            return {"list": rows}
        if name == "list_projects_data":
            return self.projects
        if name == "list_tasks":
            return self.tasks
        if name == "get_project":
            target = args.get("id") or args.get("project")
            if target not in self.project_meta:
                raise ScopeSentryToolError(f"get_project {target} 失败")
            return self.project_meta[target]
        raise AssertionError(f"未预期的工具调用: {name}")

    async def list_tools(self):
        if "tools/list" in self.fail_tools:
            raise self.fail_tools["tools/list"]
        return list(self.tools)

    async def aclose(self):
        self.closed += 1


class RecordingSink:
    """记录型资产 sink：``upsert_asset`` 真收集 kwargs，``upsert_company`` 真收集公司。"""

    def __init__(self, *, fail_on=None):
        self._fail_on = fail_on
        self.assets: list[dict] = []
        self.companies: list[tuple[str, list[str]]] = []

    def upsert_asset(self, **kwargs):
        if self._fail_on is not None and self._fail_on(kwargs):
            raise RuntimeError(f"资产写入被拒: {kwargs.get('domain') or kwargs.get('url')}")
        self.assets.append(kwargs)
        return len(self.assets)

    def upsert_company(self, name, *, domains=(), task_id=None):
        self.companies.append((name, list(domains)))
        return len(self.companies)

    def of_type(self, asset_type: str) -> list[dict]:
        return [item for item in self.assets if item.get("asset_type") == asset_type]


def configured_store(**overrides) -> MemoryDataSourceStore:
    config = {"url": BASE_URL, "api_key": API_KEY, "enabled": True}
    config.update(overrides)
    return MemoryDataSourceStore(config)


def make_service(fake, sink=None, *, store=None, company_sink=None, max_per_type=None):
    return ScopeSentryService(
        store=configured_store() if store is None else store,
        client_factory=lambda config: fake,
        asset_sink=RecordingSink() if sink is None else sink,
        company_sink=company_sink,
        max_per_type=max_per_type,
    )


def sub_row(host, *, record_type="A", values=("1.2.3.4",), ips=()):
    return {"host": host, "type": record_type, "value": list(values), "ip": list(ips)}


# --------------------------------------------------------------------- 1. 客户端


def test_client_sends_jsonrpc_with_x_api_key_and_joins_text_blocks():
    """``tools/call`` 走 JSON-RPC + ``X-API-Key``；``content`` 的 text 块拼接后解析。"""
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))
        seen["path"] = request.url.path
        seen["api_key"] = request.headers.get("X-API-Key")
        seen["method"] = payload["method"]
        seen["name"] = payload["params"]["name"]
        seen["arguments"] = payload["params"]["arguments"]
        # 真实 ScopeSentry 会把结果拆成多个 text 块
        return httpx.Response(200, json={
            "jsonrpc": "2.0",
            "id": payload["id"],
            "result": {"content": [
                {"type": "text", "text": '{"list": ['},
                {"type": "text", "text": '{"host": "a.example.com"}], "total": 1}'},
            ]},
        })

    async def call(client):
        return await client.call_tool_json("list_assets",
                                           {"asset_type": "subdomain", "pageIndex": 1})

    parsed = run(_with_client(handler, call))

    assert parsed == {"list": [{"host": "a.example.com"}], "total": 1}
    assert seen == {
        "path": "/mcp",
        "api_key": API_KEY,
        "method": "tools/call",
        "name": "list_assets",
        "arguments": {"asset_type": "subdomain", "pageIndex": 1},
    }


def test_client_is_error_becomes_tool_error():
    """``isError: true`` → :class:`ScopeSentryToolError`，错误文本带出来。"""

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))
        return httpx.Response(200, json={
            "jsonrpc": "2.0", "id": payload["id"],
            "result": {"isError": True,
                       "content": [{"type": "text", "text": "project not found"}]},
        })

    async def call(client):
        return await client.call_tool("list_assets", {"asset_type": "subdomain"})

    with pytest.raises(ScopeSentryToolError) as excinfo:
        run(_with_client(handler, call))
    assert "list_assets" in str(excinfo.value)
    assert "project not found" in str(excinfo.value)


def test_client_parses_sse_frames():
    """SSE 应答：从 ``data:`` 帧里挑 id 匹配的 JSON-RPC 结果（忽略通知帧）。"""

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))
        answer = {"jsonrpc": "2.0", "id": payload["id"],
                  "result": {"content": [{"type": "text", "text": '{"list": []}'}]}}
        body = ("event: message\n"
                'data: {"jsonrpc": "2.0", "method": "notifications/progress"}\n\n'
                "event: message\n"
                f"data: {json.dumps(answer)}\n\n")
        return httpx.Response(200, headers={"content-type": "text/event-stream"},
                              text=body)

    async def call(client):
        return await client.call_tool_json("list_tasks", {})

    assert run(_with_client(handler, call)) == {"list": []}


def test_client_maps_http_and_rpc_errors():
    """HTTP 5xx → 传输异常；JSON-RPC ``error`` → RPC 异常；非 JSON → 协议异常。"""

    def http_500(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="upstream boom")

    def rpc_error(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": payload["id"],
                                         "error": {"code": -32601, "message": "nope"}})

    def html_error(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "text/html"},
                              text="<html>login</html>")

    async def call_tool(client):
        return await client.call_tool_json("list_assets", {})

    with pytest.raises(ScopeSentryTransportError):
        run(_with_client(http_500, call_tool))
    with pytest.raises(ScopeSentryRpcError):
        run(_with_client(rpc_error, call_tool))
    with pytest.raises(ScopeSentryProtocolError):
        run(_with_client(html_error, call_tool))


def test_client_requires_url():
    """没有 url 时客户端自己就拒（不产生半个请求）。"""
    client = ScopeSentryClient("", API_KEY)

    async def call():
        return await client.call_tool_json("list_assets", {})

    with pytest.raises(ScopeSentryConfigError):
        run(call())


# --------------------------------------------------------------------- 2. 配置存储


def test_json_store_is_atomic_and_tolerates_bad_file(tmp_path):
    """JSON 存储：原子写（无残留临时文件）、坏文件读成空、非法路径不炸进程。"""
    path = tmp_path / "nested" / "scopesentry.json"
    store = JsonDataSourceStore(path)
    assert isinstance(store, DataSourceStore)
    assert store.load() == {}

    saved = store.save({"url": BASE_URL, "api_key": API_KEY, "enabled": True,
                        "tools": ["list_assets"]})
    assert saved["url"] == BASE_URL and saved["enabled"] is True
    assert json.loads(path.read_text(encoding="utf-8"))["api_key"] == API_KEY
    assert store.load()["tools"] == ["list_assets"]
    assert not list(path.parent.glob(".scopesentry.*")), "原子写不能留下临时文件"

    path.write_text("{ half json", encoding="utf-8")
    assert store.load() == {}

    path.write_text('["not", "an", "object"]', encoding="utf-8")
    assert store.load() == {}

    merged = store.update({"url": BASE_URL})
    assert merged["url"] == BASE_URL
    assert merged["enabled"] is False, "缺 api key 时不能算已启用"


# --------------------------------------------------------------------- 3. status


def test_status_redacts_api_key_and_probes_tools():
    """status 探活拿工具清单，但**绝不**回明文 api key。"""
    fake = FakeScopeSentry(tools=["list_assets", "list_projects_data"])
    store = configured_store()
    service = make_service(fake, store=store)

    payload = run(service.status())

    assert payload["exists"] is True
    assert payload["configured"] is True
    assert payload["enabled"] is True
    assert payload["reachable"] is True
    assert payload["tools"] == ["list_assets", "list_projects_data"]
    assert payload["url"] == BASE_URL
    assert payload["api_key_set"] is True
    assert API_KEY not in json.dumps(payload, ensure_ascii=False), "status 泄漏了 API key"
    assert "api_key" not in payload, "status 不该有 api_key 字段"
    # 探活成功后工具清单被缓存回 store（前端状态卡片下次不用再探）
    assert store.load()["tools"] == ["list_assets", "list_projects_data"]
    assert fake.closed == 1


def test_status_without_config_is_safe():
    """没有配置：exists/configured/enabled/reachable 全 False，且不建客户端。"""

    def boom(config):
        raise AssertionError("没配数据源不该建客户端")

    service = ScopeSentryService(store=MemoryDataSourceStore(),
                                 client_factory=boom, asset_sink=RecordingSink())
    payload = run(service.status())

    assert payload == {"exists": False, "configured": False, "enabled": False,
                       "reachable": False, "tools": [], "url": "", "api_key_set": False}


def test_status_probe_failure_keeps_reachable_false():
    """探活失败只降级成 reachable=False + warning，不抛。"""
    fake = FakeScopeSentry(fail_tools={"tools/list": RuntimeError("connect refused")})
    service = make_service(fake, store=configured_store())

    payload = run(service.status())

    assert payload["reachable"] is False
    assert payload["enabled"] is True
    assert "connect refused" in payload["warning"]


# --------------------------------------------------------------------- 4. datasource


def test_datasource_save_keeps_old_values_and_reprobes(tmp_path):
    """POST datasource：空字段保留旧值；保存后立刻重新探活并写回工具清单。"""
    fake = FakeScopeSentry(tools=["list_assets"])
    store = JsonDataSourceStore(tmp_path / "scopesentry.json")
    service = ScopeSentryService(store=store, client_factory=lambda config: fake,
                                 asset_sink=RecordingSink())

    first = run(service.configure(url=BASE_URL, api_key=""))
    assert first["url"] == BASE_URL
    assert first["configured"] is False, "只配 url 不算配置完成"
    assert first["enabled"] is False
    assert first["reachable"] is False
    assert fake.calls == [], "没配 key 不该探活"

    second = run(service.configure(url="", api_key=API_KEY))
    assert second["url"] == BASE_URL, "空 url 必须保留旧值"
    assert second["configured"] is True
    assert second["enabled"] is True
    assert second["reachable"] is True
    assert second["tools"] == ["list_assets"]
    on_disk = json.loads((tmp_path / "scopesentry.json").read_text(encoding="utf-8"))
    assert on_disk["url"] == BASE_URL and on_disk["api_key"] == API_KEY
    assert API_KEY not in json.dumps(second, ensure_ascii=False)


class _BrokenStore(DataSourceStore):
    """读抛异常 / 写抛异常的坏 store（模拟坏配置与磁盘失败）。"""

    def __init__(self, *, fail_load=False, fail_save=False):
        self.fail_load = fail_load
        self.fail_save = fail_save

    def load(self):
        if self.fail_load:
            raise ValueError("配置半截 JSON")
        return {"url": BASE_URL, "api_key": API_KEY, "enabled": True}

    def save(self, config):
        if self.fail_save:
            raise OSError("disk full")
        return dict(config)


def test_status_tolerates_broken_config_store():
    """配置读不出来：status 照常回（全 False），不让接口 500。"""
    service = ScopeSentryService(store=_BrokenStore(fail_load=True),
                                 client_factory=lambda config: FakeScopeSentry(),
                                 asset_sink=RecordingSink())

    payload = run(service.status())

    assert payload["exists"] is False and payload["reachable"] is False


def test_configure_store_failure_is_server_side_error():
    """写盘失败算服务端问题（code=datasource_store_error → 路由 502）。"""
    service = ScopeSentryService(store=_BrokenStore(fail_save=True),
                                 client_factory=lambda config: FakeScopeSentry(),
                                 asset_sink=RecordingSink())

    with pytest.raises(ScopeSentryError) as excinfo:
        run(service.configure(url=BASE_URL, api_key=API_KEY))
    assert not isinstance(excinfo.value, ScopeSentryConfigError)
    assert excinfo.value.code == "datasource_store_error"


# --------------------------------------------------------------------- 5. projects / tasks


def test_projects_and_tasks_parse_mcp_envelopes():
    """``list_projects_data`` 的 ``{result:{All:[...]}, tag:{...}}`` 与 ``list_tasks`` 的 ``list``。"""
    fake = FakeScopeSentry(
        projects={"result": {"All": [{"id": "p1", "name": "Acme"}],
                             "active": [{"id": "p2", "name": "Beta"}]},
                  "tag": {"active": 1}},
        tasks={"list": [{"name": "t1", "status": "finished"}]},
    )
    service = make_service(fake)

    projects = run(service.projects(page=2, size=20, search=" acme "))
    tasks = run(service.tasks(page=3, size=10, search="task-a"))

    assert projects == {"projects": [{"id": "p1", "name": "Acme"}],
                        "tag": {"active": 1}}
    assert tasks == {"tasks": [{"name": "t1", "status": "finished"}]}
    assert fake.calls_of("list_projects_data") == [
        {"pageIndex": 2, "pageSize": 20, "search": "acme"}]
    assert fake.calls_of("list_tasks") == [
        {"pageIndex": 3, "pageSize": 10, "search": "task-a"}]


def test_projects_requires_configured_datasource():
    service = ScopeSentryService(store=MemoryDataSourceStore(),
                                 client_factory=lambda config: FakeScopeSentry(),
                                 asset_sink=RecordingSink())
    with pytest.raises(ScopeSentryConfigError):
        run(service.projects())


# --------------------------------------------------------------------- 6. sync 分页


def test_sync_pages_until_short_page_dedupes_and_maps_fields():
    """两次 ``list_assets``：第一页满、第二页短 → 停；跨页重复的子域只入库一次。"""
    fake = FakeScopeSentry(assets={"subdomain": [
        [sub_row("a.example.com"), sub_row("b.example.com", record_type="CNAME")],
        [sub_row("a.example.com")],           # 短页 + 与第一页重复
    ]})
    sink = RecordingSink()
    service = make_service(fake, sink)

    result = run(service.sync(SyncRequest(dimension="project", targets=["p1"],
                                          asset_types=("subdomain",), page_size=2)))

    asset_calls = fake.calls_of("list_assets")
    assert len(asset_calls) == 2, f"应在短页停下，实际翻了 {len(asset_calls)} 页"
    assert [call["pageIndex"] for call in asset_calls] == [1, 2]
    assert asset_calls[0]["filter"] == {"project": ["p1"]}
    assert asset_calls[0]["asset_type"] == "subdomain"

    rows = sink.of_type("subdomain")
    assert [(row["domain"], row["record_type"]) for row in rows] == [
        ("a.example.com", "A"), ("b.example.com", "CNAME")]
    assert rows[0]["record_value"] == ["1.2.3.4"]
    assert rows[0]["src"] == {"tool": "scopesentry", "stage": "sync",
                              "target": "p1", "kind": "subdomain"}
    assert result["synced"] == {"subdomain": 2, "app": 0, "service": 0, "ip": 0}
    assert result["errors"] == [] and result["warnings"] == []


def test_sync_pages_task_dimension_filter():
    """task 维度把 filter 换成 ``{"task": [name]}``。"""
    fake = FakeScopeSentry(assets={"app": [[{"name": "Acme App"}]]})
    service = make_service(fake)

    run(service.sync({"dimension": "task", "targets": ["nightly"],
                      "asset_types": ["app"]}))

    assert fake.calls_of("list_assets")[0]["filter"] == {"task": ["nightly"]}


# --------------------------------------------------------------------- 7. sync 映射


def test_sync_maps_subdomain_app_and_both_service_kinds():
    """subdomain / app / service(url 非空→http_service，否则 other_service) + ip 补录。"""
    fake = FakeScopeSentry(assets={
        "subdomain": [[sub_row("a.example.com", ips=["203.0.113.9"])]],
        "asset": [[
            {"domain": "a.example.com", "ip": "203.0.113.9", "port": "443",
             "service": "http", "url": "https://a.example.com/", "title": "Acme",
             "status": 200, "products": ["nginx"], "icon": "12345"},
            {"domain": "db.example.com", "ip": "203.0.113.10", "port": "3306",
             "service": "mysql", "url": "", "title": "", "status": None,
             "products": []},
        ]],
        "app": [[{"name": "Acme App", "category": "shopping",
                  "description": "acme shop", "icp": "沪ICP备00000000号"}]],
    })
    sink = RecordingSink()
    service = make_service(fake, sink)

    result = run(service.sync({"dimension": "project", "targets": ["p1"]}))

    subdomains = sink.of_type("subdomain")
    assert len(subdomains) == 1 and subdomains[0]["domain"] == "a.example.com"
    ips = sink.of_type("ip")
    assert len(ips) == 1
    assert ips[0]["ip"] == "203.0.113.9"
    assert ips[0]["bound_domains"] == ["a.example.com"]

    apps = sink.of_type("app")
    assert len(apps) == 1
    assert apps[0]["app_name"] == "Acme App"
    assert apps[0]["src"]["category"] == "shopping"
    assert apps[0]["src"]["icp"] == "沪ICP备00000000号"

    http_services = sink.of_type("http_service")
    assert len(http_services) == 1
    assert http_services[0]["url"] == "https://a.example.com/"
    assert http_services[0]["technologies"] == ["nginx"]
    assert http_services[0]["status_code"] == 200
    assert http_services[0]["page_title"] == "Acme"

    other_services = sink.of_type("other_service")
    assert len(other_services) == 1
    assert other_services[0]["port"] == 3306
    assert other_services[0]["service_name"] == "mysql"
    assert other_services[0]["ip"] == "203.0.113.10"

    assert result["synced"] == {"subdomain": 1, "app": 1, "service": 2, "ip": 1}


def test_sync_skips_entries_without_identity_fields():
    """没有 host / name 的空条目静默跳过（与 Go 侧 ``if it.Host == ""`` 一致）。"""
    fake = FakeScopeSentry(assets={
        "subdomain": [[{"host": "", "type": "A"}, {"host": "ok.example.com"}]],
        "app": [[{"name": "  "}]],
    })
    sink = RecordingSink()
    service = make_service(fake, sink)

    result = run(service.sync({"dimension": "project", "targets": ["p1"]}))

    assert [row["domain"] for row in sink.of_type("subdomain")] == ["ok.example.com"]
    assert sink.of_type("app") == []
    assert result["synced"]["subdomain"] == 1 and result["synced"]["app"] == 0


# --------------------------------------------------------------------- 8. sync 截断


def test_sync_caps_per_type_and_writes_warning(monkeypatch):
    """``MAX_PER_TYPE`` 触顶即截断，并把截断写进 warnings（上限可 monkeypatch）。"""
    monkeypatch.setattr(ss, "MAX_PER_TYPE", 3)
    assert MAX_PER_TYPE == 5000, "模块默认值不该被测试改坏"
    fake = FakeScopeSentry(assets={"subdomain": [
        [sub_row("h1.example.com"), sub_row("h2.example.com")],
        [sub_row("h3.example.com"), sub_row("h4.example.com")],
    ]})
    sink = RecordingSink()
    service = make_service(fake, sink)

    result = run(service.sync(SyncRequest(dimension="project", targets=["p1"],
                                          asset_types=("subdomain",), page_size=2)))

    assert len(sink.of_type("subdomain")) == 3, "必须按上限截断"
    assert result["synced"]["subdomain"] == 3
    assert any("达到 3 条上限" in warning for warning in result["warnings"]), result["warnings"]


# --------------------------------------------------------------------- 9. sync 公司


def test_sync_creates_company_from_project_targets():
    """project 维度 + create_company：``get_project`` 的 name/target 建公司（target 按行拆）。"""
    fake = FakeScopeSentry(
        assets={"subdomain": [[sub_row("a.example.com")]]},
        project_meta={"p1": {"name": "Acme", "target": "example.com\napi.example.org\n\n"}},
    )
    sink = RecordingSink()
    service = make_service(fake, sink)

    result = run(service.sync({"dimension": "project", "targets": ["p1"],
                               "asset_types": ["subdomain"], "create_company": True}))

    assert sink.companies == [("Acme", ["example.com", "api.example.org"])]
    assert result["companies"] == ["Acme"]
    assert result["warnings"] == []
    assert fake.calls_of("get_project") == [{"id": "p1", "project": "p1"}]
    assert result["synced"]["subdomain"] == 1


def test_sync_company_failure_warns_but_assets_still_land():
    """公司建失败只进 warnings；资产照入库，errors 不受影响。"""

    class BrokenCompanySink(RecordingSink):
        def upsert_company(self, name, *, domains=(), task_id=None):
            raise RuntimeError("company store down")

    fake = FakeScopeSentry(
        assets={"subdomain": [[sub_row("a.example.com")]]},
        project_meta={"p1": {"name": "Acme", "target": "example.com"}},
    )
    sink = BrokenCompanySink()
    service = make_service(fake, sink)

    result = run(service.sync({"dimension": "project", "targets": ["p1"],
                               "asset_types": ["subdomain"], "create_company": True}))

    assert result["companies"] == []
    assert any("公司 Acme 创建失败" in warning for warning in result["warnings"])
    assert result["synced"]["subdomain"] == 1
    assert len(sink.of_type("subdomain")) == 1


def test_sync_project_meta_failure_warns_and_keeps_syncing():
    """``get_project`` 失败：写 warning，继续拉资产。"""
    fake = FakeScopeSentry(assets={"subdomain": [[sub_row("a.example.com")]]})
    sink = RecordingSink()
    service = make_service(fake, sink)

    result = run(service.sync({"dimension": "project", "targets": ["missing"],
                               "asset_types": ["subdomain"], "create_company": True}))

    assert any("详情获取失败" in warning for warning in result["warnings"])
    assert result["companies"] == []
    assert result["synced"]["subdomain"] == 1


# --------------------------------------------------------------------- 10. sync 错误


def test_sync_single_asset_failure_goes_to_errors_and_continues():
    """单条资产入库失败写 errors，后续条目继续入库（不中断整次同步）。"""
    fake = FakeScopeSentry(assets={"subdomain": [
        [sub_row("bad.example.com"), sub_row("good.example.com")]]})
    sink = RecordingSink(fail_on=lambda kwargs: kwargs.get("domain") == "bad.example.com")
    service = make_service(fake, sink)

    result = run(service.sync({"dimension": "project", "targets": ["p1"],
                               "asset_types": ["subdomain"]}))

    assert any("bad.example.com" in error for error in result["errors"]), result["errors"]
    assert result["synced"]["subdomain"] == 1
    assert [row["domain"] for row in sink.of_type("subdomain")] == ["good.example.com"]


def test_sync_fetch_failure_goes_to_errors_per_asset_type():
    """某类型拉取失败只记该类型的 error，其它类型照拉。"""
    fake = FakeScopeSentry(
        assets={"subdomain": [[sub_row("a.example.com")]],
                "app": [[{"name": "Acme App"}]]},
        fail_types={"app": ScopeSentryTransportError("list_assets 502")},
    )
    sink = RecordingSink()
    service = make_service(fake, sink)

    result = run(service.sync({"dimension": "project", "targets": ["p1"]}))

    assert any("app(p1) 拉取失败" in error for error in result["errors"]), result["errors"]
    assert result["synced"]["subdomain"] == 1
    assert result["synced"]["app"] == 0


def test_sync_unknown_asset_type_only_warns():
    """未知资产类型：只写 warning，不发请求。"""
    fake = FakeScopeSentry()
    service = make_service(fake)

    result = run(service.sync({"dimension": "project", "targets": ["p1"],
                               "asset_types": ["dns"]}))

    assert any("未知资产类型" in warning for warning in result["warnings"])
    assert fake.calls == []


def test_sync_validates_dimension_and_targets():
    """dimension 只能是 project/task；targets 不能空（都是领域异常，路由回 400）。"""
    service = make_service(FakeScopeSentry())

    with pytest.raises(ScopeSentryRequestError):
        run(service.sync({"dimension": "org", "targets": ["p1"]}))
    with pytest.raises(ScopeSentryRequestError):
        run(service.sync({"dimension": "project", "targets": []}))
    with pytest.raises(ScopeSentryRequestError):
        run(service.sync(SyncRequest(dimension="project", targets=())))


def test_sync_default_page_size_and_asset_types():
    """默认页长 100、默认三类资产；page_size 越界回退默认值。"""
    fake = FakeScopeSentry(assets={})
    service = make_service(fake)

    run(service.sync({"dimension": "project", "targets": ["p1"], "page_size": 9999}))

    asset_calls = fake.calls_of("list_assets")
    assert [call["asset_type"] for call in asset_calls] == ["subdomain", "asset", "app"]
    assert {call["pageSize"] for call in asset_calls} == {ss.DEFAULT_PAGE_SIZE}


# --------------------------------------------------------------------- 11. 路由


@pytest.fixture
def router_client():
    """把 5 条路由挂到一个干净 FastAPI 上；用完整 service 注入。"""
    created: list[TestClient] = []

    def _factory(service: ScopeSentryService) -> TestClient:
        app = FastAPI()
        app.include_router(api.router)
        api.set_service(service)
        client = TestClient(app)
        created.append(client)
        return client

    yield _factory
    api.reset_service()
    for client in created:
        client.close()


def test_router_status_projects_tasks_sync(router_client):
    """5 条路由都真的穿到 service：status / tasks / sync 返回各自的形状。"""
    fake = FakeScopeSentry(
        assets={"subdomain": [[sub_row("a.example.com")]]},
        projects={"result": {"All": [{"id": "p1", "name": "Acme"}]}, "tag": {"active": 1}},
        tasks={"list": [{"name": "t1"}]},
        tools=["list_assets"],
    )
    client = router_client(make_service(fake))

    status = client.get("/api/v1/sync/scopesentry/status")
    assert status.status_code == 200, status.text
    assert status.json()["reachable"] is True
    assert API_KEY not in status.text

    projects = client.get("/api/v1/sync/scopesentry/projects",
                          params={"page": 2, "size": 10, "search": "acme"})
    assert projects.status_code == 200, projects.text
    assert projects.json() == {"projects": [{"id": "p1", "name": "Acme"}],
                               "tag": {"active": 1}}

    tasks = client.get("/api/v1/sync/scopesentry/tasks", params={"page": 1, "size": 5})
    assert tasks.status_code == 200, tasks.text
    assert tasks.json() == {"tasks": [{"name": "t1"}]}

    synced = client.post("/api/v1/sync/scopesentry/sync", json={
        "dimension": "project", "targets": ["p1"], "asset_types": ["subdomain"]})
    assert synced.status_code == 200, synced.text
    assert synced.json()["synced"]["subdomain"] == 1
    assert fake.calls_of("list_assets")[0]["filter"] == {"project": ["p1"]}


def test_router_datasource_saves_without_echoing_api_key(router_client):
    """POST datasource：保存 url + api_key，响应不含明文 key。"""
    fake = FakeScopeSentry(tools=["list_assets"])
    store = MemoryDataSourceStore()
    service = ScopeSentryService(store=store, client_factory=lambda config: fake,
                                 asset_sink=RecordingSink())
    client = router_client(service)

    response = client.post("/api/v1/sync/scopesentry/datasource",
                           json={"url": BASE_URL, "api_key": API_KEY})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["enabled"] is True and body["reachable"] is True
    assert body["url"] == BASE_URL
    assert API_KEY not in response.text
    assert store.load()["api_key"] == API_KEY


def test_router_maps_config_error_to_400(router_client):
    """数据源没配 → 400（不是 500，也不是静默空列表）。"""
    service = ScopeSentryService(store=MemoryDataSourceStore(),
                                 client_factory=lambda config: FakeScopeSentry(),
                                 asset_sink=RecordingSink())
    client = router_client(service)

    response = client.get("/api/v1/sync/scopesentry/projects")

    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "scopesentry_not_configured"


def test_router_maps_invalid_dimension_to_400(router_client):
    client = router_client(make_service(FakeScopeSentry()))

    response = client.post("/api/v1/sync/scopesentry/sync",
                           json={"dimension": "org", "targets": ["p1"]})

    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "invalid_sync_request"


def test_router_maps_transport_error_to_502(router_client):
    """对端不可达 → 502（错误形状统一成 code/message）。"""
    fake = FakeScopeSentry(fail_tools={"list_projects_data": ScopeSentryTransportError(
        "ScopeSentry HTTP 502: bad gateway")})
    client = router_client(make_service(fake))

    response = client.get("/api/v1/sync/scopesentry/projects")

    assert response.status_code == 502
    detail = response.json()["detail"]
    assert detail["code"] == "scopesentry_unreachable"
    assert "502" in detail["message"]


def test_router_maps_store_failure_to_502(router_client):
    """数据源保存写盘失败 → 502（不是 400：这不是调用方传参的问题）。"""
    service = ScopeSentryService(store=_BrokenStore(fail_save=True),
                                 client_factory=lambda config: FakeScopeSentry(),
                                 asset_sink=RecordingSink())
    client = router_client(service)

    response = client.post("/api/v1/sync/scopesentry/datasource",
                           json={"url": BASE_URL, "api_key": API_KEY})

    assert response.status_code == 502
    assert response.json()["detail"]["code"] == "datasource_store_error"


# --------------------------------------------------------------------- 12. 接线


def test_router_is_mounted_in_app_main():
    """``app.main`` 真的挂了这五条路由（不是只写在文件里）。"""
    from app.main import app as platform_app

    # 这台 FastAPI 用 _IncludedRouter 包 include，直接翻 app.routes 只看得到包装层；
    # OpenAPI 会把所有已挂载路由摊平，正好用来断言"真的挂上了"。
    paths = set(platform_app.openapi()["paths"])
    for path in ("/api/v1/sync/scopesentry/status",
                 "/api/v1/sync/scopesentry/datasource",
                 "/api/v1/sync/scopesentry/projects",
                 "/api/v1/sync/scopesentry/tasks",
                 "/api/v1/sync/scopesentry/sync"):
        assert path in paths, f"main.py 没挂载 {path}"
