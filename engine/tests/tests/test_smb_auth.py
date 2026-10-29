"""SMB2 SESSION_SETUP + NTLMv2 弱口令验证测试（真实 socket + 证明校验）。"""
import asyncio
import hashlib
import hmac
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import pytest

from core.protocols import ntlm, smb

PASSWORD = "Secret123"
CHALLENGE = b"\xaa" * 8
TI = b"\x02\x00\x04\x00\x00\x00\x00\x00\x00\x00\x00\x00"
SESSION_ID = 0x1122334455667788


def _header(command, message_id, session_id=0, status=0):
    h = bytearray(64)
    h[0:4] = b"\xfeSMB"
    struct.pack_into("<H", h, 4, 64)
    struct.pack_into("<I", h, 8, status)
    struct.pack_into("<H", h, 12, command)
    struct.pack_into("<H", h, 14, 1)
    struct.pack_into("<Q", h, 24, message_id)
    struct.pack_into("<Q", h, 40, session_id)
    return bytes(h)


def _type2() -> bytes:
    ti = TI
    return (
        b"NTLMSSP\x00" + (2).to_bytes(4, "little")
        + b"\x00" * 8 + (0x00888205).to_bytes(4, "little")
        + CHALLENGE + b"\x00" * 8
        + len(ti).to_bytes(2, "little") + len(ti).to_bytes(2, "little")
        + (48).to_bytes(4, "little") + ti
    )


def _session_resp(status, token, message_id, session_id=SESSION_ID) -> bytes:
    body = struct.pack("<HHHH", 9, 0, 72, len(token)) + token
    return _header(1, message_id, session_id, status) + body


def _extract_token(pkt: bytes) -> bytes:
    body = pkt[64:]
    off, ln = struct.unpack("<HH", body[12:16])
    return pkt[off:off + ln]


async def _smb_server(reader, writer):
    # negotiate
    await reader.read(4096)
    neg = bytearray(64)
    neg[0:4] = b"\xfeSMB"
    struct.pack_into("<H", neg, 4, 64)
    struct.pack_into("<H", neg, 12, 0)
    writer.write(bytes(neg) + struct.pack("<HHH", 65, 1, 0x0311) + b"\x00" * 60)
    await writer.drain()

    # session setup 1
    pkt = await reader.read(4096)
    token = _extract_token(pkt)
    assert b"NTLMSSP" in token
    writer.write(_session_resp(smb.STATUS_MORE_PROCESSING_REQUIRED, _type2(), 1))
    await writer.drain()

    # session setup 2
    pkt = await reader.read(4096)
    token = _extract_token(pkt)
    raw = ntlm.find_type2(token)
    parsed = ntlm.parse_authenticate(raw)
    nt_len, _, nt_off = struct.unpack("<HHI", raw[20:28])
    nt = raw[nt_off:nt_off + nt_len]
    vhash = ntlm.ntlmv2_hash(parsed["user"], PASSWORD, parsed["domain"])
    ok = hmac.new(vhash, CHALLENGE + nt[16:], hashlib.md5).digest() == nt[:16]
    writer.write(_session_resp(0 if ok else 0xC000006D, b"", 2))
    await writer.drain()
    writer.close()


def test_spnego_init_contains_oid_and_token():
    data = smb.spnego_init(b"NTLMSSP\x00test")
    assert data[0] == 0x60
    assert b"\x2b\x06\x01\x05\x05\x02" in data
    assert b"NTLMSSP" in data


def test_session_setup_parsing_roundtrip():
    pkt = smb.build_session_setup(0, b"abc", message_id=1)
    assert pkt[0:4] == b"\xfeSMB"
    assert struct.unpack("<H", pkt[12:14])[0] == 1
    body = pkt[64:]
    assert struct.unpack("<H", body[0:2])[0] == 25
    off, ln = struct.unpack("<HH", body[12:16])
    assert pkt[off:off + ln] == b"abc"


@pytest.mark.asyncio
async def test_smb_auth_success():
    server = await asyncio.start_server(_smb_server, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        res = await smb.authenticate("127.0.0.1", port, "alice", PASSWORD, "DOM", timeout=3)
    finally:
        server.close()
    assert res.reachable
    assert res.vulnerable is True
    assert res.evidence["authenticated"] is True
    assert res.capability == "detect_auth"


@pytest.mark.asyncio
async def test_smb_auth_wrong_password():
    server = await asyncio.start_server(_smb_server, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        res = await smb.authenticate("127.0.0.1", port, "alice", "Wrong", "DOM", timeout=3)
    finally:
        server.close()
    assert res.vulnerable is False
    assert res.evidence["authenticated"] is False


@pytest.mark.asyncio
async def test_smb_auth_requires_username():
    res = await smb.authenticate("127.0.0.1", 1, "", "x")
    assert res.error == "username required"


@pytest.mark.asyncio
async def test_smb_auth_impacket_success(monkeypatch):
    monkeypatch.setattr(smb, "_impacket_available", lambda: True)
    monkeypatch.setattr(smb, "_impacket_login_sync", lambda *a, **k: True)
    res = await smb.authenticate("127.0.0.1", 445, "u", "p")
    assert res.vulnerable is True
    assert res.evidence["engine"] == "impacket"


@pytest.mark.asyncio
async def test_smb_auth_impacket_connection_error(monkeypatch):
    monkeypatch.setattr(smb, "_impacket_available", lambda: True)

    def boom(*a, **k):
        raise ConnectionRefusedError("Connection refused")

    monkeypatch.setattr(smb, "_impacket_login_sync", boom)
    res = await smb.authenticate("127.0.0.1", 445, "u", "p")
    assert res.reachable is False
    assert "ConnectionRefused" in (res.error or "")


@pytest.mark.asyncio
async def test_smb_auth_impacket_logon_failure(monkeypatch):
    monkeypatch.setattr(smb, "_impacket_available", lambda: True)

    def boom(*a, **k):
        raise RuntimeError("SMB SessionError: code: 0xc000006d - STATUS_LOGON_FAILURE")

    monkeypatch.setattr(smb, "_impacket_login_sync", boom)
    res = await smb.authenticate("127.0.0.1", 445, "u", "bad")
    assert res.vulnerable is False
    assert res.evidence["authenticated"] is False
