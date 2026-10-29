"""RDP 暴露与 NLA 探测（CP-3.6，纯 socket）。

只做 X.224 连接请求 + RDP 协商请求，读服务端协商响应：
- 0x00 PROTOCOL_RDP：未启用 TLS/NLA（传统 RDP 层）
- 0x01 PROTOCOL_TLS
- 0x02 PROTOCOL_CREDSSP：NLA 强制
- 0x04 PROTOCOL_HYBRID

不尝试口令（NLA 下需 CredSSP），capability 明确标 detect_only。
"""
from __future__ import annotations

import asyncio
import struct

from .base import ProbeResult, make_result

PROTOCOL_NAMES = {
    0: "PROTOCOL_RDP",
    1: "PROTOCOL_TLS",
    2: "PROTOCOL_CREDSSP",
    4: "PROTOCOL_HYBRID",
}


def build_connection_request(selected_protocols: int = 0x03) -> bytes:
    """X.224 CR + RDP Negotiation Request（TLS | CredSSP）。"""
    rdp_neg = struct.pack("<BBHI", 0x01, 0x00, 0x0008, selected_protocols)
    x224 = b"\x0e\xe0\x00\x00\x00\x00\x00" + rdp_neg
    tpkt_len = 4 + len(x224)
    return struct.pack(">BBH", 0x03, 0x00, tpkt_len) + x224


def parse_negotiation_response(data: bytes) -> dict:
    """解析 TPKT/X.224 + RDP Negotiation Response。"""
    if len(data) < 11:
        raise ValueError("响应过短")
    if data[0] != 0x03:
        raise ValueError("不是 TPKT")
    length = struct.unpack(">H", data[2:4])[0]
    if data[5] != 0xD0:
        raise ValueError(f"不是 X.224 CC: 0x{data[5]:02x}")
    neg_type = data[11] if len(data) > 11 else None
    if neg_type != 0x02:
        return {"negotiation": "none", "selected_protocol": None, "length": length}
    if len(data) < 19:
        raise ValueError("协商响应字段不足")
    selected = struct.unpack("<I", data[15:19])[0]
    return {
        "negotiation": "response",
        "selected_protocol": selected,
        "selected_protocol_name": PROTOCOL_NAMES.get(selected, f"UNKNOWN(0x{selected:02x})"),
        "length": length,
    }


async def probe(host: str, port: int = 3389, timeout: float = 4.0) -> ProbeResult:
    res = make_result("rdp", host, port, capability="detect_only")
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(host, port), timeout=timeout
        )
    except Exception as e:  # noqa: BLE001
        res.error = f"connect: {type(e).__name__}: {e}"
        return res

    res.reachable = True
    try:
        writer.write(build_connection_request())
        await writer.drain()
        data = await asyncio.wait_for(reader.read(1024), timeout=timeout)
        parsed = parse_negotiation_response(data)
        res.evidence = parsed
        res.capability = "detect_only"
        selected = parsed.get("selected_protocol")
        res.evidence["nla_required"] = selected in (2, 4)
        # 未强制 NLA（legacy RDP / 仅 TLS）属于配置弱点，可离线判定
        if selected in (0, 1) or parsed.get("negotiation") == "none":
            res.vulnerable = True
            res.evidence["weakness"] = "nla_not_enforced"
    except Exception as e:  # noqa: BLE001
        res.error = f"probe: {type(e).__name__}: {e}"
    finally:
        try:
            writer.close()
        except Exception:  # noqa: BLE001
            pass
    return res
