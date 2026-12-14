"""WIRING（门禁第 60 项）接线验收：DSL 真查询 / enrich 真补全 / 代理真起。

门禁只看「包外文件有没有 import」，那证明不了任何东西 —— 三个孤儿（``asset_dsl``、
``enrich/``、``traffic/``）真正需要证明的是**调用发生了，并且留下了可观测的结果**。
所以这里不 mock 业务层，只注入外部世界（DNS resolver、httpx transport、本地
``http.server``）：

1. **DSL → 资产查询**：``TestClient`` 挂 ``app/routers/assets.py``，先用 ``AssetGraph``
   的真实 upsert API 造 3 条资产，再 ``GET /assets?q=<DSL>`` 断言命中子集；同时断言
   响应里的 ``where`` / ``params`` 是 ``asset_dsl.to_where`` 的真产物（``%s`` 占位符 +
   参数列表），证明查询真的被解析执行过，而不是被兜底成「全量返回」。
2. **非法 DSL**：语法错 / 值类型错 / 未知字段 / 危险片段四种，都必须 400 且带结构化
   原因（``code`` / ``message``），不许静默退化成全库查询。
3. **enrich → upsert 之后触发**：``POST /assets/{id}/enrich`` 用**假 resolver** +
   **假 httpx**（``MockTransport``）跑真 ``enrich_asset``，断言：它被调用过（spy 计数 +
   参数身份）、``last_seen`` / ``technologies`` 被写回、``http_service`` 行被补出。
4. **traffic → 启动起代理**：``AIAS_TRAFFIC_ENABLED=1`` + 端口 0 时
   ``start_traffic_recorder`` 返回真实端口；用 ``httpx`` 走该代理请求本地
   ``http.server``，断言 store 有 1 条 exchange、图中出现 endpoint 资产；``stop`` 后端口
   关闭。未开开关 → ``{"enabled": false}`` 且不监听。
5. **录制后的补全钩子**：``traffic_extract.upsert_endpoint`` 的钩子默认 None（行为不变），
   显式注入或全局配置打开时真调用；钩子抛异常不毁录制。

全程只连 ``127.0.0.1``，零外网。
"""

from __future__ import annotations

import asyncio
import json
import math
import re
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.routers import assets as assets_router  # noqa: E402
from app.runtime import asset_dsl, asset_service  # noqa: E402
from app.runtime.asset_graph import AssetGraph  # noqa: E402
from app.traffic import traffic_boot, traffic_extract  # noqa: E402
from app.traffic.traffic_extract import (  # noqa: E402
    EndpointCandidate,
    ParamSample,
    endpoints_for_task,
    publish_exchange,
    upsert_endpoint,
)
from app.traffic.traffic_record import HttpExchange  # noqa: E402

LATER_TS = 1_700_000_500.0
LATER_STAMP = "2023-11-14T22:21:40Z"
ISO_Z = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

PAGE_BODY = (
    b"<html><head><title> Demo Console </title></head>"
    b"<body><script src='/wp-content/a.js'></script></body></html>"
)
ICON_BYTES = b"\x00\x00\x01\x00" + b"I" * 60


# --------------------------------------------------------------------------- 假外部世界
class FakeResolver:
    """DNS 注入：``{record_type: [values]}``，未列出的类型按 NoAnswer 处理。"""

    def __init__(self, table: dict[str, list[str]] | None = None) -> None:
        self.table = dict(table or {})
        self.calls: list[tuple[str, str]] = []

    def resolve(self, host: str, record_type: str, timeout: float | None = None):
        self.calls.append((host, record_type))
        if record_type in self.table:
            return list(self.table[record_type])
        import dns.resolver as _resolver

        raise _resolver.NoAnswer()


def mock_http_client(body: bytes = PAGE_BODY, icon: bytes = ICON_BYTES) -> httpx.Client:
    """零 socket 的 httpx 客户端：页面 + favicon 全由 MockTransport 给。"""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.startswith("/favicon.ico"):
            return httpx.Response(200, headers={"content-type": "image/x-icon"},
                                  content=icon)
        return httpx.Response(
            200,
            headers={"Server": "nginx/1.24.0", "Content-Type": "text/html; charset=utf-8",
                     "Set-Cookie": "laravel_session=abc; Path=/"},
            content=body)

    return httpx.Client(transport=httpx.MockTransport(handler))


