"""P5 ICS 域包：Modbus/TCP 只读读取（功能码 3/4）与响应解析。

只读、单请求、超时；网络前过 egress。测试用纯解析 + 注入连接，不依赖真实 PLC。
"""
from __future__ import annotations

import asyncio
import struct

from app.security.egress import EgressBlocked, check_egress

TIMEOUT = 3.0


def build_modbus_read(unit: int, address: int, count: int, function: int = 3,
                      transaction: int = 1) -> bytes:
    pdu = struct.pack(">BHH", function, address, count)
    return struct.pack(">HHHB", transaction, 0, len(pdu) + 1, unit) + pdu


def parse_modbus_read(response: bytes) -> dict:
    if len(response) < 9:
        return {"error": "response too short"}
    trans, proto, length, unit = struct.unpack_from(">HHHB", response, 0)
    function = response[7]
    if function & 0x80:
        return {"error": "modbus exception", "function": function,
                "exception": response[8] if len(response) > 8 else None,
                "unit": unit}
    byte_count = response[8]
    values = []
    for offset in range(9, min(len(response), 9 + byte_count), 2):
        if offset + 2 <= len(response):
            values.append(struct.unpack_from(">H", response, offset)[0])
    return {"transaction": trans, "protocol": proto, "unit": unit,
            "function": function, "values": values, "byte_count": byte_count}


async def modbus_read(args: dict) -> dict:
    host = str(args.get("host") or "").strip()
    if not host:
        return {"error": "host required"}
    try:
        port = int(args.get("port") or 502)
        unit = int(args.get("unit") or 1)
        address = int(args.get("address") or 0)
        count = max(1, min(int(args.get("count") or 1), 125))
        function = int(args.get("function") or 3)
    except (TypeError, ValueError):
        return {"error": "numeric field invalid"}
    if function not in (3, 4):
        return {"error": "only read function 3/4 allowed"}
    try:
        check_egress(host, port)
    except EgressBlocked as exc:
        return {"error": str(exc)}
    request = build_modbus_read(unit, address, count, function)
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(host, port), timeout=TIMEOUT)
        writer.write(request)
        await writer.drain()
        response = await asyncio.wait_for(reader.read(512), timeout=TIMEOUT)
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:  # noqa: BLE001
            pass
    except (OSError, asyncio.TimeoutError) as exc:
        return {"error": f"modbus: {type(exc).__name__}: {exc}"}
    out = parse_modbus_read(response)
    out["host"] = host
    return out


async def modbus_parse(args: dict) -> dict:
    raw = str(args.get("hex") or "").strip()
    try:
        return parse_modbus_read(bytes.fromhex(raw))
    except ValueError:
        return {"error": "hex invalid"}


ICS_TOOL_SCHEMAS = [
    {"type": "function", "function": {
        "name": "modbus_read",
        "description": "Read Modbus/TCP holding/input registers (function 3/4), single request.",
        "parameters": {"type": "object", "properties": {
            "host": {"type": "string"}, "port": {"type": "integer"},
            "unit": {"type": "integer"}, "address": {"type": "integer"},
            "count": {"type": "integer"}, "function": {"type": "integer"}},
            "required": ["host", "address"]}}},
    {"type": "function", "function": {
        "name": "modbus_parse", "description": "Parse a Modbus/TCP read response from hex.",
        "parameters": {"type": "object", "properties": {"hex": {"type": "string"}},
                       "required": ["hex"]}}},
]

ICS_HANDLERS = {"modbus_read": modbus_read, "modbus_parse": modbus_parse}
