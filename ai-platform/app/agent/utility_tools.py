"""P4 工具目录补充：15 个确定性本地工具（解码/解析/评分）。

这些工具不联网、不执行代码，用于补齐工具目录到 ≥40，并让模型少写一次性脚本。
工具名/参数遵循 OpenAI function calling schema。
"""
from __future__ import annotations

import base64
import binascii
import difflib
import hashlib
import html
import json
import re
import urllib.parse

MAX_TEXT = 100_000


def _fn(name: str, description: str, props: dict, required: list[str]) -> dict:
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": props, "required": required},
    }}


def _s(description: str) -> dict:
    return {"type": "string", "description": description}


UTILITY_TOOL_SCHEMAS = [
    _fn("decode_jwt", "Decode a JWT header/payload without verifying the signature.", {
        "token": _s("JWT string")}, ["token"]),
    _fn("decode_base64", "Decode base64/base64url text (UTF-8 when possible).", {
        "data": _s("Base64 text"), "urlsafe": {"type": "boolean", "description": "Use urlsafe alphabet"}},
        ["data"]),
    _fn("encode_base64", "Encode text as base64/base64url.", {
        "data": _s("Text to encode"), "urlsafe": {"type": "boolean", "description": "Use urlsafe alphabet"}},
        ["data"]),
    _fn("hash_text", "Hash text with md5/sha1/sha256/sha512.", {
        "text": _s("Input text"),
        "algorithm": {"type": "string", "enum": ["md5", "sha1", "sha256", "sha512"]}},
        ["text"]),
    _fn("extract_urls", "Extract http(s) URLs from text, deduplicated.", {
        "text": _s("Text to scan")}, ["text"]),
    _fn("regex_search", "Run a regex over text and return matches/groups (bounded).", {
        "pattern": _s("Python regex"), "text": _s("Text to scan"),
        "limit": {"type": "integer", "description": "Max matches (default 50)"}},
        ["pattern", "text"]),
    _fn("parse_headers", "Parse raw HTTP header lines into name/value pairs.", {
        "raw": _s("Header block")}, ["raw"]),
    _fn("diff_text", "Unified diff of two texts (bounded).", {
        "before": _s("Original text"), "after": _s("New text"),
        "context": {"type": "integer", "description": "Context lines (default 3)"}},
        ["before", "after"]),
    _fn("decode_html", "HTML-unescape entities.", {"text": _s("Escaped text")}, ["text"]),
    _fn("url_encode", "Percent-encode text.", {
        "text": _s("Text"), "safe": _s("Characters to keep (optional)")}, ["text"]),
    _fn("url_decode", "Percent-decode text.", {"text": _s("Encoded text")}, ["text"]),
    _fn("json_query", "Read a value from JSON using dot/bracket path, e.g. a.b[0].c.", {
        "data": _s("JSON text or object"), "path": _s("Path expression")}, ["data", "path"]),
    _fn("cve_normalize", "Validate and normalize a CVE id (CVE-YYYY-NNNN).", {
        "cve": _s("CVE id")}, ["cve"]),
    _fn("cvss_severity", "Map a CVSS base score (0-10) to a severity label.", {
        "score": {"type": "number", "description": "CVSS score"}}, ["score"]),
    _fn("risk_matrix", "Score likelihood x impact into a risk level.", {
        "likelihood": {"type": "string", "enum": ["low", "medium", "high"]},
        "impact": {"type": "string", "enum": ["low", "medium", "high"]}},
        ["likelihood", "impact"]),
    _fn("decode_js_strings", "Deterministically decode JS-obfuscated strings: base64/atob then optional RC4; returns readable strings and flag-like matches. Use for _0x/atob arrays before arbitrary code execution.", {
        "encoded": {"type": "array", "items": {"type": "string"},
                    "description": "Base64/atob strings from JS"},
        "key": _s("RC4 key (optional; auto-extracted from js_code when omitted)"),
        "js_code": _s("Optional full JS source; auto-extract base64 arrays and RC4 keys"),
        "mode": {"type": "string", "enum": ["auto", "base64", "rc4"],
                 "description": "auto tries base64, then RC4 when key is present"}},
        []),
    _fn("tool_search", "Search the full tool catalog by capability/name; returns matching tools. The planner can then enable their schemas.", {
        "query": _s("Capability or tool name, e.g. kubernetes, jwt, browser, ctf")},
        ["query"]),
    _fn("cve_search", "Search the local NVD/CVE database (416k CVEs) by keyword/description; returns CVSS/CWE/KEV/EPSS.", {
        "keyword": _s("CVE keyword, product, or vulnerability phrase"),
        "limit": {"type": "integer", "description": "Max results (default 20, max 100)"}},
        ["keyword"]),
    _fn("cve_get", "Get one CVE with CVSS/CWE/KEV/EPSS and CPE matches.", {
        "cve_id": _s("CVE id, e.g. CVE-2021-44228")}, ["cve_id"]),
    _fn("cpe_search", "Find CVEs by vendor/product/version via the local CPE dictionary (2.7M matches).", {
        "vendor": _s("Vendor, e.g. apache"), "product": _s("Product, e.g. log4j"),
        "version": _s("Optional target version"), "limit": {"type": "integer"}},
        ["vendor", "product"]),
    _fn("kev_lookup", "List CISA KEV entries, optionally filtered by CVE id.", {
        "cve_id": _s("Optional CVE id"), "limit": {"type": "integer"}}, []),
    _fn("epss_lookup", "Get EPSS score for a CVE.", {
        "cve_id": _s("CVE id")}, ["cve_id"]),
    _fn("web_search", "Live web search for security research (forums, advisories, blogs). Returns title/url/snippet citations; use official sources and quote them.", {
        "query": _s("Search query"), "top_k": {"type": "integer"}}, ["query"]),
    _fn("advisory_search", "Live search for vendor/GitHub/CVE advisories and mitigation.", {
        "query": _s("Product, version or CVE"), "top_k": {"type": "integer"}}, ["query"]),
    _fn("exploit_search", "Live domestic search for exploit/discussion references; does not execute anything.", {
        "query": _s("Product/version/CVE"), "top_k": {"type": "integer"}}, ["query"]),
    _fn("community_search", "Live search only on Chinese security communities (先知/安全客/FreeBuf/看雪/Gitee/CSDN); no foreign sites.", {
        "query": _s("Technical question"), "top_k": {"type": "integer"}}, ["query"]),
    _fn("tree_update", "Update the target business model / hypotheses after reading evidence. The tree drives the next tool choice.", {
        "target": {"type": "object", "description": "app_type, actors, objects, workflows, trust_boundaries, state_machine, attack_surface"},
        "hypotheses": {"type": "array", "items": {"type": "object"},
                       "description": "id, claim, dimension, status, confidence, evidence_ids"},
        "evidence_ids": {"type": "array", "items": {"type": "string"}}},
        ["target"]),
    _fn("attack_chain_build", "Build an evidence-backed attack chain from confirmed findings. Returns ordered steps, tactic/ATT&CK, gaps and next targets.", {
        "findings": {"type": "array", "items": {"type": "object"},
                     "description": "confirmed findings with vuln_type/location/title/confidence"},
        "target": _s("Optional target URL")}, ["findings"]),
]


