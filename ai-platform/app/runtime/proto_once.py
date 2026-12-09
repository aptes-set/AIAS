"""N-25（后半）：单次协议请求 —— gopher / redis / mysql，**不建持久隧道**。

为什么要有这一层：SSRF → Redis 写 key、SSRF → MySQL 读文件这类高频验证，用不到
"socks + 多路复用 + 长连接"，只需要**发一次、收一次、立刻断开**。持久化反而是负担：
通道常驻会被目标当成异常连接、也会让"这一次请求到底发了什么"说不清。

口径：

* 每次调用 = 一条新 TCP 连接，收发一次即关闭；:class:`OnceConnection` 的第二
  次 ``send_once`` 一定抛 :class:`ProtoClosed`（"第二次请求失败"是设计，不是 bug）。
* 目标无服务 / 不响应 → 显式 ``connect_refused`` / ``timeout``，有超时，不挂住。
* 结果永远是结构化 dict（``ok`` / ``error`` / ``bytes_sent`` / ``bytes_recv``），
  由 :func:`app.runtime.pivot.exec_channel` 写成 ``proto_once`` 事件。
* 明确**不支持**：SOCKS、长连接、多路复用、交互式 shell —— 需要那些请另建工具，
  别在这层偷偷加状态。
"""
from __future__ import annotations

import hashlib
import json
import os
import socket
import time
from typing import Any, Iterable, Sequence

DEFAULT_TIMEOUT = float(os.getenv("PROTO_TIMEOUT", "5"))
DEFAULT_MAX_RECV = int(os.getenv("PROTO_MAX_RECV", str(64 * 1024)))
MAX_SEND = int(os.getenv("PROTO_MAX_SEND", str(256 * 1024)))

__all__ = [
    "ProtoError",
    "ProtoClosed",
    "ProtoTimeout",
    "OnceConnection",
    "gopher_once",
    "redis_once",
    "mysql_read_file",
    "resp_encode",
    "RespReader",
    "target_of",
]


class ProtoError(RuntimeError):
    """协议层失败（结构化返回里表现为 ``ok=false`` + ``error``）。"""

    code = "proto_error"

    def as_result(self, **extra: Any) -> dict[str, Any]:
        out = {"ok": False, "error": self.code, "reason": str(self)}
        out.update(extra)
        return out


class ProtoClosed(ProtoError):
    """单次连接的第二次请求：必须失败（不建持久隧道）。"""

    code = "session_closed"


class ProtoTimeout(ProtoError):
    code = "timeout"


def target_of(host: str, port: int | str) -> str:
    return f"{str(host or '').strip()}:{int(port or 0)}"


# ---------------------------------------------------------------- 单次连接


