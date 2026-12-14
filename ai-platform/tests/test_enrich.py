"""S5.5-02 单测：资产自动补全（``app.enrich``）。

断言的是**行为**，不是实现细节：

1. **MMH3 是真 mmh3**：``b"hello"`` / ``b""`` / 长字节串对着参考实现的 golden 值逐条比；
   favicon 惯例（base64 先 76 列折行、末尾带换行，再取 mmh3）也钉死，否则同一套系统
   在我们这里和在 Shodan 上会是两个指纹。
2. **favicon 是归并指纹**：同一张图里两个不同 URL、同一份图标字节 → 同一个 hash
   （"N 个域名 = 1 套系统"靠这一条才成立）。
3. **DNS 三分支不抛**：成功 / 超时 / nxdomain 各自折成状态返回，注入假 resolver，零外网。
4. **探测拿到真东西**：本地 http.server 定制 Server/Content-Length/title/body →
   状态码、标题、长度、技术栈命中与证据都必须对得上。
5. **C 段默认关**：默认不产样本；开启后只生成同 /24 候选，条数 ≤ limit，且不含自己。
6. **回写三字段且失败保原值**：成功时 ``last_seen`` / ``technologies`` / ``favicon_mmh3``
   非空；探测失败时这三个字段与 ``last_seen`` 一个都不许变，只许留 ``enrich_error``。

全程无外网：DNS 全注入，HTTP 走 127.0.0.1 临时端口或 ``httpx.MockTransport``。
"""
from __future__ import annotations

import base64
import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import dns.exception
import dns.resolver
import httpx
import pytest

from app.enrich import enrich_asset, enrich_assets, enrich_graph
from app.enrich.enrich_asset import OUTCOME_FAILED, OUTCOME_OK, OUTCOME_PARTIAL
from app.enrich.enrich_dns import (
    C_SEGMENT_ENABLED_DEFAULT,
    RECORD_TYPES,
    STATUS_NXDOMAIN,
    STATUS_OK,
    STATUS_SKIPPED,
    STATUS_TIMEOUT,
    c_segment_peers,
    resolve as resolve_dns,
)
from app.enrich.enrich_mmh3 import (
    FAVICON_VECTOR,
    MMH3_VECTORS,
    favicon_b64,
    favicon_mmh3,
    mmh3_hash,
    mmh3_hash_unsigned,
    self_test,
)
from app.enrich.enrich_probe import (
    TECH_RULE_COUNT,
    TECH_RULES,
    extract_title,
    fetch_favicon,
    infer_tech,
    probe_http,
    tech_names,
)
from app.enrich.enrich_probe import tech_evidence
from app.runtime.asset_graph import AssetGraph

FIXED_TS = 1_700_000_000.0
LATER_TS = 1_700_000_500.0
LATER_STAMP = "2023-11-14T22:21:40Z"
FIXED_STAMP = "2023-11-14T22:13:20Z"

ICON_BYTES = b"\x00\x00\x01\x00" + b"F" * 60
PAGE_BODY = (
    b"<html><head><title> Demo Console </title></head>"
    b"<body><script src='/wp-content/a.js'></script>"
    b"<div data-v-1a2b3c4d>console</div></body></html>"
)
PAGE_HEADERS = {
    "Content-Type": "text/html; charset=utf-8",
    "Server": "nginx/1.24.0",
    "X-Powered-By": "Express",
    "Set-Cookie": "laravel_session=abc123; Path=/",
}


# --------------------------------------------------------------------------- 假 DNS
class FakeResolver:
    """成功的假 resolver：``{record_type: [values]}``，没列出的类型按 NoAnswer 处理。"""

    def __init__(self, table: dict[str, list[str]] | None = None) -> None:
        self.table = dict(table or {})
        self.calls: list[tuple[str, str]] = []

    def resolve(self, host: str, record_type: str, timeout: float | None = None):
        self.calls.append((host, record_type))
        if record_type in self.table:
            return list(self.table[record_type])
        raise dns.resolver.NoAnswer()


class TimeoutResolver:
    """超时分支：dnspython 的 ``Timeout``（``LifetimeTimeout`` 的父类）。"""

    def resolve(self, host: str, record_type: str, timeout: float | None = None):
        raise dns.exception.Timeout()


class NxDomainResolver:
    """nxdomain 分支：名字真不存在。"""

    def resolve(self, host: str, record_type: str, timeout: float | None = None):
        raise dns.resolver.NXDOMAIN()


