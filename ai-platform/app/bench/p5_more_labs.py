"""P5 其余域包的离线检查（API/Container/Social/Privacy/Ops/CTF）。

每条域 5 个固定样本检查，用于验证域工具/解析器可用；不替代真实靶场。
"""
from __future__ import annotations

import base64
import json

from app.agent.cloud_tools import analyze_k8s, analyze_registry, scan_iac
from app.agent.crypto_tools import caesar_bruteforce, hash_identify, jwt_analyze, xor_bruteforce
from app.agent.forensics_tools import ioc_extract
from app.agent.utility_tools import (
    decode_base64, decode_html, decode_jwt, diff_text, extract_urls, hash_text,
    json_query, regex_search, url_encode,
)
from app.bench.runner import BenchmarkCase, run_suite
from app.security.redact import redact_obj, redact_text


def _case(id_, desc, fn, check):
    async def _run(fn=fn):
        value = fn()
        if hasattr(value, "__await__"):
            value = await value
        return {"value": value}

    def _score(result, check=check):
        return 1.0 if check(result["value"]) else 0.0

    return BenchmarkCase(id_, desc, _run, _score)


def api_cases():
    token = (base64.urlsafe_b64encode(json.dumps({"alg": "HS256"}).encode()).decode().rstrip("=")
             + "." + base64.urlsafe_b64encode(json.dumps({"sub": "u1"}).encode()).decode().rstrip("=")
             + ".s")
    return [
        _case("api-01", "JSON 查询", lambda: json_query({"data": '{"a":{"b":7}}', "path": "a.b"}),
              lambda v: v.get("value") == 7),
        _case("api-02", "JWT 解码", lambda: decode_jwt({"token": token}),
              lambda v: v.get("payload", {}).get("sub") == "u1"),
        _case("api-03", "正则匹配", lambda: regex_search({"pattern": r"id=(\d+)", "text": "id=7"}),
              lambda v: v["matches"][0]["groups"] == ["7"]),
        _case("api-04", "URL 编码", lambda: url_encode({"text": "a b"}),
              lambda v: v.get("text") == "a%20b"),
        _case("api-05", "哈希", lambda: hash_text({"text": "a", "algorithm": "sha256"}),
              lambda v: v.get("hex", "").startswith("ca978112")),
    ]


def container_cases():
    return [
        _case("ctr-01", "Registry 匿名", lambda: analyze_registry(200),
              lambda v: v["anonymous"] is True),
        _case("ctr-02", "K8s 匿名", lambda: analyze_k8s({"/version": 200}),
              lambda v: v["anonymous"] is True),
        _case("ctr-03", "IaC 公开 ACL", lambda: scan_iac('acl = "public-read"'),
              lambda v: any(f["rule"] == "iac.public_read_acl" for f in v["findings"])),
        _case("ctr-04", "IaC 干净", lambda: scan_iac('acl = "private"'),
              lambda v: v["count"] == 0),
        _case("ctr-05", "S3 私有", lambda: __import__(
            "app.agent.cloud_tools", fromlist=["analyze_s3"]).analyze_s3(403, "denied"),
              lambda v: v["public_list"] is False),
    ]


def social_cases():
    return [
        _case("soc-01", "IOC IP/URL", lambda: ioc_extract("1.2.3.4 https://x.test/a"),
              lambda v: "1.2.3.4" in v["ips"] and "https://x.test/a" in v["urls"]),
        _case("soc-02", "提取 URL", lambda: extract_urls({"text": "see https://a.test"}),
              lambda v: v["urls"] == ["https://a.test"]),
        _case("soc-03", "HTML 解码", lambda: decode_html({"text": "a&amp;b"}),
              lambda v: v["text"] == "a&b"),
        _case("soc-04", "URL 编码", lambda: url_encode({"text": "a&b"}),
              lambda v: v["text"] == "a%26b"),
        _case("soc-05", "正则", lambda: regex_search({"pattern": "admin", "text": "admin"}),
              lambda v: v["count"] == 1),
    ]


def privacy_cases():
    return [
        _case("prv-01", "敏感键脱敏", lambda: redact_obj({"password": "P@ss"}),
              lambda v: v["password"] == "***"),
        _case("prv-02", "文本脱敏", lambda: redact_text('{"token":"abc"}'),
              lambda v: "***" in v),
        _case("prv-03", "IOC 提取", lambda: ioc_extract("user@corp.test"),
              lambda v: "corp.test" in v["domains"]),
        _case("prv-04", "哈希识别", lambda: hash_identify("a" * 64),
              lambda v: v["algorithm"] == "sha256"),
        _case("prv-05", "正则", lambda: regex_search({"pattern": r"\d{3}", "text": "123"}),
              lambda v: v["count"] == 1),
    ]


def ops_cases():
    return [
        _case("ops-01", "IaC 开放入站", lambda: scan_iac('cidr_blocks = ["0.0.0.0/0"]'),
              lambda v: any(f["rule"] == "iac.open_ingress" for f in v["findings"])),
        _case("ops-02", "哈希", lambda: hash_text({"text": "a", "algorithm": "sha1"}),
              lambda v: len(v["hex"]) == 40),
        _case("ops-03", "diff", lambda: diff_text({"before": "a", "after": "b"}),
              lambda v: "-a" in v["diff"] and "+b" in v["diff"]),
        _case("ops-04", "JSON", lambda: json_query({"data": '{"x":1}', "path": "x"}),
              lambda v: v["value"] == 1),
        _case("ops-05", "base64", lambda: decode_base64({"data": "aGVsbG8="}),
              lambda v: v["text"] == "hello"),
    ]


def ctf_cases():
    return [
        _case("ctf-01", "Caesar", lambda: caesar_bruteforce("iodj{ghpr}"),
              lambda v: any("flag{demo}" in c["text"] for c in v["candidates"])),
        _case("ctf-02", "XOR", lambda: xor_bruteforce(
            bytes(b ^ 0x42 for b in b"flag{demo}").hex()),
              lambda v: "flag{demo}" in v["candidates"][0]["text"]),
        _case("ctf-03", "JWT alg=none", lambda: jwt_analyze(
            base64.urlsafe_b64encode(json.dumps({"alg": "none"}).encode()).decode().rstrip("=")
            + "." + base64.urlsafe_b64encode(json.dumps({"sub": "a"}).encode()).decode().rstrip("=")
            + ".s"),
              lambda v: any(f["rule"] == "jwt.alg_none" for f in v["findings"])),
        _case("ctf-04", "MD5 识别", lambda: hash_identify("a" * 32),
              lambda v: v["algorithm"] == "md5"),
        _case("ctf-05", "base64", lambda: decode_base64({"data": "ZmxhZw=="}),
              lambda v: v["text"] == "flag"),
    ]


async def run_more_p5_labs():
    return {
        "API": await run_suite("P5-API", api_cases()),
        "Container": await run_suite("P5-Container", container_cases()),
        "Social": await run_suite("P5-Social", social_cases()),
        "Privacy": await run_suite("P5-Privacy", privacy_cases()),
        "Ops": await run_suite("P5-Ops", ops_cases()),
        "CTF": await run_suite("P5-CTF", ctf_cases()),
    }