class OnceConnection:
    """一条 TCP 连接，只允许一次 ``send_once``；用完即弃。"""

    def __init__(self, host: str, port: int, *, timeout: float | None = None,
                 max_recv: int | None = None, proto: str = "raw"):
        self.host = str(host or "").strip()
        self.port = int(port or 0)
        self.timeout = float(DEFAULT_TIMEOUT if timeout is None else timeout)
        self.max_recv = int(DEFAULT_MAX_RECV if max_recv is None else max_recv)
        self.proto = proto
        self._sock: socket.socket | None = None
        self._used = False
        self.bytes_sent = 0
        self.bytes_recv = 0

    # -- 生命周期 ------------------------------------------------------
    @property
    def closed(self) -> bool:
        return self._sock is None

    @property
    def sock(self) -> socket.socket | None:
        """底层 socket（仅 RESP 解析这类"自己读"的场景用）。"""
        return self._sock

    def open(self) -> "OnceConnection":
        if not self.host:
            raise ProtoError("empty host")
        if not (0 < self.port < 65536):
            raise ProtoError(f"invalid port: {self.port}")
        started = time.time()
        try:
            self._sock = socket.create_connection((self.host, self.port), self.timeout)
        except socket.timeout as exc:
            raise ProtoTimeout(
                f"连接 {target_of(self.host, self.port)} 超时（{self.timeout}s）：无服务或不可达") from exc
        except ConnectionRefusedError as exc:
            raise ProtoError(f"{target_of(self.host, self.port)} 拒绝连接") from exc
        except OSError as exc:
            raise ProtoError(f"连接 {target_of(self.host, self.port)} 失败："
                             f"{type(exc).__name__}: {exc}") from exc
        self._sock.settimeout(self.timeout)
        self.connect_ms = int((time.time() - started) * 1000)
        return self

    def close(self) -> None:
        sock, self._sock = self._sock, None
        if sock is None:
            return
        try:
            sock.shutdown(socket.SHUT_WR)
        except OSError:
            pass
        try:
            sock.close()
        except OSError:
            pass

    def __enter__(self) -> "OnceConnection":
        return self.open()

    def __exit__(self, *exc) -> None:
        self.close()

    # -- 收发 ----------------------------------------------------------
    def send_raw(self, payload: bytes) -> int:
        """只发不收（RESP 需要自己解析响应时用）。同样只能发一次。"""
        return self._send(payload, close_after=False)

    def send_once(self, payload: bytes, *, read: bool = True) -> bytes:
        """发一次（可选收一次）。**第二次调用必失败** —— 这就是"不建持久连接"。"""
        self._send(payload, close_after=not read)
        if not read:
            return b""
        try:
            chunk = self._sock.recv(self.max_recv) if self._sock else b""
            self.bytes_recv = len(chunk or b"")
        except socket.timeout:
            raise ProtoTimeout(
                f"等待响应超时（{self.timeout}s）：目标端口开着但不回数据"
                "（可能是非文本协议或需要先握手）") from None
        except OSError as exc:
            raise ProtoError(f"接收失败：{type(exc).__name__}: {exc}") from exc
        finally:
            self.close()
        return chunk or b""

    def _send(self, payload: bytes, *, close_after: bool) -> int:
        if self._used:
            self.close()
            raise ProtoClosed(
                "单次协议请求：本条连接已经用完并关闭，第二次请求必须失败"
                "（要再发请新建一次 OnceConnection；本层不维护会话）")
        if self._sock is None:
            raise ProtoClosed("连接已关闭，不能发送")
        data = bytes(payload or b"")
        if not data:
            raise ProtoError("empty payload")
        if len(data) > MAX_SEND:
            raise ProtoError(f"payload 过大（{len(data)} > {MAX_SEND}）：单次请求不做大流量搬运")
        self._used = True
        try:
            self._sock.sendall(data)
            self.bytes_sent = len(data)
        except socket.timeout:
            self.close()
            raise ProtoTimeout(f"发送超时（{self.timeout}s）") from None
        except OSError as exc:
            self.close()
            raise ProtoError(f"发送失败：{type(exc).__name__}: {exc}") from exc
        finally:
            if close_after:
                self.close()
        return self.bytes_sent


def _ascii_preview(data: bytes, limit: int = 300) -> str:
    text = data[:limit].decode("utf-8", "replace")
    return text.replace("\r", "\\r").replace("\n", "\\n")


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:16]


# ---------------------------------------------------------------- gopher


def gopher_once(host: str, port: int, raw_bytes: bytes | str, *,
                timeout: float | None = None, max_recv: int | None = None,
                read: bool = True) -> dict[str, Any]:
    """SSRF gopher 语义：把 ``raw_bytes`` 原样打给 host:port，收一次，断开。"""
    payload = raw_bytes.encode("utf-8") if isinstance(raw_bytes, str) else bytes(raw_bytes or b"")
    started = time.time()
    conn = OnceConnection(host, port, timeout=timeout, max_recv=max_recv, proto="gopher")
    try:
        conn.open()
        data = conn.send_once(payload, read=read)
    except ProtoError as exc:
        return exc.as_result(proto="gopher", target=target_of(host, port),
                             bytes_sent=getattr(conn, "bytes_sent", 0),
                             bytes_recv=getattr(conn, "bytes_recv", 0),
                             elapsed_ms=int((time.time() - started) * 1000))
    finally:
        conn.close()
    return {
        "ok": True,
        "proto": "gopher",
        "target": target_of(host, port),
        "bytes_sent": conn.bytes_sent,
        "bytes_recv": conn.bytes_recv,
        "payload_sha256": _digest(payload),
        "response_preview": _ascii_preview(data),
        "elapsed_ms": int((time.time() - started) * 1000),
        "persistent": False,
    }


# ---------------------------------------------------------------- redis（RESP）


