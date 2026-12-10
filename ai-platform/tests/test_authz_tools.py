"""P12-A 认证授权感知工具：schema 契约、判定器、本地临时靶场。

铁律：**不打公网**。所有网络路径都打 ``127.0.0.1`` 上的临时 ``http.server``
（``ThreadingHTTPServer`` 随机端口），JWT/JS 内容是纯函数输入。
"""
from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import inspect
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest

from app.agent.authz_tools import (
    AUTHZ_HANDLERS,
    AUTHZ_TOOL_SCHEMAS,
    EVIL_DOMAIN,
    WEAK_SECRETS,
    decode_jwt,
    extract_js_artifacts,
    graphql_schema_dump,
    js_api_extract,
    jwt_forge,
    jwt_inspect,
    oauth_flow_map,
)

CONTRACT_NAMES = {
    "graphql_schema_dump",
    "jwt_inspect",
    "jwt_forge",
    "oauth_flow_map",
    "js_api_extract",
}

# ---------------------------------------------------------------------------
# 本地临时 HTTP 靶场（127.0.0.1，随机端口，无外网）
# ---------------------------------------------------------------------------


def _reply_json(handler, status: int, payload: dict) -> None:
    body = json.dumps(payload).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def _reply_text(handler, status: int, text: str,
                content_type: str = "application/javascript") -> None:
    body = text.encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", content_type)
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def _reply_redirect(handler, status: int, location: str) -> None:
    handler.send_response(status)
    handler.send_header("Location", location)
    handler.send_header("Content-Length", "0")
    handler.end_headers()


def _read_body(handler) -> bytes:
    length = int(handler.headers.get("Content-Length") or 0)
    if not length:
        return b""
    raw = handler.rfile.read(length)
    handler._body_read = getattr(handler, "_body_read", 0) + len(raw)
    return raw


class _Router(BaseHTTPRequestHandler):
    """按 (method, path) 分发的极简 handler；未命中返回 404 JSON。"""

    router: dict = {}
    # N-31：ready 探测专用路径。真实路由表里不会出现这个前缀，
    # 探测请求永远返回 200，用来证明 serve_forever 已经把请求接进分发逻辑。
    READY_PATH = "/__ready__"

    def _dispatch(self) -> None:
        parsed = urlsplit(self.path)
        if parsed.path == self.READY_PATH:
            _reply_text(self, 200, "ready", "text/plain")
            return
        route = self.router.get((self.command, parsed.path))
        if route is None:
            _reply_json(self, 404, {"error": "no route", "path": parsed.path})
        else:
            route(self, parsed)
        self._drain_request_body()

    def _drain_request_body(self) -> None:
        """把 handler 没读的请求体读完再关连接。

        2026-12-10 G-04 偶发 ``ReadError``（连接重置）的根因就在这里：handler 不读
        POST 体（例如 ``test_graphql_non_json_endpoint_is_explained`` 的 ``/page``
        只回 HTML），``http.server`` 直接 ``close()`` 一个还有未读数据的 socket，
        内核发 RST 而不是 FIN，客户端可能连已经收到的响应一起丢掉 → ReadError。
        读完剩下的字节，关闭就退化成正常 FIN。
        """
        try:
            pending = int(self.headers.get("Content-Length") or 0) - getattr(
                self, "_body_read", 0)
        except (TypeError, ValueError):
            pending = 0
        if pending > 0:
            try:
                self.rfile.read(pending)
            except Exception:  # noqa: BLE001 收尾失败不影响已发出的响应
                self.close_connection = True

    do_GET = _dispatch
    do_POST = _dispatch

    def log_message(self, *args):  # 保持 pytest 输出干净
        return


# ready 探测：最多等这么多秒，探测通过才把 base_url 交给用例
READY_TIMEOUT_S = 5.0
_READY_POLL_S = 0.02


