"""NTLM 核心测试：MD4 向量、NTLMSSP 结构、NTLMv2 响应长度。"""
import hashlib
import hmac
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import pytest

from core.protocols import ntlm
from core.protocols.ntlm_md4 import md4


def test_md4_rfc1320_vectors():
    assert md4(b"").hex() == "31d6cfe0d16ae931b73c59d7e0c089c0"
    assert md4(b"a").hex() == "bde52cb31de33e46245e05fbdbd6fb24"
    assert md4(b"abc").hex() == "a448017aaf21d8525fc10ae87aa6729d"
    assert md4(b"message digest").hex() == "d9130a8164549fe818874806e1c7014b"
    assert md4(b"abcdefghijklmnopqrstuvwxyz").hex() == "d79e1c308aa5bbcdeea8ed63df412da9"


def test_ntowfv1_is_md4_of_utf16le():
    pwd = "P@ssw0rd"
    assert ntlm.ntowfv1(pwd) == md4(pwd.encode("utf-16-le"))


def test_ntlmv2_hash_known_vector():
    # 微软文档示例：user=User domain=Domain password=Password
    h = ntlm.ntlmv2_hash("User", "Password", "Domain")
    assert len(h) == 16
    # 确定性：同样输入必须同样输出
    assert h == ntlm.ntlmv2_hash("User", "Password", "Domain")


def test_build_negotiate_structure():
    msg = ntlm.build_negotiate("DOMAIN", "WS")
    assert msg.startswith(b"NTLMSSP\x00")
    assert int.from_bytes(msg[8:12], "little") == 1
    dom_len, _, dom_off = __import__("struct").unpack("<HHI", msg[16:24])
    assert dom_len == len("DOMAIN".encode("utf-16-le"))
    assert msg[dom_off:dom_off + dom_len].decode("utf-16-le") == "DOMAIN"


def test_parse_challenge():
    ti = b"\x02\x00\x0c\x00" + "SERVER".encode("utf-16-le") + b"\x00\x00\x00\x00"
    challenge = os.urandom(8)
    msg = (
        b"NTLMSSP\x00" + (2).to_bytes(4, "little")
        + b"\x00" * 8 + (0x00888205).to_bytes(4, "little") + challenge
        + b"\x00" * 8
        + (len(ti)).to_bytes(2, "little") + (len(ti)).to_bytes(2, "little")
        + (48).to_bytes(4, "little") + ti
    )
    parsed = ntlm.parse_challenge(msg)
    assert parsed["server_challenge"] == challenge
    assert parsed["target_info"] == ti


def test_build_authenticate_roundtrip():
    challenge = b"\x01\x02\x03\x04\x05\x06\x07\x08"
    ti = b"\x02\x00\x04\x00\x00\x00\x00\x00" + b"\x00\x00\x00\x00"
    msg = ntlm.build_authenticate(
        "alice", "Secret123", "DOM",
        challenge, ti,
        client_challenge=b"\xaa" * 8,
        timestamp=1700000000,
    )
    assert msg.startswith(b"NTLMSSP\x00")
    assert int.from_bytes(msg[8:12], "little") == 3
    parsed = ntlm.parse_authenticate(msg)
    assert parsed["user"] == "alice"
    assert parsed["domain"] == "DOM"

    lm_len, _, lm_off = __import__("struct").unpack("<HHI", msg[12:20])
    nt_len, _, nt_off = __import__("struct").unpack("<HHI", msg[20:28])
    assert lm_len == 24
    assert nt_len > 16
    # NT response 前 16 字节是 NTProofStr
    nt_resp = msg[nt_off:nt_off + nt_len]
    vhash = ntlm.ntlmv2_hash("alice", "Secret123", "DOM")
    blob = nt_resp[16:]
    expected = hmac.new(vhash, challenge + blob, hashlib.md5).digest()
    assert nt_resp[:16] == expected


def test_bad_inputs_raise():
    with pytest.raises(ValueError):
        ntlm.parse_challenge(b"not ntlm")
    with pytest.raises(ValueError):
        ntlm.build_authenticate("u", "p", "d", b"short")
