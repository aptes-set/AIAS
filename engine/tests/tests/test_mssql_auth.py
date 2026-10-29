"""MSSQL TDS Login7 + SSPI 弱口令验证测试。"""
import asyncio
import hashlib
import hmac
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import pytest

from core.protocols import mssql, ntlm

PASSWORD = "Secret123"
CHALLENGE = b"\x5a" * 8
TI = b"\x02\x00\x04\x00\x00\x00\x00\x00\x00\x00\x00\x00"


def _type2() -> bytes:
    ti = TI
    return (
        b"NTLMSSP\x00" + (2).to_bytes(4, "little")
        + b"\x00" * 8 + (0x00888205).to_bytes(4, "little")
        + CHALLENGE + b"\x00" * 8
        + len(ti).to_bytes(2, "little") + len(ti).to_bytes(2, "little")
        + (48).to_bytes(4, "little") + ti
    )


def _prelogin_resp() -> bytes:
    version = b"\x0f\x00\x07\xd0\x00\x00"
    body = (
        b"\x00" + struct.pack(">HH", 11, len(version))
        + b"\x01" + struct.pack(">HH", 17, 1) + b"\xff" + version + b"\x00"
    )
    return mssql._packet(0x04, body)


async def _read_packet(reader):
    header = await reader.readexactly(8)
    length = struct.unpack(">H", header[2:4])[0]
    body = await reader.readexactly(length - 8)
    return header[0], body


async def _server(reader, writer):
    await _read_packet(reader)  # prelogin
    writer.write(_prelogin_resp())
    await writer.drain()

    pkt_type, login7 = await _read_packet(reader)
    assert pkt_type == 0x10
    sspi_len = struct.unpack("<I", login7[0x5A:0x5E])[0]
    sspi_off = struct.unpack("<H", login7[0x4E:0x50])[0]
    type1 = login7[sspi_off:sspi_off + sspi_len]
    assert type1.startswith(b"NTLMSSP\x00")

    writer.write(mssql._packet(0x11, _type2()))
    await writer.drain()

    pkt_type, type3 = await _read_packet(reader)
    assert pkt_type == 0x11
    parsed = ntlm.parse_authenticate(type3)
    nt_len, _, nt_off = struct.unpack("<HHI", type3[20:28])
    nt = type3[nt_off:nt_off + nt_len]
    vhash = ntlm.ntlmv2_hash(parsed["user"], PASSWORD, parsed["domain"])
    ok = hmac.new(vhash, CHALLENGE + nt[16:], hashlib.md5).digest() == nt[:16]

    if ok:
        writer.write(mssql._packet(0xAD, b"\x00" * 8))
    else:
        writer.write(mssql._packet(0xAA, struct.pack("<I", 18456) + b"\x00" * 8))
    await writer.drain()
    writer.close()


def test_build_login7_layout():
    token = b"NTLMSSP\x00test"
    pkt = mssql.build_login7(token)
    assert struct.unpack("<I", pkt[0:4])[0] == len(pkt)
    assert struct.unpack("<I", pkt[0x08:0x0C])[0] == 4096
    assert pkt[0x19] == 0x80  # INTEGRATED_SECURITY
    off, ln = struct.unpack("<HH", pkt[0x4E:0x52])
    assert off == mssql.LOGIN7_FIXED_LEN
    assert pkt[off:off + ln] == token


@pytest.mark.asyncio
async def test_mssql_auth_success():
    server = await asyncio.start_server(_server, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        res = await mssql.authenticate("127.0.0.1", port, "sa", PASSWORD, "DOM", timeout=3)
    finally:
        server.close()
    assert res.reachable
    assert res.vulnerable is True
    assert res.evidence["authenticated"] is True
    assert res.capability == "detect_auth"


@pytest.mark.asyncio
async def test_mssql_auth_wrong_password():
    server = await asyncio.start_server(_server, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        res = await mssql.authenticate("127.0.0.1", port, "sa", "Wrong", "DOM", timeout=3)
    finally:
        server.close()
    assert res.vulnerable is False
    assert res.evidence["authenticated"] is False
    assert res.evidence["error_number"] == 18456


@pytest.mark.asyncio
async def test_mssql_auth_requires_username():
    res = await mssql.authenticate("127.0.0.1", 1, "", "x")
    assert res.error == "username required"