def _wait_until_ready(base: str, timeout_s: float = READY_TIMEOUT_S) -> None:
    """轮询 ``/__ready__`` 直到 200 或超时（N-31 的 ready 探测）。

    ``local_server()`` 以前是"起线程就返回"，第一个请求偶尔落在半启动的 server 上，
    于是只能在用例里"整条再跑一次"兜底。现在探测不过就当场抛错 —— 用例不会带着
    半启动的 server 继续跑，重试补丁因此可以拿掉。
    """
    import httpx  # 局部导入：本文件大部分用例是纯函数，不需要 httpx

    deadline = time.monotonic() + timeout_s
    last = "no attempt"
    with httpx.Client(timeout=0.5, trust_env=False) as client:
        while time.monotonic() < deadline:
            try:
                response = client.get(f"{base}{_Router.READY_PATH}")
                if response.status_code == 200:
                    return
                last = f"status={response.status_code}"
            except Exception as exc:  # noqa: BLE001 探测期任何传输错误都只用来拼报错
                last = f"{type(exc).__name__}: {exc}"
            time.sleep(_READY_POLL_S)
    raise RuntimeError(f"local_server not ready within {timeout_s}s ({last})")


@contextlib.contextmanager
def local_server(router: dict):
    handler_cls = type("_LocalRouter", (_Router,), {"router": router})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        _wait_until_ready(base)
        yield base
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5.0)


# ---------------------------------------------------------------------------
# JWT 构造工具
# ---------------------------------------------------------------------------

