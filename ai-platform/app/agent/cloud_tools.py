"""P5 云/容器域包工具：S3 桶、K8s API、Registry、IaC 静态扫描。

网络工具只做只读探测；IaC 是纯文本静态扫描。所有判定都返回 findings，不自动利用。
"""
from __future__ import annotations

import re
from urllib.parse import urlparse

import httpx

from app.security.egress import EgressBlocked, check_egress

TIMEOUT = 12.0


def analyze_s3(status: int, body: str) -> dict:
    text = (body or "")[:20000]
    findings = []
    if status == 200 and "ListBucketResult" in text:
        findings.append({"rule": "s3.public_list", "risk": "high"})
        if "<Key>" in text:
            findings.append({"rule": "s3.objects_exposed", "risk": "high"})
    elif status == 403:
        findings.append({"rule": "s3.list_denied", "risk": "info"})
    elif status == 404:
        findings.append({"rule": "s3.bucket_missing", "risk": "info"})
    return {"status": status, "public_list": status == 200 and "ListBucketResult" in text,
            "findings": findings}


def analyze_k8s(responses: dict[str, int]) -> dict:
    findings = []
    if responses.get("/version") == 200:
        findings.append({"rule": "k8s.version_anonymous", "risk": "medium"})
    if responses.get("/api/v1/namespaces") == 200:
        findings.append({"rule": "k8s.namespaces_anonymous", "risk": "high"})
    if responses.get("/api/v1/pods") == 200:
        findings.append({"rule": "k8s.pods_anonymous", "risk": "critical"})
    return {"anonymous": any(code == 200 for code in responses.values()),
            "findings": findings, "responses": responses}


def analyze_registry(status: int, headers: dict | None = None) -> dict:
    low = {str(k).lower(): str(v) for k, v in (headers or {}).items()}
    findings = []
    if status == 200:
        findings.append({"rule": "registry.anonymous_catalog", "risk": "high"})
    elif status == 401 and "www-authenticate" in low:
        findings.append({"rule": "registry.auth_required", "risk": "info"})
    return {"status": status, "anonymous": status == 200, "findings": findings}


_IAC_RULES = (
    ("iac.public_read_acl", re.compile(r'acl\s*=\s*"public-read"', re.I), "high"),
    ("iac.public_write_acl", re.compile(r'acl\s*=\s*"public-read-write"', re.I), "critical"),
    ("iac.open_ingress", re.compile(r'cidr_blocks?\s*=\s*\[[^\]]*"0\.0\.0\.0/0"', re.I | re.S), "high"),
    ("iac.wildcard_principal", re.compile(r'principal\s*[:=]\s*"?\*"?', re.I), "high"),
    ("iac.wildcard_action", re.compile(r'action\s*[:=]\s*"?\*"?', re.I), "high"),
    ("iac.unencrypted_volume", re.compile(r"encrypted\s*=\s*false", re.I), "medium"),
)


def scan_iac(text: str) -> dict:
    findings = []
    for rule, pattern, risk in _IAC_RULES:
        for match in pattern.finditer(text or ""):
            line = (text or "")[:match.start()].count("\n") + 1
            findings.append({"rule": rule, "risk": risk, "line": line,
                             "evidence": match.group(0)[:120]})
    return {"findings": findings, "count": len(findings)}


async def _request(method: str, url: str, *, headers: dict | None = None,
                   verify: bool = True) -> httpx.Response:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("url must be http(s)")
    try:
        check_egress(parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80))
    except EgressBlocked as exc:
        raise PermissionError(str(exc)) from exc
    # P1-8：k8s / registry 这类内网集群常用自签名证书。verify 由调用方按需放宽，
    # 但结果里必须显式标注 tls_verified=False，不能静默“连不上就算了”。
    async with httpx.AsyncClient(trust_env=False, timeout=TIMEOUT, follow_redirects=False, verify=verify) as client:
        return await client.request(method, url, headers=headers or {})


async def s3_bucket_check(args: dict) -> dict:
    url = str(args.get("url") or "").strip()
    if not url:
        bucket = str(args.get("bucket") or "").strip()
        if not bucket:
            return {"error": "url or bucket required"}
        url = f"https://{bucket}.s3.amazonaws.com/"
    try:
        resp = await _request("GET", url)
    except (ValueError, PermissionError, httpx.HTTPError) as exc:
        return {"error": str(exc)}
    out = analyze_s3(resp.status_code, resp.text)
    out["url"] = url
    return out


async def k8s_api_check(args: dict) -> dict:
    base = str(args.get("baseUrl") or "").rstrip("/")
    if not base:
        return {"error": "baseUrl required"}
    insecure = bool(args.get("insecureTls"))
    responses: dict[str, int] = {}
    tls_verified = not insecure
    try:
        for path in ("/version", "/api/v1/namespaces", "/api/v1/pods"):
            try:
                resp = await _request("GET", base + path, verify=not insecure)
            except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
                # 自签名集群：先用校验证书探一次，失败再放宽并标记 tls_verified=False。
                if insecure or "CERTIFICATE_VERIFY_FAILED" not in str(exc):
                    raise
                tls_verified = False
                resp = await _request("GET", base + path, verify=False)
            responses[path] = resp.status_code
    except (ValueError, PermissionError, httpx.HTTPError) as exc:
        return {"error": str(exc), "responses": responses, "tls_verified": tls_verified}
    out = analyze_k8s(responses)
    out["baseUrl"] = base
    out["tls_verified"] = tls_verified
    return out


async def registry_check(args: dict) -> dict:
    base = str(args.get("baseUrl") or "").rstrip("/")
    if not base:
        return {"error": "baseUrl required"}
    try:
        resp = await _request("GET", base + "/v2/")
    except (ValueError, PermissionError, httpx.HTTPError) as exc:
        return {"error": str(exc)}
    out = analyze_registry(resp.status_code, dict(resp.headers))
    out["baseUrl"] = base
    return out


async def iac_scan(args: dict) -> dict:
    return scan_iac(str(args.get("text") or ""))


CLOUD_TOOL_SCHEMAS = [
    {"type": "function", "function": {
        "name": "s3_bucket_check",
        "description": "Check whether an S3 bucket allows anonymous listing.",
        "parameters": {"type": "object", "properties": {
            "url": {"type": "string"}, "bucket": {"type": "string"}}}}},
    {"type": "function", "function": {
        "name": "k8s_api_check",
        "description": ("Probe K8s API /version, namespaces, pods anonymously. "
                        "Self-signed clusters: retries without TLS verification and "
                        "reports tls_verified=false."),
        "parameters": {"type": "object", "properties": {
            "baseUrl": {"type": "string"},
            "insecureTls": {"type": "boolean"}},
            "required": ["baseUrl"]}}},
    {"type": "function", "function": {
        "name": "registry_check",
        "description": "Check container registry /v2/ anonymous catalog.",
        "parameters": {"type": "object", "properties": {"baseUrl": {"type": "string"}},
                       "required": ["baseUrl"]}}},
    {"type": "function", "function": {
        "name": "iac_scan",
        "description": "Static scan Terraform/CloudFormation text for public ACL, 0.0.0.0/0, wildcard principal.",
        "parameters": {"type": "object", "properties": {"text": {"type": "string"}},
                       "required": ["text"]}}},
]

CLOUD_HANDLERS = {
    "s3_bucket_check": s3_bucket_check,
    "k8s_api_check": k8s_api_check,
    "registry_check": registry_check,
    "iac_scan": iac_scan,
}
