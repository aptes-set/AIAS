"""任务级出站代理（P4-3，ADR-007 §7.5）。

每个开了 ``network=true`` 的任务有一个**自己的**代理进程：

- 监听 ``127.0.0.1:<port>``（沙箱与 runner 共享 netns，所以 loopback 可达）；
- 只放行该任务的 allowlist（任务目标 + 全局镜像源等，由调用方显式给出）；
- 其他一律 403，并把每次决策写一行 JSON 到 stdout（runner 收进任务审计文件）；
- 以专用 uid（默认 1500）运行：iptables 只给这个 uid 放行出网，沙箱（uid 0）
  除了代理端口什么都出不去——这就是"唯一出口"。

支持的协议：
- ``CONNECT host:port``（HTTPS/任意 TCP 隧道，按 host 白名单）；
- 绝对 URI 的 HTTP 请求（``GET http://host/path``）。
非 HTTP 协议（nmap 原始包等）不走代理；需要时应在 P5 域包里给"显式例外"，
而不是悄悄放开整条链路。
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import hmac
import json
import socket
import sys
import time
from urllib.parse import urlsplit, urlunsplit

READY_MARK = "SX_EGRESS_READY"
MAX_HEADER_BYTES = 64 * 1024
CONNECT_TIMEOUT = 15.0
IDLE_TIMEOUT = 120.0


def host_allowed(host: str, allow: list[str]) -> bool:
    host = (host or "").strip().lower().rstrip(".")
    if not host:
        return False
    for item in allow:
        item = (item or "").strip().lower().rstrip(".")
        if not item:
            continue
        if item == "*":
            return True
        if item.startswith("."):
            if host == item[1:] or host.endswith(item):
                return True
        elif host == item or host.endswith("." + item):
            return True
    return False


def _log(task_id: str, event: dict) -> None:
    event = {"ts": time.time(), "task_id": task_id, **event}
    sys.stdout.write(json.dumps(event, ensure_ascii=False) + "\n")
    sys.stdout.flush()


class EgressProxy:
    def __init__(self, port: int, token: str, allow: list[str], task_id: str) -> None:
        self.port = int(port)
        self.token = token or ""
        self.allow = list(allow)
        self.task_id = task_id

    # ---------- 鉴权 ----------

    def _authorized(self, headers: dict[str, str]) -> bool:
        raw = headers.get("proxy-authorization", "")
        if not raw.lower().startswith("basic "):
            return False
        try:
            decoded = base64.b64decode(raw.split(" ", 1)[1]).decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            return False
        user, _, password = decoded.partition(":")
        return hmac.compare_digest(password, self.token)

    # ---------- 连接处理 ----------

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        peer = writer.get_extra_info("peername")
        try:
            request_line = await asyncio.wait_for(reader.readline(), timeout=10)
            if not request_line:
                return
            parts = request_line.decode("latin-1", "replace").strip().split()
            if len(parts) < 2:
                await self._respond(writer, 400, "bad request line")
                return
            method = parts[0]
            target = parts[1]
            version = parts[2] if len(parts) > 2 else "HTTP/1.1"
            headers = await self._read_headers(reader)
            if not self._authorized(headers):
                await self._respond(writer, 407, "proxy authentication required",
                                    extra=["Proxy-Authenticate: Basic realm=\"sentinel\""])
                _log(self.task_id, {"event": "egress.deny", "method": method, "host": "", "port": 0,
                                    "rule": "egress.proxy_auth", "reason": "bad proxy token", "peer": str(peer)})
                return

            if method.upper() == "CONNECT":
                host, port = self._split_host_port(target, default=443)
                await self._tunnel(reader, writer, method, host, port, headers)
                return

            # 绝对 URI 的普通 HTTP 请求
            parsed = urlsplit(target)
            if parsed.scheme not in ("http", "https") or not parsed.hostname:
                await self._respond(writer, 400, "only absolute-URI http requests are supported")
                return
            host = parsed.hostname
            port = parsed.port or (443 if parsed.scheme == "https" else 80)
            if not host_allowed(host, self.allow):
                await self._deny(writer, method, host, port)
                return
            _log(self.task_id, {"event": "egress.allow", "method": method, "host": host, "port": port,
                                "url": target, "rule": "egress.proxy", "allow": self.allow})
            path = urlunsplit(("", "", parsed.path or "/", parsed.query, ""))
            await self._forward_http(reader, writer, method, host, port, path, version, headers)
        except asyncio.TimeoutError:
            pass
        except Exception as exc:  # noqa: BLE001  代理不能因单连接异常退出
            _log(self.task_id, {"event": "egress.error", "error": f"{type(exc).__name__}: {exc}",
                                "peer": str(peer)})
        finally:
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:  # noqa: BLE001
                pass

    async def _read_headers(self, reader: asyncio.StreamReader) -> dict[str, str]:
        headers: dict[str, str] = {}
        total = 0
        while True:
            line = await asyncio.wait_for(reader.readline(), timeout=10)
            if not line or line in (b"\r\n", b"\n"):
                break
            total += len(line)
            if total > MAX_HEADER_BYTES:
                raise ValueError("headers too large")
            text = line.decode("latin-1", "replace")
            name, _, value = text.partition(":")
            if name:
                headers[name.strip().lower()] = value.strip()
        return headers

    @staticmethod
    def _split_host_port(value: str, default: int) -> tuple[str, int]:
        if value.startswith("["):
            host, _, rest = value[1:].partition("]")
            port = int(rest[1:]) if rest.startswith(":") and rest[1:].isdigit() else default
            return host, port
        if value.count(":") == 1:
            host, _, port_s = value.partition(":")
            if port_s.isdigit():
                return host, int(port_s)
        return value, default

    async def _deny(self, writer, method: str, host: str, port: int,
                    reason: str = "host not in allowlist") -> None:
        _log(self.task_id, {"event": "egress.deny", "method": method, "host": host, "port": port,
                            "rule": "egress.allowlist", "reason": reason, "allow": self.allow})
        await self._respond(writer, 403, f"egress blocked: {reason}")

    async def _tunnel(self, reader, writer, method, host, port, headers) -> None:
        if not host_allowed(host, self.allow):
            await self._deny(writer, method, host, port)
            return
        _log(self.task_id, {"event": "egress.allow", "method": method, "host": host, "port": port,
                            "rule": "egress.proxy", "allow": self.allow})
        try:
            upstream_r, upstream_w = await asyncio.wait_for(
                asyncio.open_connection(host, port), timeout=CONNECT_TIMEOUT
            )
        except Exception as exc:  # noqa: BLE001
            _log(self.task_id, {"event": "egress.error", "method": method, "host": host, "port": port,
                                "error": f"{type(exc).__name__}: {exc}"})
            await self._respond(writer, 502, "upstream connect failed")
            return
        writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
        await writer.drain()
        await asyncio.gather(
            self._pipe(reader, upstream_w),
            self._pipe(upstream_r, writer),
        )

    async def _forward_http(self, reader, writer, method, host, port, path, version, headers) -> None:
        try:
            upstream_r, upstream_w = await asyncio.wait_for(
                asyncio.open_connection(host, port), timeout=CONNECT_TIMEOUT
            )
        except Exception as exc:  # noqa: BLE001
            _log(self.task_id, {"event": "egress.error", "method": method, "host": host, "port": port,
                                "error": f"{type(exc).__name__}: {exc}"})
            await self._respond(writer, 502, "upstream connect failed")
            return
        skip = {"proxy-authorization", "proxy-connection", "connection", "keep-alive"}
        lines = [f"{method} {path} {version}"]
        for name, value in headers.items():
            if name in skip:
                continue
            lines.append(f"{name}: {value}")
        lines.append("Connection: close")
        upstream_w.write(("\r\n".join(lines) + "\r\n\r\n").encode("latin-1", "replace"))
        await upstream_w.drain()
        await asyncio.gather(
            self._pipe(reader, upstream_w),
            self._pipe(upstream_r, writer),
        )

    @staticmethod
    async def _pipe(src: asyncio.StreamReader, dst: asyncio.StreamWriter) -> None:
        try:
            while True:
                data = await asyncio.wait_for(src.read(65536), timeout=IDLE_TIMEOUT)
                if not data:
                    break
                dst.write(data)
                await dst.drain()
        except (asyncio.TimeoutError, ConnectionError, OSError):
            pass
        finally:
            try:
                dst.write_eof()
            except (OSError, RuntimeError):
                pass

    @staticmethod
    async def _respond(writer: asyncio.StreamWriter, status: int, reason: str,
                       extra: list[str] | None = None) -> None:
        body = f"{status} {reason}\n".encode()
        head = [f"HTTP/1.1 {status} {reason}", "Content-Type: text/plain; charset=utf-8",
                f"Content-Length: {len(body)}", "Connection: close"]
        head.extend(extra or [])
        try:
            writer.write(("\r\n".join(head) + "\r\n\r\n").encode() + body)
            await writer.drain()
        except (ConnectionError, OSError):
            pass

    # ---------- 启动 ----------

    async def serve(self) -> None:
        server = await asyncio.start_server(self.handle, host="127.0.0.1", port=self.port)
        sys.stdout.write(READY_MARK + "\n")
        sys.stdout.flush()
        async with server:
            await server.serve_forever()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Sentinel-X task egress proxy")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--token", required=True)
    parser.add_argument("--allow", default="", help="comma separated host allowlist")
    parser.add_argument("--task", default="")
    args = parser.parse_args(argv)
    allow = [item for item in args.allow.split(",") if item.strip()]
    try:
        asyncio.run(EgressProxy(args.port, args.token, allow, args.task).serve())
    except KeyboardInterrupt:
        return 0
    except OSError as exc:
        print(f"egress proxy failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
