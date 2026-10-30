"""Differential response oracle.

Compares a probe with a benign baseline and emits typed signals (status,
length, timing, reflection, error signature, sensitive leak).  ``classify_anomaly``
turns signals into ranked hypotheses with a verification plan.

No CVE/nuclei signature is required: the baseline plus a controlled difference
is enough to explain an unknown behaviour.
"""
from __future__ import annotations

import hashlib
import re
from typing import Any

ERROR_SIGNATURES = [
    (re.compile(r"SQL syntax|mysql_fetch|mysqli?_|You have an error in your SQL", re.I), "sql", "CWE-89", 26),
    (re.compile(r"ORA-\d{5}|SQLSTATE\[|syntax error at or near", re.I), "sql", "CWE-89", 24),
    (re.compile(r"PostgreSQL.*ERROR|pg_query|unterminated quoted string", re.I), "sql", "CWE-89", 24),
    (re.compile(r"SQLite.*(error|exception)|sqlite3\.", re.I), "sql", "CWE-89", 20),
    (re.compile(r"SequelizeDatabaseError|PrismaClientKnownRequestError|knex", re.I), "sql", "CWE-89", 20),
    (re.compile(r"TemplateSyntaxError|jinja2\.exceptions|UndefinedError|Twig\\Error|Smarty", re.I), "template", "CWE-1336", 26),
    (re.compile(r"freemarker|org\.thymeleaf|Velocity.*Exception", re.I), "template", "CWE-1336", 24),
    (re.compile(r"root:x:0:0:|\[extensions\]|; for 16-bit app support|boot\.ini", re.I), "file", "CWE-22", 30),
    (re.compile(r"Traceback \(most recent call last\)|at [\w.$]+\([\w.]+\.java:\d+\)|"
                r"Warning: .* on line \d+|Exception in thread|PHP Fatal error", re.I), "stack", "CWE-209", 18),
    (re.compile(r"uid=\d+\(|gid=\d+\(|Volume in drive|Directory of [A-Z]:", re.I), "command", "CWE-78", 30),
    (re.compile(r"MongoError|E11000 duplicate key|Cast to ObjectId failed", re.I), "nosql", "CWE-943", 18),
    (re.compile(r"LDAPException|invalid DN|ldap_search", re.I), "ldap", "CWE-90", 18),
    (re.compile(r"Invalid (JWT|token)|JWTDecodeError|signature verification failed", re.I), "jwt", "CWE-347", 12),
]

CWE_TITLE = {
    "CWE-20": "输入校验不足", "CWE-22": "路径穿越 / 任意文件读取",
    "CWE-78": "命令注入", "CWE-79": "跨站脚本", "CWE-89": "SQL 注入",
    "CWE-90": "LDAP 注入", "CWE-209": "错误信息泄露", "CWE-347": "JWT 签名缺陷",
    "CWE-400": "资源耗尽", "CWE-601": "开放重定向", "CWE-639": "越权访问",
    "CWE-918": "SSRF", "CWE-943": "NoSQL 注入", "CWE-1336": "模板注入",
}


def _norm(resp: Any) -> dict:
    if isinstance(resp, dict):
        status = int(resp.get("status", resp.get("status_code", 0)) or 0)
        headers = resp.get("headers") or {}
        body = resp.get("body", resp.get("text", "")) or ""
        elapsed = float(resp.get("elapsed_ms", resp.get("elapsed", 0)) or 0)
        url = resp.get("url", "")
    else:
        status = int(getattr(resp, "status_code", getattr(resp, "status", 0)) or 0)
        headers = dict(getattr(resp, "headers", {}) or {})
        body = getattr(resp, "text", "") or ""
        elapsed_obj = getattr(resp, "elapsed", None)
        elapsed = (elapsed_obj.total_seconds() * 1000) if hasattr(elapsed_obj, "total_seconds") else 0.0
        url = str(getattr(resp, "url", ""))
    body = body if isinstance(body, str) else str(body)
    return {
        "status": status,
        "headers": {str(k).lower(): str(v) for k, v in dict(headers).items()},
        "body": body[:200_000],
        "elapsed_ms": round(elapsed, 1),
        "url": url,
        "length": len(body),
        "sha": hashlib.sha256(body.encode("utf-8", "replace")).hexdigest()[:16],
        "content_type": str(dict(headers).get("content-type", "")).lower(),
    }


