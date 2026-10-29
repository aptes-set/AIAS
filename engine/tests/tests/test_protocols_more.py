"""CP-3 协议探测（二）：MSSQL / LDAP / SMB2 / dispatcher。"""
import asyncio
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import pytest

from core.protocols import dispatcher, ldap, mssql, smb, winrm
from core.protocols.base import ProbeResult


# ---------------- MSSQL ----------------

def _tds_response(version: bytes = b"\x0f\x00\x07\xd0\x00\x00") -> bytes:
    # 与 build_prelogin 一致：VERSION 在 offset 11、ENCRYPTION 在 17，数据区 6+1 字节
    body = (
        b"\x00" + struct.pack(">HH", 11, len(version))
        + b"\x01" + struct.pack(">HH", 11 + len(version), 1)
        + b"\xff"
        + version + b"\x00"
    )
    return struct.pack(">BBHHBB", 0x04, 0x01, 8 + len(body), 0, 1, 0) + body


def test_mssql_build_prelogin():
    pkt = mssql.build_prelogin()
    assert pkt[0] == 0x12
    assert len(pkt) == struct.unpack(">H", pkt[2:4])[0]


def test_mssql_parse_version():
    parsed = mssql.parse_prelogin_response(_tds_response())
    assert parsed["server_version"] == "15.0.2000"


@pytest.mark.asyncio
async def test_mssql_probe_fake_server():
    async def handler(reader, writer):
        await reader.read(256)
        writer.write(_tds_response())
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(handler, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        res = await mssql.probe("127.0.0.1", port, timeout=2)
    finally:
        server.close()
    assert res.reachable
    assert res.evidence["server_version"] == "15.0.2000"
    assert res.capability == "detect_only"


# ---------------- LDAP ----------------

def test_ldap_build_bind():
    pkt = ldap.build_anonymous_bind()
    assert pkt[0] == 0x30
    assert b"\x60" in pkt


def test_ldap_parse_success():
    parsed = ldap.parse_bind_response(b"\x30\x0c\x02\x01\x01\x61\x07\x0a\x01\x00\x04\x00\x04\x00")
    assert parsed["result_code"] == 0


def test_ldap_parse_invalid_credentials():
    parsed = ldap.parse_bind_response(b"\x30\x0c\x02\x01\x01\x61\x07\x0a\x01\x31\x04\x00\x04\x00")
    assert parsed["result_code"] == 49


@pytest.mark.asyncio
async def test_ldap_probe_fake_server():
    async def handler(reader, writer):
        await reader.read(256)
        writer.write(b"\x30\x0c\x02\x01\x01\x61\x07\x0a\x01\x00\x04\x00\x04\x00")
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(handler, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        res = await ldap.probe("127.0.0.1", port, timeout=2)
    finally:
        server.close()
    assert res.reachable and res.vulnerable


# ---------------- SMB2 ----------------

def _smb_response(dialect: int = 0x0311) -> bytes:
    header = bytearray(64)
    header[0:4] = b"\xfeSMB"
    struct.pack_into("<H", header, 4, 64)
    struct.pack_into("<H", header, 12, 0)
    body = struct.pack("<HHH", 65, 1, dialect) + b"\x00" * 60
    return bytes(header) + body


def test_smb_build_negotiate():
    pkt = smb.build_negotiate()
    assert pkt[0:4] == b"\xfeSMB"
    assert struct.unpack("<H", pkt[4:6])[0] == 64


def test_smb_parse_dialect():
    parsed = smb.parse_negotiate_response(_smb_response(0x0311))
    assert parsed["dialect"] == "0x0311"
    assert parsed["dialect_name"] == "SMB 3.1.1"


@pytest.mark.asyncio
async def test_smb_probe_fake_server():
    async def handler(reader, writer):
        await reader.read(256)
        writer.write(_smb_response(0x0302))
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(handler, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        res = await smb.probe("127.0.0.1", port, timeout=2)
    finally:
        server.close()
    assert res.reachable
    assert res.evidence["dialect_name"] == "SMB 3.0.2"


@pytest.mark.asyncio
async def test_smb1_enabled_detected():
    async def handler(reader, writer):
        data = await reader.read(256)
        if data.startswith(b"\xfeSMB"):
            writer.write(_smb_response(0x0311))
        else:
            writer.write(b"\xffSMB" + b"\x72" + b"\x00" * 40)
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(handler, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        res = await smb.probe("127.0.0.1", port, timeout=2)
    finally:
        server.close()
    assert res.evidence["smb1_enabled"] is True
    assert res.vulnerable is True
    assert res.evidence["weakness"] == "smb1_enabled"


def test_build_smb1_negotiate_header():
    pkt = smb.build_smb1_negotiate()
    assert pkt.startswith(b"\xffSMB")
    assert len(pkt) > 32


# ---------------- WinRM ----------------

def test_winrm_classify_negotiate():
    info = winrm.classify(401, {"www-authenticate": "Negotiate"})
    assert info["requires_auth"] is True
    assert info["auth_scheme"] == "Negotiate"
    assert info["unauthorized_access"] is False


def test_winrm_classify_open_200():
    info = winrm.classify(200, {})
    assert info["unauthorized_access"] is True


@pytest.mark.asyncio
async def test_winrm_probe_fake_401():
    async def handler(reader, writer):
        await reader.read(512)
        writer.write(
            b"HTTP/1.1 401 Unauthorized\r\n"
            b"WWW-Authenticate: Negotiate\r\n"
            b"Content-Length: 0\r\n\r\n"
        )
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(handler, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        res = await winrm.probe("127.0.0.1", port, timeout=2)
    finally:
        server.close()
    assert res.reachable
    assert res.evidence["auth_scheme"] == "Negotiate"
    assert res.capability == "detect_only"


# ---------------- dispatcher ----------------

@pytest.mark.asyncio
async def test_dispatcher_unknown_protocol_is_explicit():
    res = await dispatcher.probe_one("telnet", "127.0.0.1", 23, timeout=1)
    assert res.capability == "not_implemented"
    assert res.error.startswith("NOT_IMPLEMENTED")


@pytest.mark.asyncio
async def test_dispatcher_gathers_all(monkeypatch):
    async def fake(host, port=None, timeout=4.0):
        return ProbeResult(protocol="fake", host=host, port=port or 1, reachable=True)

    monkeypatch.setattr(dispatcher, "_PROBES", {"memcached": fake, "snmp": fake})
    out = await dispatcher.probe_all("127.0.0.1", ["memcached", "snmp"], timeout=1)
    assert len(out) == 2
    assert all(o["reachable"] for o in out)