def _b64decode(data: str, urlsafe: bool = False) -> bytes:
    raw = data.strip()
    raw += "=" * (-len(raw) % 4)
    fn = base64.urlsafe_b64decode if urlsafe else base64.b64decode
    return fn(raw)


async def decode_jwt(args: dict) -> dict:
    token = str(args.get("token") or "").strip()
    parts = token.split(".")
    if len(parts) < 2:
        return {"error": "not a JWT (expected header.payload.signature)"}
    try:
        header = json.loads(_b64decode(parts[0], True))
        payload = json.loads(_b64decode(parts[1], True))
    except (ValueError, binascii.Error, json.JSONDecodeError):
        return {"error": "invalid JWT encoding"}
    return {"ok": True, "header": header, "payload": payload,
            "signature_present": len(parts) > 2}


async def decode_base64(args: dict) -> dict:
    try:
        raw = _b64decode(str(args.get("data") or ""), bool(args.get("urlsafe")))
    except (ValueError, binascii.Error):
        return {"error": "invalid base64"}
    try:
        return {"ok": True, "text": raw.decode("utf-8")}
    except UnicodeDecodeError:
        return {"ok": True, "hex": raw.hex(), "text": ""}


async def encode_base64(args: dict) -> dict:
    raw = str(args.get("data") or "").encode("utf-8")
    text = (base64.urlsafe_b64encode(raw) if args.get("urlsafe")
            else base64.b64encode(raw)).decode("ascii")
    return {"ok": True, "text": text}


