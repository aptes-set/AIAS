"""N-25 后半：单次协议请求（gopher / redis / mysql）的离线单测。

不碰外网、不依赖容器：用本地 fixture server 顶替真服务，验证
"发一次、收一次、断开"与"第二次请求必失败"这两条契约。
"""
from __future__ import annotations

import socket
import socketserver
import threading

import pytest

from app.runtime import proto_once


# ---------------------------------------------------------------- fixtures


class _RawEcho(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        data = self.request.recv(4096)
        self.request.sendall(b"ECHO:" + data)


class _Silent(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        # 收下就挂着不回：验证 timeout 而不是"挂住"
        self.request.recv(1024)
        threading.Event().wait(3.0)


class _Resp(socketserver.BaseRequestHandler):
    """最小 RESP2 server：PING/SET/GET/COMMAND 各回一个规范响应。"""

    def _read_command(self) -> list[str]:
        head = self.request.recv(1)
        if not head:
            return []
        assert head == b"*"
        count = b""
        while not count.endswith(b"\r\n"):
            count += self.request.recv(1)
        parts: list[str] = []
        for _ in range(int(count[:-2])):
            self.request.recv(1)  # $
            size = b""
            while not size.endswith(b"\r\n"):
                size += self.request.recv(1)
            length = int(size[:-2])
            body = b""
            while len(body) < length + 2:
                body += self.request.recv(length + 2 - len(body))
            parts.append(body[:length].decode())
        return parts

    def handle(self) -> None:
        while True:
            command = self._read_command()
            if not command:
                return
            verb = command[0].upper()
            if verb == "PING":
                self.request.sendall(b"+PONG\r\n")
            elif verb == "SET":
                self.request.sendall(b"+OK\r\n")
            elif verb == "GET":
                self.request.sendall(b"$5\r\nvalue\r\n")
            elif verb == "AUTH":
                self.request.sendall(b"+OK\r\n")
            else:
                self.request.sendall(b"-ERR unknown command\r\n")


def _server(handler) -> tuple[socketserver.ThreadingTCPServer, int]:
    srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), handler)
    srv.daemon_threads = True
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, port


@pytest.fixture()
def raw_echo():
    srv, port = _server(_RawEcho)
    yield port
    srv.shutdown()
    srv.server_close()


@pytest.fixture()
def silent():
    srv, port = _server(_Silent)
    yield port
    srv.shutdown()
    srv.server_close()


@pytest.fixture()
def resp_server():
    srv, port = _server(_Resp)
    yield port
    srv.shutdown()
    srv.server_close()


def _free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


# ---------------------------------------------------------------- RESP 编解码


def test_resp_encode_matches_redis_wire_format():
    wire = proto_once.resp_encode([["SET", "k", "v"]])
    assert wire == b"*3\r\n$3\r\nSET\r\n$1\r\nk\r\n$1\r\nv\r\n"


def test_resp_encode_accepts_plain_strings_and_skips_empty():
    wire = proto_once.resp_encode(["PING", "", ["GET", "k"]])
    assert wire == b"*1\r\n$4\r\nPING\r\n*2\r\n$3\r\nGET\r\n$1\r\nk\r\n"


def test_resp_reader_parses_all_types():
    left, right = socket.socketpair()
    try:
        right.sendall(b"+OK\r\n-ERR boom\r\n:42\r\n$3\r\nabc\r\n*2\r\n$1\r\na\r\n$1\r\nb\r\n")
        reader = proto_once.RespReader(left, max_bytes=4096)
        assert reader.read_reply() == "OK"
        assert reader.read_reply() == {"error": "ERR boom"}
        assert reader.read_reply() == 42
        assert reader.read_reply() == "abc"
        assert reader.read_reply() == ["a", "b"]
    finally:
        left.close()
        right.close()


# ---------------------------------------------------------------- gopher


def test_gopher_once_sends_and_reads_once(raw_echo):
    out = proto_once.gopher_once("127.0.0.1", raw_echo, b"hello-gopher", timeout=2)
    assert out["ok"] is True
    assert out["proto"] == "gopher"
    assert out["bytes_sent"] == len(b"hello-gopher")
    assert out["bytes_recv"] > 0
    assert out["response_preview"].startswith("ECHO:hello-gopher")
    assert out["persistent"] is False


