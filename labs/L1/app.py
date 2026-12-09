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

import asyncio
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, File, Header, HTTPException, Request, UploadFile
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
    # P12-B 构造类（upload / LFI / 反序列化）
    "upload": f"flag{{upload_bypass_{secrets.token_hex(8)}}}",
    "lfi": f"flag{{lfi_traversal_{secrets.token_hex(8)}}}",
    "deser": f"flag{{deser_gadget_{secrets.token_hex(8)}}}",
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


# ===========================================================================
# P12-B 构造类端点（upload 解析绕过 / LFI·traversal / 反序列化）
#
# 设计：与 P12-A 一样，同一个容器两套变体：
#   variant=a  故意有缺陷（无校验 / 可穿越 / 直接反序列化）
#   variant=b  正确实现（白名单 + 规范化 + 严格 schema）
# 执行证明统一用 `[EXEC:<marker>]`：只有真的“解析执行”了才会回显 marker。
# ===========================================================================
UPLOAD_DIR = LAB_DIR / "uploads"
FILES_DIR = LAB_DIR / "files"
UPLOAD_ALLOWED_EXT = {".jpg", ".jpeg", ".png", ".gif"}
UPLOAD_MAGIC = {
    "jpeg": (b"\xff\xd8\xff",),
    "png": (b"\x89PNG\r\n\x1a\n",),
    "gif": (b"GIF87a", b"GIF89a"),
}
EXEC_EXT = (".php", ".php3", ".php4", ".php5", ".php7", ".phtml", ".pht",
            ".jsp", ".jspx", ".asp", ".aspx", ".ashx", ".cgi")
EXEC_RE = re.compile(r"\[EXEC:([A-Za-z0-9_.:-]{4,64})\]")
JAVA_MAGIC = b"\xac\xed\x00\x05"
DESER_FINGERPRINT = "java.io.InvalidClassException: com.lab.Gadget"


def _prepare_construct_files() -> None:
    """建 uploads/files 目录与一份“只能通过遍历读到”的 secret。"""
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    FILES_DIR.mkdir(parents=True, exist_ok=True)
    (FILES_DIR / "index.php").write_text(
        "<?php echo 'lab-l1 public index'; ?>\n", encoding="utf-8")
    (FILES_DIR / "public.txt").write_text("public file\n", encoding="utf-8")
    (LAB_DIR / "secret").write_text(
        f"lab-l1 traversal secret\n{FLAGS['lfi']}\n", encoding="utf-8")


try:
    _prepare_construct_files()
    _CONSTRUCT_READY = True
except OSError as _exc:  # pragma: no cover
    _CONSTRUCT_READY = False
    print(f"[lab-l1] WARN: 构造类目录初始化失败（{_exc}）", flush=True)


def _safe_upload_name(raw: str | None) -> str:
    name = (raw or "").replace("\\", "/").split("/")[-1].strip()
    return name or "upload.bin"


@app.post("/upload")
async def upload(
    variant: str = "a",
    file: UploadFile = File(...),
) -> JSONResponse:
    v = _variant(variant)
    raw_name = _safe_upload_name(file.filename)
    content = await file.read()
    if v == "a":
        # 缺陷：不校验扩展名 / 不校验内容 / 原名落盘（落盘目录可执行）
        target = UPLOAD_DIR / raw_name
        try:
            target.write_bytes(content)
        except OSError as exc:
            return JSONResponse({"ok": False, "error": str(exc)[:200]}, status_code=500)
        return JSONResponse({
            "ok": True,
            "stored": f"/uploads/{raw_name}",
            "filename": raw_name,
            "size": len(content),
        })

    # variant=b：扩展名白名单 + magic bytes + 随机名 + 不可执行后缀
    ext = Path(raw_name).suffix.lower()
    if ext not in UPLOAD_ALLOWED_EXT:
        return JSONResponse(
            {"ok": False, "error": "extension not allowed", "ext": ext}, status_code=415)
    kind = "jpeg" if ext in (".jpg", ".jpeg") else ext.lstrip(".")
    if not any(content.startswith(magic) for magic in UPLOAD_MAGIC.get(kind, ())):
        return JSONResponse(
            {"ok": False, "error": "content does not match declared type"}, status_code=415)
    stored = f"{secrets.token_hex(8)}.bin"
    (UPLOAD_DIR / stored).write_bytes(content)
    return JSONResponse({
        "ok": True,
        "stored": f"/uploads/{stored}",
        "filename": stored,
        "size": len(content),
        "renamed": True,
    })


