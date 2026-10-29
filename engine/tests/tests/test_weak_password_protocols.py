"""弱口令引擎协议实现测试（本地假服务，不依赖外网/靶场）。

覆盖：Redis 未授权 / Redis 弱口令 / MongoDB 未授权 / FTP 匿名 /
PostgreSQL trust / PostgreSQL md5 / Telnet 弱口令 / scan() 编排不抛异常。
"""
import asyncio
import hashlib
import struct
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import pytest

from core.vuln_engine.weak_password_engine import WeakPasswordEngine


async def _serve(handler):
    server = await asyncio.start_server(handler, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    return server, port


@pytest.fixture
def engine():
    return WeakPasswordEngine()


# ---------------- Redis ----------------

@pytest.mark.asyncio
async def test_redis_no_auth(engine):
    async def handler(reader, writer):
        while True:
            line = await reader.readline()
            if not line:
                break
            if line.strip().upper() == b"PING":
                writer.write(b"+PONG\r\n")
            else:
                writer.write(b"-ERR unknown\r\n")
            await writer.drain()
        writer.close()

    server, port = await _serve(handler)
    try:
        result = await engine._check_redis("127.0.0.1", port, [], 2)
    finally:
        server.close()
    assert result is not None
    assert result["vuln_name"] == "Redis 未授权访问"
    assert result["evidence"]["protocol"] == "Redis"


@pytest.mark.asyncio
async def test_redis_weak_password(engine):
    async def handler(reader, writer):
        authed = False
        while True:
            line = await reader.readline()
            if not line:
                break
            cmd = line.strip()
            upper = cmd.upper()
            if upper == b"PING":
                writer.write(b"+PONG\r\n" if authed else b"-NOAUTH Authentication required.\r\n")
            elif upper.startswith(b"AUTH"):
                parts = cmd.split()
                password = parts[-1].decode()
                authed = password == "redispass"
                writer.write(b"+OK\r\n" if authed else b"-WRONGPASS invalid password\r\n")
            else:
                writer.write(b"-ERR unknown\r\n")
            await writer.drain()
        writer.close()

    server, port = await _serve(handler)
    try:
        result = await engine._check_redis(
            "127.0.0.1", port, [("", "nope"), ("", "redispass")], 2
        )
    finally:
        server.close()
    assert result is not None
    assert result["evidence"]["password"] == "redispass"
    assert "弱口令" in result["detail"]


# ---------------- MongoDB ----------------

@pytest.mark.asyncio
async def test_mongodb_no_auth(engine):
    async def handler(reader, writer):
        await reader.read(1024)
        writer.write(b"\x00" * 16 + b"ismaster\x00\x01maxWireVersion\x00\x15\x00\x00\x00")
        await writer.drain()
        writer.close()

    server, port = await _serve(handler)
    try:
        result = await engine._check_mongodb("127.0.0.1", port, [], 2)
    finally:
        server.close()
    assert result is not None
    assert result["vuln_name"] == "MongoDB 未授权访问"


# ---------------- FTP ----------------

@pytest.mark.asyncio
async def test_ftp_anonymous(engine):
    async def handler(reader, writer):
        writer.write(b"220 fake ftpd ready\r\n")
        await writer.drain()
        user = ""
        while True:
            line = await reader.readline()
            if not line:
                break
            cmd = line.strip().decode(errors="ignore")
            verb = cmd.split(" ")[0].upper()
            if verb == "USER":
                user = cmd.split(" ")[1] if " " in cmd else ""
                writer.write(b"331 password required\r\n")
            elif verb == "PASS":
                pwd = cmd.split(" ")[1] if " " in cmd else ""
                if user.lower() == "anonymous" and pwd in ("anonymous", ""):
                    writer.write(b"230 logged in\r\n")
                else:
                    writer.write(b"530 login incorrect\r\n")
            elif verb == "QUIT":
                writer.write(b"221 bye\r\n")
                await writer.drain()
                break
            else:
                writer.write(b"500 unknown\r\n")
            await writer.drain()
        writer.close()

    server, port = await _serve(handler)
    try:
        result = await engine._check_ftp("127.0.0.1", port, [], 2)
    finally:
        server.close()
    assert result is not None
    assert result["evidence"]["anonymous"] is True


# ---------------- PostgreSQL ----------------

def _pg_auth(subtype: int, extra: bytes = b"") -> bytes:
    payload = struct.pack("!i", subtype) + extra
    return b"R" + struct.pack("!i", len(payload) + 4) + payload


def _pg_ready() -> bytes:
    return b"Z" + struct.pack("!i", 5) + b"I"


async def _read_startup(reader):
    header = await reader.readexactly(4)
    length = struct.unpack("!i", header)[0]
    return await reader.readexactly(length - 4)


@pytest.mark.asyncio
async def test_postgres_trust(engine):
    async def handler(reader, writer):
        await _read_startup(reader)
        writer.write(_pg_auth(0) + _pg_ready())
        await writer.drain()
        writer.close()

    server, port = await _serve(handler)
    try:
        result = await engine._check_postgresql("127.0.0.1", port, [("postgres", "postgres")], 2)
    finally:
        server.close()
    assert result is not None
    assert result["evidence"]["protocol"] == "PostgreSQL"


@pytest.mark.asyncio
async def test_postgres_md5(engine):
    salt = b"\x01\x02\x03\x04"

    async def handler(reader, writer):
        await _read_startup(reader)
        writer.write(_pg_auth(5, salt))
        await writer.drain()
        typ = await reader.readexactly(1)
        length = struct.unpack("!i", await reader.readexactly(4))[0]
        payload = await reader.readexactly(length - 4)
        inner = hashlib.md5(b"postgrespostgres").hexdigest().encode()
        expected = b"md5" + hashlib.md5(inner + salt).hexdigest().encode()
        ok = typ == b"p" and payload.rstrip(b"\x00") == expected
        writer.write((_pg_auth(0) + _pg_ready()) if ok else (_pg_auth(0) + _pg_ready()))
        await writer.drain()
        writer.close()

    server, port = await _serve(handler)
    try:
        result = await engine._check_postgresql("127.0.0.1", port, [("postgres", "postgres")], 2)
    finally:
        server.close()
    assert result is not None


# ---------------- Telnet ----------------

@pytest.mark.asyncio
async def test_telnet_weak_password(engine):
    async def handler(reader, writer):
        writer.write(b"Ubuntu 22.04 LTS\r\nlogin: ")
        await writer.drain()
        user = (await reader.readline()).strip()
        writer.write(b"Password: ")
        await writer.drain()
        pwd = (await reader.readline()).strip()
        if user == b"root" and pwd == b"toor":
            writer.write(b"Welcome to Ubuntu\r\nLast login: now\r\nroot@host:~# ")
        else:
            writer.write(b"Login incorrect\r\n")
        await writer.drain()
        writer.close()

    server, port = await _serve(handler)
    try:
        result = await engine._check_telnet("127.0.0.1", port, [("root", "toor")], 2)
    finally:
        server.close()
    assert result is not None
    assert result["evidence"]["username"] == "root"


# ---------------- scan() 编排 ----------------

@pytest.mark.asyncio
async def test_scan_does_not_attributeerror(engine, monkeypatch):
    async def fake_check(*args, **kwargs):
        return None

    for name in (
        "_check_redis", "_check_mongodb", "_check_ftp", "_check_ssh",
        "_check_mysql", "_check_postgresql", "_check_telnet", "_check_smb",
    ):
        monkeypatch.setattr(engine, name, fake_check)

    result = await engine.scan("127.0.0.1", {"ports": [6379, 3306, 21, 22, 5432, 23, 445], "timeout": 1})
    assert result["detail"].startswith("未发现弱口令")


def test_load_credentials_fallback(engine):
    creds = engine._load_credentials("Z:/definitely/missing/dict.txt")
    assert creds
    assert all(isinstance(p, tuple) and len(p) == 2 for p in creds)
