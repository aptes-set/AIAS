"""P5 Privacy 域工具：PII/密钥静态扫描（默认脱敏证据，不返回完整秘密）。"""
from __future__ import annotations

import re

_RULES = (
    ("pii.email", re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b"), "medium"),
    ("pii.phone_cn", re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)"), "medium"),
    ("secret.aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "high"),
    ("secret.openai_key", re.compile(r"\bsk-[A-Za-z0-9]{20,}\b"), "high"),
    ("secret.jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}\b"), "high"),
    ("secret.private_key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"), "critical"),
)

from app.agent.path_roots import allowed_roots, within_roots

# P1-9：跨平台白名单（容器行为不变，Windows/macOS 也能读本地样本）
_ROOTS = allowed_roots()


def _mask(value: str) -> str:
    if len(value) <= 8:
        return value[:2] + "***"
    return value[:4] + "***" + value[-2:]


def scan_pii(text: str) -> dict:
    findings = []
    for rule, pattern, risk in _RULES:
        for match in pattern.finditer(text or ""):
            line = (text or "")[:match.start()].count("\n") + 1
            findings.append({"rule": rule, "risk": risk, "line": line,
                             "masked": _mask(match.group(0))})
    return {"findings": findings, "count": len(findings),
            "risk": "critical" if any(f["risk"] == "critical" for f in findings) else
                    ("high" if any(f["risk"] == "high" for f in findings) else
                     ("medium" if findings else "info"))}


async def privacy_text_scan(args: dict) -> dict:
    return scan_pii(str(args.get("text") or ""))


async def privacy_file_scan(args: dict) -> dict:
    from pathlib import Path

    paths = args.get("paths") or []
    if isinstance(paths, str):
        paths = [paths]
    out = []
    for raw in paths[:50]:
        path = Path(str(raw or "")).expanduser().resolve()
        if not within_roots(path, _ROOTS):
            out.append({"path": str(raw), "error": "path outside privacy roots"})
            continue
        if not path.is_file():
            out.append({"path": str(path), "error": "not a file"})
            continue
        if path.stat().st_size > 1_048_576:
            out.append({"path": str(path), "error": "file too large"})
            continue
        out.append({"path": str(path), **scan_pii(path.read_text(encoding="utf-8", errors="replace"))})
    return {"files": out, "scanned": len(out)}


PRIVACY_TOOL_SCHEMAS = [
    {"type": "function", "function": {
        "name": "privacy_text_scan",
        "description": "Scan text for PII/secrets; evidence is masked.",
        "parameters": {"type": "object", "properties": {"text": {"type": "string"}},
                       "required": ["text"]}}},
    {"type": "function", "function": {
        "name": "privacy_file_scan",
        "description": "Read-only scan files for PII/secrets; evidence is masked.",
        "parameters": {"type": "object", "properties": {
            "paths": {"type": "array", "items": {"type": "string"}}},
            "required": ["paths"]}}},
]
PRIVACY_HANDLERS = {"privacy_text_scan": privacy_text_scan,
                    "privacy_file_scan": privacy_file_scan}
