"""P5 AD/终端域包：LDAP 过滤器安全、ADCS Web 面、Windows/Linux 持久化静态检查。

不连接真实域控/主机；网络工具只读探测，静态工具只做文本规则。
"""
from __future__ import annotations

import re
from urllib.parse import urlparse

import httpx

from app.security.egress import EgressBlocked, check_egress

_LDAP_SPECIAL = {"\\": "\\5c", "*": "\\2a", "(": "\\28", ")": "\\29",
                 "\x00": "\\00"}


def ldap_escape(value: str) -> str:
    return "".join(_LDAP_SPECIAL.get(ch, ch) for ch in (value or ""))


def analyze_ldap_filter(filter_text: str, *, user_input: str = "") -> dict:
    text = filter_text or ""
    findings = []
    if user_input:
        for ch in ("*", "(", ")", "\\"):
            if ch in user_input and f"\\{ord(ch):02x}" not in text.lower():
                findings.append({"rule": "ldap.unescaped_user_input", "risk": "high",
                                 "char": ch})
                break
    if re.search(r"\*\)\s*\(", text):
        findings.append({"rule": "ldap.filter_breakout", "risk": "high"})
    if re.search(r"\)\s*\(\s*\|", text) or re.search(r"\)\s*\(\s*&", text):
        findings.append({"rule": "ldap.filter_injection", "risk": "high"})
    if re.search(r"\badmin\*", text, re.I):
        findings.append({"rule": "ldap.wildcard_admin", "risk": "medium"})
    return {"findings": findings, "escaped": ldap_escape(user_input) if user_input else "",
            "risk": "high" if any(f["risk"] == "high" for f in findings) else
                    ("medium" if findings else "info")}


def analyze_adcs(status: int, body: str) -> dict:
    text = (body or "").lower()
    findings = []
    if status == 200 and ("certsrv" in text or "certificate services" in text):
        findings.append({"rule": "adcs.web_enrollment", "risk": "medium"})
        if "request a certificate" in text or "certfnsh" in text:
            findings.append({"rule": "adcs.enrollment_form", "risk": "high"})
    elif status in (401, 403):
        findings.append({"rule": "adcs.auth_required", "risk": "info"})
    return {"status": status, "findings": findings}


async def ldap_filter_check(args: dict) -> dict:
    return analyze_ldap_filter(str(args.get("filter") or ""),
                               user_input=str(args.get("userInput") or ""))


async def adcs_web_check(args: dict) -> dict:
    url = str(args.get("url") or "").strip()
    if not url:
        return {"error": "url required"}
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return {"error": "url must be http(s)"}
    try:
        check_egress(parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80))
    except EgressBlocked as exc:
        return {"error": str(exc)}
    try:
        async with httpx.AsyncClient(timeout=10, follow_redirects=True) as client:
            resp = await client.get(url)
    except httpx.HTTPError as exc:
        return {"error": str(exc)}
    out = analyze_adcs(resp.status_code, resp.text[:5000])
    out["url"] = url
    return out


_WIN_RULES = (
    ("persistence.run_key", re.compile(r"\\CurrentVersion\\Run(?:Once)?\b", re.I), "high"),
    ("persistence.services", re.compile(r"\\SYSTEM\\CurrentControlSet\\Services\\", re.I), "high"),
    ("persistence.imagepath", re.compile(r"\bImagePath\b", re.I), "medium"),
    ("persistence.winlogon_shell", re.compile(r"\bWinlogon\b.*\bshell\b", re.I), "high"),
    ("persistence.appinit", re.compile(r"\bAppInit_DLLs\b", re.I), "high"),
    ("persistence.scheduled_task", re.compile(r"\bschtasks(?:\.exe)?\b", re.I), "medium"),
)
_LINUX_RULES = (
    ("persistence.cron", re.compile(r"(^|\s)(crontab|/etc/cron\.|/etc/cron\.d/|@reboot)", re.I), "medium"),
    ("persistence.systemd", re.compile(r"/etc/systemd/system/|systemctl\s+enable", re.I), "medium"),
    ("persistence.rc_local", re.compile(r"/etc/rc(?:\.local|\.d/)", re.I), "high"),
    ("persistence.authorized_keys", re.compile(r"authorized_keys", re.I), "high"),
    ("persistence.ld_preload", re.compile(r"\bLD_PRELOAD\b|/etc/ld\.so\.preload", re.I), "high"),
)


def _scan(text: str, rules) -> dict:
    findings = []
    for rule, pattern, risk in rules:
        for match in pattern.finditer(text or ""):
            line = (text or "")[:match.start()].count("\n") + 1
            findings.append({"rule": rule, "risk": risk, "line": line,
                             "evidence": match.group(0)[:120]})
    return {"findings": findings, "count": len(findings),
            "risk": "high" if any(f["risk"] == "high" for f in findings) else
                    ("medium" if findings else "info")}


def scan_windows_persistence(text: str) -> dict:
    return _scan(text, _WIN_RULES)


def scan_linux_persistence(text: str) -> dict:
    return _scan(text, _LINUX_RULES)


async def windows_persistence_scan(args: dict) -> dict:
    return scan_windows_persistence(str(args.get("text") or ""))


async def linux_persistence_scan(args: dict) -> dict:
    return scan_linux_persistence(str(args.get("text") or ""))


AD_TOOL_SCHEMAS = [
    {"type": "function", "function": {
        "name": "ldap_filter_check", "description": "Analyze LDAP filter for injection and return RFC4515-escaped input.",
        "parameters": {"type": "object", "properties": {
            "filter": {"type": "string"}, "userInput": {"type": "string"}},
            "required": ["filter"]}}},
    {"type": "function", "function": {
        "name": "adcs_web_check", "description": "Check ADCS /certsrv web enrollment exposure.",
        "parameters": {"type": "object", "properties": {"url": {"type": "string"}},
                       "required": ["url"]}}},
]
AD_HANDLERS = {"ldap_filter_check": ldap_filter_check, "adcs_web_check": adcs_web_check}

ENDPOINT_TOOL_SCHEMAS = [
    {"type": "function", "function": {
        "name": "windows_persistence_scan", "description": "Scan registry/service text for Run, Services, Winlogon, AppInit, schtasks persistence.",
        "parameters": {"type": "object", "properties": {"text": {"type": "string"}},
                       "required": ["text"]}}},
    {"type": "function", "function": {
        "name": "linux_persistence_scan", "description": "Scan text for cron/systemd/rc.local/authorized_keys/LD_PRELOAD persistence.",
        "parameters": {"type": "object", "properties": {"text": {"type": "string"}},
                       "required": ["text"]}}},
]
ENDPOINT_HANDLERS = {
    "windows_persistence_scan": windows_persistence_scan,
    "linux_persistence_scan": linux_persistence_scan,
}
