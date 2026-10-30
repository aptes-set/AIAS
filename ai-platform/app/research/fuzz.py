"""Deterministic mutation grammar and budgeted probe planning.

The mutation grammar encodes *what a class of bug needs as input*, not a list of
CTF payloads.  Each mutation carries the family it belongs to and the signal the
oracle should watch for, so a discovered anomaly can be explained.

All payloads are non-destructive: read-only command probes (``id``), loopback /
metadata URLs for SSRF detection, path reads of well-known files, sleep-based
blind probes with short delays.  The campaign layer still requires an allowlist.
"""
from __future__ import annotations

import random
import re
from typing import Any, Iterable

MARKER_PREFIX = "sx9f3a"

# family -> list of (label, payload, expected_signal)
FAMILIES: dict[str, list[tuple[str, str, str]]] = {
    "sqli": [
        ("quote", "'", "error_signature"),
        ("double_quote", '"', "error_signature"),
        ("boolean_true", "1' AND '1'='1", "length_delta"),
        ("boolean_false", "1' AND '1'='2", "length_delta"),
        ("or_true", "' OR '1'='1'-- -", "auth_bypass"),
        ("union", "' UNION SELECT NULL-- -", "error_signature"),
        ("time_blind", "1' AND SLEEP(3)-- -", "timing"),
        ("stacked", "1'; SELECT 1-- -", "error_signature"),
        ("escape_backslash", "\\", "error_signature"),
    ],
    "xss": [
        ("tag", f"<{MARKER_PREFIX}>", "reflection"),
        ("script", "<script>alert(1)</script>", "reflection"),
        ("event", '"><svg/onload=alert(1)>', "reflection"),
        ("javascript_uri", "javascript:alert(1)", "reflection"),
        ("attribute_break", "' onmouseover='alert(1)", "reflection"),
    ],
    "ssti": [
        ("jinja_math", "{{7*7}}", "template_eval"),
        ("dollar_math", "${7*7}", "template_eval"),
        ("erb_math", "<%= 7*7 %>", "template_eval"),
        ("ruby_math", "#{7*7}", "template_eval"),
        ("jinja_config", "{{config}}", "template_eval"),
        ("freemarker", "<#assign x=7*7>${x}", "template_eval"),
    ],
    "command": [
        ("semicolon", ";id", "command_output"),
        ("pipe", "|id", "command_output"),
        ("subshell", "$(id)", "command_output"),
        ("backtick", "`id`", "command_output"),
        ("and", "& whoami", "command_output"),
        ("newline", "%0aid", "command_output"),
    ],
    "traversal": [
        ("unix_rel", "../../../../etc/passwd", "file_content"),
        ("unix_abs", "/etc/passwd", "file_content"),
        ("win_rel", r"..\..\..\..\windows\win.ini", "file_content"),
        ("win_abs", r"C:\Windows\win.ini", "file_content"),
        ("double_dot_slash", "....//....//etc/passwd", "file_content"),
        ("encoded", "%2e%2e%2f%2e%2e%2fetc%2fpasswd", "file_content"),
        ("null_byte", "../../../../etc/passwd%00.png", "file_content"),
    ],
    "ssrf": [
        ("loopback", "http://127.0.0.1:80/", "server_side_fetch"),
        ("metadata", "http://169.254.169.254/latest/meta-data/", "metadata_content"),
        ("ipv6_loopback", "http://[::1]/", "server_side_fetch"),
        ("decimal_ip", "http://2130706433/", "server_side_fetch"),
        ("file_scheme", "file:///etc/passwd", "file_content"),
        ("gopher", "gopher://127.0.0.1:6379/_PING", "protocol_smuggling"),
    ],
    "open_redirect": [
        ("absolute", "https://evil.example/", "redirect_external"),
        ("scheme_relative", "//evil.example/", "redirect_external"),
        ("backslash", "/\\evil.example/", "redirect_external"),
        ("scheme_confusion", "https:evil.example", "redirect_external"),
    ],
    "nosqli": [
        ("ne", '{"$ne": null}', "error_signature"),
        ("bracket", "[$ne]=1", "length_delta"),
        ("js_or", "' || '1'=='1", "length_delta"),
        ("regex", '{"$regex": "^.*"}', "length_delta"),
    ],
    "ldap": [
        ("wildcard", "*)(uid=*))(|(uid=*", "length_delta"),
        ("and", "admin)(&)", "error_signature"),
    ],
    "crlf": [
        ("header", "%0d%0aX-Injected: sx9f3a", "header_injection"),
        ("cookie", "\r\nSet-Cookie: sx9f3a=1", "header_injection"),
    ],
    "unicode": [
        ("rtl_override", "\u202e", "error_signature"),
        ("overlong_dot", "%c0%ae%c0%ae/", "file_content"),
        ("fullwidth_dot", "%uff0e%uff0e/", "file_content"),
        ("nul", "%00", "error_signature"),
    ],
    "format": [
        ("printf", "%s%s%s%n", "error_signature"),
        ("brace", "{0}{1}", "error_signature"),
        ("dollar", "${7*7}", "template_eval"),
    ],
    "boundary": [
        ("empty", "", "error_signature"),
        ("zero", "0", "length_delta"),
        ("negative", "-1", "length_delta"),
        ("int_max", "2147483647", "error_signature"),
        ("int_overflow", "2147483648", "error_signature"),
        ("big", "999999999999999999999999", "error_signature"),
        ("float_special", "1e309", "error_signature"),
        ("nan", "NaN", "error_signature"),
        ("null_literal", "null", "error_signature"),
        ("bool_literal", "true", "length_delta"),
    ],
    "type_confusion": [
        ("array", '["1"]', "error_signature"),
        ("object", '{"id":1}', "error_signature"),
        ("float", "1.5", "error_signature"),
        ("bool", "true", "length_delta"),
        ("null", "null", "error_signature"),
        ("nested", '{"$gt":""}', "length_delta"),
    ],
}