async def hash_text(args: dict) -> dict:
    algorithm = str(args.get("algorithm") or "sha256").lower()
    if algorithm not in ("md5", "sha1", "sha256", "sha512"):
        return {"error": "unsupported algorithm"}
    digest = hashlib.new(algorithm, str(args.get("text") or "").encode("utf-8")).hexdigest()
    return {"ok": True, "algorithm": algorithm, "hex": digest}


async def extract_urls(args: dict) -> dict:
    text = str(args.get("text") or "")[:MAX_TEXT]
    urls = sorted(set(re.findall(r"https?://[^\s\"'<>]+", text)))
    return {"ok": True, "urls": urls[:200], "count": len(urls)}


async def regex_search(args: dict) -> dict:
    try:
        pattern = re.compile(str(args.get("pattern") or ""), re.I | re.M)
    except re.error as exc:
        return {"error": f"invalid regex: {exc}"}
    limit = max(1, min(int(args.get("limit") or 50), 200))
    matches = []
    for match in pattern.finditer(str(args.get("text") or "")[:MAX_TEXT]):
        matches.append({"match": match.group(0)[:500],
                        "groups": list(match.groups())[:20],
                        "start": match.start()})
        if len(matches) >= limit:
            break
    return {"ok": True, "matches": matches, "count": len(matches)}


async def parse_headers(args: dict) -> dict:
    headers = []
    for line in str(args.get("raw") or "").splitlines():
        line = line.strip()
        if not line or line.startswith(("HTTP/", "GET ", "POST ", "PUT ", "DELETE ")):
            continue
        if ":" not in line:
            continue
        name, value = line.split(":", 1)
        headers.append({"name": name.strip(), "value": value.strip()})
    return {"ok": True, "headers": headers}


async def diff_text(args: dict) -> dict:
    before = str(args.get("before") or "").splitlines()
    after = str(args.get("after") or "").splitlines()
    context = max(1, min(int(args.get("context") or 3), 20))
    lines = list(difflib.unified_diff(before, after, lineterm="", n=context))
    return {"ok": True, "diff": "\n".join(lines[:2000])}


async def decode_html(args: dict) -> dict:
    return {"ok": True, "text": html.unescape(str(args.get("text") or ""))}


async def url_encode(args: dict) -> dict:
    return {"ok": True, "text": urllib.parse.quote(
        str(args.get("text") or ""), safe=str(args.get("safe") or ""))}


async def url_decode(args: dict) -> dict:
    return {"ok": True, "text": urllib.parse.unquote(str(args.get("text") or ""))}


def _path_tokens(path: str) -> list[str]:
    tokens = re.findall(r"[^.\[\]]+|\[\d+\]", path)
    return [t[1:-1] if t.startswith("[") and t.endswith("]") else t for t in tokens]


async def json_query(args: dict) -> dict:
    data = args.get("data")
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except json.JSONDecodeError as exc:
            return {"error": f"invalid json: {exc}"}
    tokens = [t for t in _path_tokens(str(args.get("path") or "")) if t]
    node = data
    for token in tokens:
        if token.isdigit():
            index = int(token)
            if not isinstance(node, list) or index >= len(node):
                return {"error": f"index out of range: {token}"}
            node = node[index]
        else:
            if not isinstance(node, dict) or token not in node:
                return {"error": f"key not found: {token}"}
            node = node[token]
    return {"ok": True, "value": node}


async def cve_normalize(args: dict) -> dict:
    value = str(args.get("cve") or "").strip().upper()
    match = re.fullmatch(r"CVE-(\d{4})-(\d{4,})", value)
    if not match:
        return {"ok": False, "valid": False, "value": value}
    return {"ok": True, "valid": True, "value": value,
            "year": int(match.group(1)), "sequence": int(match.group(2))}


async def cvss_severity(args: dict) -> dict:
    try:
        score = float(args.get("score"))
    except (TypeError, ValueError):
        return {"error": "score must be numeric"}
    if not 0 <= score <= 10:
        return {"error": "score must be between 0 and 10"}
    label = ("none" if score == 0 else "low" if score < 4 else
             "medium" if score < 7 else "high" if score < 9 else "critical")
    return {"ok": True, "score": score, "severity": label}


