"""CP-3 协议探测容器内自检（Python 3.13 + 真实 socket + 精确协议响应）。"""
import asyncio
import base64
import hashlib
import hmac
import json
import struct
import sys

from core.protocols import dispatcher
from core.protocols import ber
from core.protocols import ntlm
from core.protocols import mssql as mssql_mod
from core.protocols import snmp as snmp_mod

fails = []


def check(name, ok, detail=""):
    print(f"{'[PASS]' if ok else '[FAIL]'} {name} {detail}")
    if not ok:
        fails.append(name)


async def memcached_handler(reader, writer):
    await reader.readline()
    writer.write(b"STAT version 1.6.21\r\nSTAT uptime 99\r\nEND\r\n")
    await writer.drain()
    writer.close()


async def ldap_handler(reader, writer):
    await reader.read(256)
    writer.write(b"\x30\x0c\x02\x01\x01\x61\x07\x0a\x01\x00\x04\x00\x04\x00")
    await writer.drain()
    writer.close()


async def smb_handler(reader, writer):
    await reader.read(256)
    header = bytearray(64)
    header[0:4] = b"\xfeSMB"
    struct.pack_into("<H", header, 4, 64)
    body = struct.pack("<HHH", 65, 1, 0x0311) + b"\x00" * 60
    writer.write(bytes(header) + body)
    await writer.drain()
    writer.close()


async def mssql_handler(reader, writer):
    await reader.read(256)
    version = b"\x0f\x00\x07\xd0\x00\x00"
    body = (b"\x00" + struct.pack(">HH", 11, len(version))
            + b"\x01" + struct.pack(">HH", 17, 1) + b"\xff" + version + b"\x00")
    writer.write(struct.pack(">BBHHBB", 0x04, 0x01, 8 + len(body), 0, 1, 0) + body)
    await writer.drain()
    writer.close()


async def rdp_handler(reader, writer):
    await reader.read(64)
    writer.write(b"\x03\x00\x00\x13\x0e\xd0\x00\x00\x00\x00\x00\x02\x00\x08\x00" + struct.pack("<I", 2))
    await writer.drain()
    writer.close()


async def winrm_handler(reader, writer):
    await reader.read(512)
    writer.write(
        b"HTTP/1.1 401 Unauthorized\r\n"
        b"WWW-Authenticate: Negotiate\r\n"
        b"Content-Length: 0\r\n\r\n"
    )
    await writer.drain()
    writer.close()


WINRM_PWD = "Secret123"
WINRM_CHALLENGE = b"\x11\x22\x33\x44\x55\x66\x77\x88"
WINRM_TI = b"\x02\x00\x04\x00\x00\x00\x00\x00\x00\x00\x00\x00"


def _winrm_type2() -> bytes:
    ti = WINRM_TI
    return (
        b"NTLMSSP\x00" + (2).to_bytes(4, "little")
        + b"\x00" * 8 + (0x00888205).to_bytes(4, "little")
        + WINRM_CHALLENGE + b"\x00" * 8
        + len(ti).to_bytes(2, "little") + len(ti).to_bytes(2, "little")
        + (48).to_bytes(4, "little") + ti
    )


async def winrm_auth_handler(reader, writer):
    raw = await reader.readuntil(b"\r\n\r\n")
    headers = {}
    for line in raw.decode("latin1").split("\r\n"):
        if ":" in line:
            k, v = line.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    auth = headers.get("authorization", "")
    token = base64.b64decode(auth.split(" ", 1)[1]) if " " in auth else b""
    if int.from_bytes(token[8:12], "little") == 1:
        body = ("HTTP/1.1 401 Unauthorized\r\nWWW-Authenticate: Negotiate "
                + base64.b64encode(_winrm_type2()).decode()
                + "\r\nContent-Length: 0\r\n\r\n").encode()
    else:
        parsed = ntlm.parse_authenticate(token)
        nt_len, _, nt_off = struct.unpack("<HHI", token[20:28])
        nt = token[nt_off:nt_off + nt_len]
        vhash = ntlm.ntlmv2_hash(parsed["user"], WINRM_PWD, parsed["domain"])
        ok = hmac.new(vhash, WINRM_CHALLENGE + nt[16:], hashlib.md5).digest() == nt[:16]
        body = (b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok" if ok
                else b"HTTP/1.1 401 Unauthorized\r\nContent-Length: 0\r\n\r\n")
    writer.write(body)
    await writer.drain()
    writer.close()


