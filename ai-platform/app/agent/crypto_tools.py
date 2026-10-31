"""P5 Crypto / CTF 域包工具：JWT 分析、哈希识别、Caesar/XOR 爆破、频率分析。

全部本地、确定性；爆破只在给定文本上做，不联网。
"""
from __future__ import annotations

import base64
import binascii
import json
import re
import string
from collections import Counter

_HASH_LENGTHS = {32: "md5", 40: "sha1", 56: "sha224", 64: "sha256",
                 96: "sha384", 128: "sha512"}
_FLAG = re.compile(r"(?:flag|ctf|key|sxlab)\{[^}]{1,120}\}", re.I)


def _b64json(part: str) -> dict:
    raw = part + "=" * (-len(part) % 4)
    return json.loads(base64.urlsafe_b64decode(raw))


def jwt_analyze(token: str) -> dict:
    parts = (token or "").strip().split(".")
    if len(parts) < 2:
        return {"error": "not a JWT"}
    try:
        header = _b64json(parts[0])
        payload = _b64json(parts[1])
    except (ValueError, binascii.Error, json.JSONDecodeError):
        return {"error": "invalid JWT encoding"}
    findings = []
    alg = str(header.get("alg") or "")
    if alg.lower() == "none":
        findings.append({"rule": "jwt.alg_none", "risk": "critical"})
    if not payload.get("exp"):
        findings.append({"rule": "jwt.no_exp", "risk": "medium"})
    if header.get("kid") and re.search(r"[./\\]|union|select|\.\.", str(header["kid"]), re.I):
        findings.append({"rule": "jwt.kid_injection", "risk": "high"})
    kid = str(header.get("kid") or "")
    if kid and ("http://" in kid or "https://" in kid):
        findings.append({"rule": "jwt.kid_url", "risk": "high"})
    return {"header": header, "payload": payload, "alg": alg,
            "exp": payload.get("exp"), "findings": findings}


def hash_identify(value: str) -> dict:
    text = (value or "").strip()
    if re.fullmatch(r"[A-Fa-f0-9]+", text) and len(text) in _HASH_LENGTHS:
        return {"kind": "hex", "algorithm": _HASH_LENGTHS[len(text)],
                "length": len(text), "confidence": "high"}
    if re.fullmatch(r"[A-Za-z0-9+/]+={0,2}", text):
        return {"kind": "base64-ish", "length": len(text), "confidence": "low"}
    return {"kind": "unknown", "length": len(text), "confidence": "low"}


def _caesar(text: str, shift: int) -> str:
    out = []
    for ch in text:
        if ch.isalpha():
            base = ord("A") if ch.isupper() else ord("a")
            out.append(chr((ord(ch) - base + shift) % 26 + base))
        else:
            out.append(ch)
    return "".join(out)


def caesar_bruteforce(text: str, *, top: int = 5) -> dict:
    candidates = []
    for shift in range(26):
        plain = _caesar(text, shift)
        score = 0
        if _FLAG.search(plain):
            score += 100
        score += sum(plain.lower().count(w) for w in ("the", "and", "flag", "this", "is"))
        if plain.isprintable():
            score += 1
        candidates.append({"shift": shift, "text": plain[:500], "score": score})
    candidates.sort(key=lambda c: c["score"], reverse=True)
    return {"candidates": candidates[:max(1, min(int(top), 26))]}


def _xor_score(data: bytes) -> int:
    printable = sum(1 for b in data if b in b"\n\r\t" or 32 <= b < 127)
    text = data.decode("latin-1", "ignore").lower()
    score = printable
    score += 5 * sum(text.count(w) for w in (" the ", " and ", " flag", "this", " is "))
    if _FLAG.search(text):
        score += 200
    return score


def xor_bruteforce(data: str, *, encoding: str = "hex", top: int = 5) -> dict:
    try:
        raw = bytes.fromhex(data) if encoding == "hex" else base64.b64decode(data)
    except (ValueError, binascii.Error):
        return {"error": "invalid hex/base64 input"}
    if not raw or len(raw) > 200_000:
        return {"error": "input empty or too large"}
    candidates = []
    for key in range(1, 256):
        plain = bytes(b ^ key for b in raw)
        candidates.append({"key": key, "score": _xor_score(plain),
                           "text": plain[:300].decode("latin-1", "ignore")})
    candidates.sort(key=lambda c: c["score"], reverse=True)
    return {"candidates": candidates[:max(1, min(int(top), 32))]}


def frequency_analysis(text: str) -> dict:
    letters = [ch.lower() for ch in (text or "") if ch.isalpha()]
    total = len(letters) or 1
    counts = Counter(letters)
    return {"total_letters": len(letters),
            "top": [{"letter": k, "count": v, "percent": round(v * 100 / total, 2)}
                    for k, v in counts.most_common(10)]}


CRYPTO_TOOL_SCHEMAS = [
    {"type": "function", "function": {
        "name": "jwt_analyze", "description": "Decode JWT and flag alg=none, missing exp, kid injection.",
        "parameters": {"type": "object", "properties": {"token": {"type": "string"}},
                       "required": ["token"]}}},
    {"type": "function", "function": {
        "name": "hash_identify", "description": "Identify MD5/SHA1/SHA256/SHA512 by length/charset.",
        "parameters": {"type": "object", "properties": {"value": {"type": "string"}},
                       "required": ["value"]}}},
    {"type": "function", "function": {
        "name": "caesar_bruteforce", "description": "Try all 26 Caesar shifts and rank by English/flag.",
        "parameters": {"type": "object", "properties": {
            "text": {"type": "string"}, "top": {"type": "integer"}}, "required": ["text"]}}},
    {"type": "function", "function": {
        "name": "xor_bruteforce", "description": "Single-byte XOR brute force on hex/base64 data.",
        "parameters": {"type": "object", "properties": {
            "data": {"type": "string"}, "encoding": {"type": "string", "enum": ["hex", "base64"]},
            "top": {"type": "integer"}}, "required": ["data"]}}},
    {"type": "function", "function": {
        "name": "frequency_analysis", "description": "Letter frequency for classical ciphers.",
        "parameters": {"type": "object", "properties": {"text": {"type": "string"}},
                       "required": ["text"]}}},
]

async def jwt_analyze_tool(args: dict) -> dict:
    return jwt_analyze(str(args.get("token") or ""))


async def hash_identify_tool(args: dict) -> dict:
    return hash_identify(str(args.get("value") or ""))


async def caesar_bruteforce_tool(args: dict) -> dict:
    return caesar_bruteforce(str(args.get("text") or ""), top=int(args.get("top") or 5))


async def xor_bruteforce_tool(args: dict) -> dict:
    return xor_bruteforce(str(args.get("data") or ""),
                          encoding=str(args.get("encoding") or "hex"),
                          top=int(args.get("top") or 5))


async def frequency_analysis_tool(args: dict) -> dict:
    return frequency_analysis(str(args.get("text") or ""))


CRYPTO_HANDLERS = {
    "jwt_analyze": jwt_analyze_tool,
    "hash_identify": hash_identify_tool,
    "caesar_bruteforce": caesar_bruteforce_tool,
    "xor_bruteforce": xor_bruteforce_tool,
    "frequency_analysis": frequency_analysis_tool,
}
