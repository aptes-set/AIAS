"""S5.5-01 流量录制代理 —— asyncio HTTP(S) 正向代理 + CONNECT 隧道 + TLS MITM 录制。

对齐 ARTEX ``traffic/proxy.go``：

* ``127.0.0.1:8788``（可配，``port=0`` 时由内核选端口并回报真实端口，测试全用它）；
* 明文 HTTP 走标准正向代理：绝对 URI（``GET http://h:p/p``）与 origin-form + Host 都收；
* ``CONNECT host:port`` 先把连接切成 TLS（``loop.start_tls(server_side=True)``，用
  ``traffic_ca`` 现场签的 leaf 证书），之后在隧道里按明文 HTTP 继续读——这就是 MITM
  录制的全部秘密，没有 mitmproxy；
* 每个 exchange（请求头/体、响应状态/头/体、耗时、是否 TLS）都写进 ``TrafficStore``，
  且带 ``task_id``；给了 ``graph`` 时同时 upsert 进资产图（``tool=traffic``）；
* 上游超时 / 证书校验失败 / 连接失败一律回 **502** 并把原因记进 exchange，不静默丢包。

Python 3.10 的 ``asyncio`` 没有 ``StreamWriter.start_tls``，所以 ``_starttls`` 自己把
``StreamReaderProtocol`` 的 transport 指针换掉：暂停读 → ``start_tls`` → 回填
reader/protocol/writer 的 ``_transport``。这一步换错指针的症状是「握手成功但收不到
请求」，所以下面每个指针都写明为什么。

用法::

    ca = CertificateAuthority()
    store = TrafficStore()
    proxy = TrafficProxy(ca=ca, store=store, task_id=42, port=0)
    port = await proxy.start()          # 真实端口
    ...                                  # 客户端 proxy -> 127.0.0.1:port
    await proxy.stop()
    proxy.store.list(42)                 # 录下来的交换
"""

from __future__ import annotations

import asyncio
import json
import ssl
import time
import traceback
from dataclasses import dataclass
from typing import Any

from .traffic_ca import CertificateAuthority
from .traffic_record import HttpExchange, TrafficStore, body_bytes, decode_body

__all__ = [
    "TrafficProxy",
    "ProxyConfig",
    "ProxyError",
    "UpstreamError",
    "split_authority",
]

PROXY_AGENT = "AIAS-Traffic/1.0"

#: 转发时丢掉的逐跳头（不留转发痕迹，也不把代理自己的连接语义带给上游）。
HOP_BY_HOP = frozenset(
    {
        "connection",
        "proxy-connection",
        "proxy-authorization",
        "proxy-authenticate",
        "keep-alive",
        "te",
        "trailer",
        "upgrade",
    }
)

_HEAD_LIMIT = 256 * 1024


class ProxyError(RuntimeError):
    """代理层错误：请求头坏、目标不可解析、隧道被拒等。"""


class UpstreamError(ProxyError):
    """上游失败：超时 / TLS 校验失败 / 连接被拒。``code`` 会进 exchange.error。"""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


@dataclass
class ProxyConfig:
    """代理运行参数（全部有默认值，构造后不再变）。"""

    host: str = "127.0.0.1"
    port: int = 8788
    mitm: bool = True
    verify_upstream: bool = True
    upstream_timeout: float = 20.0
    connect_timeout: float = 10.0
    read_timeout: float = 20.0
    max_body_bytes: int = 512 * 1024
    keep_alive: bool = True
    upstream_ssl: ssl.SSLContext | None = None
    auto_publish: bool = True
    proxy_agent: str = PROXY_AGENT


@dataclass
class _Head:
    """解析后的请求头：``method/target/version/headers``。"""

    method: str
    target: str
    version: str
    headers: dict[str, str]
    raw: bytes = b""


@dataclass
class _Response:
    """上游响应：状态行 + 头 + 原始体 + 解码体 + 是否定型（可 keep-alive）。"""

    status: int
    reason: str
    version: str
    headers: dict[str, str]
    body_raw: bytes
    body: bytes
    framed: bool
    truncated: bool = False

    def header_line(self) -> str:  # pragma: no cover - 排错用
        return f"{self.version} {self.status} {self.reason}"


@dataclass(eq=False)
class _Session:
    """一条客户端连接的上下文：持有本连接的复用到上游的连接。

    上游连接**不能**挂在代理对象上——两个客户端并发时会把 A 的响应写给 B。
    """

    upstream: "_Upstream | None" = None
    requests: int = 0

    def close(self) -> None:
        if self.upstream is not None:
            self.upstream.close()
            self.upstream = None


@dataclass
class _Upstream:
    """一条复用到上游的连接（同 host:port:tls 才复用）。"""

    host: str
    port: int
    tls: bool
    reader: asyncio.StreamReader
    writer: asyncio.StreamWriter
    requests: int = 0

    def matches(self, host: str, port: int, tls: bool) -> bool:
        return (self.host, self.port, self.tls) == (host.lower(), int(port), bool(tls))

    def alive(self) -> bool:
        """连接还活着吗：对端已 EOF 或 transport 正在关，都不能复用。"""
        try:
            if self.reader.at_eof():
                return False
        except Exception:  # noqa: BLE001
            return False
        return not self.writer.is_closing()

    def close(self) -> None:
        try:
            self.writer.close()
        except Exception:  # noqa: BLE001 - 关闭失败不影响录制
            pass