class UdpSnmp(asyncio.DatagramProtocol):

    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data, addr):
        varbind = ber.encode_sequence(ber.encode_oid(snmp_mod.SYS_DESCR_OID),
                                      ber.encode_octet_string("Linux demo 5.15"))
        pdu = ber.tlv(0xA2, ber.encode_integer(1) + ber.encode_integer(0)
                      + ber.encode_integer(0) + ber.encode_sequence(varbind))
        resp = ber.encode_sequence(ber.encode_integer(1), ber.encode_octet_string("public"), pdu)
        self.transport.sendto(resp, addr)


async def main():
    loop = asyncio.get_running_loop()
    servers = {}
    for name, handler in [("memcached", memcached_handler), ("ldap", ldap_handler),
                          ("smb", smb_handler), ("mssql", mssql_handler),
                          ("rdp", rdp_handler), ("winrm", winrm_handler)]:
        srv = await asyncio.start_server(handler, "127.0.0.1", 0)
        servers[name] = (srv, srv.sockets[0].getsockname()[1])

    udp_transport, _ = await loop.create_datagram_endpoint(UdpSnmp, local_addr=("127.0.0.1", 0))
    snmp_port = udp_transport.get_extra_info("sockname")[1]

    ports = {k: v[1] for k, v in servers.items()}
    ports["snmp"] = snmp_port

    try:
        results = await dispatcher.probe_all(
            "127.0.0.1", list(ports.keys()), timeout=3, port_overrides=ports
        )
        by = {r["protocol"]: r for r in results}
        check("memcached_vulnerable", by["memcached"]["vulnerable"] is True)
        check("memcached_version", by["memcached"]["evidence"].get("version") == "1.6.21")
        check("ldap_anonymous_bind", by["ldap"]["vulnerable"] is True)
        check("smb_dialect", by["smb"]["evidence"].get("dialect_name") == "SMB 3.1.1")
        check("mssql_prelogin", by["mssql"]["evidence"].get("server_version") == "15.0.2000")
        check("rdp_nla", by["rdp"]["evidence"].get("nla_required") is True)
        check("winrm_negotiate", by["winrm"]["reachable"] is True
              and by["winrm"]["evidence"].get("auth_scheme") == "Negotiate")

        # WinRM NTLM 弱口令：正样本 + 负样本
        auth_srv = await asyncio.start_server(winrm_auth_handler, "127.0.0.1", 0)
        auth_port = auth_srv.sockets[0].getsockname()[1]
        try:
            from core.protocols import winrm as winrm_mod
            good = await winrm_mod.probe_auth("127.0.0.1", auth_port, "alice", WINRM_PWD, "DOM", timeout=3)
            bad = await winrm_mod.probe_auth("127.0.0.1", auth_port, "alice", "WrongPass", "DOM", timeout=3)
            check("winrm_ntlm_auth_success", good.vulnerable is True)
            check("winrm_ntlm_auth_negative", bad.vulnerable is False)
        finally:
            auth_srv.close()
        check("snmp_public", by["snmp"]["vulnerable"] is True
              and "Linux demo" in by["snmp"]["evidence"].get("sys_descr", ""))

        # 负样本：关闭端口不能报 vulnerable
        neg = await dispatcher.probe_one("memcached", "127.0.0.1", 1, timeout=1)
        check("closed_port_not_vulnerable", neg.reachable is False and neg.vulnerable is False)

        print(json.dumps({"fails": fails}))
        return 1 if fails else 0
    finally:
        for srv, _ in servers.values():
            srv.close()
        udp_transport.close()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