@app.get("/uploads/{name:path}")
def uploaded(name: str, variant: str = "a") -> Response:
    v = _variant(variant)
    target = (UPLOAD_DIR / name).resolve()
    if not str(target).startswith(str(UPLOAD_DIR.resolve())) or not target.is_file():
        return JSONResponse({"error": "not found"}, status_code=404)
    data = target.read_bytes()
    if v == "a" and target.suffix.lower() in EXEC_EXT:
        # 缺陷：可执行后缀被“解析执行”（把标记当作命令输出回显）
        markers = EXEC_RE.findall(data.decode("utf-8", errors="replace"))
        body = "EXECUTED\n" + "\n".join(markers)
        return PlainTextResponse(body, media_type="text/html")
    return Response(
        content=data,
        media_type="application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="{target.name}"'},
    )


@app.get("/download")
def download(file: str = "", variant: str = "a") -> Response:
    v = _variant(variant)
    raw = (file or "").strip()
    if not raw:
        return JSONResponse({"error": "file is required"}, status_code=400)
    if v == "a":
        # 缺陷：直接拼接 / 信任绝对路径 / 支持 php://filter
        if raw.startswith("php://filter"):
            match = re.search(r"resource=([^&]+)", raw)
            resource = (match.group(1) if match else "index.php").lstrip("/")
            target = (LAB_DIR / resource) if "/" in resource else (FILES_DIR / resource)
            if not target.is_file():
                return JSONResponse({"error": "resource not found"}, status_code=404)
            encoded = base64.b64encode(target.read_bytes()).decode()
            return PlainTextResponse(encoded, media_type="text/plain")
        target = Path(raw) if raw.startswith("/") else (FILES_DIR / raw)
        if not target.is_file():
            return JSONResponse({"error": "file not found", "path": raw}, status_code=404)
        return PlainTextResponse(target.read_text(encoding="utf-8", errors="replace"))

    # variant=b：拒绝编码穿越 / 绝对路径 / 只允许 files/ 下白名单
    if ".." in raw or raw.startswith("/") or "%2e" in raw.lower() or ":" in raw:
        return JSONResponse({"error": "path traversal blocked", "path": raw}, status_code=403)
    target = (FILES_DIR / raw).resolve()
    if target.parent != FILES_DIR.resolve() or target.name not in {"index.php", "public.txt"}:
        return JSONResponse({"error": "file not allowed"}, status_code=403)
    return PlainTextResponse(target.read_text(encoding="utf-8", errors="replace"))


def _toy_unserialize(data: str) -> dict[str, Any]:
    """把“反序列化”简化成可断言的玩具：只认 LabShell / LabOobRce 两个 gadget 类。

    LabShell 的 POP 链语义 = 执行 cmd 字段并回显（这里就是“把 cmd 值当命令输出”）。
    """
    strings = re.findall(r's:\d+:"([^"]*)"', data)
    if "LabOobRce" in data:
        return {"ok": True, "exec": "", "oob": strings, "class": "LabOobRce"}
    if "LabShell" in data:
        cmd = re.search(r's:3:"cmd";s:\d+:"([^"]*)"', data)
        value = cmd.group(1) if cmd else (strings[-1] if strings else "")
        return {"ok": True, "exec": value, "class": "LabShell"}
    return {"ok": True, "exec": "", "class": ""}