async def risk_matrix(args: dict) -> dict:
    levels = {"low": 1, "medium": 2, "high": 3}
    likelihood = levels.get(str(args.get("likelihood") or "").lower())
    impact = levels.get(str(args.get("impact") or "").lower())
    if not likelihood or not impact:
        return {"error": "likelihood/impact must be low|medium|high"}
    score = likelihood * impact
    level = "low" if score <= 2 else "medium" if score <= 4 else "high" if score <= 6 else "critical"
    return {"ok": True, "score": score, "level": level}


def _rc4_chars(text: str, key: str) -> str:
    """Match JS charCodeAt RC4, not UTF-8 byte RC4."""
    data = [ord(c) for c in text]
    k = key.encode("utf-8")
    if not k:
        return text
    s = list(range(256))
    j = 0
    for i in range(256):
        j = (j + s[i] + k[i % len(k)]) % 256
        s[i], s[j] = s[j], s[i]
    i = j = 0
    out = []
    for ch in data:
        i = (i + 1) % 256
        j = (j + s[i]) % 256
        s[i], s[j] = s[j], s[i]
        out.append(ch ^ s[(s[i] + s[j]) % 256])
    if all(0 <= x <= 255 for x in out):
        return bytes(out).decode("utf-8", "replace")
    return "".join(chr(x) for x in out)


async def decode_js_strings(args: dict) -> dict:
    encoded = args.get("encoded") or []
    if not isinstance(encoded, list):
        return {"error": "encoded must be a list"}
    key = str(args.get("key") or "")
    mode = str(args.get("mode") or "auto")
    js_code = str(args.get("js_code") or "")
    keys = [key] if key else []
    if js_code:
        # 从 _0x...('0x1','dhCd') 这种 decoder 调用中提取 RC4 key
        keys += re.findall(
            r"_0x[0-9a-fA-F]+\(\s*['\"]0x[0-9a-fA-F]+['\"]\s*,\s*['\"]([^'\"]+)['\"]\s*\)",
            js_code,
        )
        encoded = re.findall(r"['\"]([A-Za-z0-9+/]{16,}={0,2})['\"]", js_code)
    keys = list(dict.fromkeys(k for k in keys if k))[:30]
    results = []
    for item in encoded[:80]:
        if not isinstance(item, str):
            continue
        try:
            raw = _b64decode(item)
            text = raw.decode("utf-8", "ignore")
        except (ValueError, binascii.Error, UnicodeDecodeError):
            continue
        variants = [text]
        for k in keys:
            if mode in ("auto", "rc4"):
                variants.append(_rc4_chars(text, k))
                # 一些 JS 实现先 percent-decode，再 RC4
                variants.append(_rc4_chars(urllib.parse.unquote(text), k))
        for decoded in dict.fromkeys(variants):
            if not decoded:
                continue
            from app.agent.flags import extract_flags

            if extract_flags(decoded) or any(
                    s in decoded.lower() for s in ("coin", "score", "flag", "password", "secret")):
                results.append({"input": item[:80], "decoded": decoded[:4000]})
    from app.agent.flags import extract_flags

    joined = "".join(r["decoded"].strip("\n\r ") for r in results)
    flags = extract_flags("\n".join(r["decoded"] for r in results) + "\n" + joined)
    # 分段 flag：前缀可能不是 DASCTF/FLAG/CTF，不能写死品牌。
    prefixes = []
    suffixes = []
    for r in results:
        decoded = r["decoded"]
        prefixes += re.findall(r"(?i)([A-Za-z][A-Za-z0-9_]{1,31}\{[A-Za-z0-9_]+)$", decoded)
        suffixes += re.findall(r"(?i)([A-Za-z0-9_]{4,}\})", decoded)
    for prefix in prefixes:
        for suffix in suffixes:
            candidate = prefix + suffix
            if extract_flags(candidate):
                flags.append(candidate)
    flags = list(dict.fromkeys(flags))
    return {"ok": True, "keys": keys, "results": results, "flags": flags}