# --------------------------------------------------------------------------- 本地站点
class _Handler(BaseHTTPRequestHandler):
    """定制站点：页面带 Server / X-Powered-By / cookie / title，favicon 定长图标。"""

    protocol_version = "HTTP/1.1"

    def do_GET(self):  # noqa: N802 - http.server 的命名约定
        if self.path.startswith("/favicon.ico"):
            payload, headers = ICON_BYTES, {"Content-Type": "image/x-icon"}
        else:
            payload, headers = PAGE_BODY, PAGE_HEADERS
        self.send_response(200)
        for name, value in headers.items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):  # 静音：测试不该刷 access log
        return


@pytest.fixture()
def site():
    """127.0.0.1 上的临时端口站点，yield ``base_url``。"""
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield {"base_url": f"http://127.0.0.1:{server.server_address[1]}",
               "port": server.server_address[1]}
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.fixture()
def fake_resolver():
    """默认假 resolver：域名类资产补全一律注入它，绝不触发真实 DNS（零外网）。"""
    return FakeResolver({"A": ["203.0.113.10"], "CNAME": ["edge.demo.test."]})


def _closed_port() -> int:
    """拿一个刚被关掉的本地端口（探测必失败，且不用等超时）。"""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return int(port)


def _mock_client(icon: bytes = ICON_BYTES, body: bytes = PAGE_BODY,
                 tech_headers: dict[str, str] | None = None) -> httpx.Client:
    """注入用的 httpx 客户端：页面 + favicon 全由 MockTransport 给，零 socket。"""
    headers = {"Server": "nginx/1.24.0", "Content-Type": "text/html; charset=utf-8"}
    headers.update(tech_headers or {})

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.startswith("/favicon.ico"):
            return httpx.Response(200, headers={"content-type": "image/x-icon"}, content=icon)
        return httpx.Response(200, headers=headers, content=body)

    return httpx.Client(transport=httpx.MockTransport(handler))


# --------------------------------------------------------------------------- 1. MMH3
def test_mmh3_reference_vectors():
    """参考实现的已知值：b"hello" / 空串 / b"foo" 必须一字不差。"""
    assert mmh3_hash(b"hello") == 613153351
    assert mmh3_hash(b"") == 0
    assert mmh3_hash(b"foo") == -156908512
    # 有符号 / 无符号是同一个哈希的两种写法（负值不是错误）
    assert mmh3_hash_unsigned(b"hello") == 613153351
    assert mmh3_hash_unsigned(b"foo") == 0x100000000 - 156908512
    assert mmh3_hash(b"hello", 42) == -488910111


def test_mmh3_fixed_byte_vector():
    """固定字节串（含尾数与跨 4 字节块）：本仓库的回归锚点，任何算法改动都会红。"""
    assert mmh3_hash(bytes(range(256))) == -469103018
    assert mmh3_hash(b"AIAS-ENRICH-VECTOR") == 1542043371
    assert mmh3_hash(b"\x00" * 1000) == -211046128
    for label, payload, seed, expected in MMH3_VECTORS:
        assert mmh3_hash(payload, seed) == expected, label


def test_favicon_convention_is_base64_76_wrapped_then_mmh3():
    """favicon 惯例：先 base64（76 列折行 + 末尾换行），再对 ASCII 串取 mmh3。"""
    raw, expected = FAVICON_VECTOR
    encoded = favicon_b64(raw)
    assert encoded == base64.encodebytes(raw).decode("ascii")
    assert encoded.endswith("\n")
    assert all(len(line) <= 76 for line in encoded.splitlines())
    assert favicon_mmh3(raw) == expected
    assert favicon_mmh3(raw) == mmh3_hash(encoded.encode("ascii"))


def test_self_test_runs_all_vectors():
    """自带向量自检必须能被调用且全覆盖（不依赖装没装 mmh3 包）。"""
    results = self_test()
    assert len(results) == len(MMH3_VECTORS) + 1
    assert results["favicon(range64)"] == FAVICON_VECTOR[1]