def _families_for(param: dict) -> list[str]:
    """Choose mutation families from the parameter's semantic class."""
    probes = list(param.get("probes") or [])
    semantic = param.get("semantic") or "unknown"
    vtype = param.get("value_type") or "string"
    base = {
        "identity": ["sqli", "type_confusion", "idor"],
        "file": ["traversal", "null_byte"],
        "url": ["ssrf", "open_redirect"],
        "command": ["command"],
        "template": ["ssti", "xss"],
        "query": ["sqli", "nosqli"],
        "credential": ["type_confusion", "jwt"],
        "authorization": ["mass_assignment", "type_confusion"],
        "business": ["boundary", "type_confusion"],
        "state": ["type_confusion", "business_logic"],
        "serialized": ["type_confusion", "deserialization"],
        "text": ["xss", "ssti"],
        "pagination": ["boundary"],
        "unknown": ["boundary", "error"],
    }.get(semantic, ["boundary"])
    out = [p for p in probes if p in FAMILIES] + [b for b in base if b in FAMILIES]
    if vtype in ("integer", "boolean", "json") and "type_confusion" not in out:
        out.append("type_confusion")
    if not out:
        out = ["boundary"]
    # stable unique
    seen, final = set(), []
    for f in out:
        if f not in seen:
            seen.add(f)
            final.append(f)
    return final


def build_mutations(param: dict | str, *, value_type: str = "string",
                    semantic: str = "unknown", families: Iterable[str] | None = None,
                    max_total: int = 32) -> list[dict]:
    """Return deterministic mutations for one parameter."""
    if isinstance(param, dict):
        name = param.get("name", "")
        value_type = param.get("value_type", value_type) or value_type
        semantic = param.get("semantic", semantic) or semantic
        chosen = _families_for(param)
        sample = param.get("sample", "")
    else:
        name, sample = param, ""
        chosen = [f for f in (families or ["boundary"]) if f in FAMILIES]
    if families:
        chosen = [f for f in families if f in FAMILIES] or chosen

    out: list[dict] = []
    for family in chosen:
        for label, payload, expected in FAMILIES.get(family, []):
            # numeric params still receive string encodings; the client layer
            # decides JSON vs form encoding.
            out.append({
                "family": family,
                "label": label,
                "payload": payload,
                "expected": expected,
                "param": name,
                "original": sample,
                "destructive": False,
            })
            if len(out) >= max_total:
                return out
    return out


