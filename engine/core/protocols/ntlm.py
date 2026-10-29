"""NTLMSSP（NTLMv2）最小实现：Negotiate / Challenge 解析 / Authenticate 构造。

只用于"授权范围内的弱口令验证"：
- 不做中继、不落盘凭据；
- 单次调用只尝试一组用户名/口令，避免锁定账号（限速由调用方负责）。
"""
from __future__ import annotations

import hashlib
import hmac
import os
import struct
import time
from typing import Optional

from .ntlm_md4 import md4

SIGNATURE = b"NTLMSSP\x00"

# negotiate flags
NEGOTIATE_UNICODE = 0x00000001
NEGOTIATE_OEM = 0x00000002
REQUEST_TARGET = 0x00000004
NEGOTIATE_NTLM = 0x00000200
NEGOTIATE_ALWAYS_SIGN = 0x00008000
NEGOTIATE_EXTENDED_SESSIONSECURITY = 0x00080000
NEGOTIATE_TARGET_INFO = 0x00800000
NEGOTIATE_VERSION = 0x02000000

DEFAULT_FLAGS = (
    NEGOTIATE_UNICODE
    | NEGOTIATE_OEM
    | REQUEST_TARGET
    | NEGOTIATE_NTLM
    | NEGOTIATE_ALWAYS_SIGN
    | NEGOTIATE_EXTENDED_SESSIONSECURITY
    | NEGOTIATE_TARGET_INFO
)


def ntowfv1(password: str) -> bytes:
    return md4(password.encode("utf-16-le"))


def ntlmv2_hash(user: str, password: str, domain: str = "") -> bytes:
    ntowf = ntowfv1(password)
    identity = (user.upper() + domain).encode("utf-16-le")
    return hmac.new(ntowf, identity, hashlib.md5).digest()


def filetime(ts: Optional[float] = None) -> bytes:
    secs = int(ts if ts is not None else time.time())
    return struct.pack("<Q", (secs + 11644473600) * 10_000_000)


def _utf16(s: str) -> bytes:
    return s.encode("utf-16-le")


def _secbuf(length: int, offset: int) -> bytes:
    return struct.pack("<HHI", length, length, offset)


def build_negotiate(domain: str = "", workstation: str = "") -> bytes:
    domains = _utf16(domain)
    works = _utf16(workstation)
    base = 32
    payload = domains + works
    msg = (
        SIGNATURE
        + struct.pack("<I", 1)
        + struct.pack("<I", DEFAULT_FLAGS)
        + _secbuf(len(domains), base)
        + _secbuf(len(works), base + len(domains))
        + payload
    )
    return msg


def parse_challenge(data: bytes) -> dict:
    if not data.startswith(SIGNATURE) or struct.unpack("<I", data[8:12])[0] != 2:
        raise ValueError("不是 NTLMSSP Type2")
    flags = struct.unpack("<I", data[20:24])[0]
    server_challenge = data[24:32]
    ti_len, _, ti_off = struct.unpack("<HHI", data[40:48])
    target_info = b""
    if ti_len and ti_off + ti_len <= len(data):
        target_info = data[ti_off:ti_off + ti_len]
    return {
        "flags": flags,
        "server_challenge": server_challenge,
        "target_info": target_info,
    }


def build_authenticate(
    user: str,
    password: str,
    domain: str,
    server_challenge: bytes,
    target_info: bytes = b"",
    *,
    workstation: str = "",
    client_challenge: Optional[bytes] = None,
    timestamp: Optional[float] = None,
) -> bytes:
    if len(server_challenge) != 8:
        raise ValueError("server_challenge 必须 8 字节")

    client_challenge = client_challenge or os.urandom(8)
    blob = (
        b"\x01\x01\x00\x00"
        + b"\x00\x00\x00\x00"
        + filetime(timestamp)
        + client_challenge
        + b"\x00" * 4
        + target_info
        + b"\x00" * 4
    )
    nt_hash = ntlmv2_hash(user, password, domain)
    nt_proof = hmac.new(nt_hash, server_challenge + blob, hashlib.md5).digest()
    nt_response = nt_proof + blob
    lm_response = (
        hmac.new(nt_hash, server_challenge + client_challenge, hashlib.md5).digest()
        + client_challenge
    )

    dom = _utf16(domain)
    usr = _utf16(user)
    wks = _utf16(workstation)

    base = 64
    lm_off = base
    nt_off = lm_off + len(lm_response)
    dom_off = nt_off + len(nt_response)
    usr_off = dom_off + len(dom)
    wks_off = usr_off + len(usr)
    sk_off = wks_off + len(wks)

    msg = (
        SIGNATURE
        + struct.pack("<I", 3)
        + _secbuf(len(lm_response), lm_off)
        + _secbuf(len(nt_response), nt_off)
        + _secbuf(len(dom), dom_off)
        + _secbuf(len(usr), usr_off)
        + _secbuf(len(wks), wks_off)
        + _secbuf(0, sk_off)
        + struct.pack("<I", DEFAULT_FLAGS)
        + lm_response
        + nt_response
        + dom
        + usr
        + wks
    )
    return msg


def parse_authenticate(data: bytes) -> dict:
    """从 Type3 里读回用户名（用于自测），不打印口令。"""
    if not data.startswith(SIGNATURE) or struct.unpack("<I", data[8:12])[0] != 3:
        raise ValueError("不是 NTLMSSP Type3")
    dom_len, _, dom_off = struct.unpack("<HHI", data[28:36])
    usr_len, _, usr_off = struct.unpack("<HHI", data[36:44])
    domain = data[dom_off:dom_off + dom_len].decode("utf-16-le", errors="replace")
    user = data[usr_off:usr_off + usr_len].decode("utf-16-le", errors="replace")
    return {"domain": domain, "user": user}


def find_type2(data: bytes) -> Optional[bytes]:
    idx = data.find(SIGNATURE)
    if idx < 0:
        return None
    return data[idx:]
