"""WinRM NTLM 弱口令验证测试（真实 HTTP + NTLMv2 校验）。"""
import asyncio
import base64
import hashlib
import hmac
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import pytest

from core.protocols import dispatcher, ntlm, winrm

CHALLENGE = b"\x11\x22\x33\x44\x55\x66\x77\x88"
TARGET_INFO = b"\x02\x00\x04\x00\x00\x00\x00\x00\x00\x00\x00\x00"
PASSWORD = "Secret123"


def _type2() -> bytes:
    ti = TARGET_INFO
    return (
        b"NTLMSSP\x00" + (2).to_bytes(4, "little")
        + b"\x00" * 8 + (0x00888205).to_bytes(4, "little")
        + CHALLENGE + b"\x00" * 8
        + len(ti).to_bytes(2, "little") + len(ti).to_bytes(2, "little")
        + (48).to_bytes(4, "little") + ti
    )


def _verify_type3(data: bytes) -> bool:
    parsed = ntlm.parse_authenticate(data)
    nt_len, _, nt_off = struct.unpack("<HHI", data[20:28])
    nt = data[nt_off:nt_off + nt_len]
    if nt_len <= 16:
        return False
    vhash = ntlm.ntlmv2_hash(parsed["user"], PASSWORD, parsed["domain"])
    expected = hmac.new(vhash, CHALLENGE + nt[16:], hashlib.md5).digest()
    return nt[:16] == expected


async def _handler(reader, writer):
    raw = await reader.readuntil(b"\r\n\r\n")
    headers = {}
    for line in raw.decode("latin1").split("\r\n"):
        if ":" in line:
            k, v = line.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    auth = headers.get("authorization", "")
    token = base64.b64decode(auth.split(" ", 1)[1]) if " " in auth else b""

    if int.from_bytes(token[8:12], "little") == 1:
        body = (
            "HTTP/1.1 401 Unauthorized\r\n"
            "WWW-Authenticate: Negotiate "
            + base64.b64encode(_type2()).decode()
            + "\r\nContent-Length: 0\r\n\r\n"
        ).encode()
    else:
        ok = _verify_type3(token)
        body = (
            b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok"
            if ok else b"HTTP/1.1 401 Unauthorized\r\nContent-Length: 0\r\n\r\n"
        )
    writer.write(body)
    await writer.drain()
    writer.close()


@pytest.mark.asyncio
async def test_winrm_auth_success():
    server = await asyncio.start_server(_handler, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        res = await winrm.probe_auth("127.0.0.1", port, "alice", PASSWORD, "DOM", timeout=3)
    finally:
        server.close()
    assert res.reachable
    assert res.vulnerable is True
    assert res.evidence["authenticated"] is True
    assert res.capability == "detect_auth"


@pytest.mark.asyncio
async def test_winrm_auth_wrong_password():
    server = await asyncio.start_server(_handler, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        res = await winrm.probe_auth("127.0.0.1", port, "alice", "WrongPass", "DOM", timeout=3)
    finally:
        server.close()
    assert res.vulnerable is False
    assert res.evidence["authenticated"] is False


@pytest.mark.asyncio
async def test_winrm_auth_requires_username():
    res = await winrm.probe_auth("127.0.0.1", 1, "", "x")
    assert res.error == "username required"


@pytest.mark.asyncio
async def test_dispatcher_routes_winrm_auth(monkeypatch):
    called = {}

    async def fake_auth(host, port=5985, username="", password="", domain="", timeout=6.0):
        called.update({"host": host, "username": username, "domain": domain})
        from core.protocols.base import ProbeResult
        return ProbeResult(protocol="winrm", host=host, port=port,
                           reachable=True, vulnerable=True, capability="detect_auth")

    monkeypatch.setattr(dispatcher.winrm, "probe_auth", fake_auth)
    out = await dispatcher.probe_all(
        "127.0.0.1", ["winrm"], auth={"username": "u", "password": "p", "domain": "D"}
    )
    assert called["username"] == "u" and called["domain"] == "D"
    assert out[0]["vulnerable"] is True