async def tool_search(args: dict) -> dict:
    query = str(args.get("query") or "").strip().lower()
    if not query:
        return {"error": "query required"}
    try:
        from app.agent.manifest import search_manifests

        manifests = search_manifests(query, limit=40)
        if manifests:
            return {"ok": True, "query": query, "tools": manifests,
                    "count": len(manifests)}
    except Exception:  # noqa: BLE001
        pass
    from app.agent.tools import ALL_TOOLS
    try:
        from app.runtime.agent_registry import get_agent_registry

        disabled = get_agent_registry().disabled_tools()
    except Exception:  # noqa: BLE001 - 管理面故障不阻塞旧搜索
        disabled = set()
    from app.agent.manifest import manifest_for

    hits = []
    for schema in ALL_TOOLS:
        fn = schema.get("function") or {}
        name = str(fn.get("name") or "")
        desc = str(fn.get("description") or "")
        if name in disabled:
            continue
        if not manifest_for(name):
            continue
        if query in name.lower() or query in desc.lower():
            hits.append({"name": name, "description": desc[:300]})
    return {"ok": True, "query": query, "tools": hits[:40], "count": len(hits)}


def _cve_store():
    from app.cve import CveStore

    return CveStore()


async def cve_search(args: dict) -> dict:
    try:
        store = _cve_store()
        if not store.available:
            return {"error": "CVE database unavailable", "available": False}
        rows = store.search(str(args.get("keyword") or ""),
                            min(int(args.get("limit") or 20), 100))
        return {"ok": True, "count": len(rows), "results": rows,
                "source": "local-nvd-cve"}
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {exc}"}


async def cve_get(args: dict) -> dict:
    try:
        store = _cve_store()
        row = store.get(str(args.get("cve_id") or ""))
        if not row:
            return {"ok": True, "found": False, "cve_id": args.get("cve_id")}
        return {"ok": True, "found": True, "result": row, "source": "local-nvd-cve"}
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {exc}"}


async def cpe_search(args: dict) -> dict:
    try:
        from app.cve import Fingerprint, match_fingerprints

        store = _cve_store()
        vendor = str(args.get("vendor") or "")
        product = str(args.get("product") or "")
        version = str(args.get("version") or "")
        if version:
            result = match_fingerprints(
                store, [Fingerprint(vendor=vendor, product=product, version=version)],
                limit=min(int(args.get("limit") or 50), 200),
            )
            return {"ok": True, **result, "source": "local-nvd-cpe"}
        rows = store.candidates(vendor, product, limit=min(int(args.get("limit") or 50), 200))
        return {"ok": True, "count": len(rows), "candidates": rows,
                "source": "local-nvd-cpe"}
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {exc}"}


async def kev_lookup(args: dict) -> dict:
    try:
        store = _cve_store()
        cve_id = str(args.get("cve_id") or "").strip()
        if cve_id:
            row = store.get(cve_id)
            return {"ok": True, "kev": bool(row and row.get("kev")), "result": row}
        rows = store.kev_only(limit=min(int(args.get("limit") or 100), 500))
        return {"ok": True, "count": len(rows), "results": rows}
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {exc}"}


async def epss_lookup(args: dict) -> dict:
    try:
        store = _cve_store()
        row = store.get(str(args.get("cve_id") or ""))
        if not row:
            return {"ok": True, "found": False}
        return {"ok": True, "found": True, "cve_id": row.get("cve_id"),
                "epss": row.get("epss"), "kev": bool(row.get("kev")),
                "cvss": row.get("cvss_score")}
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {exc}"}


async def _domestic_search(query: str, top_k: int, *, sites: list[str] | None = None) -> dict:
    """Domestic-only search connector (Baidu/Sogou).

    No DuckDuckGo/Google/GitHub. Community research is restricted to
    Chinese security/community domains by the caller.
    """
    import time
    import httpx

    if not query.strip():
        return {"error": "query required"}
    q = query.strip()
    if sites:
        q = " OR ".join(f"site:{s} {q}" for s in sites[:6])
    headers = {"User-Agent": "Mozilla/5.0 (compatible; AIAS domestic research)"}
    endpoints = [
        ("baidu", "https://www.baidu.com/s", {"wd": q}),
        ("sogou", "https://www.sogou.com/web", {"query": q}),
    ]
    for source, url, params in endpoints:
        try:
            async with httpx.AsyncClient(trust_env=False, timeout=20.0, follow_redirects=True,
                                         headers=headers) as client:
                resp = await client.get(url, params=params)
            if resp.status_code >= 400:
                continue
            htmlbody = resp.text
        except Exception:
            continue
        # 百度/搜狗结果页的通用标题链接（不依赖国外站点私有 class）
        links = re.findall(
            r'<h3[^>]*>.*?<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>',
            htmlbody, flags=re.I | re.S,
        )
        out = []
        for raw_url, title in links[:max(1, min(top_k, 20))]:
            title = re.sub(r"<[^>]+>", "", html.unescape(title)).strip()
            clean_url = html.unescape(raw_url)
            if clean_url.startswith("/"):
                clean_url = ("https://www.sogou.com" + clean_url
                             if source == "sogou" else "https://www.baidu.com" + clean_url)
            out.append({
                "title": title[:300],
                "url": clean_url,
                "snippet": "",
                "source": source,
                "fetched_at": time.time(),
            })
        if out:
            return {"ok": True, "query": query, "count": len(out),
                    "results": out, "refused": False,
                    "scope": "domestic-only"}
    return {"ok": True, "query": query, "count": 0, "results": [],
            "refused": True, "scope": "domestic-only",
            "note": "Baidu/Sogou unreachable or no results"}