# --------------------------------------------------------------------------- 2. 归并指纹
def test_same_favicon_bytes_same_hash_across_urls(fake_resolver):
    """同一张图、两个不同 URL、同一份图标字节 → 同一个 favicon_mmh3。"""
    graph = AssetGraph(clock=lambda: FIXED_TS)
    client = _mock_client()
    try:
        first = graph.upsert_http_service("http://a.demo.test")
        second = graph.upsert_http_service("http://b.demo.test")
        out_a = enrich_asset(first, graph, now=LATER_TS, resolver=fake_resolver, client=client)
        out_b = enrich_asset(second, graph, now=LATER_TS, resolver=fake_resolver, client=client)
    finally:
        client.close()
    asset_a, asset_b = graph.get(first), graph.get(second)
    assert out_a.favicon_mmh3 == out_b.favicon_mmh3 == favicon_mmh3(ICON_BYTES)
    assert asset_a.favicon_mmh3 == asset_b.favicon_mmh3
    assert asset_a.favicon_mmh3 and asset_b.favicon_mmh3
    assert str(favicon_mmh3(ICON_BYTES)) == asset_a.favicon_mmh3


# --------------------------------------------------------------------------- 3. DNS
def test_dns_success_branch_records_all_types():
    """成功分支：五类记录都折成文本，状态 ok，且不抛。"""
    resolver = FakeResolver({
        "A": ["203.0.113.9"],
        "AAAA": ["2001:db8::9"],
        "CNAME": ["edge.demo.test."],
        "TXT": ['"v=spf1 -all"'],
        "MX": ["10 mx.demo.test."],
    })
    result = resolve_dns("App.Demo.Test.", resolver=resolver)
    assert result.status == STATUS_OK
    assert result.host == "app.demo.test"
    assert result.values("A") == ["203.0.113.9"]
    assert result.values("CNAME") == ["edge.demo.test"]      # 尾点已归一
    assert result.values("TXT") == ["v=spf1 -all"]           # 引号已剥
    assert result.first("MX") == "10 mx.demo.test"
    assert result.addresses() == ["203.0.113.9", "2001:db8::9"]
    assert set(result.records) <= set(RECORD_TYPES)
    assert result.has_records and result.ok
    assert result.elapsed >= 0.0
    assert [call[1] for call in resolver.calls] == list(RECORD_TYPES)


def test_dns_timeout_branch_returns_status_not_raise():
    """超时分支：折成 ``timeout``，不给上层抛异常（补全不该被一个 DNS 卡死）。"""
    result = resolve_dns("slow.demo.test", resolver=TimeoutResolver())
    assert result.status == STATUS_TIMEOUT
    assert result.errors.get("A") == "timeout"
    assert result.has_records is False and result.ok is False
    assert result.as_dict()["status"] == STATUS_TIMEOUT


def test_dns_nxdomain_branch_stops_after_first_type():
    """nxdomain 分支：名字不存在，不再逐类型空转，状态直接判死。"""
    result = resolve_dns("gone.demo.test", resolver=NxDomainResolver())
    assert result.status == STATUS_NXDOMAIN
    assert result.errors.get("A") == "nxdomain"
    assert result.records == {}


def test_dns_skips_ip_literal_and_empty_host():
    """IP 字面量没有 A 记录可查；空主机名不该发查询。"""
    literal = resolve_dns("127.0.0.1", resolver=FakeResolver({"A": ["1.2.3.4"]}))
    assert literal.status == STATUS_SKIPPED
    assert literal.records == {}
    empty = resolve_dns("   ", resolver=FakeResolver())
    assert empty.status not in (STATUS_OK,)


# --------------------------------------------------------------------------- 4. 探测
def test_probe_local_site_title_length_server():
    """本地站点：状态码 / 标题 / Content-Length / Server / 技术栈与证据逐项对得上。"""
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}"
        result = probe_http(base)
        assert result.ok and result.error == ""
        assert result.status_code == 200
        assert result.content_length == len(PAGE_BODY)
        assert result.page_title == "Demo Console"
        assert "nginx" in result.server
        names = tech_names(result.tech)
        assert {"nginx", "express", "wordpress", "vue", "laravel"} <= set(names)
        evidence = tech_evidence(result.tech)
        assert evidence["nginx"].startswith("header:server")
        assert "cookie" in evidence["laravel"]
        assert result.technologies == names
        icon = fetch_favicon(base)
        assert icon == ICON_BYTES
        assert favicon_mmh3(icon) == favicon_mmh3(ICON_BYTES)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_probe_unreachable_returns_error_object():
    """打不开的端口：返回 error 对象而不是异常，且不带状态码。"""
    result = probe_http(f"http://127.0.0.1:{_closed_port()}", timeout=2.0)
    assert result.ok is False
    assert result.status_code is None
    assert result.error
    assert result.tech == []


