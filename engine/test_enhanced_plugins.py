import pytest
import json
from unittest.mock import patch
from plugins.http_header_plugin import HttpHeaderPlugin
from plugins.cookie_audit_plugin import CookieAuditPlugin
from plugins.config_check_plugin import ConfigCheckPlugin
from plugins.sensitive_file_plugin import SensitiveFilePlugin
from plugins.api_route_plugin import ApiRoutePlugin


class Headers(dict):
    """自定义字典，添加 getall 方法以模拟 aiohttp 的 CIMultiDict"""
    def getall(self, key, default=None):
        value = self.get(key, default)
        if value is None:
            return default or []
        if isinstance(value, list):
            return value
        return [value]


class MockResponse:
    def __init__(self, status=200, headers=None, body="", content_type="text/plain"):
        self.status = status
        self.headers = Headers(headers or {})
        self._body = body
        self.content_type = content_type

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        pass

    async def text(self, *args, **kwargs):
        return self._body

    async def read(self, *args, **kwargs):
        if isinstance(self._body, bytes):
            return self._body
        return self._body.encode('utf-8')

    async def json(self, *args, **kwargs):
        if isinstance(self._body, (dict, list)):
            return self._body
        return json.loads(self._body)

    def getall(self, name, default=None):
        return self.headers.getall(name, default)


class MockSession:
    def __init__(self, response_map, post_response_map=None):
        self.response_map = response_map
        self.post_response_map = post_response_map or {}

    def get(self, url, **kwargs):
        if url in self.response_map:
            return self.response_map[url]
        base_url = url.split('?')[0]
        if base_url in self.response_map:
            return self.response_map[base_url]
        return MockResponse(status=404)

    def post(self, url, **kwargs):
        if url in self.post_response_map:
            return self.post_response_map[url]
        return MockResponse(status=404)

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        pass


def make_session(response_map, post_response_map=None):
    return MockSession(response_map, post_response_map)


# ==================== HTTP 安全头插件测试 ====================

@pytest.mark.asyncio
async def test_http_header_all_present():
    plugin = HttpHeaderPlugin()
    headers = {
        "Content-Security-Policy": "default-src 'self'",
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        "Strict-Transport-Security": "max-age=31536000",
        "Referrer-Policy": "strict-origin-when-cross-origin",
        "Permissions-Policy": "geolocation=(self)",
        "X-XSS-Protection": "1; mode=block",
        "Cross-Origin-Opener-Policy": "same-origin",
        "Cross-Origin-Resource-Policy": "same-origin",
        "Cross-Origin-Embedder-Policy": "require-corp",
        "Expect-CT": "max-age=86400, enforce",
        "Feature-Policy": "geolocation 'self'",
        "Access-Control-Allow-Origin": "https://example.com",
    }
    mock_response = MockResponse(status=200, headers=headers)
    session = make_session({"http://example.com": mock_response})
    with patch('aiohttp.ClientSession', return_value=session):
        result = await plugin.run("http://example.com")
    assert result["score"] == 87


@pytest.mark.asyncio
async def test_http_header_missing_and_invalid():
    plugin = HttpHeaderPlugin()
    headers = {
        "Content-Security-Policy": "default-src 'self'",
        "X-Content-Type-Options": "nosniff",
        "Server": "nginx/1.18.0",
    }
    mock_response = MockResponse(status=200, headers=headers)
    session = make_session({"http://example.com": mock_response})
    with patch('aiohttp.ClientSession', return_value=session):
        result = await plugin.run("http://example.com")
    assert result["score"] == 16


@pytest.mark.asyncio
async def test_http_header_error_handling():
    plugin = HttpHeaderPlugin()

    def mock_get(url, **kwargs):
        raise Exception("Connection refused")

    session = MockSession({})
    session.get = mock_get
    with patch('aiohttp.ClientSession', return_value=session):
        result = await plugin.run("http://example.com")
    assert result["error"] is not None
    assert result["score"] == 0


# ==================== Cookie 审计插件测试 ====================

@pytest.mark.asyncio
async def test_cookie_all_secure():
    plugin = CookieAuditPlugin()
    set_cookie = "session=abc123; Path=/; HttpOnly; Secure; SameSite=Strict"
    headers = {"Set-Cookie": set_cookie}
    mock_response = MockResponse(status=200, headers=headers)
    session = make_session({"http://example.com": mock_response})
    with patch('aiohttp.ClientSession', return_value=session):
        result = await plugin.run("http://example.com")
    # Path=/ 被视为过宽，因此至少有一个问题
    assert result["total_issues"] == 1
    assert any("Path" in i["issue"] for i in result["issues"])


@pytest.mark.asyncio
async def test_cookie_missing_flags():
    plugin = CookieAuditPlugin()
    set_cookie = "session=abc123; Path=/"
    headers = {"Set-Cookie": set_cookie}
    mock_response = MockResponse(status=200, headers=headers)
    session = make_session({"http://example.com": mock_response})
    with patch('aiohttp.ClientSession', return_value=session):
        result = await plugin.run("http://example.com")
    # 缺失 Secure、HttpOnly、SameSite 三项，加上 Path 过宽和敏感 Cookie 未加密共五项
    assert result["total_issues"] == 5


@pytest.mark.asyncio
async def test_cookie_samesite_none_insecure():
    plugin = CookieAuditPlugin()
    set_cookie = "session=abc123; Path=/; SameSite=None"
    headers = {"Set-Cookie": set_cookie}
    mock_response = MockResponse(status=200, headers=headers)
    session = make_session({"http://example.com": mock_response})
    with patch('aiohttp.ClientSession', return_value=session):
        result = await plugin.run("http://example.com")
    high_risk = [i for i in result["issues"] if i["risk"] == "高"]
    assert len(high_risk) >= 1