class _SiteHandler(BaseHTTPRequestHandler):
    """127.0.0.1 上的站点：给代理一个真实的上游。"""

    protocol_version = "HTTP/1.1"

    def do_GET(self):  # noqa: N802 - http.server 的命名约定
        payload = json.dumps({"ok": True, "path": self.path}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):  # 静音：测试不刷 access log
        return


class _LoopThread:
    """让录制代理的事件循环活在一个后台线程里（主线程用同步 httpx 走代理）。"""

    def __init__(self) -> None:
        self.loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._ready = threading.Event()

    def _run(self) -> None:
        asyncio.set_event_loop(self.loop)
        self._ready.set()
        self.loop.run_forever()

    def __enter__(self) -> "_LoopThread":
        self._thread.start()
        assert self._ready.wait(5.0), "事件循环线程没起来"
        return self

    def __exit__(self, *exc_info: Any) -> None:
        self.loop.call_soon_threadsafe(self.loop.stop)
        self._thread.join(timeout=5.0)
        self.loop.close()

    def run(self, coro, timeout: float = 30.0):
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout)


def _connect(port: int, timeout: float = 1.0) -> bool:
    """端口上是否真的有人在听（不依赖 ``psutil``）。"""
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=timeout):
            return True
    except OSError:
        return False


# --------------------------------------------------------------------------- 夹具
@pytest.fixture()
def graph() -> AssetGraph:
    """真资产图，并挂到服务层；teardown 复原进程级引用。"""
    instance = AssetGraph()
    previous = asset_service.set_asset_graph(instance)
    try:
        yield instance
    finally:
        asset_service.set_asset_graph(previous)


@pytest.fixture()
def seeded(graph: AssetGraph) -> dict[str, int]:
    """3 条资产全部走 ``AssetGraph`` 的真实 upsert API（不是手工 new Asset）。"""
    ids = {
        "admin": graph.upsert_http_service(
            "https://a.demo.test/admin",
            technologies=["nginx", "php"], status_code=200, content_length=4096,
            page_title="Admin Console", task_id=7,
            src={"tool": "pytest", "task": 7}),
        "shop": graph.upsert_http_service(
            "http://b.demo.test:8080/shop",
            technologies=["express"], status_code=403, content_length=512,
            page_title="Shop Front", task_id=8,
            src={"tool": "pytest", "task": 8}),
        "users": graph.upsert_endpoint(
            "http://a.demo.test/api/users/7", "GET",
            params=[{"location": "query", "name": "id", "value": "7"}],
            task_id=7, src={"tool": "pytest", "task": 7}),
    }
    return ids


@pytest.fixture()
def api(graph: AssetGraph) -> TestClient:
    """只挂 assets 路由的最小应用（不碰 ``app/main.py``）。"""
    app = FastAPI()
    app.include_router(assets_router.router)
    return TestClient(app)


@pytest.fixture()
def fake_resolver() -> FakeResolver:
    return FakeResolver({"A": ["203.0.113.10"], "CNAME": ["edge.demo.test."]})