def test_probe_redirect_limit_and_follow():
    """重定向 ≤3 跳：一次 302 后拿到最终页，final_url 是落地地址。"""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/jump":
            return httpx.Response(302, headers={"location": "/landing"})
        return httpx.Response(200, headers={"content-type": "text/html"},
                             content=b"<title>Landed</title>")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    try:
        result = probe_http("http://hop.demo.test/jump", client=client)
    finally:
        client.close()
    assert result.status_code == 200
    assert result.page_title == "Landed"
    assert result.final_url.endswith("/landing")


def test_tech_rules_cover_required_stack():
    """技术栈指纹表 ≥25 条，且必需的框架/中间件名一个不少。"""
    assert TECH_RULE_COUNT >= 25
    names = {rule.name for rule in TECH_RULES}
    required = {"nginx", "apache", "iis", "express", "spring", "php", "laravel", "thinkphp",
                "shiro", "vue", "react", "nextjs", "wordpress", "tomcat", "weblogic",
                "jenkins", "gitlab", "grafana"}
    assert required <= names
    # 三处证据来源都要有规则（header / cookie 名 / body）
    where = {rule.where for rule in TECH_RULES}
    assert {"header", "cookie", "body"} <= where
    hits = infer_tech({"x-powered-by": "PHP/8.1"}, {"think_lang": "zh-cn"},
                      "<html>whitelabel error page</html>")
    assert {"php", "thinkphp", "spring"} <= set(tech_names(hits))
    assert extract_title("<TITLE>  A \n B  </TITLE>") == "A B"
    assert extract_title("<html>no title</html>") == ""


# --------------------------------------------------------------------------- 5. C 段
def test_c_segment_default_off():
    """C 段扩展开关默认关：默认补全不产任何同段样本。"""
    assert C_SEGMENT_ENABLED_DEFAULT is False
    graph = AssetGraph(clock=lambda: FIXED_TS)
    asset_id = graph.upsert_ip("10.9.8.7")
    client = _mock_client()
    try:
        outcome = enrich_asset(asset_id, graph, now=LATER_TS, client=client)
    finally:
        client.close()
    assert outcome.c_segment == []


def test_c_segment_enabled_respects_limit():
    """开启后只生成同 /24 候选：条数 ≤ limit、不含自己、全部同段。"""
    peers = c_segment_peers("10.9.8.7", limit=5)
    assert len(peers) == 5
    assert "10.9.8.7" not in peers
    assert all(peer.startswith("10.9.8.") for peer in peers)
    assert c_segment_peers("10.9.8.7", limit=0) == []
    assert c_segment_peers("2001:db8::1", limit=8) == []
    assert c_segment_peers("not-an-ip", limit=8) == []

    graph = AssetGraph(clock=lambda: FIXED_TS)
    asset_id = graph.upsert_ip("10.9.8.7")
    client = _mock_client()
    try:
        outcome = enrich_asset(asset_id, graph, enable_c_segment=True, now=LATER_TS,
                               client=client, c_segment_limit=6)
    finally:
        client.close()
    assert 0 < len(outcome.c_segment) <= 6
    assert all(peer.startswith("10.9.8.") for peer in outcome.c_segment)


# --------------------------------------------------------------------------- 6. 回写
def test_enrich_writes_back_last_seen_technologies_favicon(site):
    """成功补全：三字段非空，``last_seen`` 钉在传入的 now 上，证据落 extra。"""
    graph = AssetGraph(clock=lambda: FIXED_TS)
    asset_id = graph.upsert_http_service(f"{site['base_url']}/")
    outcome = enrich_asset(asset_id, graph, now=LATER_TS)
    target = graph.get(asset_id)
    assert outcome.status == OUTCOME_OK and outcome.ok
    assert target.last_seen == LATER_STAMP == outcome.last_seen
    assert target.technologies and "nginx" in target.technologies
    assert target.favicon_mmh3 and target.favicon_mmh3 == str(favicon_mmh3(ICON_BYTES))
    assert target.status_code == 200
    assert target.content_length == len(PAGE_BODY)
    assert target.page_title == "Demo Console"
    evidence = target.extra["enrich"]["tech_evidence"]
    assert evidence["express"].startswith("header:x-powered-by")
    assert "enrich_error" not in target.extra
    json.dumps(outcome.as_dict())  # 结果必须可序列化（要进报告/日志）


