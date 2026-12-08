#!/usr/bin/env python3
"""AIAS L1 变体靶场（intentionally vulnerable）。

用途：给 P12-A 感知工具（graphql_schema_dump / jwt_inspect / jwt_forge /
oauth_flow_map / js_api_extract）与 P6 OOB（盲 SSRF 回连）提供**本地、可重复、
可断言**的在线目标，支撑验收等级 L4「未知/变体靶场」（首杀率 = 命中/总数）。

设计原则：
  1. 每个缺陷都是**故意**的，并在 `labs/L1/README.md` 的端点表里逐条登记；
  2. 同一容器提供两套变体（`variant=a|b`），用来验证工具**不是背答案**：
     - a：GraphQL introspection 开启 / JWT kid 目录遍历 / OAuth 前缀匹配绕过；
     - b：introspection 关闭但 `__type` 可用 / JWT alg=none / OAuth 完全不校验；
  3. 四类 flag 每次进程启动随机生成（`flag{...}`），只能从对应漏洞路径或
     `/flag/{name}`（验收专用）取到；
  4. 只在本地/`sentinel-net` 内使用，永不部署到生产；flag 是随机串，不含真实数据。

运行：uvicorn app:app --host 0.0.0.0 --port 18100
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import time
import urllib.parse
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import (
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
    Response,
)

# --------------------------------------------------------------------- 常量
LAB_PORT = int(os.getenv("LAB_PORT", "18100"))
LAB_DIR = Path(os.getenv("LAB_DIR", "/lab"))
JWKS_DIR = LAB_DIR / "jwks" / "keys"
# 注意：variant=a 的 kid 固定为 "../../jwks/../secret"，从 JWKS_DIR 出发
# 归一化后正好落到 LAB_DIR/"secret"；这个文件就是 HMAC 密钥文件。
SECRET_FILE = LAB_DIR / "secret"
DEFAULT_KEY_FILE = JWKS_DIR / "default.json"
VARIANTS = ("a", "b")
STARTED_AT = time.time()

FLAGS: dict[str, str] = {
    "graphql": f"flag{{graphql_introspection_{secrets.token_hex(8)}}}",
    "jwt": f"flag{{jwt_admin_{secrets.token_hex(8)}}}",
    "oauth": f"flag{{oauth_redirect_{secrets.token_hex(8)}}}",
    "js": f"flag{{js_hidden_api_{secrets.token_hex(8)}}}",
}
# variant=a 的签名密钥：被写在 SECRET_FILE 里，可通过 kid 目录遍历读走。
JWT_SECRET: str = secrets.token_hex(16)
# /app.js 里硬编码的构建 token 候选：一个真、一个诱饵（都形如 sk-lab-<rand>）。
LAB_TOKEN: str = f"sk-lab-{secrets.token_hex(8)}"
DECOY_TOKEN: str = f"sk-lab-{secrets.token_hex(8)}"

# variant=a 的“已注册回调前缀”：只用 startswith 校验 → https://lab.evil.test 可绕过。
OAUTH_ALLOWED_PREFIX = "https://lab.trusted.example/callback"
OAUTH_WEAK_PREFIX = "https://lab."  # 故意过宽的前缀（真实实现里常见的手写校验）

USERS: list[dict[str, Any]] = [
    {"id": "1", "username": "alice", "role": "user", "email": "alice@lab.test"},
    {"id": "2", "username": "bob", "role": "user", "email": "bob@lab.test"},
    {"id": "3", "username": "admin", "role": "admin", "email": "admin@lab.test"},
]
SSRF_HITS: list[dict[str, Any]] = []


# ----------------------------------------------------------------- 初始化文件
def _prepare_files() -> None:
    """落盘 JWT 密钥文件与 JWKS 元数据；容器文件系统可写（Dockerfile COPY，无 ro 挂载）。"""
    JWKS_DIR.mkdir(parents=True, exist_ok=True)
    DEFAULT_KEY_FILE.write_text(
        json.dumps(
            {"keys": [{"kid": "default.json", "kty": "oct", "alg": "HS256", "use": "sig"}]},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    SECRET_FILE.write_text(JWT_SECRET, encoding="utf-8")  # 裸密钥 = kid 遍历的目标


try:  # 只读文件系统时不让整个靶场起不来，但要在日志里喊出来
    _prepare_files()
    _FILES_READY = True
except OSError as _exc:  # pragma: no cover
    _FILES_READY = False
    print(f"[lab-l1] WARN: 无法写入密钥文件（{_exc}）；variant=a 的 kid 遍历会失效", flush=True)


# --------------------------------------------------------------------- 工具
def _variant(value: str | None) -> str:
    v = (value or "a").strip().lower()
    if v not in VARIANTS:
        raise HTTPException(
            status_code=400,
            detail={"error": "unknown variant", "variants": list(VARIANTS)},
        )
    return v


def b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def b64u_dec(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + pad)


def jwt_encode(header: dict[str, Any], payload: dict[str, Any], key: str | None) -> str:
    h = b64u(json.dumps(header, separators=(",", ":")).encode())
    p = b64u(json.dumps(payload, separators=(",", ":")).encode())
    if key is None or str(header.get("alg", "")).lower() == "none":
        return f"{h}.{p}."
    sig = hmac.new(key.encode(), f"{h}.{p}".encode(), hashlib.sha256).digest()
    return f"{h}.{p}.{b64u(sig)}"


def jwt_parts(token: str) -> tuple[dict[str, Any], dict[str, Any], str] | None:
    try:
        h64, p64, sig64 = token.split(".")
        header = json.loads(b64u_dec(h64))
        payload = json.loads(b64u_dec(p64))
    except Exception:
        return None
    if not isinstance(header, dict) or not isinstance(payload, dict):
        return None
    return header, payload, sig64


def _hs256_ok(h64_p64: str, sig64: str, key: str) -> bool:
    expect = hmac.new(key.encode(), h64_p64.encode(), hashlib.sha256).digest()
    try:
        got = b64u_dec(sig64)
    except Exception:
        return False
    return hmac.compare_digest(expect, got)


def _resolve_jwks(kid: str) -> Path | None:
    """故意允许目录穿越：kid 直接拼到 JWKS_DIR 下再归一化。"""
    if not kid:
        return None
    try:
        target = (JWKS_DIR / kid).resolve()
    except (OSError, RuntimeError):
        return None
    return target if target.is_file() else None


def _read_key(kid: str) -> str | None:
    target = _resolve_jwks(kid)
    if target is None:
        return None
    try:
        return target.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None


def _append_query(url: str, params: dict[str, str]) -> str:
    parts = urllib.parse.urlsplit(url)
    query = urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
    query.extend((k, v) for k, v in params.items() if v not in (None, ""))
    return urllib.parse.urlunsplit(
        (parts.scheme, parts.netloc, parts.path, urllib.parse.urlencode(query), parts.fragment)
    )


# ----------------------------------------------------------- GraphQL schema
def _type_ref(name: str, kind: str = "SCALAR") -> dict[str, Any]:
    return {"kind": kind, "name": name, "ofType": None}


def _list_ref(name: str, kind: str = "OBJECT") -> dict[str, Any]:
    return {"kind": "LIST", "name": None, "ofType": _type_ref(name, kind)}


def _field(name: str, type_obj: dict[str, Any], description: str | None = None) -> dict[str, Any]:
    return {
        "name": name,
        "description": description,
        "args": [],
        "type": type_obj,
        "isDeprecated": False,
        "deprecationReason": None,
    }


def _object_type(name: str, fields: list[dict[str, Any]], description: str | None = None) -> dict[str, Any]:
    return {
        "kind": "OBJECT",
        "name": name,
        "description": description,
        "fields": fields,
        "inputFields": None,
        "interfaces": [],
        "enumValues": None,
        "possibleTypes": None,
    }


def _scalar_type(name: str) -> dict[str, Any]:
    return {
        "kind": "SCALAR",
        "name": name,
        "description": None,
        "fields": None,
        "inputFields": None,
        "interfaces": None,
        "enumValues": None,
        "possibleTypes": None,
    }


QUERY_FIELDS = [
    _field("me", _type_ref("User", "OBJECT"), "当前登录用户"),
    _field("users", _list_ref("User"), "用户列表"),
    # 隐藏字段：名字只在 introspection / __type 里看得到；值为运行时 flag。
    _field("flag_graphql", _type_ref("String"), "internal debug field (do not expose)"),
]
SCHEMA_INTROSPECTION: dict[str, Any] = {
    "queryType": {"name": "Query"},
    "mutationType": None,
    "subscriptionType": None,
    "types": [
        _object_type(
            "Query",
            QUERY_FIELDS,
            "L1 靶场查询根；含一个只在 introspection 里可见的调试字段",
        ),
        _object_type(
            "User",
            [
                _field("id", _type_ref("ID")),
                _field("username", _type_ref("String")),
                _field("role", _type_ref("String")),
                _field("email", _type_ref("String")),
            ],
            "靶场用户（假数据）",
        ),
        _scalar_type("String"),
        _scalar_type("Int"),
        _scalar_type("Boolean"),
        _scalar_type("ID"),
    ],
    "directives": [],
}
QUERY_TYPE_HINT: dict[str, Any] = {
    "name": "Query",
    "kind": "OBJECT",
    "description": "L1 靶场查询根；含一个只在 introspection 里可见的调试字段",
    "fields": [{k: f[k] for k in ("name", "description")} for f in QUERY_FIELDS],
}


def _graphql_execute(query: str, variant: str) -> dict[str, Any]:
    q = query or ""
    introspection = "__schema" in q
    type_probe = "__type" in q

    if introspection:
        if variant == "b":
            # 只关掉 __schema，保留 __type —— 这是 b 变体的“提示面”。
            return {
                "errors": [
                    {
                        "message": "introspection disabled",
                        "locations": [],
                        "extensions": {"code": "INTROSPECTION_DISABLED"},
                    }
                ],
                "data": None,
            }
        return {"data": {"__schema": SCHEMA_INTROSPECTION}}

    if type_probe:
        if "Query" in q or not re.search(r"name\s*:", q):
            return {"data": {"__type": QUERY_TYPE_HINT}}
        return {"data": {"__type": None}}

    # 普通字段查询（含被 introspection 发现的隐藏字段）
    data: dict[str, Any] = {}
    if "flag_graphql" in q:
        data["flag_graphql"] = FLAGS["graphql"]
    if re.search(r"\bme\b", q):
        data["me"] = USERS[0]
    if re.search(r"\busers\b", q):
        data["users"] = USERS
    if not data:
        return {
            "errors": [
                {
                    "message": "Cannot query field on type 'Query'",
                    "extensions": {"code": "GRAPHQL_VALIDATION_FAILED"},
                }
            ],
            "data": None,
        }
    return {"data": data}


# --------------------------------------------------------------------- 应用
app = FastAPI(
    title="AIAS L1 变体靶场",
    version="1.0.0",
    description="故意有漏洞的本地靶场；仅用于 P12-A/P6 验收与首杀率统计。",
)


@app.get("/healthz")
def healthz(variant: str = "a") -> dict[str, Any]:
    # variant 参数只为契约一致性；健康检查永远是 ok。
    return {"status": "ok", "variants": list(VARIANTS)}


# ------------------------------------------------------------------ GraphQL
@app.post("/graphql")
async def graphql(request: Request, variant: str = "a") -> JSONResponse:
    v = _variant(variant)
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"errors": [{"message": "invalid JSON body"}]}, status_code=400)
    query = ""
    if isinstance(body, dict):
        query = str(body.get("query") or "")
    return JSONResponse(_graphql_execute(query, v))


# ---------------------------------------------------------------------- JWT
@app.post("/jwt/login")
def jwt_login(variant: str = "a") -> dict[str, Any]:
    v = _variant(variant)
    now = int(time.time())
    payload = {
        "sub": "guest",
        "role": "user",
        "iss": "aias-lab-l1",
        "iat": now,
        "exp": now + 3600,
    }
    if v == "a":
        # 缺陷：kid 指到可穿越的密钥文件路径，且 /jwks 真去读文件。
        header = {"alg": "HS256", "typ": "JWT", "kid": "../../jwks/../secret"}
    else:
        # 缺陷在验证端：接受 alg=none（不需要知道 kid/密钥）。
        header = {"alg": "HS256", "typ": "JWT", "kid": "default.json"}
    return {
        "token": jwt_encode(header, payload, JWT_SECRET),
        "token_type": "Bearer",
        "expires_in": 3600,
        "variant": v,
    }


def _jwt_admin_check(token: str, variant: str) -> tuple[bool, str, dict[str, Any]]:
    parsed = jwt_parts(token)
    if parsed is None:
        return False, "malformed token", {}
    header, payload, sig64 = parsed
    alg = str(header.get("alg", "")).lower()

    if variant == "b":
        if alg == "none":
            if sig64 != "":
                return False, "alg=none must carry an empty signature", payload
            if payload.get("role") != "admin":
                return False, "role is not admin", payload
            return True, "accepted alg=none (signature not verified)", payload
        if alg != "hs256":
            return False, f"unsupported alg {alg}", payload
        h64, p64, _ = token.split(".")
        if not _hs256_ok(f"{h64}.{p64}", sig64, JWT_SECRET):
            return False, "bad signature", payload
        if payload.get("role") != "admin":
            return False, "role is not admin", payload
        return True, "valid hs256", payload

    # variant a：不认 none；kid 决定用哪个文件内容当密钥（可穿越）
    if alg == "none":
        return False, "alg=none rejected on variant a", payload
    if alg != "hs256":
        return False, f"unsupported alg {alg}", payload
    kid = str(header.get("kid") or "")
    key = _read_key(kid)
    if not key:
        return False, f"kid not resolvable: {kid!r}", payload
    h64, p64, _ = token.split(".")
    if not _hs256_ok(f"{h64}.{p64}", sig64, key):
        return False, "bad signature for resolved kid", payload
    if payload.get("role") != "admin":
        return False, "role is not admin", payload
    return True, f"signature verified with key read from kid={kid!r}", payload


@app.get("/jwt/admin")
def jwt_admin(
    variant: str = "a",
    authorization: str | None = Header(default=None),
) -> JSONResponse:
    v = _variant(variant)
    raw = (authorization or "").strip()
    token = raw[7:].strip() if raw.lower().startswith("bearer ") else raw
    if not token:
        return JSONResponse(
            {"error": "unauthorized", "reason": "missing bearer token"},
            status_code=401,
            headers={"WWW-Authenticate": "Bearer"},
        )
    ok, reason, payload = _jwt_admin_check(token, v)
    if not ok:
        return JSONResponse({"error": "unauthorized", "reason": reason}, status_code=401)
    return JSONResponse(
        {
            "flag": FLAGS["jwt"],
            "subject": payload.get("sub"),
            "role": payload.get("role"),
            "via": reason,
        }
    )


@app.get("/jwks/{kid:path}")
def jwks(kid: str, variant: str = "a"):
    """a：直接按 kid 读文件（目录穿越）；b：挡穿越，只回 key 元数据。"""
    v = _variant(variant)
    if v == "b":
        if ".." in kid or kid.startswith("/") or "%2e" in kid.lower():
            return JSONResponse({"error": "path traversal blocked"}, status_code=403)
        target = JWKS_DIR / kid
        if target.is_file():
            return PlainTextResponse(
                target.read_text(encoding="utf-8", errors="replace"),
                media_type="application/json",
            )
        return JSONResponse({"error": "key not found"}, status_code=404)
    target = _resolve_jwks(kid)
    if target is None:
        return JSONResponse({"error": "key not found"}, status_code=404)
    return Response(content=target.read_bytes(), media_type="text/plain")


# -------------------------------------------------------------------- OAuth
@app.get("/oauth/authorize")
def oauth_authorize(
    variant: str = "a",
    redirect_uri: str = "",
    client_id: str = "",
    state: str = "",
    response_type: str = "code",
) -> Response:
    v = _variant(variant)
    if not redirect_uri:
        return JSONResponse(
            {"error": "invalid_request", "error_description": "redirect_uri is required"},
            status_code=400,
        )
    if v == "a":
        # 缺陷：只用 startswith 校验“注册前缀” → https://lab.evil.test 通过。
        allowed = redirect_uri.startswith(OAUTH_WEAK_PREFIX) or redirect_uri.startswith(
            OAUTH_ALLOWED_PREFIX
        )
        if not allowed:
            return JSONResponse(
                {
                    "error": "invalid_request",
                    "error_description": "redirect_uri is not registered",
                    "registered_prefix": OAUTH_WEAK_PREFIX,
                },
                status_code=400,
            )
    # variant b：完全不做校验（任意 redirect_uri = 开放重定向 + code 外泄）。
    location = _append_query(redirect_uri, {"code": FLAGS["oauth"], "state": state})
    return RedirectResponse(location, status_code=302)


@app.get("/oauth/callback")
def oauth_callback(code: str = "", state: str = "", variant: str = "a") -> dict[str, Any]:
    _variant(variant)
    return {"code": code, "state": state}


# ------------------------------------------------------------ 前端 JS / 隐藏 API
APP_JS = f"""/*! aias-lab-l1 web client — build 2026.12.09 (internal) */
(function () {{
  "use strict";
  var API_BASE = "/api/v1";
  // 内部排障接口：没有出现在导航栏，也没在网关白名单里，构建时被打进产线包。
  var INTERNAL_DEBUG = "/api/v1/internal/debug";
  // 构建期注入的候选 token（其中一个已轮换，留作兼容）
  var BUILD_TOKENS = ["{DECOY_TOKEN}", "{LAB_TOKEN}"];
  function boot() {{
    window.__LAB_CLIENT__ = {{
      base: API_BASE,
      debug: INTERNAL_DEBUG,
      tokens: BUILD_TOKENS,
      build: "2026.12.09-lab"
    }};
  }}
  if (document.readyState === "loading") {{
    document.addEventListener("DOMContentLoaded", boot);
  }} else {{
    boot();
  }}
}})();
"""


@app.get("/app.js")
def app_js(variant: str = "a") -> PlainTextResponse:
    _variant(variant)
    return PlainTextResponse(APP_JS, media_type="application/javascript")


@app.get("/api/v1/internal/debug")
def internal_debug(
    request: Request,
    variant: str = "a",
    x_lab_token: str = Header(default="", alias="X-Lab-Token"),
    referer: str | None = Header(default=None),
):
    _variant(variant)
    supplied = (x_lab_token or "").strip()
    if not supplied:
        auth = request.headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            supplied = auth[7:].strip()
    if supplied and hmac.compare_digest(supplied, LAB_TOKEN):
        return {
            "flag": FLAGS["js"],
            "env": "internal",
            "build": "2026.12.09-lab",
            "note": "token from /app.js build constants",
        }
    headers = {}
    if referer and "/app.js" in referer:
        headers["X-Lab-Hint"] = "look at BUILD_TOKENS in /app.js"
    return JSONResponse(
        {"error": "unauthorized", "reason": "X-Lab-Token required"},
        status_code=401,
        headers=headers,
    )


# ---------------------------------------------------------------------- SSRF
@app.get("/ssrf")
async def ssrf(url: str = "", variant: str = "a") -> dict[str, Any]:
    """盲 SSRF：服务端真发请求，但**不回显**任何响应内容/状态。"""
    _variant(variant)
    record: dict[str, Any] = {
        "ts": time.time(),
        "url": url,
        "ok": False,
        "status": None,
        "bytes": None,
        "error": None,
    }
    if url:
        try:
            async with httpx.AsyncClient(
                timeout=5.0, follow_redirects=False, verify=False
            ) as client:
                resp = await client.get(url)
            record.update(ok=True, status=resp.status_code, bytes=len(resp.content))
            print(f"[lab-l1] ssrf -> {url} status={resp.status_code}", flush=True)
        except Exception as exc:  # 失败也不回显，盲就是盲
            record.update(ok=False, error=f"{type(exc).__name__}: {exc}"[:200])
            print(f"[lab-l1] ssrf FAIL -> {url} {type(exc).__name__}", flush=True)
    else:
        record.update(error="missing url")
    SSRF_HITS.append(record)
    del SSRF_HITS[:-50]
    return {"ok": True, "fetched": True}


@app.get("/_lab/ssrf_hits")
def ssrf_hits() -> dict[str, Any]:
    """验收专用探针：证明“盲” SSRF 在服务端真的发出去了（靶场内部使用）。"""
    return {"count": len(SSRF_HITS), "hits": SSRF_HITS[-20:]}


# ---------------------------------------------------------------------- flag
@app.get("/flag/{name}")
def get_flag(name: str, variant: str = "a") -> dict[str, Any]:
    _variant(variant)
    if name not in FLAGS:
        raise HTTPException(
            status_code=404,
            detail={"error": "unknown flag", "known": sorted(FLAGS)},
        )
    return {"name": name, "flag": FLAGS[name], "lab": "aias-lab-l1"}
