"""SNMP 默认 community 探测（CP-3.5，纯 BER + UDP）。

只做 GET sysDescr（1.3.6.1.2.1.1.1.0），不发 SET，不爆破 v3。
判定：默认 community（public/private）能取到 sysDescr → 信息泄露。
"""
from __future__ import annotations

import asyncio
import socket

from . import ber
from .base import ProbeResult, make_result

SYS_DESCR_OID = "1.3.6.1.2.1.1.1.0"
DEFAULT_COMMUNITIES = ("public", "private", "community")


def build_get(community: str, oid: str = SYS_DESCR_OID, request_id: int = 1, version: int = 1) -> bytes:
    varbind = ber.encode_sequence(ber.encode_oid(oid), ber.encode_null())
    varbinds = ber.encode_sequence(varbind)
    pdu = ber.tlv(
        0xA0,  # GetRequest
        ber.encode_integer(request_id)
        + ber.encode_integer(0)   # error status
        + ber.encode_integer(0)   # error index
        + varbinds,
    )
    return ber.encode_sequence(
        ber.encode_integer(version),
        ber.encode_octet_string(community),
        pdu,
    )


def parse_response(data: bytes) -> dict:
    """解析 SNMP GetResponse，返回 {version, community, error_status, sys_descr}。"""
    tag, body, _ = ber.read_tlv(data)
    if tag != 0x30:
        raise ValueError(f"不是 SEQUENCE: 0x{tag:02x}")
    items = list(ber.iter_tlvs(body))
    if len(items) < 3:
        raise ValueError("响应字段不足")
    version = ber.decode_integer(items[0][1])
    community = items[1][1].decode("utf-8", errors="replace")
    pdu_tag, pdu_body = items[2]
    if pdu_tag != 0xA2:
        raise ValueError(f"不是 GetResponse: 0x{pdu_tag:02x}")
    pdu_items = list(ber.iter_tlvs(pdu_body))
    if len(pdu_items) < 4:
        raise ValueError("PDU 字段不足")
    error_status = ber.decode_integer(pdu_items[1][1])
    sys_descr = None
    varbinds = pdu_items[3][1]
    for _, vb in ber.iter_tlvs(varbinds):
        vb_items = list(ber.iter_tlvs(vb))
        if len(vb_items) >= 2 and vb_items[1][0] == 0x04:
            sys_descr = vb_items[1][1].decode("utf-8", errors="replace")
            break
    return {
        "version": version,
        "community": community,
        "error_status": error_status,
        "sys_descr": sys_descr,
    }


def _exchange(host: str, port: int, payload: bytes, timeout: float) -> bytes:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(timeout)
    try:
        sock.sendto(payload, (host, port))
        data, _ = sock.recvfrom(8192)
        return data
    finally:
        sock.close()


async def probe(
    host: str,
    port: int = 161,
    timeout: float = 3.0,
    communities: tuple[str, ...] = DEFAULT_COMMUNITIES,
) -> ProbeResult:
    res = make_result("snmp", host, port)
    loop = asyncio.get_running_loop()
    for community in communities:
        try:
            data = await loop.run_in_executor(
                None, _exchange, host, port, build_get(community), timeout
            )
        except socket.timeout:
            res.error = "timeout"
            continue
        except Exception as e:  # noqa: BLE001
            res.error = f"{type(e).__name__}: {e}"
            continue

        res.reachable = True
        try:
            parsed = parse_response(data)
        except Exception as e:  # noqa: BLE001
            res.error = f"parse: {type(e).__name__}: {e}"
            continue

        if parsed.get("error_status") == 0 and parsed.get("sys_descr"):
            res.vulnerable = True
            res.capability = "detect"
            res.evidence = {
                "community": community,
                "sys_descr": parsed["sys_descr"][:300],
                "snmp_version": parsed.get("version"),
            }
            return res

    if res.reachable and res.error is None:
        res.error = "community 均被拒绝或无 sysDescr"
    return res
