"""P5 Crypto/CTF 域：JWT/哈希/Caesar/XOR/频率。"""
from __future__ import annotations

import base64
import json

from app.agent.crypto_tools import (
    caesar_bruteforce,
    frequency_analysis,
    hash_identify,
    jwt_analyze,
    xor_bruteforce,
)
from app.agent.executor import TOOL_NAMES


def _jwt(header: dict, payload: dict) -> str:
    enc = lambda obj: base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")
    return f"{enc(header)}.{enc(payload)}.sig"


def test_jwt_findings():
    out = jwt_analyze(_jwt({"alg": "none", "kid": "../../etc/passwd"},
                           {"sub": "admin", "exp": 1}))
    rules = {f["rule"] for f in out["findings"]}
    assert {"jwt.alg_none", "jwt.kid_injection"} <= rules
    assert out["payload"]["sub"] == "admin"


def test_hash_identify():
    assert hash_identify("d41d8cd98f00b204e9800998ecf8427e")["algorithm"] == "md5"
    assert hash_identify("a" * 64)["algorithm"] == "sha256"
    assert hash_identify("not-a-hash")["kind"] == "unknown"


def test_caesar_finds_flag():
    encoded = "iodj{ghpr}"  # flag{demo} shifted by 3
    out = caesar_bruteforce(encoded)
    assert any("flag{demo}" in c["text"] for c in out["candidates"][:3])


def test_xor_bruteforce_finds_single_byte_key():
    plain = b"flag{demo} this is xor"
    data = bytes(b ^ 0x42 for b in plain).hex()
    out = xor_bruteforce(data)
    assert out["candidates"][0]["key"] == 0x42
    assert "flag{demo}" in out["candidates"][0]["text"]


def test_frequency_and_registration():
    freq = frequency_analysis("aaaa bbbb c")
    assert freq["top"][0]["letter"] == "a"
    assert {"jwt_analyze", "hash_identify", "caesar_bruteforce",
            "xor_bruteforce", "frequency_analysis"} <= TOOL_NAMES
