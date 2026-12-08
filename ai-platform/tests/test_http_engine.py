"""
M2 可编程请求引擎测试。

跑法（容器内）：
    docker exec sentinel-ai python -m pytest /app/tests/test_http_engine.py -v

不依赖外网：使用 backend:8080/actuator/health 与一个不可达地址做错误分支覆盖。
"""
from __future__ import annotations

import socket
import asyncio

import pytest

from app.collector.spec import RequestSpec, ResponseSpec
from app.collector.http_engine import get_engine, close_engine
from app.collector.importer import parse_curl, parse_burp, parse_har, parse_any
from app.collector.exporter import to_curl, to_har


BACKEND_HEALTH = "http://backend:8080/actuator/health"


def _backend_host_resolves() -> bool:
    """backend 是 compose 服务名，只有容器网络内才解析得到。"""
    try:
        socket.getaddrinfo("backend", 8080)
        return True
    except OSError:
        return False


pytestmark = pytest.mark.skipif(
    not _backend_host_resolves(),
    reason="需要 compose 内网（backend:8080）；宿主机请用 docker exec aias-ai pytest 跑本文件",
)


@pytest.fixture(scope="module")
def engine():
    return get_engine()


@pytest.mark.asyncio
async def test_get_health(engine):
    resp = await engine.execute(RequestSpec(method="GET", url=BACKEND_HEALTH))
    assert resp.status == 200
    assert resp.body_hash and resp.body_hash.startswith("sha256:")
    assert resp.error is None


@pytest.mark.asyncio
async def test_custom_header(engine):
    spec = RequestSpec(method="GET", url=BACKEND_HEALTH,
                       headers={"User-Agent": "test-ua", "X-Test": "1"})
    resp = await engine.execute(spec)
    assert resp.status == 200


@pytest.mark.asyncio
async def test_post_json_body(engine):
    spec = RequestSpec(method="POST", url=BACKEND_HEALTH,
                       body='{"ping":1}', body_encoding="json")
    resp = await engine.execute(spec)
    assert resp.status in (200, 400, 404, 405)


@pytest.mark.asyncio
async def test_head_method(engine):
    resp = await engine.execute(RequestSpec(method="HEAD", url=BACKEND_HEALTH))
    assert resp.status in (200, 405)


@pytest.mark.asyncio
async def test_options_method(engine):
    resp = await engine.execute(RequestSpec(method="OPTIONS", url=BACKEND_HEALTH))
    assert resp.status in (200, 204, 405)


@pytest.mark.asyncio
async def test_cookies(engine):
    spec = RequestSpec(method="GET", url=BACKEND_HEALTH, cookies={"a": "1", "b": "2"})
    resp = await engine.execute(spec)
    assert resp.status == 200


@pytest.mark.asyncio
async def test_http10(engine):
    resp = await engine.execute(RequestSpec(method="GET", url=BACKEND_HEALTH, http_version="1.0"))
    assert resp.status in (200, 400, 505)


@pytest.mark.asyncio
async def test_http11(engine):
    resp = await engine.execute(RequestSpec(method="GET", url=BACKEND_HEALTH, http_version="1.1"))
    assert resp.status == 200


@pytest.mark.asyncio
async def test_timeout(engine):
    spec = RequestSpec(method="GET", url="http://10.255.255.1:9/", timeout=0.5)
    resp = await engine.execute(spec)
    assert resp.status is None
    assert resp.error is not None


@pytest.mark.asyncio
async def test_invalid_url(engine):
    resp = await engine.execute(RequestSpec(method="GET", url=""))
    assert resp.error == "url 为空"


@pytest.mark.asyncio
async def test_no_redirects(engine):
    resp = await engine.execute(RequestSpec(method="GET", url=BACKEND_HEALTH, follow_redirects=False))
    assert resp.status == 200


def test_parse_curl_simple():
    spec = parse_curl("curl 'http://example.com/api?x=1'")
    assert spec.method == "GET"
    assert "example.com" in spec.url


def test_parse_curl_post_json():
    spec = parse_curl("""curl -X POST 'https://t.com/login' -H 'Content-Type: application/json' -d '{"u":"a","p":"b"}'""")
    assert spec.method == "POST"
    assert spec.body_encoding == "json"
    assert '"u":"a"' in spec.body


def test_parse_curl_cookie():
    spec = parse_curl("curl -b 'sid=abc; role=admin' http://t.com/")
    assert spec.cookies.get("sid") == "abc"
    assert spec.cookies.get("role") == "admin"


def test_parse_burp():
    raw = """POST /api/order?id=1 HTTP/1.1
Host: example.com
Content-Type: application/json
Cookie: sid=abc

{"id":1}"""
    spec = parse_burp(raw)
    assert spec.method == "POST"
    assert spec.url == "http://example.com/api/order?id=1"
    assert spec.cookies.get("sid") == "abc"
    assert spec.body_encoding == "json"


def test_parse_har():
    har = {"log": {"entries": [
        {"request": {"method": "GET", "url": "http://a.com/x", "headers": [], "cookies": [], "httpVersion": "HTTP/1.1"}},
        {"request": {"method": "POST", "url": "http://a.com/y", "headers": [{"name": "Content-Type", "value": "application/json"}],
                     "cookies": [], "httpVersion": "HTTP/2", "postData": {"text": '{"a":1}'}}},
    ]}}
    specs = parse_har(har)
    assert len(specs) == 2
    assert specs[0].method == "GET"
    assert specs[1].body_encoding == "json"
    assert specs[1].http_version == "2"


def test_parse_any_curl():
    assert isinstance(parse_any("curl http://a.com/"), RequestSpec)


def test_parse_any_burp():
    assert isinstance(parse_any("GET /x HTTP/1.1\nHost: a.com\n\n"), RequestSpec)


def test_to_curl_roundtrip():
    spec = RequestSpec(method="POST", url="http://t.com/a",
                       headers={"Content-Type": "application/json"}, body='{"x":1}')
    cmd = to_curl(spec)
    assert cmd.startswith("curl")
    assert "-X POST" in cmd
    assert "http://t.com/a" in cmd


def test_to_har():
    spec = RequestSpec(method="GET", url="http://t.com/")
    resp = ResponseSpec(status=200, body="ok", elapsed_ms=10)
    har = to_har([(spec, resp)])
    assert har["log"]["version"] == "1.2"
    assert len(har["log"]["entries"]) == 1
    assert har["log"]["entries"][0]["response"]["status"] == 200