async def web_search(args: dict) -> dict:
    try:
        return await _domestic_search(str(args.get("query") or ""),
                                      int(args.get("top_k") or 8))
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {exc}"}


async def advisory_search(args: dict) -> dict:
    q = str(args.get("query") or "")
    return await _domestic_search(f"{q} 安全公告 漏洞 修复",
                                  int(args.get("top_k") or 8))


async def exploit_search(args: dict) -> dict:
    q = str(args.get("query") or "")
    return await _domestic_search(f"{q} 漏洞 分析 利用 复现",
                                  int(args.get("top_k") or 8))


async def community_search(args: dict) -> dict:
    q = str(args.get("query") or "")
    sites = [
        "xz.aliyun.com", "www.anquanke.com", "www.freebuf.com",
        "bbs.kanxue.com", "gitee.com", "blog.csdn.net",
    ]
    return await _domestic_search(q, int(args.get("top_k") or 8), sites=sites)


async def tree_update(args: dict) -> dict:
    target = args.get("target") if isinstance(args.get("target"), dict) else {}
    hypotheses = args.get("hypotheses") if isinstance(args.get("hypotheses"), list) else []
    return {"ok": True, "target": target,
            "hypotheses": [h for h in hypotheses if isinstance(h, dict)][:30],
            "evidence_ids": args.get("evidence_ids") or []}


async def attack_chain_build(args: dict) -> dict:
    """P12-D：用机制库把已确认的发现串成攻击链（不再 import 旧 app.agents 栈）。

    硬门槛：finding 必须是 confirmed 且带 evidence_ids，否则拒绝构建——
    报告里的攻击链不能建立在“疑似”上。
    """
    try:
        from app.mechanisms.catalog import load_catalog
        from app.mechanisms.chain import build_chain

        findings = args.get("findings")
        if not isinstance(findings, list):
            return {"error": "findings must be a list"}
        mechanisms = load_catalog(args.get("catalog_path"))
        result = build_chain(findings, mechanisms, target=str(args.get("target") or ""))
        if not result.get("ok"):
            return {
                "ok": False,
                "error": result.get("error"),
                "reason": result.get("reason"),
                "rejected": result.get("rejected") or [],
                "chain": result.get("chain") or {},
            }
        return {"ok": True, "chain": result["chain"],
                "rejected": result.get("rejected") or [],
                "next_targets": result.get("next_targets") or []}
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {exc}"}


UTILITY_HANDLERS = {
    "decode_jwt": decode_jwt, "decode_base64": decode_base64,
    "encode_base64": encode_base64, "hash_text": hash_text,
    "extract_urls": extract_urls, "regex_search": regex_search,
    "parse_headers": parse_headers, "diff_text": diff_text,
    "decode_html": decode_html, "url_encode": url_encode,
    "url_decode": url_decode, "json_query": json_query,
    "cve_normalize": cve_normalize, "cvss_severity": cvss_severity,
    "risk_matrix": risk_matrix, "decode_js_strings": decode_js_strings,
    "tool_search": tool_search,
    "cve_search": cve_search, "cve_get": cve_get, "cpe_search": cpe_search,
    "kev_lookup": kev_lookup, "epss_lookup": epss_lookup,
    "web_search": web_search, "advisory_search": advisory_search,
    "exploit_search": exploit_search, "community_search": community_search,
    "tree_update": tree_update,
    "attack_chain_build": attack_chain_build,
}


async def dispatch(name: str, args: dict) -> dict:
    handler = UTILITY_HANDLERS.get(name)
    if handler is None:
        return {"error": f"unknown utility tool: {name}"}
    return await handler(args or {})