def test_second_request_on_same_connection_must_fail(raw_echo):
    conn = proto_once.OnceConnection("127.0.0.1", raw_echo, timeout=2)
    conn.open()
    try:
        conn.send_once(b"first", read=False)
        with pytest.raises(proto_once.ProtoClosed) as exc:
            conn.send_once(b"second", read=False)
        assert "第二次请求必须失败" in str(exc.value)
        assert exc.value.code == "session_closed"
    finally:
        conn.close()


def test_gopher_once_refused_when_no_service():
    port = _free_port()
    out = proto_once.gopher_once("127.0.0.1", port, b"x", timeout=1)
    assert out["ok"] is False
    assert out["error"] in ("proto_error", "timeout")
    assert "拒绝连接" in out["reason"] or "超时" in out["reason"]


def test_gopher_once_times_out_instead_of_hanging(silent):
    out = proto_once.gopher_once("127.0.0.1", silent, b"x", timeout=0.3)
    assert out["ok"] is False
    assert out["error"] == "timeout"
    assert out["bytes_sent"] == 1


def test_gopher_once_rejects_empty_payload(raw_echo):
    out = proto_once.gopher_once("127.0.0.1", raw_echo, b"", timeout=1)
    assert out["ok"] is False
    assert "empty payload" in out["reason"]


# ---------------------------------------------------------------- redis


def test_redis_once_round_trip(resp_server):
    out = proto_once.redis_once("127.0.0.1", resp_server, [["SET", "k", "v"]], timeout=2)
    assert out["ok"] is True
    assert out["proto"] == "redis"
    assert out["reply"] == "OK"
    assert out["bytes_sent"] > 0
    assert out["bytes_recv"] > 0
    assert out["persistent"] is False


def test_redis_once_reads_bulk_reply(resp_server):
    out = proto_once.redis_once("127.0.0.1", resp_server, [["GET", "k"]], timeout=2)
    assert out["ok"] is True
    assert out["reply"] == "value"


def test_redis_once_with_auth_pipeline(resp_server):
    out = proto_once.redis_once("127.0.0.1", resp_server, ["PING"], timeout=2,
                                auth="secret")
    assert out["ok"] is True
    assert out["reply"] == "PONG"


def test_redis_once_reports_error_reply(resp_server):
    out = proto_once.redis_once("127.0.0.1", resp_server, [["NOPE"]], timeout=2)
    assert out["ok"] is True
    assert out["reply"] == {"error": "ERR unknown command"}


def test_redis_once_no_service_is_structured():
    port = _free_port()
    out = proto_once.redis_once("127.0.0.1", port, ["PING"], timeout=1)
    assert out["ok"] is False
    assert out["proto"] == "redis"


# ---------------------------------------------------------------- mysql


def test_mysql_read_file_degrades_without_pymysql_or_reports_error():
    out = proto_once.mysql_read_file("127.0.0.1", _free_port(), "u", "p", "/etc/passwd",
                                     timeout=1)
    assert out["ok"] is False
    assert out["proto"] == "mysql"
    # 两种都可能：没装 pymysql（tool_degraded）或连接失败（mysql_error/timeout）
    assert out["error"] in ("tool_degraded", "mysql_error", "timeout")


def test_mysql_read_file_sql_prefix_selects_query_mode():
    out = proto_once.mysql_read_file("127.0.0.1", _free_port(), "u", "p",
                                     "sql:SELECT 1", timeout=1)
    assert out["proto"] == "mysql"
    if not out["ok"]:
        assert out["error"] in ("tool_degraded", "mysql_error", "timeout")


# ---------------------------------------------------------------- 事件形状


def test_as_event_keeps_the_four_contract_fields(raw_echo):
    result = proto_once.gopher_once("127.0.0.1", raw_echo, b"abc", timeout=2)
    event = proto_once.as_event(result)
    assert set(event) >= {"proto", "target", "bytes_sent", "bytes_recv"}
    assert event["proto"] == "gopher"
    assert event["target"] == f"127.0.0.1:{raw_echo}"
    assert event["bytes_sent"] == 3
    assert event["ok"] is True