def _class(status: int) -> int:
    return status // 100 if status else 0


def compare_responses(baseline: Any, probe: Any, *, marker: str = "",
                      sensitive_markers: list[str] | None = None,
                      timing_repeats: int = 1) -> dict:
    b, p = _norm(baseline), _norm(probe)
    signals: list[dict] = []

    def sig(stype: str, score: int, detail: str, **extra):
        signals.append({"type": stype, "score": score, "detail": detail, **extra})

    if _class(b["status"]) != _class(p["status"]):
        sig("status_class_change", 34, f"{b['status']} -> {p['status']}")
    if p["status"] >= 500 and b["status"] < 500:
        sig("status_5xx", 30, f"probe triggered {p['status']}")

    for rx, kind, cwe, weight in ERROR_SIGNATURES:
        m = rx.search(p["body"])
        if m and not rx.search(b["body"]):
            sig("error_signature", weight, f"{kind}: {m.group(0)[:80]}", kind=kind, cwe=cwe)

    if marker and marker in p["body"]:
        encoded = marker.replace("<", "&lt;").replace(">", "&gt;") in p["body"] and marker not in p["body"]
        sig("reflection", 28 if encoded else 42,
            "marker reflected" + (" (encoded)" if encoded else " (raw)"), encoded=encoded)
    for hk, hv in p["headers"].items():
        if marker and marker in hv:
            sig("header_injection", 40, f"marker in header {hk}")

    for sm in sensitive_markers or []:
        if sm and sm in p["body"] and sm not in b["body"]:
            sig("sensitive_leak", 55, f"cross-response marker leaked: {sm[:40]}")

    if b["content_type"] and p["content_type"] and b["content_type"] != p["content_type"]:
        sig("content_type_change", 16, f"{b['content_type']} -> {p['content_type']}")

    delta = p["length"] - b["length"]
    if b["length"] >= 80 and abs(delta) >= max(120, int(b["length"] * 0.35)):
        sig("length_delta", 24, f"{b['length']} -> {p['length']} ({delta:+d})", delta=delta)

    if p["elapsed_ms"] and b["elapsed_ms"]:
        ratio = p["elapsed_ms"] / max(1.0, b["elapsed_ms"])
        if p["elapsed_ms"] - b["elapsed_ms"] > 900 and ratio > 2.5:
            sig("timing", 22 if timing_repeats < 2 else 34,
                f"{b['elapsed_ms']}ms -> {p['elapsed_ms']}ms (x{ratio:.1f})")

    seen: dict[str, dict] = {}
    for s in signals:
        k = s.get("kind") or s["type"]
        if k not in seen or s["score"] > seen[k]["score"]:
            seen[k] = s
    deduped = list(seen.values())
    score = min(100, sum(s["score"] for s in deduped))
    return {
        "anomaly": score >= 40,
        "score": score,
        "signals": deduped,
        "baseline": {k: b[k] for k in ("status", "length", "elapsed_ms", "content_type")},
        "probe": {k: p[k] for k in ("status", "length", "elapsed_ms", "content_type")},
        "body_sha": {"baseline": b["sha"], "probe": p["sha"]},
        "identical": b["sha"] == p["sha"] and b["status"] == p["status"],
    }