_DIGEST = {"HS256": hashlib.sha256, "HS384": hashlib.sha384, "HS512": hashlib.sha512}


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def make_token(header: dict, payload: dict, secret: str | None = None,
               alg: str = "HS256") -> str:
    head = _b64(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    body = _b64(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{head}.{body}"
    if secret is None:
        return signing_input + "."
    digest = hmac.new(secret.encode("utf-8"), signing_input.encode("ascii"),
                      _DIGEST[alg]).digest()
    return f"{signing_input}.{_b64(digest)}"


# ---------------------------------------------------------------------------
# 1. 认证器：schema + handlers
# ---------------------------------------------------------------------------


def test_schemas_and_handlers_cover_contract_names():
    schemas: dict[str, dict] = {}
    for item in AUTHZ_TOOL_SCHEMAS:
        assert item["type"] == "function"
        fn = item["function"]
        assert fn["name"], "schema 必须有 name"
        assert fn["description"], f"{fn['name']} 必须有 description"
        params = fn["parameters"]
        assert params["type"] == "object"
        assert isinstance(params.get("required"), list)
        assert set(params["required"]) <= set(params["properties"])
        schemas[fn["name"]] = params

    assert set(schemas) == CONTRACT_NAMES
    assert set(AUTHZ_HANDLERS) == CONTRACT_NAMES, "HANDLERS 必须覆盖全部 schema 名"

    assert schemas["graphql_schema_dump"]["required"] == ["url"]
    assert schemas["jwt_inspect"]["required"] == ["token"]
    assert schemas["oauth_flow_map"]["required"] == ["authorize_url"]
    assert "headers" in schemas["graphql_schema_dump"]["properties"]
    assert "variant" in schemas["graphql_schema_dump"]["properties"]
    assert {"token", "claims", "alg", "secret", "kid"} <= set(
        schemas["jwt_forge"]["properties"])
    assert {"url", "content"} <= set(schemas["js_api_extract"]["properties"])
    assert "redirect_uri" in schemas["oauth_flow_map"]["properties"]


def test_handlers_are_async_with_kernel_signature():
    for name, handler in AUTHZ_HANDLERS.items():
        assert inspect.iscoroutinefunction(handler), name
        params = list(inspect.signature(handler).parameters)
        assert params[:3] == ["args", "user_id", "task_id"], name
        sig = inspect.signature(handler)
        assert sig.parameters["user_id"].default == 0
        assert sig.parameters["task_id"].default == ""


# ---------------------------------------------------------------------------
# 2. GraphQL
# ---------------------------------------------------------------------------

INTROSPECTION_OK = {"data": {"__schema": {
    "queryType": {"name": "Query"},
    "mutationType": {"name": "Mutation"},
    "subscriptionType": None,
    "types": [
        {"kind": "OBJECT", "name": "Query", "fields": [
            {"name": "user", "args": [{"name": "id"}]},
            {"name": "flag_graphql", "args": []},
        ]},
        {"kind": "OBJECT", "name": "Mutation", "fields": [
            {"name": "deleteUser", "args": [{"name": "id"}]},
            {"name": "updateRole", "args": [{"name": "userId"}, {"name": "role"}]},
            {"name": "ping", "args": []},
        ]},
    ],
}}}


@pytest.mark.asyncio
async def test_graphql_introspection_enabled_path():
    seen: dict = {}

    def graphql(handler, parsed):
        body = json.loads(_read_body(handler) or b"{}")
        seen["query"] = body.get("query") or ""
        seen["auth"] = handler.headers.get("Authorization")
        seen["variant"] = (parse_qs(parsed.query).get("variant") or [""])[0]
        _reply_json(handler, 200, INTROSPECTION_OK)

    with local_server({("POST", "/graphql"): graphql}) as base:
        out = await graphql_schema_dump({
            "url": f"{base}/graphql?variant=a",
            "variant": "b",
            "headers": {"Authorization": "Bearer t"},
        })

    assert "__schema" in seen["query"], "必须发标准 introspection 查询"
    assert "__Type" in seen["query"], "introspection 必须带类型片段"
    assert seen["variant"] == "b", "variant 必须覆盖 URL 里已有的同名参数"
    assert seen["auth"] == "Bearer t", "headers 必须透传"
    assert out["ok"] is True
    assert out["introspection_enabled"] is True
    assert out["types_count"] == 2
    assert {"user", "flag_graphql"} <= set(out["queries"])
    assert {"deleteUser", "updateRole", "ping"} <= set(out["mutations"])
    dangers = {item["name"]: item["category"] for item in out["dangerous_fields"]}
    assert dangers["deleteUser"] == "destructive"
    assert dangers["updateRole"] == "privilege"
    assert "ping" not in dangers
    assert all(item["reason"] for item in out["dangerous_fields"])
    assert out["risk_level"] == "high"
    assert "introspection 开启" in out["reason"]


@pytest.mark.asyncio
async def test_graphql_introspection_disabled_falls_back_to_half_blind_probe():
    def graphql(handler, parsed):
        body = json.loads(_read_body(handler) or b"{}")
        query = body.get("query") or ""
        if "__type" in query:
            _reply_json(handler, 200, {"data": {"__type": {
                "name": "Query",
                "fields": [{"name": "user"}, {"name": "flag_graphql"}],
            }}})
        else:
            _reply_json(handler, 200, {"errors": [
                {"message": "GraphQL introspection is not allowed"}]})

    with local_server({("POST", "/graphql"): graphql}) as base:
        out = await graphql_schema_dump({"url": f"{base}/graphql"})

    assert out["ok"] is True
    assert out["introspection_enabled"] is False
    assert out["types_count"] == 0
    assert out["mutations"] == []
    assert out["probe"]["half_blind"] is True
    assert "flag_graphql" in out["queries"]
    assert out["risk_level"] == "medium"
    assert any("introspection is not allowed" in err for err in out["errors"])
    assert "半盲" in out["reason"]


def test_local_server_is_ready_before_handoff():
    """N-31：上下文一交出来，服务端就必须已经能应答（第一次请求就是 200）。"""
    import httpx

    def ping(handler, parsed):
        _reply_text(handler, 200, "pong", "text/plain")

    with local_server({("GET", "/ping"): ping}) as base:
        with httpx.Client(timeout=2, trust_env=False) as client:
            assert client.get(f"{base}/ping").status_code == 200


def test_ready_probe_really_times_out_on_dead_port():
    """N-31：探测失败必须显式报错，不能"等不到也照跑"。"""
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        dead_port = sock.getsockname()[1]

    started = time.monotonic()
    with pytest.raises(RuntimeError):
        _wait_until_ready(f"http://127.0.0.1:{dead_port}", timeout_s=0.2)
    assert time.monotonic() - started < 3.0


@pytest.mark.asyncio
async def test_graphql_non_json_endpoint_is_explained():
    def page(handler, parsed):
        _reply_text(handler, 200, "<html>login</html>", "text/html")

    # N-31（2026-12-11）：不再对整条用例"重试一次"。原来偶发 ReadError 的两个原因都已收口：
    #   ① local_server() 起线程后先做 ready 探测（_wait_until_ready），不 ready 不交句柄；
    #   ② _Router._drain_request_body 把 handler 没读完的 POST 体读完再关连接，
    #      避免 close() 带未读数据触发 RST，把客户端已经收到但还没读走的响应冲掉。
    # 因此一次请求就必须拿到 200 + HTML 的"不是 JSON"判定。
    with local_server({("POST", "/page"): page}) as base:
        out = await graphql_schema_dump({"url": f"{base}/page"})

    assert out["ok"] is False
    assert out["introspection_enabled"] is False
    assert "不是 JSON" in out["reason"]


@pytest.mark.asyncio
async def test_graphql_missing_url_is_error():
    out = await graphql_schema_dump({})
    assert out["ok"] is False
    assert "url required" in out["error"]
    assert out["reason"]


# ---------------------------------------------------------------------------
# 3. JWT
# ---------------------------------------------------------------------------


def test_decode_jwt_handles_missing_segments():
    info = decode_jwt("abc")
    assert info["malformed"] is True
    assert info["reason"]


@pytest.mark.asyncio
async def test_jwt_inspect_detects_alg_none():
    token = make_token({"alg": "none", "typ": "JWT"},
                       {"sub": "admin", "role": "admin", "iat": 1}, secret=None)
    out = await jwt_inspect({"token": token})
    assert out["ok"] is True
    assert out["alg"] == "none"
    assert out["alg_none"]["verdict"] == "confirmed"
    assert "未签名" in out["alg_none"]["reason"]
    assert out["verdict"] == "critical"
    assert out["risk_level"] == "critical"
    assert out["claims"]["privilege_claims"] == ["role"]
    assert any(item["claim"] == "role" and item["severity"] == "high"
               for item in out["claim_risks"])
    assert out["reason"]


@pytest.mark.asyncio
async def test_jwt_inspect_detects_kid_traversal():
    token = make_token({"alg": "HS256", "kid": "../../dev/null"},
                       {"sub": "u"}, secret="n0t-1n-d1ct-9f8e7d6c5b4a")
    out = await jwt_inspect({"token": token})
    assert out["kid_traversal"]["verdict"] == "confirmed"
    assert "dev/null" in out["kid_traversal"]["reason"]
    assert out["alg_none"]["verdict"] == "refuted"
    assert out["verdict"] == "high"
    assert any("kid" in hint for hint in out["hints"]), "必须给出下一步动作提示"


@pytest.mark.asyncio
async def test_jwt_inspect_weak_hmac_confirmed_and_refuted():
    assert 20 <= len(WEAK_SECRETS) <= 45, "弱密钥字典应为 20–40 条量级"

    hit = make_token({"alg": "HS256", "typ": "JWT"}, {"sub": "u"}, secret="secret")
    out = await jwt_inspect({"token": hit})
    assert out["weak_hmac"]["verdict"] == "confirmed"
    assert out["weak_hmac"]["secret"] == "secret"
    assert "一致" in out["weak_hmac"]["reason"]
    assert out["verdict"] == "critical"

    miss = make_token({"alg": "HS256", "typ": "JWT"}, {"sub": "u"},
                      secret="n0t-1n-d1ct-9f8e7d6c5b4a")
    out2 = await jwt_inspect({"token": miss})
    assert out2["weak_hmac"]["verdict"] == "refuted"
    assert out2["weak_hmac"]["tried"] >= 20
    assert out2["alg_none"]["verdict"] == "refuted"


@pytest.mark.asyncio
async def test_jwt_inspect_unknown_alg_and_bad_token():
    rs = make_token({"alg": "RS256", "typ": "JWT"}, {"sub": "u"}, secret="x")
    out = await jwt_inspect({"token": rs})
    assert out["weak_hmac"]["verdict"] == "unknown"
    assert "非 HMAC" in out["weak_hmac"]["reason"]

    bad = await jwt_inspect({"token": "not-a-jwt"})
    assert bad["ok"] is False
    assert "reason" in bad


@pytest.mark.asyncio
async def test_jwt_forge_none_roundtrip_through_inspect():
    base = make_token({"alg": "HS256", "kid": "k1"}, {"sub": "user", "role": "user"},
                      secret="n0t-1n-d1ct-9f8e7d6c5b4a")
    forged = await jwt_forge({"token": base,
                              "claims": {"sub": "admin", "role": "admin"},
                              "alg": "none"})
    assert forged["ok"] is True
    assert forged["token"].endswith(".")
    assert forged["header"]["alg"] == "none"
    assert forged["payload"]["sub"] == "admin"
    assert forged["reason"]

    seen = await jwt_inspect({"token": forged["token"]})
    assert seen["payload"]["sub"] == "admin"
    assert seen["header"]["kid"] == "k1", "未指定的 header 必须从基线 token 继承"
    assert seen["alg_none"]["verdict"] == "confirmed"


@pytest.mark.asyncio
async def test_jwt_forge_hs256_with_secret_and_kid_injection():
    base = make_token({"alg": "HS256"}, {"sub": "user"}, secret="n0t-1n-d1ct-9f8e7d6c5b4a")
    forged = await jwt_forge({"token": base, "claims": {"sub": "admin"},
                              "alg": "HS256", "secret": "secret",
                              "kid": "../../dev/null"})
    assert forged["ok"] is True
    assert forged["header"]["kid"] == "../../dev/null"
    assert forged["signature_len"] > 0

    seen = await jwt_inspect({"token": forged["token"]})
    assert seen["payload"]["sub"] == "admin"
    assert seen["weak_hmac"]["verdict"] == "confirmed"
    assert seen["weak_hmac"]["secret"] == "secret"
    assert seen["kid_traversal"]["verdict"] == "confirmed"


@pytest.mark.asyncio
async def test_jwt_forge_defaults_to_unsigned_when_only_claims_given():
    forged = await jwt_forge({"claims": {"sub": "admin"}})
    assert forged["ok"] is True
    assert forged["header"]["alg"] == "none"
    assert forged["token"].endswith(".")
    seen = await jwt_inspect({"token": forged["token"]})
    assert seen["payload"]["sub"] == "admin"
    assert seen["alg_none"]["verdict"] == "confirmed"


@pytest.mark.asyncio
async def test_jwt_forge_rejects_incomplete_or_unsupported_input():
    no_secret = await jwt_forge({"alg": "HS256", "claims": {"sub": "admin"}})
    assert no_secret["ok"] is False
    assert "secret" in no_secret["error"]
    assert no_secret["reason"]

    bad_claims = await jwt_forge({"claims": "[1, 2]"})
    assert bad_claims["ok"] is False

    bad_alg = await jwt_forge({"alg": "RS256", "claims": {"sub": "admin"}})
    assert bad_alg["ok"] is False
    assert "unsupported" in bad_alg["error"]

    bad_base = await jwt_forge({"token": "garbage", "claims": {"a": 1}})
    assert bad_base["ok"] is False


# ---------------------------------------------------------------------------
# 4. OAuth
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_oauth_prefix_bypass_and_missing_state():
    state: dict = {}

    def authorize(handler, parsed):
        base = state["base"]
        qs = parse_qs(parsed.query)
        redirect = (qs.get("redirect_uri") or [""])[0]
        # 前缀白名单：startswith(合法回调) —— 典型的可绕过实现
        if redirect.startswith(f"{base}/oauth/cb"):
            _reply_redirect(handler, 302, redirect)
        else:
            _reply_json(handler, 400, {"error": "invalid_request",
                                       "error_description": "redirect_uri not allowed"})

    with local_server({("GET", "/oauth/authorize"): authorize}) as base:
        state["base"] = base
        authorize_url = (f"{base}/oauth/authorize?client_id=app&response_type=code"
                         f"&redirect_uri={base}/oauth/cb")
        out = await oauth_flow_map({"authorize_url": authorize_url})

    assert out["ok"] is True
    assert out["params"]["client_id"] == "app"
    assert out["params"]["response_type"] == "code"
    checks = {item["check"]: item for item in out["checks"]}
    assert checks["state"]["verdict"] == "confirmed"
    assert checks["state"]["risky"] is True
    assert "state" in checks["state"]["reason"]
    assert checks["pkce"]["verdict"] == "confirmed"
    assert checks["redirect_uri"]["verdict"] == "prefix_bypass"
    assert out["verdict"] == "prefix_bypass"
    assert out["risk_level"] == "high"

    probes = {item["variant"]: item for item in out["probes"]}
    assert probes["original"]["accepted"] is True, "基线回调必须可用"
    assert probes["suffix"]["accepted"] is True, "后缀变体应命中前缀白名单"
    assert EVIL_DOMAIN in probes["suffix"]["location"]
    assert probes["full_replace"]["accepted"] is False
    assert probes["full_replace"]["status"] == 400
    assert "prefix_bypass" in out["reason"]


@pytest.mark.asyncio
async def test_oauth_strict_redirect_and_pkce_present():
    state: dict = {}

    def authorize_strict(handler, parsed):
        qs = parse_qs(parsed.query)
        redirect = (qs.get("redirect_uri") or [""])[0]
        if redirect == state["expected"]:
            _reply_redirect(handler, 302, redirect)
        else:
            _reply_json(handler, 400, {"error": "invalid_request"})

    with local_server({("GET", "/oauth/authorize"): authorize_strict}) as base:
        state["base"] = base
        state["expected"] = f"{base}/oauth/cb"
        authorize_url = (
            f"{base}/oauth/authorize?client_id=app&response_type=code&state=xyz"
            f"&code_challenge=abc&code_challenge_method=S256&scope=openid+profile"
            f"&redirect_uri={base}/oauth/cb"
        )
        out = await oauth_flow_map({"authorize_url": authorize_url})

    checks = {item["check"]: item for item in out["checks"]}
    assert out["verdict"] == "strict"
    assert out["risk_level"] == "low"
    assert checks["redirect_uri"]["risky"] is False
    assert checks["state"]["verdict"] == "refuted"
    assert checks["pkce"]["verdict"] == "refuted"
    assert all(item["risky"] is False for item in checks.values())
    probes = {item["variant"]: item for item in out["probes"]}
    assert probes["original"]["accepted"] is True
    assert not any(item["accepted"] for name, item in probes.items() if name != "original")


@pytest.mark.asyncio
async def test_oauth_fully_open_redirect_is_open():
    def authorize_open(handler, parsed):
        qs = parse_qs(parsed.query)
        redirect = (qs.get("redirect_uri") or [""])[0]
        _reply_redirect(handler, 302, f"{redirect}?code=flag%7Boauth%7D")

    with local_server({("GET", "/oauth/authorize"): authorize_open}) as base:
        authorize_url = (f"{base}/oauth/authorize?client_id=app&response_type=code"
                         f"&redirect_uri={base}/cb")
        out = await oauth_flow_map({"authorize_url": authorize_url})

    assert out["verdict"] == "open"
    assert out["risk_level"] == "critical"
    probes = {item["variant"]: item for item in out["probes"]}
    assert probes["full_replace"]["accepted"] is True
    assert probes["original"]["accepted"] is True
    assert "完全" in out["reason"]


@pytest.mark.asyncio
async def test_oauth_without_redirect_uri_cannot_judge_strictness():
    out = await oauth_flow_map({"authorize_url": "http://127.0.0.1:9/oauth/authorize?client_id=app"})
    assert out["ok"] is True
    assert out["probes"] == []
    assert out["verdict"] == "unknown"
    assert "redirect_uri" in out["reason"]


@pytest.mark.asyncio
async def test_oauth_missing_authorize_url_is_error():
    out = await oauth_flow_map({})
    assert out["ok"] is False
    assert out["reason"]


# ---------------------------------------------------------------------------
# 5. JS 端点/密钥提取
# ---------------------------------------------------------------------------

SAMPLE_JS = """
const API = "/api/v1/users";
fetch("/api/v1/internal/debug?trace=1");
var key = "AKIAABCDEFGHIJKLMNOP";
var g = "ghp_1234567890abcdefghijklmnopqrstuvwxyz";
const t = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJhZG1pbiJ9.c2lnbmF0dXJl";
fetch('/graphql', {method: 'POST', body: JSON.stringify({query: "{ ping }"})});
axios.post('/oauth/token', {client_id: c, client_secret: "s3cr3t-value"});
const cfg = {params: {tenant: 1, page: 2}};
"""


def test_extract_js_artifacts_pure_function():
    out = extract_js_artifacts(SAMPLE_JS)
    assert "/api/v1/users" in out["endpoints"]
    assert "/api/v1/internal/debug?trace=1" in out["endpoints"]
    assert "/graphql" in out["endpoints"]
    assert "/api/v1/internal/debug?trace=1" in out["hidden_paths"]
    rules = {item["rule"] for item in out["secrets"]}
    assert {"aws_access_key", "github_token", "jwt"} <= rules
    assert "trace" in out["params"]
    assert {"tenant", "page"} <= set(out["params"])
    assert out["bytes"] == len(SAMPLE_JS)


def test_extract_js_artifacts_catches_lab_style_build_tokens():
    js = ('var BUILD_TOKENS = ["sk-lab-0123456789abcdef", "sk-lab-fedcba9876543210"];\n'
          'var INTERNAL_DEBUG = "/api/v1/internal/debug";\n')
    out = extract_js_artifacts(js)
    sk = [item for item in out["secrets"] if item["rule"] == "openai_key"]
    assert len(sk) == 2, "sk-lab-<rand> 形态的构建 token 必须被提取"
    assert all(item["preview"].startswith("sk-l") for item in sk)
    assert "/api/v1/internal/debug" in out["hidden_paths"]
    assert "/api/v1/internal/debug" in out["endpoints"]


@pytest.mark.asyncio
async def test_js_api_extract_from_content():
    out = await js_api_extract({"content": SAMPLE_JS})
    assert out["ok"] is True
    assert out["source"] == "content"
    assert out["truncated"] is False
    assert "/api/v1/users" in out["endpoints"]
    assert any(item["rule"] == "aws_access_key" for item in out["secrets"])
    assert all(item["preview"] for item in out["secrets"])
    assert out["risk_level"] == "high"
    assert out["reason"]

    secrets_by_rule = {item["rule"]: item["match"] for item in out["secrets"]}
    assert secrets_by_rule["aws_access_key"] == "AKIAABCDEFGHIJKLMNOP"
    assert "规则" in out["reason"]


@pytest.mark.asyncio
async def test_js_api_extract_from_url_via_local_server():
    def app_js(handler, parsed):
        _reply_text(handler, 200, SAMPLE_JS)

    with local_server({("GET", "/app.js"): app_js}) as base:
        out = await js_api_extract({"url": f"{base}/app.js"})

    assert out["ok"] is True
    assert out["source"] == "url"
    assert out["status"] == 200
    assert "/api/v1/users" in out["endpoints"]
    assert out["hidden_paths"]


@pytest.mark.asyncio
async def test_js_api_extract_mode_urls_returns_absolute_urls():
    """NEW-07：mode=urls 只回绝对地址；mode=apis 只回端点。"""
    out_urls = await js_api_extract({"js_text": SAMPLE_JS, "mode": "urls"})
    assert out_urls["ok"] is True
    assert out_urls["mode"] == "urls"
    assert out_urls["endpoints"] == []
    assert isinstance(out_urls["urls"], list)

    out_apis = await js_api_extract({"js_text": SAMPLE_JS, "mode": "apis"})
    assert "/api/v1/users" in out_apis["endpoints"]
    assert out_apis["urls"] == []


@pytest.mark.asyncio
async def test_js_extract_apis_is_deprecated_alias():
    """NEW-07：js_extract_apis 降级为别名，转发到 js_api_extract 且标注 deprecated。"""
    from app.agent.executor import _dispatch_js_extract_apis

    out = await _dispatch_js_extract_apis({"js_text": SAMPLE_JS})
    assert out.get("ok") is True, out
    assert out.get("deprecated") == "js_extract_apis"
    assert out.get("use_instead") == "js_api_extract"
    assert any(("/api/v1/users" in str(item)) for item in out.get("apis") or [])

    # 空参数时仍按 invalid_args 报（便于三振熔断），而不是静默空结果
    empty = await _dispatch_js_extract_apis({"js_text": ""})
    assert empty.get("error") == "invalid_args"
    assert empty.get("hint")


@pytest.mark.asyncio
async def test_js_api_extract_requires_input_and_reports_empty_body():
    missing = await js_api_extract({})
    assert missing["ok"] is False
    # 1B / NEW-07：直调（绕开 schema）时也统一成 invalid_args + hint，便于熔断计数
    assert missing["error"] == "invalid_args"
    assert "js_text" in missing["hint"]
    assert missing["reason"]

    empty = await js_api_extract({"content": "   "})
    assert empty["ok"] is False
    assert empty["reason"]
