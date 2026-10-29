"""CP-3 纯 Python 协议探测测试：BER / memcached / SNMP / RDP。"""
import asyncio
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import pytest

from core.protocols import ber
from core.protocols import memcached as mc
from core.protocols import rdp
from core.protocols import snmp


# ---------------- BER ----------------

def test_ber_integer_roundtrip():
    for n in (0, 1, 127, 128, 65535):
        tag, value, _ = ber.read_tlv(ber.encode_integer(n))
        assert tag == 0x02 and ber.decode_integer(value) == n


def test_ber_oid_roundtrip():
    for oid in ("1.3.6.1.2.1.1.1.0", "1.3.6.1.4.1.311.10"):
        tag, value, _ = ber.read_tlv(ber.encode_oid(oid))
        assert tag == 0x06
        assert ber.decode_oid(value) == oid


def test_ber_long_length():
    data = ber.encode_octet_string("x" * 300)
    tag, value, _ = ber.read_tlv(data)
    assert tag == 0x04 and len(value) == 300


# ---------------- memcached ----------------

@pytest.mark.asyncio
async def test_memcached_unauthorized():
    async def handler(reader, writer):
        line = await reader.readline()
        if line.strip() == b"stats":
            writer.write(b"STAT version 1.6.21\r\nSTAT uptime 12345\r\nSTAT curr_connections 3\r\nEND\r\n")
        else:
            writer.write(b"ERROR\r\n")
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(handler, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        res = await mc.probe("127.0.0.1", port, timeout=2)
    finally:
        server.close()
    assert res.reachable and res.vulnerable
    assert res.evidence["version"] == "1.6.21"


@pytest.mark.asyncio
async def test_memcached_closed_port():
    res = await mc.probe("127.0.0.1", 1, timeout=0.5)
    assert res.reachable is False and res.vulnerable is False


# ---------------- SNMP ----------------

def _snmp_response(community: str, descr: str, req_id: int = 1) -> bytes:
    varbind = ber.encode_sequence(ber.encode_oid(snmp.SYS_DESCR_OID), ber.encode_octet_string(descr))
    varbinds = ber.encode_sequence(varbind)
    pdu = ber.tlv(0xA2, ber.encode_integer(req_id) + ber.encode_integer(0)
                  + ber.encode_integer(0) + varbinds)
    return ber.encode_sequence(ber.encode_integer(1), ber.encode_octet_string(community), pdu)


def test_snmp_build_and_parse():
    req = snmp.build_get("public")
    tag, body, _ = ber.read_tlv(req)
    assert tag == 0x30
    items = list(ber.iter_tlvs(body))
    assert items[1][1] == b"public"

    parsed = snmp.parse_response(_snmp_response("public", "Linux demo 5.15"))
    assert parsed["community"] == "public"
    assert parsed["sys_descr"] == "Linux demo 5.15"
    assert parsed["error_status"] == 0


class _UdpEcho(asyncio.DatagramProtocol):
    def __init__(self):
        self.transport = None

    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data, addr):
        # 只回应 public 的请求
        if b"public" in data:
            self.transport.sendto(_snmp_response("public", "Linux demo 5.15"), addr)


@pytest.mark.asyncio
async def test_snmp_probe_public_community():
    loop = asyncio.get_running_loop()
    transport, _ = await loop.create_datagram_endpoint(_UdpEcho, local_addr=("127.0.0.1", 0))
    port = transport.get_extra_info("sockname")[1]
    try:
        res = await snmp.probe("127.0.0.1", port, timeout=2)
    finally:
        transport.close()
    assert res.reachable and res.vulnerable
    assert "Linux demo" in res.evidence["sys_descr"]


# ---------------- RDP ----------------

def test_rdp_build_request():
    req = rdp.build_connection_request()
    assert req[0] == 0x03 and req[5] == 0xE0


def test_rdp_parse_nla_response():
    body = b"\x03\x00\x00\x13\x0e\xd0\x00\x00\x00\x00\x00\x02\x00\x08\x00" + struct.pack("<I", 2)
    parsed = rdp.parse_negotiation_response(body)
    assert parsed["selected_protocol"] == 2
    assert parsed["selected_protocol_name"] == "PROTOCOL_CREDSSP"


def test_rdp_parse_bad_prefix():
    with pytest.raises(ValueError):
        rdp.parse_negotiation_response(b"\x00" * 20)


@pytest.mark.asyncio
async def test_rdp_probe_against_fake_server():
    async def handler(reader, writer):
        await reader.read(64)
        writer.write(b"\x03\x00\x00\x13\x0e\xd0\x00\x00\x00\x00\x00\x02\x00\x08\x00" + struct.pack("<I", 2))
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(handler, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        res = await rdp.probe("127.0.0.1", port, timeout=2)
    finally:
        server.close()
    assert res.reachable
    assert res.evidence["nla_required"] is True
    assert res.vulnerable is False


@pytest.mark.asyncio
async def test_rdp_probe_flags_nla_disabled():
    async def handler(reader, writer):
        await reader.read(64)
        # selected protocol = 0 (legacy RDP)
        writer.write(b"\x03\x00\x00\x13\x0e\xd0\x00\x00\x00\x00\x00\x02\x00\x08\x00" + struct.pack("<I", 0))
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(handler, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        res = await rdp.probe("127.0.0.1", port, timeout=2)
    finally:
        server.close()
    assert res.vulnerable is True
    assert res.evidence["weakness"] == "nla_not_enforced"