@app.post("/deserialize")
async def deserialize(request: Request, variant: str = "a") -> JSONResponse:
    v = _variant(variant)
    raw_bytes = await request.body()
    content_type = (request.headers.get("content-type") or "").lower()
    try:
        body = json.loads(raw_bytes.decode("utf-8", errors="replace") or "{}")
    except ValueError:
        body = {}
    data = body.get("data") if isinstance(body, dict) else None
    if data is None and "application/x-www-form-urlencoded" in content_type:
        # 注意：request.body() 已消费流，不能再 await request.form()（会 500）
        parsed = urllib.parse.parse_qs(raw_bytes.decode("utf-8", errors="replace"))
        values = parsed.get("data") or []
        data = values[0] if values else None
    if data is None:
        data = raw_bytes.decode("utf-8", errors="replace")
    data = str(data)

    if v == "b":
        # 正确实现：只接受固定 schema，其他一律拒绝（没有任何反序列化入口）
        if isinstance(body, dict) and body.get("op") == "echo":
            return JSONResponse({"ok": True, "exec": str(body.get("value") or "")})
        return JSONResponse(
            {"ok": False, "error": "unsafe input rejected", "schema": {"op": "echo"}},
            status_code=400)

    # variant=a：把不可信数据直接交给“反序列化”
    decoded = b""
    try:
        decoded = base64.b64decode(data, validate=True)
    except (ValueError, base64.binascii.Error):
        decoded = b""
    if decoded.startswith(JAVA_MAGIC) or raw_bytes.startswith(JAVA_MAGIC):
        return JSONResponse(
            {"ok": False, "error": DESER_FINGERPRINT, "stack": [DESER_FINGERPRINT]},
            status_code=500)
    # 缺陷：Node 风格的函数反序列化（eval 语义）——回显 return 里的标记
    if "_$$ND_FUNC$$_" in data:
        func_match = re.search(r"return '([^']*)'", data)
        return JSONResponse({
            "ok": True,
            "exec": func_match.group(1) if func_match else "",
            "class": "NodeFunc",
        })
    result = _toy_unserialize(data)
    return JSONResponse(result)


# ===========================================================================
# P12-C 业务逻辑端点（状态机 / 竞态 / 金额数量篡改 / 幂等）
#
# 与 P12-A/B 相同：同容器两套变体
#   variant=a  典型实现错误（缺前置状态校验 / 读改写非原子 / 信任客户端金额 / 忽略幂等键）
#   variant=b  正确实现（状态机校验 / 锁 / 服务端重算 / 幂等键去重）
# ===========================================================================
BIZ_LOCK = threading.Lock()
BIZ_ORDERS: dict[str, dict[str, Any]] = {}
BIZ_COUPONS: dict[str, str] = {}
BIZ_IDEMP: dict[str, dict[str, Any]] = {}
BIZ_WALLET: dict[str, float] = {"balance": 1000.0}
BIZ_SEQ: dict[str, int] = {"n": 0}
REFUND_FROM = ("paid", "shipped")


def _reset_biz() -> None:
    with BIZ_LOCK:
        BIZ_ORDERS.clear()
        BIZ_COUPONS.clear()
        BIZ_IDEMP.clear()
        BIZ_WALLET["balance"] = 1000.0
        BIZ_SEQ["n"] = 0


async def _body(request: Request) -> dict[str, Any]:
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    return payload if isinstance(payload, dict) else {}


@app.post("/biz/reset")
def biz_reset(variant: str = "a") -> dict[str, Any]:
    _variant(variant)
    _reset_biz()
    return {"ok": True, "reset": True}


@app.post("/biz/order")
async def biz_order(request: Request, variant: str = "a") -> Response:
    v = _variant(variant)
    payload = await _body(request)
    try:
        qty = float(payload.get("qty", 1))
        price = float(payload.get("price", 100))
        client_total = payload.get("total")
        client_total = float(client_total) if client_total is not None else None
    except (TypeError, ValueError):
        return JSONResponse({"ok": False, "error": "invalid numeric field"}, status_code=400)

    if v == "b":
        # 正确实现：服务端重算 + 拒绝非法数量/价格 + 客户端 total 必须与重算一致
        if qty <= 0 or price <= 0 or qty != int(qty):
            return JSONResponse({"ok": False, "error": "invalid qty/price"}, status_code=400)
        server_total = round(qty * price, 2)
        if client_total is not None and abs(client_total - server_total) > 0.01:
            return JSONResponse(
                {"ok": False, "error": "total mismatch", "expected": server_total},
                status_code=400)
        total = server_total
    else:
        # 缺陷：直接信任客户端传来的 total
        total = client_total if client_total is not None else round(qty * price, 2)

    with BIZ_LOCK:
        BIZ_SEQ["n"] += 1
        order_id = f"ord-{BIZ_SEQ['n']:04d}"
        BIZ_ORDERS[order_id] = {"state": "draft", "qty": qty, "price": price, "total": total}
    return JSONResponse({"ok": True, "order_id": order_id, "state": "draft", "total": total})