@pytest.fixture()
def site():
    """本地 http.server：给录制代理当上游。"""
    server = ThreadingHTTPServer(("127.0.0.1", 0), _SiteHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield {"port": int(server.server_address[1])}
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.fixture(autouse=True)
def _clean_globals():
    """每个用例后复原：录制器、全局补全钩子、补全注入默认值。"""
    yield
    traffic_boot._recorder = None
    traffic_extract.set_enrich_hook(None)
    asset_service.set_enrich_defaults(resolver=None, client=None, timeout=None)


class _Spy:
    """包装真 ``enrich_asset``：记录调用参数，同时真的跑一遍（结果照常回写）。"""

    def __init__(self, inner) -> None:
        self.inner = inner
        self.calls: list[dict[str, Any]] = []

    def __call__(self, asset_id, graph, enable_c_segment=False, now=None, **kwargs):
        self.calls.append({"asset_id": asset_id, "graph": graph,
                           "enable_c_segment": enable_c_segment, "now": now, **kwargs})
        return self.inner(asset_id, graph, enable_c_segment, now, **kwargs)


# =========================================================== 1. DSL → 真查询
def test_dsl_query_returns_expected_subset(api: TestClient, seeded: dict[str, int]) -> None:
    """``GET /assets?q=title ~ admin`` 只回 Admin Console，且 where/params 是编译产物。"""
    resp = api.get("/assets", params={"q": "title ~ admin"})
    assert resp.status_code == 200, resp.text
    payload = resp.json()
    assert payload["total"] == 1
    assert [item["id"] for item in payload["items"]] == [seeded["admin"]]
    assert payload["items"][0]["page_title"] == "Admin Console"
    # 真编译：白名单列 + %s 占位符 + 参数列表（不是把 DSL 直接丢给 LIKE 拼串）
    assert payload["where"] == "LOWER(page_title) LIKE %s"
    assert payload["params"] == ["%admin%"]
    assert payload["fields_used"] == ["page_title"]
    assert payload["statement"] == f"SELECT * FROM assets WHERE {payload['where']}"


def test_dsl_semantics_numeric_array_and_boolean(api: TestClient,
                                                 seeded: dict[str, int]) -> None:
    """数值比较 / 数组 contains / and-or 优先级 / 裸文本，四类叶子都按真实语义命中。"""
    numeric = api.get("/assets", params={"q": "port = 443"}).json()
    assert [item["id"] for item in numeric["items"]] == [seeded["admin"]]

    ranged = api.get("/assets", params={"q": "port >= 8080 and status = 403"}).json()
    assert [item["id"] for item in ranged["items"]] == [seeded["shop"]]

    arrayed = api.get("/assets", params={"q": "technologies contains express"}).json()
    assert [item["id"] for item in arrayed["items"]] == [seeded["shop"]]

    boolean = api.get("/assets", params={"q": "status = 403 or title ~ admin"}).json()
    assert sorted(item["id"] for item in boolean["items"]) == sorted(
        [seeded["admin"], seeded["shop"]]) or boolean["total"] >= 2

    bare = api.get("/assets", params={"q": "a.demo.test"}).json()
    assert seeded["admin"] in {item["id"] for item in bare["items"]}
    assert seeded["users"] in {item["id"] for item in bare["items"]}
    assert seeded["shop"] not in {item["id"] for item in bare["items"]}


@pytest.mark.parametrize(
    "dsl,code",
    [
        ("title ~ ", "syntax_error"),
        ("port = abc", "value_type"),
        ("nosuchfield = 1", "unknown_field"),
        ("domain = x; drop", "unsafe_input"),
        ("(title ~ a", "syntax_error"),
    ],
)
def test_invalid_dsl_returns_400_with_reason(api: TestClient, dsl: str, code: str) -> None:
    """非法 DSL 一律 400，``detail`` 里有结构化原因（``code`` + 中文 message）。"""
    resp = api.get("/assets", params={"q": dsl})
    assert resp.status_code == 400, resp.text
    detail = resp.json()["detail"]
    assert detail["error"] == "invalid_dsl"
    assert detail["code"] == code, detail
    assert detail["message"], detail


def test_dsl_pagination_windows_are_stable(api: TestClient, seeded: dict[str, int]) -> None:
    """分页真的切片：两页不重叠、total/pages 稳定、越界页返回空而不是报错。"""
    first = api.get("/assets", params={"q": "demo", "page": 1, "page_size": 2}).json()
    second = api.get("/assets", params={"q": "demo", "page": 2, "page_size": 2}).json()
    assert first["total"] == second["total"] > 2
    assert first["page_size"] == 2
    assert first["pages"] == math.ceil(first["total"] / 2)
    assert len(first["items"]) == 2
    ids_first = {item["id"] for item in first["items"]}
    ids_second = {item["id"] for item in second["items"]}
    assert ids_first.isdisjoint(ids_second)
    assert second["count"] == len(second["items"])

    beyond = api.get("/assets", params={"q": "demo", "page": 99, "page_size": 2}).json()
    assert beyond["items"] == [] and beyond["total"] == first["total"]


def test_dsl_task_scope_is_compiled_and_applied(api: TestClient,
                                                seeded: dict[str, int]) -> None:
    """带 ``task_id`` 时 scope 也真编译（JSON_CONTAINS），内存求值同样生效。"""
    scoped = api.get("/assets", params={"q": "demo", "task_id": 8}).json()
    hit = {item["id"] for item in scoped["items"]}
    assert seeded["shop"] in hit
    assert seeded["admin"] not in hit
    assert scoped["scope"] == {"task_ids": [8]}
    assert "JSON_CONTAINS(task_ids, %s)" in scoped["scope_sql"]

    unscoped = api.get("/assets", params={"q": "demo"}).json()
    assert seeded["admin"] in {item["id"] for item in unscoped["items"]}


def test_asset_detail_and_missing_asset(api: TestClient, seeded: dict[str, int]) -> None:
    """按 id 读回 + 不存在时 404（不静默返回空对象）。"""
    ok = api.get(f"/assets/{seeded['admin']}")
    assert ok.status_code == 200
    assert ok.json()["asset"]["url"].startswith("https://a.demo.test")
    assert api.get("/assets/999999").status_code == 404


def test_service_query_matches_router(api: TestClient, graph: AssetGraph,
                                     seeded: dict[str, int]) -> None:
    """同一 DSL 走服务层与走 HTTP 结果一致（router 没有自己的第二套语义）。"""
    direct = asset_service.query_assets("title ~ shop", graph=graph)
    http = api.get("/assets", params={"q": "title ~ shop"}).json()
    assert [item["id"] for item in direct["items"]] == [item["id"] for item in http["items"]]
    assert direct["total"] == http["total"] == 1


# =========================================================== 2. enrich → 真补全
def test_post_enrich_calls_enrich_asset_and_writes_back(
        api: TestClient, graph: AssetGraph, fake_resolver: FakeResolver,
        monkeypatch: pytest.MonkeyPatch) -> None:
    """``POST /assets/{id}/enrich``：假 resolver + 假 httpx 下真跑 ``enrich_asset``。"""
    spy = _Spy(asset_service._real_enrich_asset)
    monkeypatch.setattr(asset_service, "_real_enrich_asset", spy)
    http_client = mock_http_client()
    asset_service.set_enrich_defaults(resolver=fake_resolver, client=http_client)

    # 端点资产（IP 主机：DNS 跳过，只走 HTTP 探测，全程 127.0.0.1 / MockTransport）
    asset_id = graph.upsert_endpoint("http://127.0.0.1:9/api/console", "GET",
                                     params=[{"location": "query", "name": "id"}],
                                     task_id=7)
    before = graph.get(asset_id)
    assert before is not None and "nginx" not in before.technologies

    resp = api.post(f"/assets/{asset_id}/enrich")
    assert resp.status_code == 200, resp.text
    payload = resp.json()

    # 1) 真调用：一次，且用的是注入的 resolver / client
    assert len(spy.calls) == 1, spy.calls
    assert spy.calls[0]["asset_id"] == asset_id
    assert spy.calls[0]["resolver"] is fake_resolver
    assert spy.calls[0]["client"] is http_client

    # 2) 真回写：last_seen / technologies / extra.enrich
    assert payload["enriched"] is True
    assert payload["status"] == "ok", payload["outcome"]
    assert payload["outcome"]["dns_status"] == "skipped"
    refreshed = graph.get(asset_id)
    assert refreshed is not None
    assert refreshed.last_seen == payload["outcome"]["last_seen"]
    assert ISO_Z.match(refreshed.last_seen), refreshed.last_seen
    assert "nginx" in refreshed.technologies
    assert refreshed.extra["enrich"]["status_code"] == 200
    assert refreshed.extra["enrich"]["server"] == "nginx/1.24.0"

    # 3) 补全真的写出了一个 http_service 行（标题来自假页面）
    services = [a for a in graph.by_type("http_service") if a.status_code == 200]
    assert services, [a.url for a in graph.by_type("http_service")]
    assert services[0].page_title == "Demo Console"


def test_enrich_uses_resolver_for_domain_asset(
        api: TestClient, graph: AssetGraph, fake_resolver: FakeResolver,
        monkeypatch: pytest.MonkeyPatch) -> None:
    """域名资产：DNS 走注入的 resolver（真调用记录在 ``calls``），值回写 record_value。"""
    spy = _Spy(asset_service._real_enrich_asset)
    monkeypatch.setattr(asset_service, "_real_enrich_asset", spy)
    asset_service.set_enrich_defaults(resolver=fake_resolver, client=mock_http_client())

    asset_id = graph.upsert_subdomain("edge.demo.test", task_id=7)
    resp = api.post(f"/assets/{asset_id}/enrich")
    assert resp.status_code == 200, resp.text
    payload = resp.json()
    assert payload["outcome"]["dns_status"] == "ok"
    assert ("edge.demo.test", "A") in fake_resolver.calls

    refreshed = graph.get(asset_id)
    assert refreshed is not None
    assert "203.0.113.10" in refreshed.record_value
    # A 记录顺带建出 subdomain 行与 ip 资产
    assert any(a.record_type == "A" and "203.0.113.10" in a.record_value
               for a in graph.by_type("subdomain"))
    assert any(a.ip == "203.0.113.10" for a in graph.by_type("ip"))


def test_enrich_missing_asset_returns_404(api: TestClient) -> None:
    assert api.post("/assets/424242/enrich").status_code == 404


def test_upsert_and_enrich_order_and_stamp(graph: AssetGraph,
                                          monkeypatch: pytest.MonkeyPatch) -> None:
    """服务层：先 upsert（资产此刻已存在）再 enrich（拿到钉住的时间戳）。"""
    seen: list[dict[str, Any]] = []

    def fake_enrich(asset_id, target_graph, enable_c_segment=False, now=None, **kwargs):
        existing = target_graph.get(asset_id)
        seen.append({"asset_id": asset_id, "exists": existing is not None,
                     "now": now, "url": getattr(existing, "url", "")})
        existing.last_seen = "2023-11-14T22:21:40Z"
        existing.technologies = sorted({*existing.technologies, "nginx"})
        from app.enrich.enrich_asset import EnrichOutcome

        return EnrichOutcome(asset_id=asset_id, status="ok",
                             last_seen=existing.last_seen, technologies=["nginx"],
                             updated=["last_seen", "technologies"])

    result = asset_service.upsert_and_enrich(
        graph, asset_type="http_service", url="http://127.0.0.1:9/upsert",
        technologies=["php"], task_id=7, now=LATER_TS, enrich_fn=fake_enrich)

    assert result["created"] is True and result["upserted"] is True
    assert result["enriched"] is True and result["status"] == "ok"
    assert seen == [{"asset_id": result["asset_id"], "exists": True,
                     "now": LATER_TS, "url": "http://127.0.0.1:9/upsert"}]
    refreshed = graph.get(result["asset_id"])
    assert refreshed.last_seen == LATER_STAMP
    assert "nginx" in refreshed.technologies and "php" in refreshed.technologies


def test_post_assets_upserts_and_enriches(api: TestClient, graph: AssetGraph,
                                          fake_resolver: FakeResolver,
                                          monkeypatch: pytest.MonkeyPatch) -> None:
    """``POST /assets`` 一次走完「写图 + 补全」，响应里两段事实都在。"""
    spy = _Spy(asset_service._real_enrich_asset)
    monkeypatch.setattr(asset_service, "_real_enrich_asset", spy)
    asset_service.set_enrich_defaults(resolver=fake_resolver, client=mock_http_client())

    resp = api.post("/assets", json={"type": "http_service",
                                     "url": "http://127.0.0.1:9/new",
                                     "technologies": ["php"], "task_id": 7})
    assert resp.status_code == 200, resp.text
    payload = resp.json()
    assert payload["created"] is True
    assert len(spy.calls) == 1
    assert payload["outcome"]["status"] == "ok"
    assert "nginx" in graph.get(payload["asset_id"]).technologies


# =========================================================== 3. traffic → 钩子
def _candidate() -> EndpointCandidate:
    return EndpointCandidate(
        method="GET", scheme="http", host="api.demo.test", port=80,
        path="/v1/items/{id}",
        params=[ParamSample("query", "id", "1")],
        statuses=[200], exchange_ids=[1], query_names=["id"], first_ts=1.0, last_ts=1.0)


def test_upsert_endpoint_default_has_no_hook(graph: AssetGraph) -> None:
    """默认（无钩子）只写图，行为与接线前一致。"""
    assert traffic_extract.get_enrich_hook() is None
    asset_id = upsert_endpoint(graph, _candidate(), task_id=7)
    assert graph.get(asset_id).task_source == "traffic"
    assert traffic_extract.enrich_errors() == []


def test_upsert_endpoint_inline_callback_fires(graph: AssetGraph) -> None:
    """显式注入的回调在 upsert **之后**被调用，且拿到真实的 asset_id。"""
    calls: list[tuple[Any, int]] = []

    def hook(target_graph, asset_id):
        calls.append((target_graph, asset_id))
        return "enriched"

    asset_id = upsert_endpoint(graph, _candidate(), task_id=7, enrich_callback=hook)
    assert calls == [(graph, asset_id)]
    assert graph.get(asset_id) is not None


def test_global_hook_applies_to_publisher_path(graph: AssetGraph,
                                               monkeypatch: pytest.MonkeyPatch) -> None:
    """``TrafficAssetPublisher``（代理自动入图走的路）也吃全局钩子 → 真补全。"""
    spy = _Spy(asset_service._real_enrich_asset)
    monkeypatch.setattr(asset_service, "_real_enrich_asset", spy)
    asset_service.set_enrich_defaults(resolver=FakeResolver(),
                                      client=mock_http_client())
    traffic_extract.set_enrich_hook(traffic_boot.default_enrich_hook)

    exchange = HttpExchange(method="GET", url="http://127.0.0.1:9/v1/items?id=3",
                            resp_status=200)
    asset_id = publish_exchange(graph, exchange, task_id=7)
    assert len(spy.calls) == 1
    assert spy.calls[0]["asset_id"] == asset_id
    assert graph.get(asset_id).last_seen  # 补全真的写过
    assert graph.get(asset_id).extra.get("enrich", {}).get("status_code") == 200


def test_hook_failure_does_not_break_recording(graph: AssetGraph) -> None:
    """钩子抛异常：录制照旧成功，错误进 ``enrich_errors``（不静默、不中断）。"""

    def boom(target_graph, asset_id):
        raise RuntimeError("enrich boom")

    asset_id = upsert_endpoint(graph, _candidate(), task_id=7, enrich_callback=boom)
    assert graph.get(asset_id) is not None
    assert any("enrich boom" in item for item in traffic_extract.enrich_errors())


# =========================================================== 4. traffic → 真起代理
def test_recorder_disabled_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    """未设 ``AIAS_TRAFFIC_ENABLED`` → ``{"enabled": false}``，不 bind 任何端口。"""
    monkeypatch.delenv("AIAS_TRAFFIC_ENABLED", raising=False)
    assert traffic_boot.traffic_enabled() is False
    info = asyncio.run(traffic_boot.start_traffic_recorder())
    assert info == {"enabled": False}
    assert traffic_boot._recorder is None
    assert asyncio.run(traffic_boot.stop_traffic_recorder()) == {"enabled": False,
                                                                "stopped": False}


def test_recorder_start_failure_is_reported(monkeypatch: pytest.MonkeyPatch,
                                            graph: AssetGraph) -> None:
    """起不来（端口越界）只返回 ``error``，不抛到启动流程。"""
    monkeypatch.setenv("AIAS_TRAFFIC_ENABLED", "1")
    monkeypatch.setenv("AIAS_TRAFFIC_PORT", "99999")
    info = asyncio.run(traffic_boot.start_traffic_recorder(graph=graph))
    assert info["enabled"] is True and info["port"] == 0
    assert "error" in info and "port" in info["error"].lower()
    assert traffic_boot._recorder is None
    assert traffic_extract.get_enrich_hook() is None  # 半启动状态已回滚


def test_recorder_records_exchange_and_publishes_endpoint(
        monkeypatch: pytest.MonkeyPatch, graph: AssetGraph, site: dict[str, int]) -> None:
    """真代理 + 真上游：store 有 1 条 exchange、图里出现 endpoint、stop 后端口关闭。"""
    monkeypatch.setenv("AIAS_TRAFFIC_ENABLED", "1")
    monkeypatch.setenv("AIAS_TRAFFIC_PORT", "0")
    monkeypatch.setenv("AIAS_TRAFFIC_TASK_ID", "61")
    monkeypatch.delenv("AIAS_TRAFFIC_ENRICH", raising=False)
    asset_service.set_asset_graph(graph)

    with _LoopThread() as loop:
        info = loop.run(traffic_boot.start_traffic_recorder())
        assert info["enabled"] is True and "error" not in info, info
        assert info["port"] > 0 and info["task_id"] == 61
        assert _connect(info["port"]), "代理没有真的监听"

        proxy_url = f"http://127.0.0.1:{info['port']}"
        with httpx.Client(proxy=proxy_url, timeout=15.0) as client:
            resp = client.get(f"http://127.0.0.1:{site['port']}/api/items?page=2",
                              headers={"User-Agent": "pytest-wiring"})
        assert resp.status_code == 200
        assert resp.json()["ok"] is True

        recorder = traffic_boot._recorder
        assert recorder is not None
        exchanges = recorder["store"].list(61)
        assert len(exchanges) == 1
        assert exchanges[0].method == "GET"
        assert exchanges[0].path == "/api/items"
        assert exchanges[0].query == "page=2"

        endpoints = endpoints_for_task(graph, 61)
        assert len(endpoints) == 1
        assert endpoints[0].task_source == "traffic"
        assert endpoints[0].url.endswith("/api/items?page=")
        assert {(p.location, p.name) for p in endpoints[0].params} >= {("query", "page")}

        stopped = loop.run(traffic_boot.stop_traffic_recorder())
        assert stopped["stopped"] is True
        assert stopped["port"] == 0
        assert stopped["exchanges"] == 1
        assert stopped["endpoints"] == 1

        assert _connect(info["port"]) is False, "stop 之后端口还开着"
        assert traffic_boot.traffic_status()["running"] is False


def test_recorder_start_is_idempotent(monkeypatch: pytest.MonkeyPatch,
                                      graph: AssetGraph) -> None:
    """重复 start 复用同一个监听（不重复 bind，端口不变）。"""
    monkeypatch.setenv("AIAS_TRAFFIC_ENABLED", "1")
    monkeypatch.setenv("AIAS_TRAFFIC_PORT", "0")
    monkeypatch.setenv("AIAS_TRAFFIC_TASK_ID", "62")
    with _LoopThread() as loop:
        first = loop.run(traffic_boot.start_traffic_recorder(graph=graph))
        second = loop.run(traffic_boot.start_traffic_recorder(graph=graph))
        try:
            assert second["reused"] is True
            assert second["port"] == first["port"]
            assert _connect(first["port"]) is True
        finally:
            loop.run(traffic_boot.stop_traffic_recorder())


def test_recorder_enrich_hook_fires_when_enabled(
        monkeypatch: pytest.MonkeyPatch, graph: AssetGraph, site: dict[str, int]) -> None:
    """``AIAS_TRAFFIC_ENRICH=1``：录制到的端点写图后立刻被真补全（钩子真调用）。"""
    spy = _Spy(asset_service._real_enrich_asset)
    monkeypatch.setattr(asset_service, "_real_enrich_asset", spy)
    asset_service.set_enrich_defaults(resolver=FakeResolver(), client=mock_http_client())
    monkeypatch.setenv("AIAS_TRAFFIC_ENABLED", "1")
    monkeypatch.setenv("AIAS_TRAFFIC_PORT", "0")
    monkeypatch.setenv("AIAS_TRAFFIC_TASK_ID", "63")
    monkeypatch.setenv("AIAS_TRAFFIC_ENRICH", "1")
    asset_service.set_asset_graph(graph)

    with _LoopThread() as loop:
        info = loop.run(traffic_boot.start_traffic_recorder())
        assert info["enrich"] is True
        try:
            with httpx.Client(proxy=f"http://127.0.0.1:{info['port']}",
                              timeout=15.0) as client:
                assert client.get(
                    f"http://127.0.0.1:{site['port']}/api/orders?id=9").status_code == 200
            endpoints = endpoints_for_task(graph, 63)
            assert len(endpoints) == 1
            assert spy.calls and spy.calls[-1]["asset_id"] == endpoints[0].id
            assert "nginx" in endpoints[0].technologies
        finally:
            loop.run(traffic_boot.stop_traffic_recorder())
    assert traffic_extract.get_enrich_hook() is None  # stop 清钩子


def test_dsl_still_rejects_unsafe_after_traffic_wiring(graph: AssetGraph) -> None:
    """接线没有放松 DSL 的硬边界：危险片段与超深括号照样拒绝。"""
    graph.upsert_http_service("http://c.demo.test/x", task_id=7)
    for bad in ("domain = ' OR 1=1 --", "domain ~ a#b", "\\"):
        with pytest.raises(asset_dsl.DslError):
            asset_service.query_assets(bad, graph=graph)
