"""MSSQL TDS 探测与弱口令验证（CP-3.6，纯 socket + 自写 NTLM）。

- PRELOGIN（0x12）读版本，capability=detect_only；
- Login7 + SSPI 交换（type1/type2/type3）做弱口令验证，capability=detect_auth。
不做 xp_cmdshell 等利用动作。
"""
from __future__ import annotations

import asyncio
import struct

from . import ntlm
from .base import ProbeResult, make_result

VERSION_OFFSET = 11
CLIENT_VERSION = bytes([0x0A, 0x00, 0x00, 0x00, 0x00, 0x00])  # 10.0.0.0


def build_prelogin() -> bytes:
    table = (
        b"\x00" + struct.pack(">HH", VERSION_OFFSET, 6)      # VERSION
        + b"\x01" + struct.pack(">HH", VERSION_OFFSET + 6, 1)  # ENCRYPTION
        + b"\xff"                                            # terminator
    )
    payload = table + CLIENT_VERSION + b"\x00"  # ENCRYPT_OFF
    header = struct.pack(">BBHHBB", 0x12, 0x01, 8 + len(payload), 0, 1, 0)
    return header + payload


def parse_prelogin_response(data: bytes) -> dict:
    if len(data) < 8:
        raise ValueError("响应过短")
    packet_type = data[0]
    if packet_type != 0x04:
        raise ValueError(f"不是 TDS 响应: 0x{packet_type:02x}")
    body = data[8:]
    pos = 0
    version = None
    while pos < len(body):
        token = body[pos]
        if token == 0xFF:
            break
        if pos + 5 > len(body):
            break
        offset, length = struct.unpack(">HH", body[pos + 1:pos + 5])
        pos += 5
        if token == 0x00 and offset + length <= len(body):
            raw = body[offset:offset + length]
            if len(raw) >= 6:
                version = f"{raw[0]}.{raw[1]}.{int.from_bytes(raw[2:4], 'big')}"
    if version is None:
        raise ValueError("未解析到 VERSION 选项")
    return {"server_version": version, "packet_type": packet_type}


async def probe(host: str, port: int = 1433, timeout: float = 4.0) -> ProbeResult:
    res = make_result("mssql", host, port, capability="detect_only")
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(host, port), timeout=timeout
        )
    except Exception as e:  # noqa: BLE001
        res.error = f"connect: {type(e).__name__}: {e}"
        return res
    res.reachable = True
    try:
        writer.write(build_prelogin())
        await writer.drain()
        data = await asyncio.wait_for(reader.read(4096), timeout=timeout)
        res.evidence = parse_prelogin_response(data)
    except Exception as e:  # noqa: BLE001
        res.error = f"probe: {type(e).__name__}: {e}"
    finally:
        try:
            writer.close()
        except Exception:  # noqa: BLE001
            pass
    return res


# =====================================================
# TDS Login7 + SSPI（NTLMv2 弱口令验证）
# =====================================================

PKT_LOGIN7 = 0x10
PKT_SSPI = 0x11
PKT_LOGINACK = 0xAD
PKT_ERROR = 0xAA

LOGIN7_FIXED_LEN = 94


def _packet(packet_type: int, payload: bytes) -> bytes:
    return struct.pack(">BBHHBB", packet_type, 0x01, 8 + len(payload), 0, 1, 0) + payload


async def _read_packet(reader, timeout: float):
    header = await asyncio.wait_for(reader.readexactly(8), timeout=timeout)
    length = struct.unpack(">H", header[2:4])[0]
    body = await asyncio.wait_for(reader.readexactly(max(0, length - 8)), timeout=timeout)
    return header[0], body


def build_login7(sspi_token: bytes, tds_version: int = 0x74000004) -> bytes:
    total = LOGIN7_FIXED_LEN + len(sspi_token)
    buf = bytearray(total)
    struct.pack_into("<I", buf, 0x00, total)          # Length
    struct.pack_into("<I", buf, 0x04, tds_version)    # TDSVersion
    struct.pack_into("<I", buf, 0x08, 4096)           # PacketSize
    struct.pack_into("<I", buf, 0x0C, 0)              # ClientProgVer
    struct.pack_into("<I", buf, 0x10, 1234)           # ClientPID
    struct.pack_into("<I", buf, 0x14, 0)              # ConnectionID
    buf[0x18] = 0xE0                                  # OptionFlags1
    buf[0x19] = 0x80                                  # OptionFlags2: INTEGRATED_SECURITY
    buf[0x1A] = 0x00                                  # TypeFlags
    buf[0x1B] = 0x00                                  # OptionFlags3
    struct.pack_into("<i", buf, 0x1C, 0)              # ClientTimeZone
    struct.pack_into("<I", buf, 0x20, 0x409)          # ClientLCID (en-US)
    # 所有字符串区留空；SSPI token 紧跟在固定区之后
    struct.pack_into("<HH", buf, 0x4E, LOGIN7_FIXED_LEN, len(sspi_token))
    struct.pack_into("<I", buf, 0x5A, len(sspi_token))
    buf[LOGIN7_FIXED_LEN:] = sspi_token
    return bytes(buf)


async def authenticate(
    host: str,
    port: int = 1433,
    username: str = "",
    password: str = "",
    domain: str = "",
    timeout: float = 6.0,
) -> ProbeResult:
    """MSSQL 弱口令验证（单组凭据，调用方负责限速）。"""
    res = make_result("mssql", host, port, capability="detect_auth")
    if not username:
        res.error = "username required"
        return res
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(host, port), timeout=timeout
        )
    except Exception as e:  # noqa: BLE001
        res.error = f"connect: {type(e).__name__}: {e}"
        return res

    res.reachable = True
    try:
        # 1) prelogin
        writer.write(build_prelogin())
        await writer.drain()
        await _read_packet(reader, timeout)

        # 2) Login7 with NTLMSSP Type1
        type1 = ntlm.build_negotiate(domain)
        writer.write(_packet(PKT_LOGIN7, build_login7(type1)))
        await writer.drain()
        pkt_type, body = await _read_packet(reader, timeout)
        if pkt_type != PKT_SSPI:
            res.error = f"expected SSPI, got 0x{pkt_type:02x}"
            res.evidence = {"stage": "type1", "packet_type": pkt_type}
            return res
        raw2 = ntlm.find_type2(body)
        if raw2 is None:
            res.error = "no NTLM challenge in SSPI packet"
            return res
        challenge = ntlm.parse_challenge(raw2)

        # 3) SSPI with NTLMSSP Type3
        type3 = ntlm.build_authenticate(
            username, password, domain,
            challenge["server_challenge"], challenge["target_info"],
        )
        writer.write(_packet(PKT_SSPI, type3))
        await writer.drain()
        pkt_type2, body2 = await _read_packet(reader, timeout)

        ok = pkt_type2 == PKT_LOGINACK
        res.vulnerable = ok
        res.evidence = {
            "stage": "type3",
            "packet_type": pkt_type2,
            "authenticated": ok,
            "domain": domain,
        }
        if not ok and pkt_type2 == PKT_ERROR and body2:
            res.evidence["error_number"] = struct.unpack("<I", body2[:4])[0] if len(body2) >= 4 else None
    except Exception as e:  # noqa: BLE001
        res.error = f"authenticate: {type(e).__name__}: {e}"
    finally:
        try:
            writer.close()
        except Exception:  # noqa: BLE001
            pass
    return res