def test_enrich_dns_writes_record_value_and_rows():
    """DNS 回写：分型落 subdomain 行，主行 record_value 收全量值，A 记录连带建 ip 资产。"""
    resolver = FakeResolver({
        "A": ["203.0.113.9"],
        "CNAME": ["edge.demo.test."],
        "TXT": ['"v=spf1 -all"'],
    })
    graph = AssetGraph(clock=lambda: FIXED_TS)
    asset_id = graph.upsert_subdomain("app.demo.test")
    client = _mock_client()
    try:
        outcome = enrich_asset(asset_id, graph, now=LATER_TS, resolver=resolver, client=client)
    finally:
        client.close()
    target = graph.get(asset_id)
    assert outcome.dns_status == STATUS_OK
    assert target.record_value, "主行 record_value 不能空"
    assert "203.0.113.9" in target.record_value
    assert "v=spf1 -all" in target.record_value
    rows = {(a.type, a.record_type): a for a in graph.iter_assets() if a.type == "subdomain"}
    assert rows[("subdomain", "A")].record_value == ["203.0.113.9"]
    assert rows[("subdomain", "CNAME")].record_value == ["edge.demo.test"]
    assert any(a.type == "ip" and a.ip == "203.0.113.9" for a in graph.iter_assets())
    assert "record_value" in outcome.updated


def test_enrich_failure_keeps_original_fields():
    """探测失败：三字段与 ``last_seen`` 一个不变，只留 ``enrich_error``（绝不置空）。"""
    graph = AssetGraph(clock=lambda: FIXED_TS)
    asset_id = graph.upsert_http_service(
        f"http://127.0.0.1:{_closed_port()}/",
        technologies=["seeded-tech"], favicon_mmh3="12345", page_title="Seeded",
    )
    outcome = enrich_asset(asset_id, graph, now=LATER_TS, timeout=2.0)
    target = graph.get(asset_id)
    assert outcome.status == OUTCOME_FAILED
    assert target.technologies == ["seeded-tech"]
    assert target.favicon_mmh3 == "12345"
    assert target.page_title == "Seeded"
    assert target.last_seen == FIXED_STAMP, "失败不该刷新 last_seen"
    error = target.extra.get("enrich_error")
    assert error and error["errors"] and error["probe"] != "ok"
    assert "probe:" in " ".join(error["errors"])


def test_enrich_partial_when_dns_fails_but_probe_works():
    """DNS nxdomain 但探测成功：状态 partial，图里保留探测结论并记 DNS 失败原因。"""
    graph = AssetGraph(clock=lambda: FIXED_TS)
    asset_id = graph.upsert_subdomain("gone.demo.test")
    client = _mock_client()
    try:
        outcome = enrich_asset(asset_id, graph, now=LATER_TS, resolver=NxDomainResolver(),
                               client=client)
    finally:
        client.close()
    target = graph.get(asset_id)
    assert outcome.status == OUTCOME_PARTIAL
    assert outcome.dns_status == STATUS_NXDOMAIN
    assert target.record_value == []
    assert target.technologies and target.favicon_mmh3
    assert "dns:nxdomain" in target.extra["enrich_error"]["errors"]


def test_enrich_graph_batch_fills_all_assets(fake_resolver):
    """批量跑一遍：每个资产三字段齐全，统计口径与 outcomes 一致。"""
    graph = AssetGraph(clock=lambda: FIXED_TS)
    ids = [graph.upsert_http_service(f"http://host{i}.demo.test") for i in range(3)]
    ids.append(graph.upsert_ip("10.9.8.7"))
    client = _mock_client()
    try:
        summary = enrich_graph(graph, types=("http_service",), now=LATER_TS,
                               resolver=fake_resolver, client=client)
        outcomes = enrich_assets(ids, graph, now=LATER_TS, resolver=fake_resolver, client=client)
    finally:
        client.close()
    assert summary["assets"] == len(summary["outcomes"]) == 3
    assert summary["ok"] + summary["partial"] + summary["failed"] + summary["skipped"] == 3
    assert len(outcomes) == 4
    for asset_id in ids:
        target = graph.get(asset_id)
        assert target.last_seen
        assert target.technologies
        assert target.favicon_mmh3


def test_enrich_unknown_asset_returns_failed_outcome():
    """不存在的 asset_id：返回 failed 结果，不抛。"""
    graph = AssetGraph(clock=lambda: FIXED_TS)
    outcome = enrich_asset(999, graph, now=LATER_TS)
    assert outcome.status == OUTCOME_FAILED
    assert outcome.errors == ["asset not found"]
