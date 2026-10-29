"""LDAP 匿名绑定探测（CP-3.3，纯 BER）。

只发 anonymous simple bind（name="" / password=""），解析 BindResponse.resultCode：
- 0  success → 匿名绑定可用（信息泄露面）
- 49 invalidCredentials → 需认证
不做注入/密码喷洒（由上层工具按授权策略单独启用）。
"""
from __future__ import annotations

import asyncio

from . import ber
from .base import ProbeResult, make_result


def build_anonymous_bind(message_id: int = 1) -> bytes:
    bind_request = ber.tlv(
        0x60,  # [APPLICATION 0] BindRequest
        ber.encode_integer(3)          # version
        + ber.encode_octet_string("")  # name
        + ber.tlv(0x80, b""),          # simple auth, empty
    )
    return ber.encode_sequence(ber.encode_integer(message_id), bind_request)


def parse_bind_response(data: bytes) -> dict:
    tag, body, _ = ber.read_tlv(data)
    if tag != 0x30:
        raise ValueError(f"不是 LDAPMessage: 0x{tag:02x}")
    items = list(ber.iter_tlvs(body))
    if len(items) < 2:
        raise ValueError("LDAPMessage 字段不足")
    message_id = ber.decode_integer(items[0][1])
    app_tag, app_body = items[1]
    if app_tag != 0x61:
        raise ValueError(f"不是 BindResponse: 0x{app_tag:02x}")
    fields = list(ber.iter_tlvs(app_body))
    if not fields or fields[0][0] != 0x0A:
        raise ValueError("BindResponse 缺少 resultCode")
    result_code = ber.decode_integer(fields[0][1])
    diagnostic = fields[2][1].decode("utf-8", errors="replace") if len(fields) > 2 else ""
    return {
        "message_id": message_id,
        "result_code": result_code,
        "diagnostic": diagnostic,
    }


async def probe(host: str, port: int = 389, timeout: float = 4.0) -> ProbeResult:
    res = make_result("ldap", host, port, capability="detect")
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(host, port), timeout=timeout
        )
    except Exception as e:  # noqa: BLE001
        res.error = f"connect: {type(e).__name__}: {e}"
        return res
    res.reachable = True
    try:
        writer.write(build_anonymous_bind())
        await writer.drain()
        data = await asyncio.wait_for(reader.read(4096), timeout=timeout)
        parsed = parse_bind_response(data)
        res.evidence = parsed
        res.vulnerable = parsed["result_code"] == 0
    except Exception as e:  # noqa: BLE001
        res.error = f"probe: {type(e).__name__}: {e}"
    finally:
        try:
            writer.close()
        except Exception:  # noqa: BLE001
            pass
    return res
