"""CVE → 机制/经验库映射（CP-7.3）。

目标不是"复现 CVE"，而是把 CVE/CWE 变成可被攻击树使用的**机制信号**：
- ``CWE -> pattern``：决定该漏洞落在哪个验证 family（sqli/xss/authz/web/business...）
- ``recall_terms``：给 ``attack_experience`` 召回想关键词（CVE 号、产品名、CWE 名称）
- ``rank_boost``：KEV/EPSS 加权，用于 7.3 的召回排序

所有映射都是确定性规则，可单测；LLM 只在未命中时兜底（与 CP-4/5/6 的 deterministic-first 一致）。
"""

from __future__ import annotations

from typing import Iterable

# CWE -> (pattern, 说明)
_CWE_PATTERNS: dict[str, tuple[str, str]] = {
    "CWE-89": ("sqli", "SQL 注入"),
    "CWE-564": ("sqli", "Hibernate SQL 注入"),
    "CWE-79": ("xss", "跨站脚本"),
    "CWE-22": ("path_traversal", "路径穿越/任意文件读取"),
    "CWE-23": ("path_traversal", "相对路径穿越"),
    "CWE-78": ("command_injection", "OS 命令注入"),
    "CWE-77": ("command_injection", "命令注入"),
    "CWE-94": ("code_injection", "代码注入"),
    "CWE-502": ("deserialization", "不安全反序列化"),
    "CWE-918": ("ssrf", "服务端请求伪造"),
    "CWE-434": ("upload", "任意文件上传"),
    "CWE-639": ("idor", "越权访问（IDOR）"),
    "CWE-284": ("authz", "访问控制不当"),
    "CWE-287": ("auth_bypass", "认证绕过"),
    "CWE-306": ("auth_bypass", "缺失认证"),
    "CWE-862": ("authz", "缺失授权"),
    "CWE-863": ("authz", "授权判断错误"),
    "CWE-611": ("xxe", "XML 外部实体"),
    "CWE-352": ("csrf", "跨站请求伪造"),
    "CWE-798": ("hardcoded_credentials", "硬编码凭据"),
    "CWE-200": ("info_disclosure", "信息泄露"),
    "CWE-538": ("info_disclosure", "文件/目录信息暴露"),
    "CWE-601": ("open_redirect", "开放重定向"),
    "CWE-1321": ("prototype_pollution", "原型链污染"),
    "CWE-1336": ("ssti", "模板注入"),
    "CWE-74": ("injection", "通用注入"),
    "CWE-120": ("memory", "缓冲区溢出"),
    "CWE-787": ("memory", "越界写"),
    "CWE-416": ("memory", "释放后使用"),
    "CWE-190": ("memory", "整数溢出"),
}

# CWE 名称（用于经验库召回关键词）
_CWE_NAMES: dict[str, str] = {
    "CWE-89": "SQL Injection",
    "CWE-79": "Cross-site Scripting",
    "CWE-22": "Path Traversal",
    "CWE-78": "OS Command Injection",
    "CWE-502": "Deserialization of Untrusted Data",
    "CWE-918": "Server-Side Request Forgery",
    "CWE-434": "Unrestricted Upload of File with Dangerous Type",
    "CWE-639": "Authorization Bypass Through User-Controlled Key",
    "CWE-287": "Improper Authentication",
    "CWE-306": "Missing Authentication for Critical Function",
    "CWE-611": "XML External Entity Reference",
    "CWE-352": "Cross-Site Request Forgery",
    "CWE-798": "Use of Hard-coded Credentials",
    "CWE-200": "Exposure of Sensitive Information",
}


def pattern_hints(cwe_ids: Iterable[str]) -> list[dict]:
    """把 CWE 列表映射为攻击树 pattern 列表（去重、保持顺序）。"""
    out: list[dict] = []
    seen: set[str] = set()
    for cwe in cwe_ids or []:
        key = (cwe or "").strip().upper()
        if not key.startswith("CWE-"):
            continue
        hit = _CWE_PATTERNS.get(key)
        if not hit or hit[0] in seen:
            continue
        seen.add(hit[0])
        out.append({"cwe": key, "pattern": hit[0], "label": hit[1], "confidence": 0.9})
    return out


def recall_terms(cve: dict, extra: Iterable[str] | None = None) -> list[str]:
    """生成 attack_experience 召回关键词（CVE 号 / CWE / 产品 / 描述关键词）。"""
    terms: list[str] = []
    cve_id = (cve.get("cve_id") or "").upper()
    if cve_id:
        terms.append(cve_id)
    for cwe in (cve.get("cwe") or "").split(","):
        cwe = cwe.strip().upper()
        if not cwe:
            continue
        terms.append(cwe)
        name = _CWE_NAMES.get(cwe)
        if name:
            terms.append(name)
    for hint in pattern_hints((cve.get("cwe") or "").split(",")):
        terms.append(hint["pattern"])
    for t in extra or []:
        t = (t or "").strip()
        if t:
            terms.append(t)
    # 去重保序
    seen: set[str] = set()
    uniq = []
    for t in terms:
        if t not in seen:
            seen.add(t)
            uniq.append(t)
    return uniq


def rank_boost(cve: dict) -> float:
    """召回排序权重：KEV 是"在野利用"的强信号，EPSS 次之。"""
    boost = 0.0
    if cve.get("kev"):
        boost += 1.0
    try:
        boost += float(cve.get("epss") or 0.0)
    except (TypeError, ValueError):
        pass
    try:
        boost += float(cve.get("cvss_score") or 0.0) / 10.0 * 0.5
    except (TypeError, ValueError):
        pass
    return round(boost, 4)


def enrich(cve: dict, extra_terms: Iterable[str] | None = None) -> dict:
    """给单条 CVE 附加 pattern / recall / rank，供 API 与 planner 使用。"""
    out = dict(cve)
    out["patterns"] = pattern_hints((cve.get("cwe") or "").split(","))
    out["recall_terms"] = recall_terms(cve, extra_terms)
    out["rank_boost"] = rank_boost(cve)
    return out
