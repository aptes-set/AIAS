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
        async with httpx.AsyncClient(trust_env=False, timeout=10, follow_redirects=True) as client:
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


from app.agent.path_roots import allowed_roots, within_roots

# P1-9：跨平台白名单（容器行为不变，Windows/macOS 也能读本地样本）
_ENDPOINT_ROOTS = allowed_roots()


def _endpoint_path(raw: str):
    from pathlib import Path

    path = Path(str(raw or "")).expanduser().resolve()
    if not within_roots(path, _ENDPOINT_ROOTS):
        raise PermissionError("path outside endpoint roots")
    if not path.is_file():
        raise FileNotFoundError(str(path))
    if path.stat().st_size > 1_048_576:
        raise ValueError("file too large")
    return path


async def endpoint_file_scan(args: dict) -> dict:
    """只读扫描本地文件中的 Windows/Linux 持久化迹象。"""
    paths = args.get("paths") or []
    if isinstance(paths, str):
        paths = [paths]
    out = []
    for raw in paths[:50]:
        try:
            path = _endpoint_path(str(raw))
            text = path.read_text(encoding="utf-8", errors="replace")
        except (PermissionError, FileNotFoundError, ValueError) as exc:
            out.append({"path": str(raw), "error": str(exc)})
            continue
        findings = scan_windows_persistence(f"{path}\n{text}")["findings"] + \
            scan_linux_persistence(f"{path}\n{text}")["findings"]
        out.append({"path": str(path), "findings": findings, "count": len(findings)})
    return {"files": out, "scanned": len(out)}


async def ldap_search(args: dict) -> dict:
    """只读 LDAP 查询：绑定、search，返回条目属性（不写、不改）。"""
    try:
        import ldap3
    except ImportError:
        return {"error": "ldap3 not installed"}
    host = str(args.get("host") or "").strip()
    base = str(args.get("baseDn") or "").strip()
    if not host or not base:
        return {"error": "host and baseDn required"}
    try:
        port = int(args.get("port") or 389)
        limit = max(1, min(int(args.get("limit") or 50), 200))
    except (TypeError, ValueError):
        return {"error": "port/limit invalid"}
    attrs = args.get("attributes") or ["cn", "sAMAccountName", "mail", "memberOf"]
    if isinstance(attrs, str):
        attrs = [a.strip() for a in attrs.split(",") if a.strip()]
    try:
        server = ldap3.Server(host, port=port, use_ssl=bool(args.get("useSsl")),
                              get_info=ldap3.NONE, connect_timeout=5)
        conn = ldap3.Connection(
            server, user=str(args.get("bindDn") or ""),
            password=str(args.get("password") or ""),
            auto_bind=True, receive_timeout=8)
        ok = conn.search(base, str(args.get("filter") or "(objectClass=*)"),
                         attributes=attrs, size_limit=limit)
        entries = []
        for item in conn.entries[:limit]:
            try:
                entries.append(item.entry_attributes_as_dict)
            except Exception:  # noqa: BLE001
                entries.append({"dn": item.entry_dn})
        conn.unbind()
    except Exception as exc:  # noqa: BLE001 ldap3 的异常类型很多
        return {"error": f"ldap: {type(exc).__name__}: {exc}"}
    return {"ok": bool(ok), "count": len(entries), "entries": entries,
            "host": host, "baseDn": base}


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
    {"type": "function", "function": {
        "name": "ldap_search", "description": "Read-only LDAP bind+search; returns entry attributes.",
        "parameters": {"type": "object", "properties": {
            "host": {"type": "string"}, "port": {"type": "integer"},
            "useSsl": {"type": "boolean"}, "bindDn": {"type": "string"},
            "password": {"type": "string"}, "baseDn": {"type": "string"},
            "filter": {"type": "string"}, "attributes": {"type": "array",
                                                          "items": {"type": "string"}},
            "limit": {"type": "integer"}},
            "required": ["host", "baseDn"]}}},
]
AD_HANDLERS = {
    "ldap_filter_check": ldap_filter_check,
    "adcs_web_check": adcs_web_check,
    "ldap_search": ldap_search,
}

ENDPOINT_TOOL_SCHEMAS = [
    {"type": "function", "function": {
        "name": "windows_persistence_scan", "description": "Scan registry/service text for Run, Services, Winlogon, AppInit, schtasks persistence.",
        "parameters": {"type": "object", "properties": {"text": {"type": "string"}},
                       "required": ["text"]}}},
    {"type": "function", "function": {
        "name": "linux_persistence_scan", "description": "Scan text for cron/systemd/rc.local/authorized_keys/LD_PRELOAD persistence.",
        "parameters": {"type": "object", "properties": {"text": {"type": "string"}},
                       "required": ["text"]}}},
    {"type": "function", "function": {
        "name": "endpoint_file_scan", "description": "Read-only scan local files for Windows/Linux persistence indicators.",
        "parameters": {"type": "object", "properties": {
            "paths": {"type": "array", "items": {"type": "string"}}},
            "required": ["paths"]}}},
]
ENDPOINT_HANDLERS = {
    "windows_persistence_scan": windows_persistence_scan,
    "linux_persistence_scan": linux_persistence_scan,
    "endpoint_file_scan": endpoint_file_scan,
}
