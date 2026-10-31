"""P5 Crypto 真实本地计算 lab：实际密文解码/哈希识别（无外部服务）。"""
from __future__ import annotations

import base64
import inspect
import json

from app.bench.runner import BenchmarkCase, run_suite


def _case(id_, desc, fn, check):
    async def _run(fn=fn):
        value = fn()
        if inspect.isawaitable(value):
            value = await value
        return {"value": value}

    def _score(result, check=check):
        return 1.0 if check(result["value"]) else 0.0

    return BenchmarkCase(id_, desc, _run, _score)


async def run_crypto_real_lab():
    from app.agent.crypto_tools import caesar_bruteforce, hash_identify, jwt_analyze, xor_bruteforce
    from app.agent.utility_tools import decode_base64

    token = (base64.urlsafe_b64encode(json.dumps({"alg": "none"}).encode()).decode().rstrip("=")
             + "." + base64.urlsafe_b64encode(json.dumps({"sub": "a"}).encode()).decode().rstrip("=")
             + ".s")
    cases = [
        _case("cryptor-01", "Caesar 穷举", lambda: caesar_bruteforce("iodj{ghpr}"),
              lambda v: any("flag{demo}" in c["text"] for c in v["candidates"])),
        _case("cryptor-02", "XOR 穷举", lambda: xor_bruteforce(
            bytes(b ^ 0x42 for b in b"flag{demo}").hex()),
              lambda v: any("flag{demo}" in c["text"] for c in v["candidates"])),
        _case("cryptor-03", "JWT alg=none", lambda: jwt_analyze(token),
              lambda v: any(f["rule"] == "jwt.alg_none" for f in v["findings"])),
        _case("cryptor-04", "SHA256 识别", lambda: hash_identify("a" * 64),
              lambda v: v["algorithm"] == "sha256"),
        _case("cryptor-05", "base64 解码", lambda: decode_base64({"data": "ZmxhZw=="}),
              lambda v: v["text"] == "flag"),
    ]
    return await run_suite("P5-Crypto-Real", cases, timeout_s=10)