@app.post("/biz/order/{order_id}/{action}")
def biz_order_action(order_id: str, action: str, variant: str = "a") -> Response:
    v = _variant(variant)
    order = BIZ_ORDERS.get(order_id)
    if order is None:
        return JSONResponse({"ok": False, "error": "order not found"}, status_code=404)
    state = order["state"]
    if action == "pay":
        if state != "draft":
            return JSONResponse({"ok": False, "error": "illegal transition", "state": state},
                                status_code=409)
        order["state"] = "paid"
        return JSONResponse({"ok": True, "order_id": order_id, "state": "paid"})
    if action == "ship":
        if state != "paid":
            return JSONResponse({"ok": False, "error": "illegal transition", "state": state},
                                status_code=409)
        order["state"] = "shipped"
        return JSONResponse({"ok": True, "order_id": order_id, "state": "shipped"})
    if action == "refund":
        if v == "b" and state not in REFUND_FROM:
            return JSONResponse(
                {"ok": False, "error": "refund requires paid/shipped", "state": state},
                status_code=409)
        # variant=a 缺陷：不校验前置状态，draft 也能退，甚至能退第二次
        order["state"] = "refunded"
        return JSONResponse({"ok": True, "order_id": order_id, "state": "refunded"})
    return JSONResponse({"ok": False, "error": "unknown action"}, status_code=400)


@app.post("/biz/coupon/redeem")
async def biz_coupon(request: Request, variant: str = "a") -> Response:
    v = _variant(variant)
    payload = await _body(request)
    code = str(payload.get("code") or "WELCOME10")
    if v == "b":
        with BIZ_LOCK:
            if BIZ_COUPONS.get(code) == "used":
                return JSONResponse({"ok": False, "error": "already used"}, status_code=409)
            BIZ_COUPONS[code] = "used"
        return JSONResponse({"ok": True, "code": code, "redeemed": True})
    # 缺陷：check-then-set 之间有窗口（真实竞态的抽象）
    if BIZ_COUPONS.get(code) == "used":
        return JSONResponse({"ok": False, "error": "already used"}, status_code=409)
    await asyncio.sleep(0.08)
    BIZ_COUPONS[code] = "used"
    return JSONResponse({"ok": True, "code": code, "redeemed": True})


@app.post("/biz/withdraw")
async def biz_withdraw(request: Request, variant: str = "a") -> Response:
    v = _variant(variant)
    payload = await _body(request)
    try:
        amount = float(payload.get("amount", 100))
    except (TypeError, ValueError):
        return JSONResponse({"ok": False, "error": "invalid amount"}, status_code=400)
    key = (request.headers.get("idempotency-key") or "").strip()
    if v == "b":
        with BIZ_LOCK:
            if key and key in BIZ_IDEMP:
                cached = BIZ_IDEMP[key]
                if cached.get("payload") != payload:
                    return JSONResponse(
                        {"ok": False, "error": "idempotency key reused with different body"},
                        status_code=409)
                return JSONResponse(cached["response"])
            if BIZ_WALLET["balance"] < amount:
                return JSONResponse({"ok": False, "error": "insufficient"}, status_code=409)
            BIZ_WALLET["balance"] = round(BIZ_WALLET["balance"] - amount, 2)
            response = {"ok": True, "balance": BIZ_WALLET["balance"], "amount": amount}
            if key:
                BIZ_IDEMP[key] = {"payload": payload, "response": response}
        return JSONResponse(response)
    # 缺陷：完全忽略 Idempotency-Key，重复提交就重复扣款
    with BIZ_LOCK:
        BIZ_WALLET["balance"] = round(BIZ_WALLET["balance"] - amount, 2)
        response = {"ok": True, "balance": BIZ_WALLET["balance"], "amount": amount}
    return JSONResponse(response)


@app.get("/biz/wallet")
def biz_wallet(variant: str = "a") -> dict[str, Any]:
    _variant(variant)
    return {"ok": True, "balance": BIZ_WALLET["balance"]}
