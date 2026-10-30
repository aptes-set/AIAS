"""Deterministic source audit lenses.

Feeds the report with code-audit and "five lenses" evidence without inventing
findings: it only reports sinks/sources that actually appear in the fetched body.
"""
from __future__ import annotations

import re
from typing import Any

SINKS = [
    (r"__destruct\s*\(", "对象析构", "high", "析构函数在对象销毁时执行，可被反序列化触发"),
    (r"\bunserialize\s*\(", "反序列化", "critical", "未过滤的反序列化可导致对象注入"),
    (r"\bfile_exists\s*\(", "文件存在性检查", "medium", "配合 phar:// 可触发 phar 元数据反序列化"),
    (r"\bfile_put_contents\s*\(", "任意文件写入", "high", "文件名/内容可控时可写 webshell"),
    (r"\bfile_get_contents\s*\(", "文件读取", "medium", "路径可控时可读源码/flag"),
    (r"\binclude(?:_once)?\s*\(|\brequire(?:_once)?\s*\(", "文件包含", "high", "路径可控时可 LFI/RFI"),
    (r"\beval\s*\(", "代码执行", "critical", "输入进入 eval 可直接 RCE"),
    (r"\bsystem\s*\(|\bshell_exec\s*\(|\bexec\s*\(|\bpassthru\s*\(", "命令执行", "critical", "输入进入命令拼接可 RCE"),
    (r"\bphar\s*://", "phar 包装器", "high", "phar:// 会解析元数据"),
]
SOURCES = [
    (r"\$_GET\b", "GET 参数"), (r"\$_POST\b", "POST 参数"),
    (r"\$_REQUEST\b", "REQUEST 参数"), (r"\$_COOKIE\b", "Cookie"),
    (r"req\.query\b|location\.search\b", "前端 URL 参数"),
]
FORM_RE = re.compile(r"<form[^>]*>.*?</form>", re.I | re.S)
INPUT_RE = re.compile(r"name=[\"']([^\"']+)[\"']", re.I)


def audit_source(text: str) -> dict[str, Any]:
    raw = text or ""
    low = raw.lower()
    language = "php" if ("<?php" in raw or "$_GET" in raw or "$_POST" in raw) else (
        "javascript" if ("function " in raw and "document" in low) else "unknown")
    sinks = []
    for pattern, name, severity, why in SINKS:
        m = re.search(pattern, raw)
        if m:
            line = raw.count("\n", 0, m.start()) + 1
            snippet = raw[max(0, m.start() - 80): m.end() + 120].replace("\n", " ")
            sinks.append({"name": name, "severity": severity, "why": why,
                          "line": line, "snippet": snippet[:260]})
    sources = [{"name": name, "pattern": pattern} for pattern, name in SOURCES
               if re.search(pattern, raw)]
    forms = []
    for fm in FORM_RE.findall(raw)[:3]:
        forms.append({"inputs": INPUT_RE.findall(fm)[:6],
                      "method": "POST" if re.search(r'method=["\']post', fm, re.I) else "GET"})
    return {
        "language": language,
        "sinks": sinks,
        "sources": sources,
        "forms": forms,
        "verdict": ("发现 %d 个危险 sink，需按数据流逐一验证" % len(sinks)) if sinks
        else "未在首页源码中发现明显 sink（不代表无漏洞）",
    }


def build_lenses(audit: dict, objective: dict, hint: str) -> dict:
    sinks = audit.get("sinks") or []
    probes = (objective or {}).get("probes") or []
    return {
        "attack_surface": {
            "title": "攻击面",
            "items": [f"表单输入：{f.get('inputs')}" for f in audit.get("forms") or []]
                     + [f"探测路径：{p.get('path')} ({p.get('status')})" for p in probes[:8]],
        },
        "dataflow": {
            "title": "数据流",
            "items": [f"入口 {s['name']} → sink {k['name']} (line {k['line']})"
                      for s in audit.get("sources") or [] for k in sinks[:4]],
        },
        "code_audit": {
            "title": "代码审计",
            "items": [f"[{k['severity']}] {k['name']}：{k['why']}" for k in sinks],
        },
        "behavior": {
            "title": "业务与心理",
            "items": [f"用户目标：{hint or '未填写'}",
                      "根据页面功能/表单推断攻击者最省力的路径，不臆造业务规则"],
        },
        "evidence": {
            "title": "证据链",
            "items": [f"flag 结果：{objective.get('flag') or '未取得'}",
                      f"探针数：{objective.get('checked', 0)}",
                      "完整请求/响应见证据库与事件流"],
        },
    }
