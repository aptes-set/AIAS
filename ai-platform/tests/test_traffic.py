"""S5.5-01 流量录制代理：真代理、真 TLS、真资产图的验收测试。

这里不 mock 任何东西：上游是真的 ``asyncio`` HTTP/HTTPS 服务（``127.0.0.1`` + 临时
端口），客户端是真的 ``httpx``（走代理、只信任本 CA），资产图是真的
``app.runtime.asset_graph.AssetGraph``。断言看的是「录到的事实」和「图里查得到什么」，
不是函数被调用过。

覆盖四条验收线：

1. CA：``ssl`` 上下文能加载；同域名两次签发返回**同一张**证书（缓存）；不同域名不同证书。
2. HTTP 正向代理：本地上游 + ``httpx`` 走代理 → store 里出现 1 条字段齐全的 exchange。
3. ``CONNECT`` + TLS MITM：本地 HTTPS 上游（CA 签的证书），客户端信任 CA → 明文请求被
   录制（``tls=True``，path/body 全在）。
4. 参数提取 + 归一化合并 + 入图隔离：四类位置都提取到，随机 query/时间戳归一后同端点
   合并成 1 个 endpoint，upsert 后 ``AssetGraph`` 查得到且 ``task_source=traffic``，
   另一个 task 查不到。

全部测试只连 ``127.0.0.1``，不碰外网。
"""

from __future__ import annotations

import asyncio
import json
import socket
import ssl
from pathlib import Path
from typing import Any

import httpx
import pytest
from cryptography.x509.oid import NameOID

from app.runtime.asset_graph import AssetGraph
from app.traffic.traffic_ca import CertificateAuthority, CertificateError
from app.traffic.traffic_extract import (
    candidate_from_exchange,
    derive_endpoints,
    endpoints_for_task,
    extract_params,
    mask_value,
    normalize_path,
    publish_exchange,
    sync_task,
    upsert_endpoint,
)
from app.traffic.traffic_proxy import ProxyConfig, TrafficProxy, split_authority
from app.traffic.traffic_record import (
    CrossTaskAccessError,
    HttpExchange,
    TrafficStore,
    decode_body,
    normalize_body_text,
    normalize_query,
)

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")


# --------------------------------------------------------------------- 夹具
@pytest.fixture()
def ca() -> CertificateAuthority:
    authority = CertificateAuthority()
    try:
        yield authority
    finally:
        authority.cleanup()


@pytest.fixture()
def store() -> TrafficStore:
    instance = TrafficStore()
    try:
        yield instance
    finally:
        instance.close()


@pytest.fixture()
def graph() -> AssetGraph:
    return AssetGraph()


# --------------------------------------------------------------------- 本地上游
class LocalUpstream:
    """本地 HTTP/HTTPS 上游：把收到的请求原样记下来，回一个可预期的响应。

    ``mode`` 决定响应形态，用来覆盖录制的三条分支：
    ``json``（Content-Length）、``chunked``（分块）、``hang``（永不应答，测超时）、
    ``close``（不应答直接断，测 reset）。
    """

    def __init__(self, *, ca: CertificateAuthority | None = None, tls: bool = False,
                 mode: str = "json", delay: float = 0.0) -> None:
        self.ca = ca
        self.tls = tls
        self.mode = mode
        self.delay = delay
        self.seen: list[dict[str, Any]] = []
        self._server: asyncio.AbstractServer | None = None
        self.port = 0

    async def start(self) -> int:
        ssl_ctx = self.ca.server_context("127.0.0.1") if self.tls and self.ca else None
        self._server = await asyncio.start_server(
            self._handle, "127.0.0.1", 0, ssl=ssl_ctx
        )
        self.port = int(self._server.sockets[0].getsockname()[1])
        return self.port

    async def stop(self) -> None:
        server, self._server = self._server, None
        if server is not None:
            server.close()
            try:
                await server.wait_closed()
            except Exception:  # noqa: BLE001
                pass

    def _record(self, head: bytes, body: bytes) -> None:
        lines = head.decode("latin-1").split("\r\n")
        headers: dict[str, str] = {}
        for line in lines[1:]:
            if ":" in line:
                name, _, value = line.partition(":")
                headers[name.strip().lower()] = value.strip()
        self.seen.append(
            {"line": lines[0], "headers": headers, "body": body.decode("utf-8", "replace")}
        )

    async def _handle(self, reader: asyncio.StreamReader,
                      writer: asyncio.StreamWriter) -> None:
        try:
            while True:
                head = await reader.readuntil(b"\r\n\r\n")
                if not head:
                    return
                length = 0
                for line in head.split(b"\r\n"):
                    if line.lower().startswith(b"content-length:"):
                        length = int(line.split(b":", 1)[1].strip() or 0)
                body = await reader.readexactly(length) if length else b""
                self._record(head, body)
                if self.delay:
                    await asyncio.sleep(self.delay)
                if self.mode == "hang":
                    await asyncio.sleep(30)
                    return
                if self.mode == "close":
                    writer.close()
                    return
                payload = json.dumps(
                    {"ok": True, "method": head.split(b" ")[0].decode(),
                     "path": head.split(b" ")[1].decode(),
                     "echo": body.decode("utf-8", "replace")}
                ).encode()
                if self.mode == "chunked":
                    writer.write(
                        b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                        b"Transfer-Encoding: chunked\r\n\r\n"
                    )
                    for start in range(0, len(payload), 17):
                        piece = payload[start:start + 17]
                        writer.write(f"{len(piece):x}\r\n".encode() + piece + b"\r\n")
                    writer.write(b"0\r\n\r\n")
                else:
                    writer.write(
                        b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                        b"Content-Length: %d\r\n\r\n" % len(payload) + payload
                    )
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionResetError, BrokenPipeError):
            return
        finally:
            try:
                writer.close()
            except Exception:  # noqa: BLE001
                pass