def split_authority(target: str, default_port: int = 80) -> tuple[str, int]:
    """``host:port`` / ``[::1]:port`` / ``host`` → (host, port)。"""
    text = (target or "").strip()
    if not text:
        raise ProxyError("空的 authority")
    if text.startswith("["):
        host, _, rest = text[1:].partition("]")
        port_text = rest.lstrip(":")
        return host.lower(), int(port_text) if port_text else default_port
    if text.count(":") == 1:
        host, _, port_text = text.partition(":")
        try:
            return host.lower(), int(port_text or default_port)
        except ValueError as exc:
            raise ProxyError(f"端口非法：{text}") from exc
    return text.lower(), default_port


def _default_port(scheme: str) -> int:
    return 443 if (scheme or "").lower() == "https" else 80


class TrafficProxy:
    """录制型正向代理：明文与 MITM 两条路径共用一套录制/入图逻辑。"""

    def __init__(
        self,
        *,
        ca: CertificateAuthority | None = None,
        store: TrafficStore | None = None,
        task_id: int = 1,
        graph: Any = None,
        config: ProxyConfig | None = None,
        **overrides: Any,
    ) -> None:
        if int(task_id) <= 0:
            raise ValueError("代理必须绑定正数 task_id（录制按 task 隔离）")
        self.ca = ca or CertificateAuthority()
        self.store = store or TrafficStore()
        self.task_id = int(task_id)
        self.graph = graph
        cfg = config or ProxyConfig()
        for key, value in overrides.items():
            if not hasattr(cfg, key):
                raise TypeError(f"未知代理参数：{key}")
            setattr(cfg, key, value)
        self.config = cfg
        self._server: asyncio.AbstractServer | None = None
        self._port = int(cfg.port)
        self._clients: set[asyncio.StreamWriter] = set()
        self._sessions: set[_Session] = set()
        self._publisher: Any = None
        self.last_error = ""
        self.stats: dict[str, int] = {
            "connections": 0,
            "requests": 0,
            "tunnels": 0,
            "published": 0,
            "errors": 0,
            "upstream_errors": 0,
        }
        if graph is not None and cfg.auto_publish:
            from .traffic_extract import TrafficAssetPublisher

            self._publisher = TrafficAssetPublisher(graph, task_id=self.task_id,
                                                    store=self.store)

    # ------------------------------------------------------------------ 生命周期
    async def start(self) -> int:
        """起监听；``port=0`` 时返回内核分配的真实端口。"""
        if self._server is not None:
            return self._port
        self._server = await asyncio.start_server(
            self._on_client, self.config.host, int(self.config.port), limit=_HEAD_LIMIT
        )
        socks = self._server.sockets or []
        if socks:
            self._port = int(socks[0].getsockname()[1])
        return self._port

    async def stop(self) -> None:
        """关监听 + 关所有上游/客户端连接（不残留 socket，测试靠它收尾）。"""
        server, self._server = self._server, None
        if server is not None:
            server.close()
            try:
                await server.wait_closed()
            except Exception:  # noqa: BLE001
                pass
        for session in list(self._sessions):
            session.close()
        self._sessions.clear()
        for writer in list(self._clients):
            try:
                writer.close()
            except Exception:  # noqa: BLE001
                pass
        self._clients.clear()
        await asyncio.sleep(0)

    @property
    def port(self) -> int:
        return self._port

    @property
    def address(self) -> str:
        return f"{self.config.host}:{self._port}"

    @property
    def url(self) -> str:
        """给 ``httpx.Client(proxy=...)`` 用的 URL。"""
        return f"http://{self.config.host}:{self._port}"

    async def __aenter__(self) -> "TrafficProxy":
        await self.start()
        return self

    async def __aexit__(self, *exc_info: Any) -> None:
        await self.stop()

    # ------------------------------------------------------------------ 连接分发
    async def _on_client(self, reader: asyncio.StreamReader,
                         writer: asyncio.StreamWriter) -> None:
        self.stats["connections"] += 1
        self._clients.add(writer)
        peer = writer.get_extra_info("peername") or ("", 0)
        peer_text = f"{peer[0]}:{peer[1]}" if isinstance(peer, tuple) and len(peer) > 1 else ""
        try:
            await self._serve_connection(reader, writer, peer_text)
        except (asyncio.IncompleteReadError, ConnectionResetError, BrokenPipeError):
            pass
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - 单连接异常不能拖垮代理
            self.stats["errors"] += 1
            self.last_error = traceback.format_exc()
        finally:
            self._clients.discard(writer)
            try:
                writer.close()
            except Exception:  # noqa: BLE001
                pass

    async def _serve_connection(self, reader: asyncio.StreamReader,
                                writer: asyncio.StreamWriter, peer: str) -> None:
        """一条客户端连接上可能有多条请求（keep-alive），CONNECT 之后进隧道循环。"""
        session = _Session()
        self._sessions.add(session)
        try:
            while True:
                head = await self._read_head(reader, writer, peer=peer)
                if head is None:
                    return
                if head.method.upper() == "CONNECT":
                    await self._handle_connect(reader, writer, head, peer, session)
                    return
                scheme = self._scheme_of(head)
                keep = await self._serve_request(reader, writer, head, session=session,
                                                 scheme=scheme, client_tls=False, peer=peer)
                if not keep or not self.config.keep_alive:
                    return
        finally:
            session.close()
            self._sessions.discard(session)

    def _scheme_of(self, head: _Head) -> str:
        target = head.target or ""
        low = target.lower()
        if low.startswith("https://"):
            return "https"
        if low.startswith("http://"):
            return "http"
        if head.headers.get("x-forwarded-proto", "").lower().startswith("https"):
            return "https"
        return "http"

    # ------------------------------------------------------------------ 请求解析
    async def _read_head(self, reader: asyncio.StreamReader,
                         writer: asyncio.StreamWriter, *, peer: str = "") -> _Head | None:
        try:
            raw = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"),
                                         timeout=self.config.read_timeout)
        except asyncio.TimeoutError:
            self.stats["errors"] += 1
            with self._suppress():
                writer.write(self._error_bytes(408, "client_timeout", "读请求头超时"))
                await writer.drain()
            return None
        except asyncio.IncompleteReadError:
            return None
        except asyncio.LimitOverrunError:
            self.stats["errors"] += 1
            with self._suppress():
                writer.write(self._error_bytes(431, "head_too_large", "请求头过大"))
                await writer.drain()
            return None
        if not raw or raw == b"\r\n\r\n":
            return None
        text = raw.decode("latin-1")
        lines = text.split("\r\n")
        request_line = lines[0].strip()
        parts = request_line.split()
        if len(parts) < 2:
            raise ProxyError(f"坏请求行：{request_line[:120]}")
        method, target = parts[0], parts[1]
        version = parts[2] if len(parts) > 2 else "HTTP/1.0"
        headers: dict[str, str] = {}
        for line in lines[1:]:
            if not line.strip():
                continue
            name, _, value = line.partition(":")
            key = name.strip().lower()
            if not key:
                continue
            headers[key] = f"{headers[key]}, {value.strip()}" if key in headers else value.strip()
        return _Head(method=method.upper(), target=target, version=version,
                     headers=headers, raw=raw)

    async def _read_request_body(self, reader: asyncio.StreamReader,
                                 head: _Head) -> bytes:
        """按 Content-Length / chunked 读请求体；chunked 非法就当作空体。"""
        if "chunked" in head.headers.get("transfer-encoding", "").lower():
            return await self._read_chunked(reader)
        length_text = head.headers.get("content-length", "")
        if not length_text:
            return b""
        try:
            length = int(length_text.split(",")[0].strip())
        except ValueError:
            raise ProxyError(f"Content-Length 非法：{length_text!r}") from None
        if length <= 0:
            return b""
        return await asyncio.wait_for(reader.readexactly(length),
                                      timeout=self.config.read_timeout)

    async def _read_chunked(self, reader: asyncio.StreamReader) -> bytes:
        """读 chunked 体（只留解码后的体用于录制；转发侧重算 Content-Length）。"""
        data = bytearray()
        while True:
            line = await asyncio.wait_for(reader.readuntil(b"\r\n"),
                                          timeout=self.config.read_timeout)
            size_text = line.strip().split(b";")[0]
            try:
                size = int(size_text or b"0", 16)
            except ValueError:
                break
            if size == 0:
                while True:  # trailer
                    trailer = await asyncio.wait_for(reader.readuntil(b"\r\n"),
                                                     timeout=self.config.read_timeout)
                    if trailer in (b"\r\n", b"\n"):
                        break
                break
            chunk = await asyncio.wait_for(reader.readexactly(size),
                                           timeout=self.config.read_timeout)
            if len(data) < self.config.max_body_bytes:
                data += chunk
            await asyncio.wait_for(reader.readexactly(2), timeout=self.config.read_timeout)
        return bytes(data)

    # ------------------------------------------------------------------ 转发
    def _target_url(self, head: _Head, scheme: str) -> tuple[str, str, int, str]:
        """→ (url, host, port, path_with_query)。绝对 URI 与 origin-form 都支持。"""
        target = head.target or ""
        low = target.lower()
        if low.startswith("http://") or low.startswith("https://"):
            scheme_abs, _, rest = target.partition("://")
            authority, _, path_q = rest.partition("/")
            host, port = split_authority(authority, _default_port(scheme_abs))
            path_q = "/" + path_q if path_q or rest.endswith("/") else "/"
            return f"{scheme_abs.lower()}://{authority}{path_q}", host, port, path_q
        authority = head.headers.get("host", "")
        if not authority:
            raise ProxyError("origin-form 请求缺 Host 头")
        host, port = split_authority(authority, _default_port(scheme))
        path_q = target or "/"
        if not path_q.startswith("/"):
            path_q = "/" + path_q
        netloc = authority
        return f"{scheme}://{netloc}{path_q}", host, port, path_q

    def _build_request(self, head: _Head, body: bytes, path_q: str, host: str,
                       port: int, scheme: str) -> bytes:
        """重建请求头：丢逐跳头、统一 Content-Length、补 Host。"""
        netloc = host if int(port) == _default_port(scheme) else f"{host}:{int(port)}"
        lines = [f"{head.method} {path_q} HTTP/1.1"]
        sent_host = False
        for name, value in head.headers.items():
            low = name.lower()
            if low in HOP_BY_HOP or low in ("content-length", "transfer-encoding"):
                continue
            if low == "host":
                if not sent_host:
                    lines.append(f"Host: {netloc}")
                    sent_host = True
                continue
            lines.append(f"{name}: {value}")
        if not sent_host:
            lines.append(f"Host: {netloc}")
        if body or head.headers.get("content-length") is not None:
            lines.append(f"Content-Length: {len(body)}")
        lines.append("Connection: keep-alive")
        return ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1") + body

    async def _upstream_for(self, session: _Session, host: str, port: int,
                            tls: bool) -> _Upstream:
        """取（或建）本连接用到上游的连接；同一目标复用，跨目标换新。"""
        current = session.upstream
        if current is not None and current.alive() and current.matches(host, port, tls):
            return current
        session.close()
        ctx: ssl.SSLContext | None = None
        if tls:
            ctx = self.config.upstream_ssl
            if ctx is None and self.config.verify_upstream:
                ctx = self.ca.client_context()
            elif ctx is None:
                ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_NONE
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(host, int(port), ssl=ctx,
                                        server_hostname=host if ctx else None),
                timeout=self.config.connect_timeout,
            )
        except asyncio.TimeoutError as exc:
            raise UpstreamError("upstream_timeout", f"连接 {host}:{port} 超时") from exc
        except ssl.SSLCertVerificationError as exc:
            raise UpstreamError("upstream_tls_error", f"证书校验失败：{exc.verify_message}") from exc
        except ssl.SSLError as exc:
            raise UpstreamError("upstream_tls_error", str(exc)) from exc
        except (ConnectionRefusedError, OSError) as exc:
            raise UpstreamError("upstream_unreachable", f"{host}:{port} {exc}") from exc
        conn = _Upstream(host=host.lower(), port=int(port), tls=tls,
                         reader=reader, writer=writer)
        session.upstream = conn
        return conn

    async def _read_response(self, reader: asyncio.StreamReader, method: str) -> _Response:
        """读完整响应（含体），返回原始体与解码体；EOF 定型的情况标 framed=False。"""
        try:
            raw_head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"),
                                              timeout=self.config.upstream_timeout)
        except asyncio.IncompleteReadError as exc:
            raise UpstreamError("upstream_closed", "上游在读响应头前关闭") from exc
        except asyncio.TimeoutError as exc:
            raise UpstreamError("upstream_timeout", "上游响应头超时") from exc
        text = raw_head.decode("latin-1")
        lines = text.split("\r\n")
        status_line = lines[0].strip()
        parts = status_line.split(" ", 2)
        if len(parts) < 2 or not parts[1].isdigit():
            raise UpstreamError("upstream_bad_status", status_line[:120])
        version, status = parts[0], int(parts[1])
        reason = parts[2] if len(parts) > 2 else ""
        headers: dict[str, str] = {}
        for line in lines[1:]:
            if not line.strip():
                continue
            name, _, value = line.partition(":")
            key = name.strip().lower()
            if not key:
                continue
            headers[key] = f"{headers[key]}, {value.strip()}" if key in headers else value.strip()

        no_body = (method.upper() == "HEAD" or status in (204, 304) or 100 <= status < 200)
        if no_body:
            return _Response(status, reason, version, headers, b"", b"", framed=True)

        if "chunked" in headers.get("transfer-encoding", "").lower():
            body_raw, body = await self._read_chunked_response(reader)
            return _Response(status, reason, version, headers, body_raw, body, framed=True)

        length_text = headers.get("content-length")
        if length_text:
            try:
                length = int(length_text.split(",")[0].strip())
            except ValueError:
                length = -1
            if length >= 0:
                try:
                    body = await asyncio.wait_for(reader.readexactly(length),
                                                  timeout=self.config.upstream_timeout)
                except asyncio.IncompleteReadError as exc:
                    raise UpstreamError("upstream_truncated",
                                        f"响应体不足 {length}B") from exc
                except asyncio.TimeoutError as exc:
                    raise UpstreamError("upstream_timeout", "上游响应体超时") from exc
                truncated = length > self.config.max_body_bytes
                return _Response(status, reason, version, headers, body, body, True, truncated)

        # 无长度也无 chunked：读到 EOF 定型（此时连接不能复用）
        try:
            body = await asyncio.wait_for(reader.read(), timeout=self.config.upstream_timeout)
        except asyncio.TimeoutError as exc:
            raise UpstreamError("upstream_timeout", "上游响应体超时") from exc
        return _Response(status, reason, version, headers, body, body, framed=False)

    async def _read_chunked_response(self, reader: asyncio.StreamReader) -> tuple[bytes, bytes]:
        raw = bytearray()
        body = bytearray()
        while True:
            line = await asyncio.wait_for(reader.readuntil(b"\r\n"),
                                          timeout=self.config.upstream_timeout)
            raw += line
            try:
                size = int(line.strip().split(b";")[0] or b"0", 16)
            except ValueError:
                raise UpstreamError("upstream_bad_chunk", "chunk 长度非法") from None
            if size == 0:
                while True:
                    trailer = await asyncio.wait_for(reader.readuntil(b"\r\n"),
                                                     timeout=self.config.upstream_timeout)
                    raw += trailer
                    if trailer in (b"\r\n", b"\n"):
                        break
                break
            chunk = await asyncio.wait_for(reader.readexactly(size + 2),
                                           timeout=self.config.upstream_timeout)
            raw += chunk
            body += chunk[:size]
        return bytes(raw), bytes(body)

    def _compose_response(self, resp: _Response, *, keep: bool) -> bytes:
        """回给客户端：状态行 + 头（去逐跳，重写 Connection）+ 原始体。"""
        lines = [f"{resp.version} {resp.status} {resp.reason}".rstrip()]
        for name, value in resp.headers.items():
            if name.lower() in HOP_BY_HOP:
                continue
            lines.append(f"{name}: {value}")
        lines.append(f"Connection: {'keep-alive' if keep else 'close'}")
        head = ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1")
        return head + resp.body_raw

    # ------------------------------------------------------------------ 单请求服务
    async def _serve_request(self, reader: asyncio.StreamReader,
                             writer: asyncio.StreamWriter, head: _Head, *,
                             session: _Session, scheme: str, client_tls: bool, peer: str,
                             sni: str = "") -> bool:
        """转发一条请求并录制；返回「客户端连接是否还能继续用」。"""
        self.stats["requests"] += 1
        started = time.perf_counter()
        try:
            body = await self._read_request_body(reader, head)
            url, host, port, path_q = self._target_url(head, scheme)
        except (ProxyError, asyncio.TimeoutError) as exc:
            self.stats["errors"] += 1
            with self._suppress():
                writer.write(self._error_bytes(400, "bad_request", str(exc)))
                await writer.drain()
            return False

        exchange = HttpExchange(
            task_id=self.task_id,
            method=head.method,
            url=url,
            headers=dict(head.headers),
            req_body=decode_body(body[: self.config.max_body_bytes]),
            tls=bool(client_tls),
            http_version=head.version,
            client_addr=peer,
            extra={"sni": sni} if sni else {},
        )
        try:
            reused = (session.upstream is not None and session.upstream.alive()
                      and session.upstream.matches(host, port, scheme == "https"))
            try:
                resp = await self._forward(session, head, body, path_q, host, port, scheme)
            except UpstreamError as exc:
                # 复用到一条「上游刚关掉、我们还不知道」的连接：换新连接重试一次。
                if not reused or exc.code not in ("upstream_reset", "upstream_closed",
                                                  "upstream_bad_status"):
                    raise
                session.close()
                resp = await self._forward(session, head, body, path_q, host, port, scheme)
        except UpstreamError as exc:
            session.close()
            return await self._fail(writer, exchange, exc.code, exc.detail, started)
        except asyncio.TimeoutError:
            session.close()
            return await self._fail(writer, exchange, "upstream_timeout", "上游超时", started)
        except (BrokenPipeError, ConnectionResetError) as exc:
            session.close()
            return await self._fail(writer, exchange, "upstream_reset", str(exc), started)

        duration = (time.perf_counter() - started) * 1000.0
        exchange.resp_status = resp.status
        exchange.resp_headers = dict(resp.headers)
        exchange.resp_body = decode_body(resp.body[: self.config.max_body_bytes])
        exchange.duration_ms = round(duration, 3)
        exchange.truncated = resp.truncated or len(resp.body) > self.config.max_body_bytes

        keep = self._should_keep(head, resp)
        if not resp.framed or resp.truncated:
            keep = False
        if not self.config.keep_alive:
            keep = False
        self._record(exchange)
        with self._suppress():
            writer.write(self._compose_response(resp, keep=keep))
            await writer.drain()
        if not keep:
            session.close()
        return keep

    async def _forward(self, session: _Session, head: _Head, body: bytes, path_q: str,
                       host: str, port: int, scheme: str) -> _Response:
        """把一条请求写到上游并读完响应；连接级异常统一折成 ``UpstreamError``。"""
        upstream = await self._upstream_for(session, host, port, scheme == "https")
        payload = self._build_request(head, body, path_q, host, port, scheme)
        try:
            upstream.writer.write(payload)
            await asyncio.wait_for(upstream.writer.drain(),
                                   timeout=self.config.upstream_timeout)
            resp = await self._read_response(upstream.reader, head.method)
        except (BrokenPipeError, ConnectionResetError) as exc:
            raise UpstreamError("upstream_reset", str(exc)) from exc
        except asyncio.IncompleteReadError as exc:
            raise UpstreamError("upstream_closed", "上游提前关闭") from exc
        upstream.requests += 1
        return resp

    def _should_keep(self, head: _Head, resp: _Response) -> bool:
        client_conn = head.headers.get("connection", "").lower()
        if head.version.upper() == "HTTP/1.0":
            return "keep-alive" in client_conn
        return "close" not in client_conn

    async def _fail(self, writer: asyncio.StreamWriter, exchange: HttpExchange,
                    code: str, detail: str, started: float) -> bool:
        """上游失败：记 exchange（含错误码）+ 回 502，绝不让客户端挂死。"""
        self.stats["upstream_errors"] += 1
        exchange.error = code
        exchange.resp_status = 502
        exchange.duration_ms = round((time.perf_counter() - started) * 1000.0, 3)
        exchange.extra["error_detail"] = detail
        self._record(exchange)
        with self._suppress():
            writer.write(self._error_bytes(502, code, detail))
            await writer.drain()
        return False

    def _error_bytes(self, status: int, code: str, detail: str) -> bytes:
        body = json.dumps({"error": code, "detail": detail,
                           "proxy": self.config.proxy_agent}).encode("utf-8")
        reason = {400: "Bad Request", 408: "Request Timeout", 431: "Request Header Fields Too Large",
                  502: "Bad Gateway"}.get(status, "Error")
        head = (
            f"HTTP/1.1 {status} {reason}\r\n"
            f"Content-Type: application/json\r\n"
            f"Content-Length: {len(body)}\r\n"
            f"Connection: close\r\n\r\n"
        ).encode("latin-1")
        return head + body

    # ------------------------------------------------------------------ CONNECT / MITM
    async def _handle_connect(self, reader: asyncio.StreamReader,
                              writer: asyncio.StreamWriter, head: _Head, peer: str,
                              session: _Session) -> None:
        """CONNECT：回 200 后切成 TLS（MITM）或在纯隧道里泵字节。"""
        try:
            host, port = split_authority(head.target, 443)
        except ProxyError:
            with self._suppress():
                writer.write(self._error_bytes(400, "bad_connect", head.target))
                await writer.drain()
            return
        if not self.config.mitm:
            await self._tunnel(reader, writer, head, host, port, peer)
            return
        started = time.perf_counter()
        writer.write(
            b"HTTP/1.1 200 Connection Established\r\n"
            + f"Proxy-Agent: {self.config.proxy_agent}\r\n\r\n".encode("latin-1")
        )
        await writer.drain()
        # 立刻暂停读：ClientHello 必须留在 tls 传输里，不能被明文 reader 吃掉。
        transport = writer.transport
        try:
            transport.pause_reading()
        except Exception:  # noqa: BLE001 - 部分 transport 不支持，忽略
            pass
        try:
            ssl_ctx = self.ca.server_context(host, alpn=("h2", "http/1.1"))
            new_transport = await self._starttls(writer, ssl_ctx)
        except (ssl.SSLError, ConnectionResetError, BrokenPipeError, asyncio.TimeoutError) as exc:
            self.stats["errors"] += 1
            self._record(HttpExchange(
                task_id=self.task_id, method="CONNECT",
                url=f"https://{host}:{port}", tls=True, client_addr=peer,
                resp_status=502, error="mitm_handshake_failed",
                duration_ms=round((time.perf_counter() - started) * 1000.0, 3),
                extra={"detail": str(exc)},
            ))
            with self._suppress():
                writer.close()
            return
        self.stats["tunnels"] += 1
        # B3-02：ALPN 协商到 h2 时走 HTTP/2 解帧（上游仍用 HTTP/1.1 转发并录制）。
        try:
            ssl_obj = new_transport.get_extra_info("ssl_object")
            protocol = ssl_obj.selected_alpn_protocol() if ssl_obj is not None else None
        except Exception:  # noqa: BLE001
            protocol = None
        if protocol == "h2":
            await self._serve_h2(reader, writer, host, peer, session)
            return
        # 隧道内是明文 HTTP：逐条转发并录制
        while True:
            try:
                inner = await self._read_head(reader, writer, peer=peer)
            except ProxyError:
                return
            if inner is None:
                return
            if inner.method.upper() == "CONNECT":
                # TLS 内再来 CONNECT：拒绝，避免无限套娃
                with self._suppress():
                    writer.write(self._error_bytes(400, "nested_connect", inner.target))
                    await writer.drain()
                return
            keep = await self._serve_request(reader, writer, inner, session=session,
                                             scheme="https", client_tls=True, peer=peer,
                                             sni=host)
            if not keep:
                return

    async def _serve_h2(self, reader: asyncio.StreamReader,
                        writer: asyncio.StreamWriter, host: str, peer: str,
                        session: _Session) -> None:
        """B3-02：最小 HTTP/2 服务端（h2 解帧 → HTTP/1.1 上游 → h2 回帧 + 录制）。

        支持单个请求的 headers/body 与响应回写；上游沿用既有 `_forward`
        （HTTP/1.1 keep-alive 复用），因此录制/入图/脱敏链路不变。响应超过初始
        流控窗口的部分按窗口截断（边界见 HANDOFF），常见 API 响应不受影响。
        """
        from h2.config import H2Configuration
        from h2.connection import H2Connection
        from h2.events import DataReceived, RequestReceived, StreamEnded

        conn = H2Connection(config=H2Configuration(client_side=False,
                                                   header_encoding="utf-8"))
        conn.initiate_connection()
        writer.write(conn.data_to_send())
        await writer.drain()
        streams: dict[int, dict[str, Any]] = {}
        while True:
            try:
                data = await reader.read(65536)
            except (ConnectionResetError, BrokenPipeError):
                break
            if not data:
                break
            events = conn.receive_data(data)
            for event in events:
                if isinstance(event, RequestReceived):
                    headers: dict[str, str] = {}
                    for key, value in event.headers:
                        k = key.decode("latin-1") if isinstance(key, bytes) else str(key)
                        v = value.decode("latin-1") if isinstance(value, bytes) else str(value)
                        headers[k.lower()] = v
                    method = headers.pop(":method", "GET")
                    path = headers.pop(":path", "/")
                    headers.pop(":scheme", None)
                    headers.pop(":authority", None)
                    headers["host"] = host
                    streams[event.stream_id] = {
                        "head": _Head(method, path, "HTTP/2", headers),
                        "body": bytearray(), "done": False}
                elif isinstance(event, DataReceived):
                    stream = streams.get(event.stream_id)
                    if stream is not None:
                        stream["body"].extend(event.data)
                    try:
                        conn.acknowledge_received_data(event.flow_controlled_length,
                                                       event.stream_id)
                    except Exception:  # noqa: BLE001
                        pass
                elif isinstance(event, StreamEnded):
                    stream = streams.get(event.stream_id)
                    if stream is None or stream["done"]:
                        continue
                    stream["done"] = True
                    await self._h2_forward_stream(conn, writer, event.stream_id, stream,
                                                  peer, session, host)
            writer.write(conn.data_to_send())
            await writer.drain()

    async def _h2_forward_stream(self, conn: Any, writer: asyncio.StreamWriter,
                                stream_id: int, stream: dict[str, Any], peer: str,
                                session: _Session, host: str) -> None:
        started = time.perf_counter()
        head: _Head = stream["head"]
        body = bytes(stream["body"])
        try:
            url, hhost, port, path_q = self._target_url(head, "https")
        except ProxyError as exc:
            conn.reset_stream(stream_id)
            self.stats["errors"] += 1
            return
        exchange = HttpExchange(
            task_id=self.task_id, method=head.method, url=url,
            headers=dict(head.headers), req_body=decode_body(
                body[: self.config.max_body_bytes]),
            tls=True, http_version="HTTP/2", client_addr=peer,
            extra={"sni": host, "h2": True})
        try:
            resp = await self._forward(session, head, body, path_q, hhost, port, "https")
        except (UpstreamError, asyncio.TimeoutError) as exc:
            self.stats["upstream_errors"] += 1
            exchange.error = getattr(exc, "code", "upstream_timeout")
            exchange.resp_status = 502
            exchange.duration_ms = round((time.perf_counter() - started) * 1000.0, 3)
            self._record(exchange)
            try:
                conn.send_headers(stream_id, [(":status", "502")], end_stream=True)
            except Exception:  # noqa: BLE001
                pass
            return
        duration = (time.perf_counter() - started) * 1000.0
        exchange.resp_status = resp.status
        exchange.resp_headers = dict(resp.headers)
        exchange.resp_body = decode_body(resp.body[: self.config.max_body_bytes])
        exchange.duration_ms = round(duration, 3)
        exchange.truncated = resp.truncated or len(resp.body) > self.config.max_body_bytes
        self._record(exchange)
        headers = [(":status", str(resp.status))]
        skip = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
                "te", "trailer", "transfer-encoding", "upgrade", "content-length"}
        for key, value in resp.headers.items():
            if key.lower() not in skip:
                headers.append((key.lower(), str(value)))
        payload = resp.body_raw
        try:
            conn.send_headers(stream_id, headers, end_stream=not payload)
            offset = 0
            while offset < len(payload):
                window = conn.local_flow_control_window(stream_id)
                if window <= 0:
                    break  # 边界：超出初始窗口部分截断，等客户端 WindowUpdated 再扩展
                chunk = payload[offset:offset + min(window, 16384)]
                conn.send_data(stream_id, chunk,
                               end_stream=(offset + len(chunk) >= len(payload)))
                offset += len(chunk)
            if payload and offset == 0:
                conn.end_stream(stream_id)
        except Exception:  # noqa: BLE001 - 回帧失败不拖垮连接
            try:
                conn.reset_stream(stream_id)
            except Exception:
                pass

    async def _starttls(self, writer: asyncio.StreamWriter,
                        ssl_ctx: ssl.SSLContext) -> asyncio.BaseTransport:
        """把已有明文连接升级成 TLS 服务端（Python 3.10 没有 StreamWriter.start_tls）。

        三个指针必须一起换：
        * ``writer._transport``：后续 write 走 TLS 传输；
        * ``reader._transport``：SSL 传输 resume_reading 时用，不换就再也读不到数据；
        * ``protocol._transport``：``connection_lost``/流控用，不换会往旧 transport 写。
        """
        loop = asyncio.get_running_loop()
        transport = writer.transport
        protocol = transport.get_protocol()
        new_transport = await loop.start_tls(transport, protocol, ssl_ctx, server_side=True)
        writer._transport = new_transport  # type: ignore[attr-defined]
        reader = getattr(protocol, "_stream_reader", None)
        if reader is not None:
            reader._transport = new_transport  # type: ignore[attr-defined]
        if hasattr(protocol, "_transport"):
            protocol._transport = new_transport  # type: ignore[attr-defined]
        return new_transport

    async def _tunnel(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter,
                      head: _Head, host: str, port: int, peer: str) -> None:
        """纯隧道模式（``mitm=False``）：只转字节，不做解密，仍记一条 CONNECT。"""
        started = time.perf_counter()
        try:
            up_reader, up_writer = await asyncio.wait_for(
                asyncio.open_connection(host, int(port)),
                timeout=self.config.connect_timeout)
        except (asyncio.TimeoutError, OSError) as exc:
            self._record(HttpExchange(
                task_id=self.task_id, method="CONNECT",
                url=f"https://{host}:{port}", tls=True, client_addr=peer,
                resp_status=502, error="upstream_unreachable",
                duration_ms=round((time.perf_counter() - started) * 1000.0, 3),
                extra={"detail": str(exc)},
            ))
            with self._suppress():
                writer.write(self._error_bytes(502, "upstream_unreachable", str(exc)))
                await writer.drain()
            return
        writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
        await writer.drain()
        self.stats["tunnels"] += 1
        exchange = HttpExchange(
            task_id=self.task_id, method="CONNECT", url=f"https://{host}:{port}",
            headers=dict(head.headers), tls=True, client_addr=peer, resp_status=200,
            duration_ms=round((time.perf_counter() - started) * 1000.0, 3),
            extra={"tunnel": True},
        )
        self._record(exchange)

        async def pump(src: asyncio.StreamReader, dst: asyncio.StreamWriter) -> None:
            try:
                while True:
                    chunk = await src.read(65536)
                    if not chunk:
                        break
                    dst.write(chunk)
                    await dst.drain()
            except (ConnectionResetError, BrokenPipeError):
                pass
            finally:
                with self._suppress():
                    dst.close()

        await asyncio.gather(pump(reader, up_writer), pump(up_reader, writer))

    # ------------------------------------------------------------------ 落库 / 入图
    def _record(self, exchange: HttpExchange) -> HttpExchange:
        """写进 store（按 task 隔离），并按需 upsert 资产图。"""
        try:
            stored = self.store.add(exchange, task_id=self.task_id)
        except Exception:  # noqa: BLE001 - 录制失败不阻断转发
            self.stats["errors"] += 1
            return exchange
        if self._publisher is not None and not stored.error:
            aid = self._publisher.publish(stored)
            if aid is not None:
                self.stats["published"] += 1
        return stored

    def exchanges(self) -> list[HttpExchange]:
        """本 task 录到的全部交换（便捷入口，内部仍然强制 task_id）。"""
        return self.store.list(self.task_id)

    def endpoints(self) -> list[Any]:
        """从录制派生端点候选（不写图）。"""
        from .traffic_extract import derive_endpoints

        return derive_endpoints(self.exchanges())

    def summary(self) -> dict[str, Any]:
        """代理 + 录制 + 入图的合并摘要（验收/日志用一句话说清）。"""
        out: dict[str, Any] = {
            "listen": self.address,
            "task_id": self.task_id,
            "mitm": self.config.mitm,
            "ca_fingerprint": self.ca.ca_fingerprint,
            "exchanges": self.store.count(self.task_id),
            "endpoints": len(self.endpoints()),
        }
        out.update({f"stat_{k}": v for k, v in self.stats.items()})
        if self._publisher is not None:
            out.update({f"publish_{k}": v for k, v in self._publisher.stats().items()})
        return out

    class _suppress:
        """吞掉「连接已断」类异常的内联上下文（不在录制主流程里写 try/except 噪音）。"""

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb) -> bool:
            return exc_type is not None and issubclass(
                exc_type, (ConnectionResetError, BrokenPipeError, ssl.SSLError,
                           asyncio.IncompleteReadError, TimeoutError, OSError))
