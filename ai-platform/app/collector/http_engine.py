"""HttpEngine：AI 中台内部统一可编程 HTTP 客户端（单例 + 连接池）。

6.0 CP-2 加固：
- trust_env=False（禁用容器代理污染）
- AsyncHTTPTransport(retries=2)（连接层重试）
- keepalive_expiry=15s（避免 Windows Docker NAT 掐空闲连接后复用报 EIO）
- 幂等方法应用层重试（ConnectError / ReadError / RemoteProtocolError / WriteError）
- 应用层重试失败时重建 client，丢弃可能坏掉的连接池
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import time

import httpx

from app.collector.spec import RequestSpec, ResponseSpec
from app.config import settings
from app.clients import backend as backend_client

logger = logging.getLogger(__name__)

try:
    import h2  # noqa: F401
    _H2_AVAILABLE = True
except Exception:
    _H2_AVAILABLE = False


# 网络层默认参数（6.0 CP-2 加固）
_DEFAULT_CONNECT_TIMEOUT = 10.0
_DEFAULT_TOTAL_TIMEOUT = 30.0
_DEFAULT_KEEPALIVE_EXPIRY = 15.0
_DEFAULT_RETRIES = 2
_RETRYABLE_EXC = (
    httpx.ConnectError,
    httpx.ReadError,
    httpx.RemoteProtocolError,
    httpx.WriteError,
)
_IDEMPOTENT_METHODS = {"GET", "HEAD", "OPTIONS", "TRACE"}


def _sha256(s: str | None) -> str | None:
    if s is None:
        return None
    return "sha256:" + hashlib.sha256(s.encode("utf-8", errors="replace")).hexdigest()


def _body_for_evidence(body) -> str | None:
    """证据落库用：二进制请求体只记录元信息，避免把 base64 大块写进 http_exchange。"""
    if body is None:
        return None
    if isinstance(body, (bytes, bytearray)):
        return f"[binary {len(body)} bytes]"
    return body


def _decode_body(raw: bytes | None) -> str:
    if not raw:
        return ""
    try:
        return raw.decode("utf-8", errors="replace")
    except Exception:
        return ""


class HttpEngine:
    def __init__(self) -> None:
        max_conn = int(getattr(settings, "http_engine_max_connections", 20) or 20)
        self._max_conn = max_conn
        self._client: httpx.AsyncClient | None = None
        self._loop = None

    def _build_client(self) -> httpx.AsyncClient:
        limits = httpx.Limits(
            max_connections=self._max_conn,
            max_keepalive_connections=self._max_conn,
            keepalive_expiry=_DEFAULT_KEEPALIVE_EXPIRY,
        )
        transport = httpx.AsyncHTTPTransport(retries=_DEFAULT_RETRIES, limits=limits)
        return httpx.AsyncClient(
            transport=transport,
            timeout=httpx.Timeout(_DEFAULT_TOTAL_TIMEOUT, connect=_DEFAULT_CONNECT_TIMEOUT),
            # redirects are followed manually so every hop passes the egress check
            follow_redirects=False,
            verify=True,
            trust_env=False,
        )

    def _ensure_client(self) -> httpx.AsyncClient:
        try:
            current_loop = asyncio.get_running_loop()
        except RuntimeError:
            current_loop = None
        need_new = (
            self._client is None
            or self._client.is_closed
            or self._loop is not current_loop
        )
        if need_new:
            if self._client is not None:
                logger.debug(
                    "HttpEngine 重建 client (old_loop_closed=%s)",
                    self._loop.is_closed() if self._loop else True,
                )
            self._client = self._build_client()
            self._loop = current_loop
            logger.info(
                "HttpEngine client created (max_conn=%s, retries=%s, keepalive=%ss, h2=%s, loop=%s)",
                self._max_conn, _DEFAULT_RETRIES, _DEFAULT_KEEPALIVE_EXPIRY, _H2_AVAILABLE, id(current_loop),
            )
        return self._client

    async def close(self) -> None:
        if self._client is not None and not self._client.is_closed:
            try:
                await self._client.aclose()
                logger.info("HttpEngine client closed")
            except RuntimeError:
                logger.debug("HttpEngine client 所在 loop 已关闭，跳过 aclose")
        self._client = None
        self._loop = None

    async def _send_once(self, spec: RequestSpec, headers: dict, cookies: dict) -> httpx.Response:
        client = self._ensure_client()
        body = spec.body
        if isinstance(body, (bytes, bytearray)):
            content: bytes | None = bytes(body)
        else:
            content = body.encode("utf-8") if body else None
        req = client.build_request(
            method=spec.method.upper(),
            url=spec.url,
            headers=headers,
            content=content,
            cookies=cookies,
            timeout=httpx.Timeout(spec.timeout) if spec.timeout else httpx.USE_CLIENT_DEFAULT,
        )
        return await client.send(req, follow_redirects=False)

    async def _send_with_retry(self, spec: RequestSpec, headers: dict, cookies: dict) -> httpx.Response:
        method = spec.method.upper()
        attempts = 1 + (_DEFAULT_RETRIES if method in _IDEMPOTENT_METHODS else 0)
        for attempt in range(1, attempts + 1):
            try:
                return await self._send_once(spec, headers, cookies)
            except _RETRYABLE_EXC as e:
                logger.warning(
                    "HttpEngine transient error attempt=%s/%s method=%s url=%s err=%s: %s",
                    attempt, attempts, method, spec.url, type(e).__name__, e,
                )
                if attempt >= attempts:
                    raise
                try:
                    old = self._client
                    if old is not None and not old.is_closed:
                        await old.aclose()
                except Exception:
                    pass
                self._client = None
                self._loop = None
                await asyncio.sleep(0.2 * attempt)

    async def execute(self, spec: RequestSpec, user_id: int = 0,
                      task_id: str = "") -> ResponseSpec:
        if not spec.url:
            return ResponseSpec(error="url 为空")
        if spec.proxy:
            logger.warning("per-request proxy 暂不支持（httpx 需 client 级配置），已忽略 proxy=%s", spec.proxy)

        from dataclasses import replace

        from app.security.egress import EgressBlocked, check_url, resolve_target_url
        spec = replace(spec, url=resolve_target_url(spec.url))
        try:
            check_url(spec.url)
        except EgressBlocked as exc:
            return ResponseSpec(error=str(exc))

        started = time.time()
        resp_spec = ResponseSpec()
        # NEW-02：请求地址在 check_url 之后就已确定，先记下来 ——
        # 即使后面超时/连不上，证据里也知道"打了谁"。
        resp_spec.url = spec.url

        http_version = spec.http_version or "1.1"
        if http_version == "2" and not _H2_AVAILABLE:
            http_version = "1.1"
            logger.warning("HTTP/2 不可用（缺 h2 依赖），降级为 1.1")

        headers = dict(spec.headers or {})
        if spec.body_encoding == "json" and "Content-Type" not in headers:
            headers["Content-Type"] = "application/json"
        elif spec.body_encoding == "form" and "Content-Type" not in headers:
            headers["Content-Type"] = "application/x-www-form-urlencoded"

        cookies = dict(spec.cookies or {})

        try:
            raw_resp = await self._send_with_retry(spec, headers, cookies)
            history = [str(raw_resp.url)]
            hops = 0
            while (spec.follow_redirects and raw_resp.status_code in (301, 302, 303, 307, 308)
                   and hops < 5):
                location = raw_resp.headers.get("location")
                if not location:
                    break
                from urllib.parse import urljoin
                next_url = urljoin(str(raw_resp.url), location)
                try:
                    check_url(next_url)
                except EgressBlocked as exc:
                    resp_spec.error = f"redirect blocked: {exc}"
                    break
                hop_spec = replace(spec, url=next_url, follow_redirects=False)
                raw_resp = await self._send_with_retry(hop_spec, headers, cookies)
                history.append(str(raw_resp.url))
                hops += 1
            elapsed = int((time.time() - started) * 1000)

            body_text = _decode_body(raw_resp.content)
            max_bytes = int(getattr(settings, "evidence_body_max_bytes", 1048576) or 1048576)
            stored_body = body_text
            if len(stored_body.encode("utf-8", errors="replace")) > max_bytes:
                stored_body = stored_body.encode("utf-8", errors="replace")[:max_bytes].decode("utf-8", errors="replace")

            resp_spec.status = raw_resp.status_code
            resp_spec.final_url = str(raw_resp.url)
            resp_spec.headers = dict(raw_resp.headers)
            resp_spec.body = stored_body
            resp_spec.body_preview = (body_text[:2000] if body_text else "")
            resp_spec.body_hash = _sha256(body_text)
            resp_spec.elapsed_ms = elapsed
            resp_spec.redirect_chain = history
            resp_spec.tls_info = _extract_tls_info(raw_resp)
            try:
                resp_spec.set_cookies = raw_resp.headers.get_list("set-cookie") or []
            except Exception:
                resp_spec.set_cookies = []

        except httpx.TimeoutException as e:
            resp_spec.error = f"timeout: {e}"
        except httpx.ConnectError as e:
            resp_spec.error = f"connect_error: {e}"
        except httpx.TooManyRedirects as e:
            resp_spec.error = f"too_many_redirects: {e}"
        except Exception as e:
            logger.exception("HttpEngine.execute failed")
            resp_spec.error = f"{type(e).__name__}: {e}"

        if user_id:
            try:
                payload = {
                    "taskId": _legacy_task_id(task_id),
                    "sessionId": spec.session_id,
                    "label": spec.label,
                    "method": spec.method.upper(),
                    "url": spec.url,
                    "requestHeaders": _to_json(headers),
                    "requestCookies": _to_json(cookies),
                    "requestBody": _body_for_evidence(spec.body),
                    "responseStatus": resp_spec.status,
                    "responseHeaders": _to_json(resp_spec.headers),
                    "responseBody": resp_spec.body,
                    "bodyHash": resp_spec.body_hash,
                    "elapsedMs": resp_spec.elapsed_ms,
                    "error": resp_spec.error,
                    "tlsInfo": _to_json(resp_spec.tls_info),
                    "tags": spec.tags or None,
                }
                w = await backend_client.write_http_exchange(payload, user_id=user_id)
                if isinstance(w, dict) and "exchangeId" in w:
                    resp_spec.exchange_id = str(w["exchangeId"])
            except Exception:
                logger.exception("写证据失败（不阻断请求）")

        return resp_spec


def _extract_tls_info(resp: httpx.Response) -> dict | None:
    try:
        ext = getattr(resp, "extensions", None) or {}
        net = ext.get("network_stream")
        if not net:
            return None
        ssl_obj = net.get_extra_info("ssl_object")
        if not ssl_obj:
            return None
        cert = ssl_obj.getpeercert() or {}
        return {
            "version": ssl_obj.version(),
            "cipher": ssl_obj.cipher()[0] if ssl_obj.cipher() else None,
            "subject": str(cert.get("subject", "")),
            "issuer": str(cert.get("issuer", "")),
            "notAfter": cert.get("notAfter"),
        }
    except Exception:
        return None


def _to_json(obj) -> str | None:
    if obj is None:
        return None
    import json
    try:
        return json.dumps(obj, ensure_ascii=False, default=str)
    except Exception:
        return str(obj)


def _safe_int(v) -> int:
    try:
        return int(v)
    except Exception:
        return 0


def _legacy_task_id(v) -> int:
    """Map UUID tasks to the same stable 60-bit Finding/evidence namespace."""
    raw = str(v or "").replace("-", "")
    if len(raw) >= 15 and all(c in "0123456789abcdefABCDEF" for c in raw):
        try:
            return int(raw[:15], 16)
        except ValueError:
            return 0
    return _safe_int(v)


_engine: HttpEngine | None = None


def get_engine() -> HttpEngine:
    global _engine
    if _engine is None:
        _engine = HttpEngine()
    return _engine


async def close_engine() -> None:
    global _engine
    if _engine is not None:
        await _engine.close()
        _engine = None