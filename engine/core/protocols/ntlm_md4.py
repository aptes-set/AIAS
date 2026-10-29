"""纯 Python MD4（RFC 1320），用于 NTLM 的 NTOWFv1。

hashlib 在部分 OpenSSL 构建里不提供 md4，这里自带一份，保证离线镜像可用。
"""
from __future__ import annotations

import struct


def _left_rotate(x: int, n: int) -> int:
    x &= 0xFFFFFFFF
    return ((x << n) | (x >> (32 - n))) & 0xFFFFFFFF


def md4(data: bytes) -> bytes:
    msg = bytearray(data)
    bit_len = (len(data) * 8) & 0xFFFFFFFFFFFFFFFF
    msg.append(0x80)
    while len(msg) % 64 != 56:
        msg.append(0)
    msg += struct.pack("<Q", bit_len)

    a, b, c, d = 0x67452301, 0xEFCDAB89, 0x98BADCFE, 0x10325476

    for offset in range(0, len(msg), 64):
        x = list(struct.unpack("<16I", msg[offset:offset + 64]))
        aa, bb, cc, dd = a, b, c, d

        # round 1
        for i in range(16):
            k = i
            s = [3, 7, 11, 19][i % 4]
            f = (b & c) | (~b & d)
            a = _left_rotate(a + f + x[k], s)
            a, b, c, d = d, a, b, c

        # round 2
        for i in range(16):
            k = (i % 4) * 4 + i // 4
            s = [3, 5, 9, 13][i % 4]
            f = (b & c) | (b & d) | (c & d)
            a = _left_rotate(a + f + x[k] + 0x5A827999, s)
            a, b, c, d = d, a, b, c

        # round 3
        order = [0, 8, 4, 12, 2, 10, 6, 14, 1, 9, 5, 13, 3, 11, 7, 15]
        for i in range(16):
            k = order[i]
            s = [3, 9, 11, 15][i % 4]
            f = b ^ c ^ d
            a = _left_rotate(a + f + x[k] + 0x6ED9EBA1, s)
            a, b, c, d = d, a, b, c

        a = (a + aa) & 0xFFFFFFFF
        b = (b + bb) & 0xFFFFFFFF
        c = (c + cc) & 0xFFFFFFFF
        d = (d + dd) & 0xFFFFFFFF

    return struct.pack("<4I", a, b, c, d)