# ==================== 配置风险插件测试 ====================

@pytest.mark.asyncio
async def test_config_check_actuator_found():
    plugin = ConfigCheckPlugin()
    response_map = {
        "http://example.com/actuator": MockResponse(
            status=200,
            body='{"_links":{"self":{"href":"http://example.com/actuator"}}}',
            headers={"Content-Type": "application/json"}
        ),
    }
    session = make_session(response_map)
    with patch('aiohttp.ClientSession', return_value=session):
        result = await plugin.run("http://example.com")
    assert len(result["findings"]) >= 1
    paths = [f["path"] for f in result["findings"]]
    assert "/actuator" in paths


@pytest.mark.asyncio
async def test_config_check_debug_enabled():
    plugin = ConfigCheckPlugin()
    response_map = {
        "http://example.com/console?debug=true": MockResponse(
            status=200,
            body="debug=true, traceback...",
        ),
    }
    session = make_session(response_map)
    with patch('aiohttp.ClientSession', return_value=session):
        result = await plugin.run("http://example.com")
    assert any(f["path"] == "/console?debug=true" for f in result["findings"])


@pytest.mark.asyncio
async def test_config_check_no_issues():
    plugin = ConfigCheckPlugin()
    session = make_session({})
    with patch('aiohttp.ClientSession', return_value=session):
        result = await plugin.run("http://example.com")
    assert len(result["findings"]) == 0


# ==================== 敏感文件插件测试 ====================

@pytest.mark.asyncio
async def test_sensitive_file_git_config():
    plugin = SensitiveFilePlugin()
    response_map = {
        "http://example.com/.git/config": MockResponse(
            status=200,
            body="[core]\n\trepositoryformatversion = 0\n",
        ),
    }
    session = make_session(response_map)
    with patch('aiohttp.ClientSession', return_value=session):
        result = await plugin.run("http://example.com")
    assert any(f["path"] == "/.git/config" for f in result["found_files"])


@pytest.mark.asyncio
async def test_sensitive_file_aws_credentials():
    plugin = SensitiveFilePlugin()
    response_map = {
        "http://example.com/.aws/credentials": MockResponse(
            status=200,
            body="[default]\naws_access_key_id = AKIA...\n",
        ),
    }
    session = make_session(response_map)
    with patch('aiohttp.ClientSession', return_value=session):
        result = await plugin.run("http://example.com")
    assert any(f["path"] == "/.aws/credentials" for f in result["found_files"])


@pytest.mark.asyncio
async def test_sensitive_file_dockerfile():
    plugin = SensitiveFilePlugin()
    # 插件中路径已改为小写 /dockerfile，测试必须匹配
    response_map = {
        "http://example.com/dockerfile": MockResponse(
            status=200,
            body="FROM python:3.9\nRUN pip install flask\n",
        ),
    }
    session = make_session(response_map)
    with patch('aiohttp.ClientSession', return_value=session):
        result = await plugin.run("http://example.com")
    assert any(f["path"] == "/dockerfile" for f in result["found_files"])


# ==================== API 路由插件测试 ====================

@pytest.mark.asyncio
async def test_api_route_from_page_and_js():
    plugin = ApiRoutePlugin()
    response_map = {
        "http://example.com": MockResponse(
            status=200,
            body='<html><script src="/static/app.js"></script></html>',
        ),
        "http://example.com/static/app.js": MockResponse(
            status=200,
            body='const api = "/api/v1/users";\nconst admin = "/admin/dashboard";',
        ),
    }
    session = make_session(response_map)
    with patch('aiohttp.ClientSession', return_value=session):
        result = await plugin.run("http://example.com")
    paths = [r["path"] for r in result["found_routes"]]
    assert "/api/v1/users" in paths
    assert "/admin/dashboard" in paths


@pytest.mark.asyncio
async def test_api_route_swagger():
    plugin = ApiRoutePlugin()
    swagger_json = {
        "openapi": "3.0.0",
        "paths": {
            "/api/v1/pets": {"get": {}},
            "/api/v1/users": {"post": {}}
        }
    }
    response_map = {
        "http://example.com": MockResponse(status=200, body="<html></html>"),
        "http://example.com/v2/api-docs": MockResponse(
            status=200,
            body=json.dumps(swagger_json),
            headers={"Content-Type": "application/json"}
        ),
    }
    session = make_session(response_map)
    with patch('aiohttp.ClientSession', return_value=session):
        result = await plugin.run("http://example.com")
    paths = [r["path"] for r in result["found_routes"]]
    assert "/api/v1/pets" in paths
    assert "/api/v1/users" in paths


@pytest.mark.asyncio
async def test_api_route_graphql():
    plugin = ApiRoutePlugin()
    introspection_response = {
        "data": {
            "__schema": {
                "queryType": {"name": "Query"},
                "mutationType": {"name": "Mutation"}
            }
        }
    }
    response_map = {
        "http://example.com": MockResponse(status=200, body="<html></html>"),
    }
    post_response_map = {
        "http://example.com/graphql": MockResponse(
            status=200,
            body=json.dumps(introspection_response),
            headers={"Content-Type": "application/json"}
        ),
    }
    session = make_session(response_map, post_response_map)
    with patch('aiohttp.ClientSession', return_value=session):
        result = await plugin.run("http://example.com")
    paths = [r["path"] for r in result["found_routes"]]
    assert "/graphql" in paths