class RespReader:
    """最小 RESP2 读取器（只读，不能重放；单次请求够用）。"""

    def __init__(self, sock: socket.socket, max_bytes: int = DEFAULT_MAX_RECV):
        self.sock = sock
        self.max_bytes = int(max_bytes)
        self.buf = b""
        self.read_bytes = 0

    def _fill(self) -> bool:
        if self.read_bytes >= self.max_bytes:
            raise ProtoError(f"响应超过上限 {self.max_bytes} 字节")
        chunk = self.sock.recv(min(65536, self.max_bytes - self.read_bytes))
        if not chunk:
            return False
        self.buf += chunk
        self.read_bytes += len(chunk)
        return True

    def _line(self) -> bytes:
        while b"\r\n" not in self.buf:
            if not self._fill():
                if not self.buf:
                    raise ProtoError("连接被对端关闭（没有 RESP 响应）")
                line, self.buf = self.buf, b""
                return line
        line, _, self.buf = self.buf.partition(b"\r\n")
        return line

    def _exact(self, size: int) -> bytes:
        while len(self.buf) < size + 2:
            if not self._fill():
                raise ProtoError("RESP bulk 数据被截断")
        data, self.buf = self.buf[:size], self.buf[size + 2:]
        return data

    def read_reply(self) -> Any:
        line = self._line()
        if not line:
            raise ProtoError("空 RESP 响应")
        kind, body = line[:1], line[1:]
        if kind == b"+":
            return body.decode("utf-8", "replace")
        if kind == b"-":
            return {"error": body.decode("utf-8", "replace")}
        if kind == b":":
            try:
                return int(body)
            except ValueError:
                return body.decode("utf-8", "replace")
        if kind == b"$":
            try:
                size = int(body)
            except ValueError:
                raise ProtoError(f"非法 RESP bulk 长度: {body!r}") from None
            if size < 0:
                return None
            return self._exact(size).decode("utf-8", "replace")
        if kind == b"*":
            try:
                count = int(body)
            except ValueError:
                raise ProtoError(f"非法 RESP array 长度: {body!r}") from None
            if count < 0:
                return None
            return [self.read_reply() for _ in range(count)]
        raise ProtoError(f"未知 RESP 类型: {line[:16]!r}")


def _command_parts(command: Any) -> list[str]:
    if isinstance(command, (list, tuple)):
        return [str(part) for part in command]
    text = str(command or "").strip()
    return text.split() if text else []


def resp_encode(commands: Iterable[Any]) -> bytes:
    """把命令列表编码成 RESP 数组（``*N\\r\\n$len\\r\\narg\\r\\n...``）。"""
    parts: list[str] = []
    for command in commands or []:
        argv = _command_parts(command)
        if not argv:
            continue
        parts.append(f"*{len(argv)}\r\n")
        for arg in argv:
            raw = arg.encode("utf-8")
            parts.append(f"${len(raw)}\r\n")
            parts.append(arg)
            parts.append("\r\n")
    return "".join(parts).encode("utf-8")


def redis_once(host: str, port: int, commands: Sequence[Any], *,
               timeout: float | None = None, max_recv: int | None = None,
               auth: str = "", database: int | None = None) -> dict[str, Any]:
    """RESP 单次请求：可选 AUTH/SELECT，然后发命令，读一个回复，断开。"""
    started = time.time()
    pipeline: list[Any] = []
    if auth:
        pipeline.append(["AUTH", auth])
    if database is not None:
        pipeline.append(["SELECT", str(int(database))])
    pipeline.extend(list(commands or []))
    payload = resp_encode(pipeline)
    conn = OnceConnection(host, port, timeout=timeout, max_recv=max_recv, proto="redis")
    reply: Any = None
    try:
        conn.open()
        conn.send_raw(payload)
        sock = conn.sock
        if sock is None:
            raise ProtoClosed("连接已关闭，无法读取 Redis 响应")
        reader = RespReader(sock, max_bytes=int(DEFAULT_MAX_RECV if max_recv is None else max_recv))
        replies = [reader.read_reply() for _ in pipeline]
        reply = replies[-1] if replies else None
        conn.bytes_recv = reader.read_bytes
    except socket.timeout:
        return ProtoTimeout(f"等待 Redis 响应超时（{conn.timeout}s）").as_result(
            proto="redis", target=target_of(host, port), bytes_sent=conn.bytes_sent,
            bytes_recv=conn.bytes_recv, elapsed_ms=int((time.time() - started) * 1000))
    except ProtoError as exc:
        return exc.as_result(proto="redis", target=target_of(host, port),
                             bytes_sent=conn.bytes_sent, bytes_recv=conn.bytes_recv,
                             elapsed_ms=int((time.time() - started) * 1000))
    finally:
        conn.close()
    return {
        "ok": True,
        "proto": "redis",
        "target": target_of(host, port),
        "commands": [_command_parts(command) for command in (commands or [])],
        "bytes_sent": conn.bytes_sent,
        "bytes_recv": conn.bytes_recv,
        "reply": reply,
        "elapsed_ms": int((time.time() - started) * 1000),
        "persistent": False,
    }


