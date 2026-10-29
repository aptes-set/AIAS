"""纯标准库 ASN.1 BER 编解码（SNMP/LDAP 共用）。

只实现探测需要的子集：SEQUENCE / INTEGER / OCTET STRING / NULL / OID / context-tag。
不引入 pyasn1，保证离线镜像可用。
"""
from __future__ import annotations


def encode_length(n: int) -> bytes:
    if n < 0x80:
        return bytes([n])
    body = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(body)]) + body


def tlv(tag: int, value: bytes) -> bytes:
    return bytes([tag]) + encode_length(len(value)) + value


def encode_integer(n: int, tag: int = 0x02) -> bytes:
    if n == 0:
        return tlv(tag, b"\x00")
    length = max(1, (n.bit_length() + 8) // 8)
    return tlv(tag, n.to_bytes(length, "big", signed=True))


def encode_octet_string(s: str | bytes) -> bytes:
    data = s.encode() if isinstance(s, str) else s
    return tlv(0x04, data)


def encode_null() -> bytes:
    return tlv(0x05, b"")


def encode_sequence(*items: bytes) -> bytes:
    return tlv(0x30, b"".join(items))


def encode_oid(oid: str) -> bytes:
    parts = [int(p) for p in oid.strip(".").split(".")]
    if len(parts) < 2:
        raise ValueError("OID 至少两段")
    body = bytes([parts[0] * 40 + parts[1]])
    for p in parts[2:]:
        if p < 0x80:
            body += bytes([p])
        else:
            chunks = []
            while p:
                chunks.append(p & 0x7F)
                p >>= 7
            chunks.reverse()
            body += bytes([c | 0x80 for c in chunks[:-1]] + [chunks[-1]])
    return tlv(0x06, body)


def decode_length(buf: bytes, offset: int) -> tuple[int, int]:
    first = buf[offset]
    if first < 0x80:
        return first, offset + 1
    n = first & 0x7F
    if n == 0 or offset + 1 + n > len(buf):
        raise ValueError("非法的 BER 长度")
    return int.from_bytes(buf[offset + 1: offset + 1 + n], "big"), offset + 1 + n


def read_tlv(buf: bytes, offset: int = 0) -> tuple[int, bytes, int]:
    """返回 (tag, value, next_offset)。"""
    if offset >= len(buf):
        raise ValueError("BER 越界")
    tag = buf[offset]
    length, pos = decode_length(buf, offset + 1)
    end = pos + length
    if end > len(buf):
        raise ValueError("BER 长度超出缓冲区")
    return tag, buf[pos:end], end


def iter_tlvs(buf: bytes):
    offset = 0
    while offset < len(buf):
        tag, value, offset = read_tlv(buf, offset)
        yield tag, value


def decode_integer(value: bytes) -> int:
    return int.from_bytes(value, "big", signed=True)


def decode_oid(value: bytes) -> str:
    if not value:
        return ""
    first = value[0]
    parts = [first // 40, first % 40]
    cur = 0
    for b in value[1:]:
        cur = (cur << 7) | (b & 0x7F)
        if not b & 0x80:
            parts.append(cur)
            cur = 0
    return ".".join(str(p) for p in parts)
