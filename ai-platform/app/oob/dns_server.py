"""P6 OOB：最小 DNS 回连监听器（asyncio UDP，无第三方 DNS 库）。

为什么自己写解析：只需要"从 QNAME 里取一个 32 位 hex token，然后应答 A 记录"，
引入 dnslib 这种依赖对夜间构建是额外风险；这里只处理标准查询报文，畸形包直接丢弃。

约定：
- QNAME 形如 ``<token>.oob.local``（域名由 OOB_DOMAIN 控制，默认 oob.local），
  第一段 label 必须是 32 位十六进制 token。
- 命中 token → 记录 callback（protocol=dns）并回 A 记录（默认 127.0.0.1）。
- 未命中 token → 回 NXDOMAIN（RCODE=3），不落库（避免把扫描噪音写成证据）。
- 端口默认 5353：ai 服务以非 root 运行，绑不了 53；生产上由前置 DNAT 53→5353，
  或在沙箱侧用 ``dig @aias-ai -p 5353 <token>.oob.local`` 直接验证。
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import socket
import struct
from typing import Any

from app.oob.store import OobStore, get_store

logger = logging.getLogger(__name__)

TOKEN_LABEL = re.compile(r"^[0-9a-f]{32}$")
_TXT = b""

_server: tuple[asyncio.AbstractEventLoop, asyncio.BaseTransport] | None = None


def parse_question(data: bytes) -> tuple[str, int, int, int] | None:
    """返回 (qname, qtype, qclass, question_end_offset)；畸形报文返回 None。"""
    if len(data) < 12:
        return None
    qdcount = struct.unpack("!H", data[4:6])[0]
    if qdcount < 1:
        return None
    idx = 12
    labels: list[str] = []
    while idx < len(data):
        length = data[idx]
        if length == 0:
            idx += 1
            break
        if length & 0xC0:  # 问题段不允许压缩指针
            return None
        end = idx + 1 + length
        if end > len(data) or len(labels) >= 32:
            return None
        labels.append(data[idx + 1:end].decode("latin-1"))
        idx = end
    if idx + 4 > len(data):
        return None
    qtype, qclass = struct.unpack("!HH", data[idx:idx + 4])
    return ".".join(labels), qtype, qclass, idx + 4


def build_response(data: bytes, question_end: int, *, answer_ip: str = "",
                   rcode: int = 0) -> bytes:
    """构造应答：仅回一个 A 记录（或 NXDOMAIN）。"""
    question = data[12:question_end]
    answer_count = 1 if answer_ip else 0
    flags = 0x8180 | (rcode & 0x0F)  # QR=1 RD=1 RA=1 + rcode
    out = data[:2] + struct.pack("!HHHHH", flags, 1, answer_count, 0, 0) + question
    if answer_ip:
        try:
            packed = socket.inet_aton(answer_ip)
        except OSError:
            packed = socket.inet_aton("127.0.0.1")
        out += b"\xc0\x0c" + struct.pack("!HHIH", 1, 1, 60, 4) + packed
    return out


def extract_token(qname: str) -> str | None:
    label = (qname or "").split(".")[0].strip().lower()
    return label if TOKEN_LABEL.match(label) else None


class OobDnsProtocol(asyncio.DatagramProtocol):
    def __init__(self, store: OobStore, answer_ip: str = "127.0.0.1") -> None:
        self.store = store
        self.answer_ip = answer_ip
        self.transport: asyncio.BaseTransport | None = None
        self.hits = 0
        self.misses = 0
        self.dropped = 0

    def connection_made(self, transport: asyncio.BaseTransport) -> None:  # type: ignore[override]
        self.transport = transport

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:  # type: ignore[override]
        parsed = parse_question(data)
        if parsed is None:
            self.dropped += 1
            return
        qname, qtype, _qclass, qend = parsed
        token = extract_token(qname)
        if token is None:
            self.misses += 1
            self._send(build_response(data, qend, rcode=3), addr)
            return
        self.hits += 1
        record = {
            "protocol": "dns",
            "method": "DNS",
            "path": qname,
            "qname": qname,
            "qtype": qtype,
            "headers": {},
            "body": "",
            "source_ip": addr[0],
        }
        asyncio.create_task(self._record(token, record))
        self._send(build_response(data, qend, answer_ip=self.answer_ip), addr)

    def _send(self, payload: bytes, addr: tuple[str, int]) -> None:
        if self.transport is None:
            return
        try:
            self.transport.sendto(payload, addr)  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001 对端已关就是丢包
            pass

    async def _record(self, token: str, record: dict[str, Any]) -> None:
        try:
            stored = await self.store.add_callback(token, record)
            if stored is None:
                logger.debug("OOB dns: unknown/expired token %s", token)
        except Exception:  # noqa: BLE001
            logger.exception("OOB dns: record failed token=%s", token)


async def ensure_dns_server(store: OobStore | None = None) -> dict[str, Any]:
    """启动 DNS 监听（幂等）。失败不阻断服务启动，由 /api/internal/v1/oob/health 暴露。"""
    global _server
    if os.getenv("OOB_DNS_ENABLED", "1") in ("0", "false", "False"):
        return {"ok": False, "reason": "disabled"}
    if _server is not None:
        return {"ok": True, "reused": True, "port": int(os.getenv("OOB_DNS_PORT", "5353"))}
    port = int(os.getenv("OOB_DNS_PORT", "5353"))
    answer_ip = os.getenv("OOB_DNS_ANSWER", "127.0.0.1")
    loop = asyncio.get_running_loop()
    try:
        transport, _protocol = await loop.create_datagram_endpoint(
            lambda: OobDnsProtocol(store or get_store(), answer_ip=answer_ip),
            local_addr=("0.0.0.0", port),
        )
    except Exception as exc:  # noqa: BLE001 端口占用/权限问题：记录但不阻塞
        logger.warning("OOB dns server bind failed on %s: %s", port, exc)
        return {"ok": False, "reason": str(exc), "port": port}
    _server = (loop, transport)
    logger.info("OOB dns server listening on 0.0.0.0:%s (domain=%s)", port,
                os.getenv("OOB_DOMAIN", "oob.local"))
    return {"ok": True, "port": port}


async def stop_dns_server() -> None:
    global _server
    if _server is None:
        return
    _loop, transport = _server
    try:
        transport.close()
    except Exception:  # noqa: BLE001
        pass
    _server = None