# ---------------------------------------------------------------- mysql 读文件


def mysql_read_file(host: str, port: int, user: str, passwd: str, path: str, *,
                    timeout: float | None = None, database: str = "",
                    sql: str = "") -> dict[str, Any]:
    """单次 MySQL 连接读文件（``LOAD_FILE``）或跑一条只读 SQL。

    ``path`` 以 ``sql:`` 开头 → 直接当查询执行（验收"读已知表"走这条，
    因为 MySQL 8 默认 ``secure_file_priv=NULL``，``LOAD_FILE`` 会返回 NULL）。
    """
    started = time.time()
    timeout_s = float(DEFAULT_TIMEOUT if timeout is None else timeout)
    query = sql or ""
    mode = "load_file"
    if not query:
        if str(path).lower().startswith("sql:"):
            query = str(path)[4:]
            mode = "sql"
        else:
            query = "SELECT LOAD_FILE(%s)"
    try:
        import pymysql  # noqa: PLC0415 容器镜像里已装；测试环境缺库时降级而不是崩
    except ImportError:
        return {"ok": False, "error": "tool_degraded", "proto": "mysql",
                "target": target_of(host, port),
                "reason": "pymysql 未安装：mysql_read_file 需要 requirements.txt 里的 pymysql"}
    conn = None
    try:
        conn = pymysql.connect(host=host, port=int(port or 3306), user=user,
                               password=passwd, database=database or None,
                               connect_timeout=timeout_s, read_timeout=timeout_s,
                               write_timeout=timeout_s, autocommit=True,
                               charset="utf8mb4")
        with conn.cursor() as cursor:
            if mode == "sql":
                cursor.execute(query)
            else:
                cursor.execute(query, (str(path),))
            rows = cursor.fetchmany(5)
    except Exception as exc:  # noqa: BLE001 连接/鉴权/SQL 失败都结构化返回
        name = type(exc).__name__
        code = "timeout" if "timeout" in name.lower() else "mysql_error"
        return {"ok": False, "error": code, "proto": "mysql",
                "target": target_of(host, port), "mode": mode,
                "reason": f"{name}: {str(exc)[:300]}",
                "bytes_sent": 0, "bytes_recv": 0,
                "elapsed_ms": int((time.time() - started) * 1000)}
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass
    content = ""
    if rows:
        first = rows[0]
        value = first[0] if isinstance(first, (list, tuple)) and first else first
        if isinstance(value, (bytes, bytearray)):
            content = value.decode("utf-8", "replace")
        elif value is not None:
            content = str(value)
    payload = content.encode("utf-8", "replace")
    return {
        "ok": True,
        "proto": "mysql",
        "target": target_of(host, port),
        "mode": mode,
        "path": str(path),
        "query": query,
        "bytes_sent": len(query.encode("utf-8")),
        "bytes_recv": len(payload),
        "content_preview": content[:500],
        "content_sha256": _digest(payload),
        "null_result": bool(mode == "load_file" and not content),
        "elapsed_ms": int((time.time() - started) * 1000),
        "persistent": False,
    }


def as_event(result: dict[str, Any]) -> dict[str, Any]:
    """压成 ``proto_once`` 事件的 payload（{proto, target, bytes_sent, bytes_recv} + 细节）。"""
    return {
        "proto": str(result.get("proto") or ""),
        "target": str(result.get("target") or ""),
        "bytes_sent": int(result.get("bytes_sent") or 0),
        "bytes_recv": int(result.get("bytes_recv") or 0),
        "ok": bool(result.get("ok")),
        "error": str(result.get("error") or ""),
        "elapsed_ms": int(result.get("elapsed_ms") or 0),
    }


def main(argv: list[str] | None = None) -> int:  # 小工具：手工验证用
    import argparse

    ap = argparse.ArgumentParser(description="单次协议请求（N-25）")
    ap.add_argument("proto", choices=["gopher", "redis", "mysql"])
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--data", default="PING\r\n")
    ap.add_argument("--command", action="append", default=[])
    ap.add_argument("--user", default="")
    ap.add_argument("--password", default="")
    ap.add_argument("--path", default="")
    ap.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT)
    args = ap.parse_args(argv)
    if args.proto == "gopher":
        out = gopher_once(args.host, args.port, args.data, timeout=args.timeout)
    elif args.proto == "redis":
        out = redis_once(args.host, args.port, args.command or [["PING"]], timeout=args.timeout)
    else:
        out = mysql_read_file(args.host, args.port, args.user, args.password, args.path,
                              timeout=args.timeout)
    print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