def plan_probes(surface: dict, *, budget: int = 160, seed: int = 20261030,
                families: Iterable[str] | None = None,
                allow_methods: Iterable[str] | None = None,
                per_endpoint: int = 18) -> dict[str, Any]:
    """Turn an attack-surface inventory into a budgeted, diverse probe plan.

    The plan is *offline*: no request is sent.  It is safe to call for previews
    and for user approval before a live campaign.
    """
    allow = {m.upper() for m in (allow_methods or ["GET", "POST", "PUT", "PATCH"])}
    rng = random.Random(seed)
    endpoints = list(surface.get("endpoints") or [])
    endpoints.sort(key=lambda e: -int(e.get("score", 0)))

    buckets: list[list[dict]] = []
    baselines: list[dict] = []
    for ep in endpoints:
        if ep.get("method", "GET").upper() not in allow:
            continue
        ep_probes: list[dict] = []
        for param in ep.get("params") or []:
            muts = build_mutations(param, families=families)
            rng.shuffle(muts)
            for m in muts[:max(2, per_endpoint // max(1, len(ep.get("params") or [1])))]:
                ep_probes.append({
                    "endpoint": ep["id"],
                    "method": ep["method"],
                    "path": ep["path"],
                    "param": param["name"],
                    "location": param.get("location", "query"),
                    "value_type": param.get("value_type", "string"),
                    "semantic": param.get("semantic", "unknown"),
                    **m,
                })
            baselines.append({
                "endpoint": ep["id"], "method": ep["method"], "path": ep["path"],
                "param": param["name"], "location": param.get("location", "query"),
                "payload": param.get("sample") or ("1" if param.get("value_type") == "integer" else "test"),
            })
        if ep_probes:
            buckets.append(ep_probes[:per_endpoint])

    # round-robin across endpoints for diversity, then trim to budget
    probes: list[dict] = []
    idx = 0
    while len(probes) < budget and any(idx < len(b) for b in buckets):
        for b in buckets:
            if idx < len(b) and len(probes) < budget:
                probes.append(b[idx])
        idx += 1
        if idx > 10000:
            break

    for i, p in enumerate(probes):
        p["id"] = f"p{i + 1:04d}"
        p["marker"] = f"{MARKER_PREFIX}-{i + 1:04d}"
        if p["family"] == "xss":
            p["payload"] = p["payload"].replace(MARKER_PREFIX, p["marker"])
        if p["family"] == "crlf":
            p["payload"] = p["payload"].replace(MARKER_PREFIX, p["marker"])

    return {
        "probes": probes,
        "baselines": baselines[:budget],
        "stats": {
            "endpoints": len(buckets),
            "params": len(baselines),
            "probes": len(probes),
            "budget": budget,
            "by_family": _count(probes, "family"),
            "by_endpoint": _count(probes, "endpoint"),
        },
        "safety": {
            "methods": sorted(allow),
            "destructive": False,
            "note": "计划阶段不发请求；live 阶段需 allowlist + authorizationConfirmed",
        },
    }


def _count(items: list[dict], key: str) -> dict[str, int]:
    out: dict[str, int] = {}
    for it in items:
        k = str(it.get(key, ""))
        out[k] = out.get(k, 0) + 1
    return dict(sorted(out.items(), key=lambda kv: -kv[1]))


def classify_payload_family(payload: str) -> str:
    """Best-effort reverse mapping, used when importing external payloads."""
    low = payload.lower()
    if re.search(r"sleep\(|benchmark\(|pg_sleep", low):
        return "sqli"
    if re.search(r"\.\./|\.\.\\|%2e%2e", low):
        return "traversal"
    if re.search(r"169\.254\.169\.254|127\.0\.0\.1|localhost|file://|gopher://", low):
        return "ssrf"
    if re.search(r"\{\{|\$\{|<%=|#\{", payload):
        return "ssti"
    if re.search(r"<script|<svg|onerror=|onload=", low):
        return "xss"
    if re.search(r";\s*id|\|id|\$\(id\)|`id`", low):
        return "command"
    return "unknown"
