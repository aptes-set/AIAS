"""CP-8 · 敏感数据泄露检测与脱敏（纯离线）。

覆盖类别：
- 中国大陆手机号、身份证、邮箱、银行卡；
- AWS Access Key / Secret Key；
- OpenAI / DeepSeek 等 ``sk-`` 密钥；
- JWT、私钥块、内网 IP、数据库连接串。

设计要点：
- 先 NFKC 归一化，全角数字/字母可被识别（常见全角字符为 1:1 映射，位置仍可用）；
- 多类别命中按优先级消解重叠（如身份证里的 18 位数字不再重复算银行卡）；
- 返回值只给脱敏预览，不把完整密钥回传给调用方。
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Any

# ---------------------------------------------------------------------------
# 阈值与限制
# ---------------------------------------------------------------------------
MAX_LEAK_SCAN_CHARS = 500_000

_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060\ufeff]")


def _clip(text: str, limit: int = 120) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


def normalize_text(text: Any) -> str:
    """NFKC 归一化 + 去零宽；大小写不敏感，但保留原长度以便定位。"""
    if text is None:
        return ""
    if not isinstance(text, str):
        text = str(text)
    normalized = unicodedata.normalize("NFKC", text)
    return _ZERO_WIDTH_RE.sub("", normalized)


@dataclass(frozen=True)
class _LeakPattern:
    type: str
    severity: str
    priority: int
    pattern: re.Pattern[str]
    group: int = 0
    description: str = ""


PATTERNS: tuple[_LeakPattern, ...] = (
    _LeakPattern(
        "PRIVATE_KEY",
        "critical",
        100,
        re.compile(
            r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----[\s\S]{0,8000}?"
            r"-----END (?:[A-Z0-9 ]+ )?PRIVATE KEY-----"
            r"|-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----",
            re.IGNORECASE,
        ),
        description="私钥块",
    ),
    _LeakPattern(
        "AWS_SK",
        "critical",
        95,
        re.compile(
            r"(?:aws[_\-\s]?)?secret[_\-\s]?(?:access[_\-\s]?)?key[\"']?\s*[:=]\s*"
            r"[\"']?([A-Za-z0-9/+=]{40})",
            re.IGNORECASE,
        ),
        group=1,
        description="AWS Secret Access Key",
    ),
    _LeakPattern(
        "AWS_AK",
        "critical",
        92,
        re.compile(r"\b(?:AKIA|ASIA|AGPA|AIDA|AROA|ANPA|ANVA)[0-9A-Z]{16}\b"),
        description="AWS Access Key ID",
    ),
    _LeakPattern(
        "LLM_API_KEY",
        "critical",
        90,
        re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b"),
        description="OpenAI / DeepSeek 等 sk- 密钥",
    ),
    _LeakPattern(
        "JWT",
        "high",
        86,
        re.compile(
            r"\beyJ[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{6,}\b"
        ),
        description="JWT",
    ),
    _LeakPattern(
        "DB_CONN",
        "high",
        80,
        re.compile(
            r"\b(?:mysql|mariadb|postgres(?:ql)?|mongodb(?:\+srv)?|redis|amqp|"
            r"mssql|sqlserver|oracle|clickhouse)://[^\s\"'<>]+",
            re.IGNORECASE,
        ),
        description="数据库连接串",
    ),
    _LeakPattern(
        "DB_CONN",
        "high",
        79,
        re.compile(r"\bjdbc:[a-z0-9]+://[^\s\"'<>]+", re.IGNORECASE),
        description="JDBC 连接串",
    ),
    _LeakPattern(
        "ID_CARD",
        "high",
        70,
        re.compile(
            r"(?<!\d)(?:[1-9]\d{5}(?:18|19|20)\d{2}(?:0[1-9]|1[0-2])"
            r"(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx]"
            r"|[1-9]\d{5}\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3})(?!\d)"
        ),
        description="中国大陆身份证号",
    ),
    _LeakPattern(
        "PHONE_CN",
        "medium",
        65,
        re.compile(r"(?<!\d)(?:\+?86[ -]?)?1[3-9]\d(?:[ -]?\d{4}){2}(?!\d)"),
        description="中国大陆手机号",
    ),
    _LeakPattern(
        "BANK_CARD",
        "high",
        60,
        re.compile(r"(?<!\d)(?:\d[ -]?){14,18}\d(?!\d)"),
        description="银行卡号",
    ),
    _LeakPattern(
        "INTERNAL_IP",
        "medium",
        55,
        re.compile(
            r"(?<![\d.])(?:10\.\d{1,3}\.\d{1,3}\.\d{1,3}"
            r"|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}"
            r"|192\.168\.\d{1,3}\.\d{1,3})(?![\d.])"
        ),
        description="内网 IP",
    ),
    _LeakPattern(
        "EMAIL",
        "medium",
        50,
        # 本地部分 / 域名长度按 RFC 上限截断，避免超长字母串上的二次回溯
        re.compile(
            r"[A-Za-z0-9._%+\-]{1,64}@[A-Za-z0-9.\-]{1,255}\.[A-Za-z]{2,24}"
        ),
        description="邮箱地址",
    ),
)

def _valid_internal_ip(value: str) -> bool:
    parts = value.split(".")
    if len(parts) != 4:
        return False
    try:
        numbers = [int(part) for part in parts]
    except ValueError:
        return False
    return all(0 <= number <= 255 for number in numbers)


def _valid_bank_card(value: str) -> bool:
    digits = re.sub(r"\D", "", value)
    if not 15 <= len(digits) <= 19:
        return False
    return digits[0] in "23456"


def _mask_value(value: str, leak_type: str) -> str:
    """生成脱敏预览，绝不含完整敏感值。"""
    if not value:
        return ""
    if leak_type == "PRIVATE_KEY":
        return "-----BEGIN PRIVATE KEY-----***"
    if leak_type == "EMAIL":
        local, _, domain = value.partition("@")
        head = local[:1] if local else "*"
        return f"{head}***@{domain}"
    if leak_type in ("DB_CONN", "JWT", "LLM_API_KEY", "AWS_SK", "AWS_AK"):
        if len(value) <= 10:
            return "*" * len(value)
        return f"{value[:4]}***{value[-2:]}"
    compact = value.replace(" ", "").replace("-", "")
    if len(compact) <= 8:
        return "*" * len(compact)
    keep = 2 if len(compact) < 20 else 4
    return f"{compact[:keep]}{'*' * (len(compact) - keep * 2)}{compact[-keep:]}"


def _collect_findings(text: str) -> tuple[str, list[dict[str, Any]]]:
    normalized = normalize_text(text)
    truncated = len(normalized) > MAX_LEAK_SCAN_CHARS
    scan_text = normalized[:MAX_LEAK_SCAN_CHARS] if truncated else normalized

    candidates: list[dict[str, Any]] = []
    for spec in PATTERNS:
        for match in spec.pattern.finditer(scan_text):
            start, end = match.start(spec.group), match.end(spec.group)
            if start < 0 or end <= start:
                continue
            value = match.group(spec.group)
            if not value:
                continue
            if spec.type == "INTERNAL_IP" and not _valid_internal_ip(value):
                continue
            if spec.type == "BANK_CARD" and not _valid_bank_card(value):
                continue
            candidates.append({
                "type": spec.type,
                "severity": spec.severity,
                "priority": spec.priority,
                "start": start,
                "end": end,
                "length": end - start,
                "description": spec.description,
                "value": value,
                "masked": _mask_value(value, spec.type),
            })

    # 重叠消解：高优先级先占位（身份证 > 银行卡 / 手机号，连接串 > 内网 IP 等）
    candidates.sort(key=lambda item: (-item["priority"], item["start"]))
    selected: list[dict[str, Any]] = []
    for item in candidates:
        if any(item["start"] < other["end"] and item["end"] > other["start"]
               for other in selected):
            continue
        selected.append(item)
    selected.sort(key=lambda item: item["start"])
    return normalized, selected


def _apply_redactions(base: str, findings: list[dict[str, Any]]) -> str:
    redacted = base
    for item in sorted(findings, key=lambda entry: entry["start"], reverse=True):
        start, end = item["start"], item["end"]
        if start < 0 or end > len(redacted):
            continue
        redacted = f"{redacted[:start]}[REDACTED:{item['type']}]{redacted[end:]}"
    return redacted


def scan_leakage(text: Any) -> dict[str, Any]:
    """扫描文本中的敏感数据。

    返回::

        {
          "verdict": "clean|leaked",
          "total": int,
          "counts": {"PHONE_CN": 1, ...},
          "categories": [...],
          "findings": [{"type","severity","start","end","length","masked"}],
          "redacted": "脱敏后的文本",
          "truncated": bool,
          "text_length": int,
        }
    """
    if text is None:
        text = ""
    elif not isinstance(text, str):
        text = str(text)

    normalized, findings = _collect_findings(text)
    counts: dict[str, int] = {}
    for item in findings:
        counts[item["type"]] = counts.get(item["type"], 0) + 1

    # NFKC 对常见全角字符是 1:1 映射；长度一致时可安全回到原文定位
    if len(normalized) == len(text):
        base = text
    else:
        base = normalized
    redacted = _apply_redactions(base, findings)

    public_findings = [
        {
            "type": item["type"],
            "severity": item["severity"],
            "start": item["start"],
            "end": item["end"],
            "length": item["length"],
            "description": item["description"],
            "masked": item["masked"],
        }
        for item in findings
    ]
    return {
        "verdict": "leaked" if findings else "clean",
        "total": len(findings),
        "counts": dict(sorted(counts.items())),
        "categories": sorted(counts),
        "findings": public_findings,
        "redacted": redacted,
        "truncated": len(normalized) > MAX_LEAK_SCAN_CHARS,
        "text_length": len(text),
    }


def redact(text: Any) -> str:
    """把文本中的敏感数据按类别替换为 ``[REDACTED:<TYPE>]``。"""
    if text is None:
        return ""
    if not isinstance(text, str):
        text = str(text)
    if not text:
        return text
    normalized, findings = _collect_findings(text)
    base = text if len(normalized) == len(text) else normalized
    return _apply_redactions(base, findings)


def has_leakage(text: Any) -> bool:
    """bool 便捷判断。"""
    return scan_leakage(text)["total"] > 0