def classify_anomaly(signals: list[dict], *, family: str = "", param: str = "",
                     repeated: int = 0) -> list[dict]:
    types = {s["type"] for s in signals}
    hyps: list[dict] = []

    def add(cwe: str, confidence: int, rationale: str, verify: list[str]):
        hyps.append({"cwe": cwe, "title": CWE_TITLE.get(cwe, cwe),
                     "confidence": min(96, confidence + (8 if repeated >= 2 else 0)),
                     "rationale": rationale, "verify": verify})

    if "error_signature" in types:
        for s in signals:
            if s["type"] != "error_signature":
                continue
            k = s.get("kind")
            mapping = {
                "sql": ("CWE-89", 82, ["布尔真/假对照", "时间盲注 >=3 次重复", "确认参数化是否可绕过"]),
                "template": ("CWE-1336", 84, ["{{7*7}} 求值确认", "确认沙箱逃逸"]),
                "file": ("CWE-22", 88, ["读取第二个已知文件", "确认白名单绕过"]),
                "command": ("CWE-78", 90, ["只读命令 id 复现", "确认回显通道"]),
                "stack": ("CWE-209", 52, ["确认泄露路径/版本", "换参数复现"]),
                "nosql": ("CWE-943", 70, ["$ne/$regex 布尔对照", "确认越权数据"]),
                "ldap": ("CWE-90", 68, ["通配符/闭合括号对照"]),
                "jwt": ("CWE-347", 55, ["alg=none / 算法混淆 / 弱密钥"]),
            }
            if k in mapping:
                cwe, conf, verify = mapping[k]
                add(cwe, conf, f"触发 {k} 错误指纹：{s['detail']}", verify)

    if "reflection" in types:
        raw = any(s.get("encoded") is False for s in signals if s["type"] == "reflection")
        add("CWE-79", 74 if raw else 58, "标记被原样反射" if raw else "标记被编码后反射",
            ["确认反射上下文", "上下文匹配 payload", "检查 CSP"])
    if "template_eval" in types:
        add("CWE-1336", 80, "数学表达式疑似服务端求值", ["7*7 与 7*8 两次确认"])
    if "length_delta" in types and "error_signature" not in types:
        add("CWE-20", 38, "响应长度随输入显著变化", ["+/-1 对照排除随机", "JSON 字段级比较"])
    if "timing" in types:
        add("CWE-89", 45, "探针引入稳定延时，疑似盲注", ["重复 3 次取中位数", "不同 sleep 时长线性验证"])
    if "status_class_change" in types and family in ("type_confusion", "boundary"):
        add("CWE-20", 40, "类型/边界输入改变状态码类别", ["对比 400/401/403/500 分支"])
    if "sensitive_leak" in types:
        add("CWE-639", 72, "出现其他上下文的敏感标记，疑似越权", ["确认数据归属", "第二账号交叉验证"])
    if "header_injection" in types:
        add("CWE-113", 66, "标记进入响应头，疑似头注入", ["检查 CRLF 净化", "确认 Set-Cookie 注入"])
    if "redirect_external" in types:
        add("CWE-601", 60, "跳转目标指向外部域", ["确认 Location 可控"])

    if not hyps and signals:
        fallback = {
            "traversal": ("CWE-22", 42, "路径型输入导致响应差异", ["两个已知文件对比"]),
            "ssrf": ("CWE-918", 40, "URL 型输入导致响应差异", ["回连监听确认"]),
            "ssti": ("CWE-1336", 44, "模板型输入导致响应差异", ["数学表达式确认"]),
            "sqli": ("CWE-89", 40, "查询型输入导致响应差异", ["布尔/时间对照"]),
        }.get(family, ("CWE-20", 30, "输入导致可复现差异", ["人工复核差异来源"]))
        add(*fallback)

    best: dict[str, dict] = {}
    for h in hyps:
        if h["cwe"] not in best or h["confidence"] > best[h["cwe"]]["confidence"]:
            best[h["cwe"]] = h
    out = list(best.values())
    out.sort(key=lambda h: -h["confidence"])
    return out


def baseline_fingerprint(resp: Any) -> dict:
    b = _norm(resp)
    return {k: b[k] for k in ("status", "length", "elapsed_ms", "content_type", "sha")}