def free_port() -> int:
    """拿一个当前空闲的 127.0.0.1 端口（用完就释放，仅用于构造「没人监听」的地址）。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


# --------------------------------------------------------------------- 1. CA
def test_ca_root_is_self_signed_and_ten_years(ca: CertificateAuthority) -> None:
    """根证书：自签、CA:TRUE、有效期 ≥ 10 年（客户端导入一次能长期用）。"""
    cert = ca.ca_cert
    assert cert.subject == cert.issuer
    common_names = cert.issuer.get_attributes_for_oid(NameOID.COMMON_NAME)
    assert common_names[0].value == ca.common_name
    validity = (cert.not_valid_after_utc - cert.not_valid_before_utc).days
    assert validity >= 3650
    assert ca.ca_cert_path.exists() and ca.ca_key_path.exists()
    assert b"BEGIN CERTIFICATE" in ca.ca_cert_path.read_bytes()


def test_ca_verify_context_can_be_loaded(ca: CertificateAuthority) -> None:
    """``load_verify_context()`` 产出可用的客户端上下文：对方证书要能真正验过。"""
    ctx = ca.load_verify_context()
    assert isinstance(ctx, ssl.SSLContext)
    assert ctx.verify_mode == ssl.CERT_REQUIRED
    assert ctx.check_hostname is True
    assert ctx.cert_store_stats()["x509_ca"] >= 1
    # 换成 PEM 文件也能建上下文（外部客户端/浏览器导入路径）
    ctx2 = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx2.load_verify_locations(cafile=str(ca.ca_cert_path))
    assert ctx2.cert_store_stats()["x509_ca"] >= 1


def test_leaf_cache_returns_same_certificate(ca: CertificateAuthority) -> None:
    """同域名两次签发必须拿到同一张证书（缓存命中不重签）。"""
    first = ca.leaf_for("api.example.test")
    second = ca.leaf_for("api.example.test")
    assert first is second
    assert first.serial == second.serial
    assert first.cert_pem == second.cert_pem
    assert ca.cache_stats() == {"hits": 1, "misses": 1, "leaves": 1}
    forced = ca.leaf_for("api.example.test", force=True)
    assert forced.serial != first.serial  # 强制重签确实是新的
    assert ca.cache_stats()["misses"] == 2


def test_different_hosts_get_different_certificates(ca: CertificateAuthority) -> None:
    """不同域名不同证书，且 SAN 里写着对应域名/IP（从证书结构里读，不看 PEM 文本）。"""
    from cryptography import x509
    from cryptography.x509.oid import ExtensionOID

    one = ca.leaf_for("api.example.test")
    two = ca.leaf_for("admin.example.test")
    ip = ca.leaf_for("127.0.0.1")
    assert one.serial != two.serial != ip.serial
    assert len({one.cert_pem, two.cert_pem, ip.cert_pem}) == 3

    def san_of(pem: bytes) -> list[str]:
        cert = x509.load_pem_x509_certificate(pem)
        ext = cert.extensions.get_extension_for_oid(ExtensionOID.SUBJECT_ALTERNATIVE_NAME)
        names = []
        for name in ext.value:
            names.append(str(getattr(name, "value", name)))
        return names

    assert "api.example.test" in san_of(one.cert_pem)
    assert "admin.example.test" in san_of(two.cert_pem)
    assert "127.0.0.1" in san_of(ip.cert_pem)
    # leaf 不是 CA，链路上只有本 CA 能签它
    leaf_cert = x509.load_pem_x509_certificate(one.cert_pem)
    assert leaf_cert.issuer == ca.ca_cert.subject
    assert leaf_cert.signature_hash_algorithm is not None


def test_ca_pem_roundtrip_keeps_identity(ca: CertificateAuthority, tmp_path: Path) -> None:
    """PEM 落盘再加载，指纹一致；缺文件时报证书层错误而不是静默新建一张。"""
    saved_cert, saved_key = ca.save(tmp_path / "ca-out")
    assert saved_cert.exists() and saved_key.exists()
    reloaded = CertificateAuthority.load(tmp_path / "ca-out")
    assert reloaded.ca_fingerprint == ca.ca_fingerprint
    assert reloaded.leaf_for("api.example.test").cert_pem
    with pytest.raises(CertificateError):
        CertificateAuthority.load(tmp_path / "missing-dir")


# --------------------------------------------------------------------- 2. HTTP 代理
def test_http_proxy_records_one_full_exchange(ca: CertificateAuthority,
                                              store: TrafficStore) -> None:
    """真实链路：httpx → 代理 → 本地上游，store 里必须出现 1 条字段齐全的交换。"""

    async def scenario() -> dict[str, Any]:
        upstream = LocalUpstream()
        up_port = await upstream.start()
        proxy = TrafficProxy(ca=ca, store=store, task_id=11, port=0, upstream_timeout=5.0)
        port = await proxy.start()
        try:
            async with httpx.AsyncClient(proxy=proxy.url, timeout=10.0) as client:
                resp = await client.get(
                    f"http://127.0.0.1:{up_port}/api/items?page=2",
                    headers={"X-Trace-Id": "abc123", "User-Agent": "pytest-recorder"},
                )
            assert resp.status_code == 200
            assert resp.json()["ok"] is True
            assert len(store.list(11)) == 1
            exchange = store.list(11)[0]
            return {"exchange": exchange, "upstream": upstream.seen, "port": port}
        finally:
            await proxy.stop()
            await upstream.stop()

    result = asyncio.run(scenario())
    exchange: HttpExchange = result["exchange"]
    assert exchange.method == "GET"
    assert exchange.url == f"http://127.0.0.1:{exchange.port}/api/items?page=2"
    assert exchange.path == "/api/items"
    assert exchange.query == "page=2"
    assert exchange.resp_status == 200
    assert exchange.tls is False
    assert exchange.headers["x-trace-id"] == "abc123"
    assert exchange.headers["user-agent"] == "pytest-recorder"
    assert json.loads(exchange.resp_body)["path"] == "/api/items?page=2"
    assert exchange.duration_ms >= 0.0
    assert exchange.req_body == ""
    # 上游确实收到了代理转发的请求（不是本地伪造的响应）
    assert result["upstream"][0]["line"].endswith("/api/items?page=2 HTTP/1.1")


def test_http_proxy_records_post_body_and_headers(ca: CertificateAuthority,
                                                  store: TrafficStore) -> None:
    """POST 的 JSON 体、Content-Type、自定义头都要全量录下来。"""

    async def scenario() -> HttpExchange:
        upstream = LocalUpstream()
        up_port = await upstream.start()
        proxy = TrafficProxy(ca=ca, store=store, task_id=12, port=0)
        await proxy.start()
        try:
            async with httpx.AsyncClient(proxy=proxy.url, timeout=10.0) as client:
                resp = await client.post(
                    f"http://127.0.0.1:{up_port}/api/login",
                    json={"user": "bob", "password": "hunter2"},
                    headers={"X-Api-Version": "3", "Cookie": "sid=abcd1234"},
                )
            assert resp.status_code == 200
            assert proxy.last_error == ""
            return store.list(12)[0]
        finally:
            await proxy.stop()
            await upstream.stop()

    exchange = asyncio.run(scenario())
    assert exchange.method == "POST"
    assert json.loads(exchange.req_body)["user"] == "bob"
    assert exchange.headers["content-type"].startswith("application/json")
    assert exchange.headers["x-api-version"] == "3"
    assert exchange.headers["cookie"] == "sid=abcd1234"
    assert exchange.resp_status == 200


def test_proxy_port_zero_reports_real_port(ca: CertificateAuthority,
                                           store: TrafficStore) -> None:
    """``port=0`` 时 ``start()`` 必须回报内核分配的真实端口，且该端口真的在监听。"""

    async def scenario() -> tuple[int, int]:
        proxy = TrafficProxy(ca=ca, store=store, task_id=13, port=0)
        reported = await proxy.start()
        assert reported == proxy.port
        assert reported != 0
        open_port = free_port()
        try:
            reader, writer = await asyncio.open_connection("127.0.0.1", reported)
            writer.write(b"GET http://127.0.0.1:1/x HTTP/1.1\r\nHost: 127.0.0.1:1\r\n\r\n")
            await writer.drain()
            head = await reader.readuntil(b"\r\n\r\n")
            writer.close()
            assert head.startswith(b"HTTP/1.1 502")
            return reported, open_port
        finally:
            await proxy.stop()

    reported, _ = asyncio.run(scenario())
    assert 1024 < reported < 65536


def test_upstream_unreachable_returns_502_and_records_error(
        ca: CertificateAuthority, store: TrafficStore) -> None:
    """上游连不上：必须回 502，并把错误码记进 exchange（不是静默丢连接）。"""
    dead_port = free_port()

    async def scenario() -> tuple[int, int]:
        proxy = TrafficProxy(ca=ca, store=store, task_id=14, port=0, upstream_timeout=3.0)
        await proxy.start()
        try:
            async with httpx.AsyncClient(proxy=proxy.url, timeout=15.0) as client:
                resp = await client.get(f"http://127.0.0.1:{dead_port}/nope")
            return resp.status_code, len(store.list(14))
        finally:
            await proxy.stop()

    status, recorded = asyncio.run(scenario())
    assert status == 502
    assert recorded == 1
    exchange = store.list(14)[0]
    assert exchange.resp_status == 502
    assert exchange.error in {"upstream_unreachable", "upstream_reset", "upstream_timeout"}


def test_upstream_timeout_returns_502(ca: CertificateAuthority,
                                      store: TrafficStore) -> None:
    """上游挂住不回：代理按 ``upstream_timeout`` 回 502 而不是无限等。"""

    async def scenario() -> None:
        upstream = LocalUpstream(mode="hang")
        up_port = await upstream.start()
        proxy = TrafficProxy(ca=ca, store=store, task_id=15, port=0,
                             upstream_timeout=0.5, connect_timeout=1.0,
                             read_timeout=5.0)
        await proxy.start()
        try:
            async with httpx.AsyncClient(proxy=proxy.url, timeout=20.0) as client:
                resp = await client.get(f"http://127.0.0.1:{up_port}/slow")
            assert resp.status_code == 502
        finally:
            await proxy.stop()
            await upstream.stop()

    asyncio.run(scenario())
    exchange = store.list(15)[0]
    assert exchange.error == "upstream_timeout"
    assert exchange.resp_status == 502


def test_chunked_response_body_recorded(ca: CertificateAuthority,
                                        store: TrafficStore) -> None:
    """分块响应：录到的是拼好的体，客户端也拿到完整 JSON。"""

    async def scenario() -> dict[str, Any]:
        upstream = LocalUpstream(mode="chunked")
        up_port = await upstream.start()
        proxy = TrafficProxy(ca=ca, store=store, task_id=16, port=0)
        await proxy.start()
        try:
            async with httpx.AsyncClient(proxy=proxy.url, timeout=10.0) as client:
                resp = await client.get(f"http://127.0.0.1:{up_port}/api/list")
            return {"status": resp.status_code, "body": resp.json()}
        finally:
            await proxy.stop()
            await upstream.stop()

    result = asyncio.run(scenario())
    assert result["status"] == 200
    assert result["body"]["ok"] is True
    exchange = store.list(16)[0]
    assert "chunked" in exchange.resp_headers.get("transfer-encoding", "")
    assert json.loads(exchange.resp_body)["path"] == "/api/list"


# --------------------------------------------------------------------- 3. CONNECT + MITM
def test_connect_mitm_records_plaintext_https(ca: CertificateAuthority,
                                              store: TrafficStore) -> None:
    """CONNECT + 动态证书 MITM：HTTPS 请求的明文路径与方法必须被录到。"""

    async def scenario() -> dict[str, Any]:
        upstream = LocalUpstream(ca=ca, tls=True)
        up_port = await upstream.start()
        proxy = TrafficProxy(ca=ca, store=store, task_id=21, port=0)
        await proxy.start()
        try:
            async with httpx.AsyncClient(proxy=proxy.url, timeout=15.0,
                                         verify=ca.load_verify_context()) as client:
                resp = await client.get(
                    f"https://127.0.0.1:{up_port}/v1/secure?token=abc",
                    headers={"X-Auth": "bearer-xyz"},
                )
            return {"status": resp.status_code, "body": resp.json(),
                    "tunnels": proxy.stats["tunnels"]}
        finally:
            await proxy.stop()
            await upstream.stop()

    result = asyncio.run(scenario())
    assert result["status"] == 200
    assert result["body"]["ok"] is True
    assert result["tunnels"] == 1
    exchanges = store.list(21)
    assert len(exchanges) == 1
    exchange = exchanges[0]
    assert exchange.tls is True
    assert exchange.method == "GET"
    assert exchange.url.startswith("https://127.0.0.1:")
    assert exchange.path == "/v1/secure"
    assert exchange.query == "token=abc"
    assert exchange.headers["x-auth"] == "bearer-xyz"
    assert exchange.resp_status == 200
    assert exchange.extra.get("sni") == "127.0.0.1"


def test_mitm_leaf_is_cached_across_connections(ca: CertificateAuthority,
                                                store: TrafficStore) -> None:
    """两次 CONNECT 到同一域名只签一次证书（缓存复用，不逐请求重签）。"""

    async def scenario() -> dict[str, Any]:
        upstream = LocalUpstream(ca=ca, tls=True)
        up_port = await upstream.start()
        proxy = TrafficProxy(ca=ca, store=store, task_id=22, port=0)
        await proxy.start()
        try:
            async with httpx.AsyncClient(proxy=proxy.url, timeout=15.0,
                                         verify=ca.load_verify_context()) as client:
                await client.get(f"https://127.0.0.1:{up_port}/a")
                await client.get(f"https://127.0.0.1:{up_port}/b")
            return {"stats": ca.cache_stats(), "tunnels": proxy.stats["tunnels"]}
        finally:
            await proxy.stop()
            await upstream.stop()

    result = asyncio.run(scenario())
    assert result["tunnels"] >= 1
    assert result["stats"]["leaves"] == 1
    assert len(store.list(22)) >= 2


# --------------------------------------------------------------------- 4. 参数提取
def test_extract_four_param_locations() -> None:
    """query / body-json / header / cookie 四类位置都要能提出来，且带样例值。"""
    exchange = HttpExchange(
        id=1,
        task_id=1,
        method="POST",
        url="https://api.example.test/v1/login?next=%2Fhome&_t=1712345678901",
        headers={
            "content-type": "application/json",
            "x-api-version": "3",
            "cookie": "sid=abcd1234; theme=dark",
            "host": "api.example.test",
            "content-length": "63",
        },
        req_body=json.dumps({"user": "bob", "password": "hunter2", "age": 30}),
        resp_status=200,
    )
    params = extract_params(exchange)
    locations = {p.location for p in params}
    assert locations == {"query", "body-json", "header", "cookie"}
    by_key = {(p.location, p.name): p.value for p in params}
    assert by_key[("query", "next")] == "/home"
    assert by_key[("body-json", "user")] == "bob"
    assert by_key[("body-json", "age")] == "30"
    assert by_key[("header", "x-api-version")] == "3"
    assert by_key[("cookie", "theme")] == "dark"
    # 密钥类样例值必须脱敏（只留长度提示），cookie 会话号不能原样落图
    assert by_key[("body-json", "password")] == "<secret:7>"
    assert "abcd1234" not in by_key[("cookie", "sid")]
    # hop-by-hop 头不算参数
    assert ("header", "host") not in by_key


def test_form_body_params_detected() -> None:
    """form-urlencoded 体走 body-form 位置。"""
    exchange = HttpExchange(
        task_id=1, method="POST", url="http://127.0.0.1:1/login",
        headers={"content-type": "application/x-www-form-urlencoded"},
        req_body="u=bob&p=secret123&remember=1",
    )
    params = {(p.location, p.name): p.value for p in extract_params(exchange)}
    assert params[("body-form", "u")] == "bob"
    assert params[("body-form", "remember")] == "1"


def test_randomized_requests_merge_into_one_endpoint() -> None:
    """三次「同端点但时间戳/随机数不同」的请求 → 合并为 1 个 endpoint。"""
    common = {
        "task_id": 31,
        "method": "GET",
        "headers": {"x-request-id": "9f8e7d6c5b4a"},
        "resp_status": 200,
    }
    exchanges = [
        HttpExchange(id=1, url="https://api.example.test/v1/users/42/orders?"
                               "_t=1712345678901&page=2&nonce=6f1c2d3e4a5b6c7d", **common),
        HttpExchange(id=2, url="https://api.example.test/v1/users/77/orders?"
                               "_t=1712345999999&page=2&nonce=a1b2c3d4e5f60718", **common),
        HttpExchange(id=3, url="https://api.example.test/v1/users/9/orders?"
                               "ts=1712345123456&page=2", **common),
    ]
    endpoints = derive_endpoints(exchanges)
    assert len(endpoints) == 1
    only = endpoints[0]
    assert only.path == "/v1/users/{id}/orders"
    assert only.count == 3
    assert only.query_names == ["page"]  # 随机/时间戳参数不进端点身份
    kept, dropped = normalize_query(
        "page=2&_t=1712345678901&nonce=6f1c2d3e4a5b6c7d&q=abc")
    assert kept == [("page", "2"), ("q", "abc")]
    assert [name for name, _ in dropped] == ["_t", "nonce"]


def test_normalization_strips_timestamps_and_hashes() -> None:
    """归一化：体里的时间戳/UUID/长 hex 抹掉，两次不同请求因此可以判等。"""
    first = normalize_body_text(
        '{"ts":1712345678901,"id":"0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0",'
        '"digest":"deadbeefdeadbeefdeadbeef","at":"2026-12-14T03:04:05Z"}')
    second = normalize_body_text(
        '{"ts":1712399999999,"id":"11111111-2222-3333-4444-555555555555",'
        '"digest":"ffffffffffffffffffffffff","at":"2026-12-15T09:08:07Z"}')
    assert first == second
    assert "<ts13>" in first and "<uuid>" in first and "<hex>" in first


def test_mask_value_and_path_template() -> None:
    """样例值脱敏与路径模板化：这两件事决定入图后会不会泄漏/能不能合并。"""
    assert mask_value("password", "hunter2") == "<secret:7>"
    assert mask_value("email", "bob@example.com") == "b***@example.com"
    assert mask_value("phone", "13812345678") == "138****78"
    assert mask_value("q", "abc") == "abc"
    assert len(mask_value("note", "x" * 40)) < 40
    assert normalize_path("/v1/users/42/orders") == "/v1/users/{id}/orders"
    assert normalize_path("/v1/users/0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0") == (
        "/v1/users/{uuid}")
    assert normalize_path("/static/") == "/static"
    assert normalize_path("") == "/"


# --------------------------------------------------------------------- 5. 资产图
def test_upsert_endpoint_lands_in_asset_graph(graph: AssetGraph) -> None:
    """推导出的 endpoint 真要写进 ``AssetGraph``，且 provenance 是 traffic。"""
    exchange = HttpExchange(
        id=1, task_id=41, method="POST",
        url="https://api.example.test/v1/login?next=%2Fhome&_t=1712345678901",
        headers={"content-type": "application/json", "x-api-version": "3",
                 "cookie": "sid=abcd1234"},
        req_body=json.dumps({"user": "bob", "password": "hunter2"}),
        resp_status=200, resp_body='{"ok":true}', duration_ms=12.5,
    )
    candidate = candidate_from_exchange(exchange)
    asset_id = upsert_endpoint(graph, candidate, task_id=41)
    assert asset_id > 0
    asset = graph.get(asset_id)
    assert asset is not None
    assert asset.type == "endpoint"
    assert asset.method == "POST"
    assert asset.url == "https://api.example.test/v1/login?next="
    assert asset.task_source == "traffic"
    assert 41 in asset.task_ids
    assert asset.domain == "api.example.test"
    # 参数位置与样例值都进图（这是后续注入该喂哪里的依据）
    params = {(p.location, p.name): p.value for p in asset.params}
    assert params[("query", "next")] == "/home"
    assert params[("body-json", "user")] == "bob"
    assert params[("body-json", "password")] == "<secret:7>"
    assert params[("header", "x-api-version")] == "3"
    assert ("cookie", "sid") in params
    # 幂等：同端点再写一次只合并，不新增
    before = len(graph.by_type("endpoint"))
    upsert_endpoint(graph, candidate, task_id=41)
    assert len(graph.by_type("endpoint")) == before


def test_asset_graph_is_isolated_by_task(graph: AssetGraph) -> None:
    """task 41 的 endpoint，task 42 查不到（跨任务不可读）。"""
    exchange = HttpExchange(id=1, task_id=41, method="GET",
                            url="http://api.example.test/v1/only-41",
                            resp_status=200)
    publish_exchange(graph, exchange, task_id=41)
    mine = endpoints_for_task(graph, 41)
    assert [a.url for a in mine] == ["http://api.example.test/v1/only-41"]
    assert endpoints_for_task(graph, 42) == []
    assert endpoints_for_task(graph, 41, method="POST") == []
    assert endpoints_for_task(graph, 41, method="GET")


def test_sync_task_publishes_all_endpoints(graph: AssetGraph, store: TrafficStore) -> None:
    """批量 sync：一个 task 的录制变成多个 endpoint 资产，参数合并到同一个。"""
    store.add(HttpExchange(method="GET", url="http://h.example.test/a/1?_t=1712345678901",
                           resp_status=200), task_id=51)
    store.add(HttpExchange(method="GET", url="http://h.example.test/a/2?_t=1712345999999",
                           resp_status=200), task_id=51)
    store.add(HttpExchange(method="POST", url="http://h.example.test/a",
                           headers={"content-type": "application/json"},
                           req_body='{"x":1}', resp_status=201), task_id=51)
    store.add(HttpExchange(method="GET", url="http://h.example.test/other",
                           resp_status=200), task_id=52)
    ids = sync_task(graph, store, 51)
    assert len(ids) == 2
    urls = sorted(a.url for a in endpoints_for_task(graph, 51))
    assert urls == ["http://h.example.test/a", "http://h.example.test/a/{id}"]
    assert endpoints_for_task(graph, 52) == []
    assert all(a.task_source == "traffic" for a in endpoints_for_task(graph, 51))


def test_proxy_auto_publishes_into_graph(ca: CertificateAuthority, store: TrafficStore,
                                         graph: AssetGraph) -> None:
    """代理挂上 graph 后，一次真实请求就自动 upsert（不用手工 sync）。"""

    async def scenario() -> int:
        upstream = LocalUpstream()
        up_port = await upstream.start()
        proxy = TrafficProxy(ca=ca, store=store, task_id=61, graph=graph, port=0)
        await proxy.start()
        try:
            async with httpx.AsyncClient(proxy=proxy.url, timeout=10.0) as client:
                resp = await client.get(f"http://127.0.0.1:{up_port}/api/report?id=7")
            assert resp.status_code == 200
            return proxy.stats["published"]
        finally:
            await proxy.stop()
            await upstream.stop()

    published = asyncio.run(scenario())
    assert published == 1
    assets = endpoints_for_task(graph, 61)
    assert len(assets) == 1
    assert assets[0].task_source == "traffic"
    assert assets[0].url.endswith("/api/report?id=")
    assert {(p.location, p.name) for p in assets[0].params} >= {("query", "id")}


# --------------------------------------------------------------------- 6. 存储隔离
def test_store_blocks_cross_task_reads(store: TrafficStore) -> None:
    """store 层硬隔离：跨 task 读 id 直接抛 CrossTaskAccessError，不是返回 None。"""
    kept = store.add(HttpExchange(method="GET", url="http://a.example.test/x"),
                     task_id=71)
    store.add(HttpExchange(method="GET", url="http://a.example.test/y"), task_id=72)
    assert store.count(71) == 1 and store.count(72) == 1
    assert [e.url for e in store.list(71)] == ["http://a.example.test/x"]
    assert [e.url for e in store.list(72)] == ["http://a.example.test/y"]
    assert store.get(71, kept.id) is kept
    with pytest.raises(CrossTaskAccessError):
        store.get(72, kept.id)
    with pytest.raises(KeyError):
        store.get(71, 10_000)
    assert store.clear(71) == 1
    assert store.count(71) == 0 and store.count(72) == 1


def test_store_sqlite_persistence(tmp_path: Path) -> None:
    """sqlite 落盘：换个 store 实例仍能按 task 读回同一份录制。"""
    db = tmp_path / "traffic.db"
    first = TrafficStore(db_path=str(db))
    exchange = HttpExchange(method="PUT", url="http://a.example.test/v1/item/5",
                            headers={"x-token": "t0ken"}, req_body='{"n":1}',
                            resp_status=204)
    first.add(exchange, task_id=81)
    first.add(HttpExchange(method="GET", url="http://a.example.test/only-82"),
              task_id=82)
    first.close()

    second = TrafficStore(db_path=str(db))
    try:
        loaded = second.load_task(81)
        assert len(loaded) == 1
        assert loaded[0].method == "PUT"
        assert loaded[0].url.endswith("/v1/item/5")
        assert loaded[0].resp_status == 204
        assert loaded[0].headers["x-token"] == "t0ken"
        assert second.load_task(82)[0].url.endswith("/only-82")
        assert second.load_task(99) == []
    finally:
        second.close()


# --------------------------------------------------------------------- 7. 杂项行为
def test_upstream_cert_failure_returns_502(ca: CertificateAuthority,
                                           store: TrafficStore) -> None:
    """上游证书不由本 CA 签发：代理必须拒连并回 502（不是静默降级成不校验）。"""

    async def scenario() -> int:
        foreign = CertificateAuthority(common_name="Foreign CA")
        upstream = LocalUpstream(ca=foreign, tls=True)
        up_port = await upstream.start()
        proxy = TrafficProxy(ca=ca, store=store, task_id=17, port=0,
                             verify_upstream=True, connect_timeout=3.0)
        await proxy.start()
        try:
            async with httpx.AsyncClient(proxy=proxy.url, timeout=15.0,
                                         verify=ca.load_verify_context()) as client:
                resp = await client.get(f"https://127.0.0.1:{up_port}/cert-mismatch")
            assert resp.json()["error"] == "upstream_tls_error"
            return resp.status_code
        finally:
            await proxy.stop()
            await upstream.stop()
            foreign.cleanup()

    status = asyncio.run(scenario())
    assert status == 502
    exchange = store.list(17)[0]
    assert exchange.error == "upstream_tls_error"
    assert exchange.resp_status == 502
    assert "证书" in exchange.extra.get("error_detail", "") or exchange.extra


def test_store_groups_same_endpoint(store: TrafficStore) -> None:
    """store 层同端点合并：随机 query 抹掉后 3 条记录归到 1 个端点键。"""
    store.add(HttpExchange(method="GET", url="http://a.example.test/v1/x?_t=1712345678901",
                           resp_status=200), task_id=19)
    store.add(HttpExchange(method="GET", url="http://a.example.test/v1/x?_t=1712345999999",
                           resp_status=200), task_id=19)
    store.add(HttpExchange(method="GET", url="http://a.example.test/v1/y",
                           resp_status=200), task_id=19)
    assert store.count(19) == 3
    assert store.endpoint_count(19) == 2
    groups = store.group_by_endpoint(19)
    assert sorted(len(v) for v in groups.values()) == [1, 2]


def test_split_authority_variants() -> None:
    """CONNECT/绝对 URI 的 authority 解析：IPv4、域名、IPv6、缺端口。"""
    assert split_authority("127.0.0.1:8443", 443) == ("127.0.0.1", 8443)
    assert split_authority("api.example.test", 443) == ("api.example.test", 443)
    assert split_authority("Example.test:80", 443) == ("example.test", 80)
    assert split_authority("[::1]:9000", 443) == ("::1", 9000)


def test_decode_body_handles_binary() -> None:
    """二进制体用 base64 记录，文本体原样记录——不能因为不是 UTF-8 就把体丢掉。"""
    assert decode_body(b"hello") == "hello"
    assert decode_body(b"\xff\xfe\x00\x01").startswith("base64:")
    assert decode_body("") == ""
    assert decode_body("base64:aGk=").startswith("base64:")


def test_proxy_requires_positive_task_id(ca: CertificateAuthority) -> None:
    """task_id 是隔离的锚点，缺省或非正数直接拒绝构造。"""
    with pytest.raises(ValueError):
        TrafficProxy(ca=ca, task_id=0)
    with pytest.raises(TypeError):
        TrafficProxy(ca=ca, task_id=1, no_such_option=True)


def test_proxy_config_overrides_are_applied(ca: CertificateAuthority) -> None:
    """``ProxyConfig`` + 关键字覆盖都要落到实际使用的配置上。"""
    config = ProxyConfig(host="127.0.0.1", port=0, upstream_timeout=3.5)
    proxy = TrafficProxy(ca=ca, task_id=1, config=config, mitm=False,
                         connect_timeout=1.5)
    assert proxy.config.upstream_timeout == 3.5
    assert proxy.config.mitm is False
    assert proxy.config.connect_timeout == 1.5
    assert proxy.url == "http://127.0.0.1:0"


def test_tunnel_only_mode_records_connect(ca: CertificateAuthority,
                                          store: TrafficStore) -> None:
    """``mitm=False`` 时退化成纯隧道：不解密，但仍记一条 CONNECT（说明录过这条隧道）。"""

    async def scenario() -> None:
        upstream = LocalUpstream(ca=ca, tls=True)
        up_port = await upstream.start()
        proxy = TrafficProxy(ca=ca, store=store, task_id=91, port=0, mitm=False)
        await proxy.start()
        try:
            async with httpx.AsyncClient(proxy=proxy.url, timeout=15.0,
                                         verify=ca.load_verify_context()) as client:
                resp = await client.get(f"https://127.0.0.1:{up_port}/tunnel")
            assert resp.status_code == 200
        finally:
            await proxy.stop()
            await upstream.stop()

    asyncio.run(scenario())
    exchanges = store.list(91)
    assert len(exchanges) == 1
    assert exchanges[0].method == "CONNECT"
    assert exchanges[0].tls is True
    assert exchanges[0].extra.get("tunnel") is True
    
