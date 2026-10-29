"""机制-信号关联库（CP-2 · 1.6，种子 20+ 模式）。

作用：把"观测到的信号"映射到"漏洞机制 → 验证分支类型 → ATT&CK 战术"，
给 BranchIntegrator 提供 rule_context，给 PlannerAgent 提供分支类型先验。

设计：
- 纯确定性关键词匹配，可离线、可单测、可解释；
- 每个模式只描述"机制"，不描述"利用"；
- 命中只给 rule_context 一个加权项，不直接产出 Finding（避免规则误报直接进报告）。

CP-3 的 `attack_experience`（可执行知识库）会复用同一套 pattern_id。
"""
from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Any, Iterable


@dataclass(frozen=True)
class MechanismPattern:
    pattern_id: str
    name: str
    branch_type: str
    tactic: str
    severity: str
    keywords: tuple[str, ...]
    verification: str

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["keywords"] = list(self.keywords)
        return d


PATTERNS: tuple[MechanismPattern, ...] = (
    MechanismPattern("sqli-error", "SQL 报错回显", "injection", "initial-access", "high",
                     ("you have an error in your sql", "sql syntax", "sqlstate", "ora-0",
                      "unclosed quotation", "mysql_fetch", "sql 报错", "sql注入"),
                     "布尔/时间盲注对照：AND 1=1 vs AND 1=2，比较状态码/长度/耗时"),
    MechanismPattern("sqli-boolean", "SQL 布尔盲注", "injection", "initial-access", "high",
                     ("and 1=1", "or 1=1", "boolean", "响应长度差异", "布尔盲注"),
                     "同一参数两套真/假 payload，响应差异需稳定可复现"),
    MechanismPattern("sqli-time", "SQL 时间盲注", "injection", "initial-access", "high",
                     ("sleep(", "benchmark(", "pg_sleep", "time-based", "时间盲注"),
                     "延时 payload 与基线耗时对比，需重复 2 次排除网络抖动"),
    MechanismPattern("ssti", "模板注入", "injection", "execution", "critical",
                     ("{{7*7}}", "jinja2", "template injection", "freemarker", "${7*7}", "ssti"),
                     "注入算术表达式看是否被求值（49），再做沙箱逃逸判定"),
    MechanismPattern("xss-reflect", "反射型 XSS", "injection", "collection", "medium",
                     ("<script>", "alert(1)", "reflected", "xss", "反射型"),
                     "确认响应未编码回显，且 CSP/HttpOnly 不阻断"),
    MechanismPattern("ssrf", "服务端请求伪造", "injection", "discovery", "high",
                     ("169.254.169.254", "ssrf", "internal service", "url=http", "内网请求"),
                     "用可控 URL 指向回环/元数据地址，以响应差异或带外确认"),
    MechanismPattern("idor", "越权访问对象", "authz", "collection", "high",
                     ("order id", "user_id", "idor", "object reference", "越权", "换 id", "遍历 id"),
                     "双账号对照：A 的 token 访问 B 的资源，状态码/内容需变化"),
    MechanismPattern("privilege-escalation", "权限提升", "authz", "privilege-escalation", "critical",
                     ("role=admin", "admin endpoint", "403 bypass", "普通用户访问 admin", "垂直越权"),
                     "普通角色 token 访问管理端点，与匿名/管理员三方对照"),
    MechanismPattern("jwt-none", "JWT 算法混淆/无签名", "authz", "credential-access", "high",
                     ("alg=none", "jwt", "unsigned token", "弱密钥", "jwt 伪造"),
                     "改 alg=none 或弱密钥重签，观察服务端是否接受"),
    MechanismPattern("oauth-redirect", "OAuth 回调滥用", "authz", "credential-access", "high",
                     ("redirect_uri", "oauth", "state parameter", "授权码", "callback"),
                     "篡改 redirect_uri/state，观察是否回跳外域或 token 泄露"),
    MechanismPattern("graphql-introspection", "GraphQL 内省/批量", "authz", "discovery", "medium",
                     ("__schema", "graphql", "introspection", "批量查询"),
                     "内省查询是否开放；批量别名查询是否绕过限流"),
    MechanismPattern("race-condition", "竞态条件", "concurrency", "impact", "high",
                     ("并发", "concurrent", "race", "duplicate", "toctou", "同时提交", "重复核销"),
                     "同一资源并发 N 次，成功次数 > 允许次数即为命中"),
    MechanismPattern("business-logic", "业务规则绕过", "business_logic", "impact", "high",
                     ("negative quantity", "负数", "refund", "coupon", "优惠券", "amount", "余额"),
                     "构造边界值（负数/零/超额），对照业务规则断言"),
    MechanismPattern("file-upload", "文件上传绕过", "injection", "execution", "critical",
                     ("upload", "multipart", "content-type", "webshell", ".php", "文件上传"),
                     "改扩展名/MIME/魔术字节，验证落盘后是否可执行"),
    MechanismPattern("path-traversal", "路径穿越", "injection", "discovery", "high",
                     ("../", "path traversal", "etc/passwd", "目录穿越", "..%2f"),
                     "编码变体穿越，读取已知只读文件做存在性验证"),
    MechanismPattern("lfi", "文件包含", "injection", "execution", "critical",
                     ("include(", "lfi", "php://filter", "file include", "文件包含"),
                     "php://filter 读取源码，或包含可控临时文件"),
    MechanismPattern("deserialization", "反序列化", "injection", "execution", "critical",
                     ("java serialized", "ro0ab", "ysoserial", "unserialize(", "反序列化"),
                     "先判序列化魔数/入口，再验证是否触发类加载（不投递破坏性 gadget）"),
    MechanismPattern("command-injection", "命令注入", "injection", "execution", "critical",
                     ("command injection", ";id", "| whoami", "rce", "命令注入"),
                     "分号/管道/命令替换三组 payload，以延时或回显确认"),
    MechanismPattern("weak-password", "弱口令", "credential", "credential-access", "high",
                     ("weak password", "弱口令", "default credential", "admin/admin", "默认密码"),
                     "小字典 + 限速，命中即停，避免锁号"),
    MechanismPattern("redis-unauth", "Redis 未授权", "protocol", "credential-access", "critical",
                     ("redis", "ping", "pong", "6379", "config get"),
                     "PING 是否返回 PONG；AUTH 后 PING 判断弱口令"),
    MechanismPattern("smb-null-session", "SMB 空会话/漏洞", "protocol", "lateral-movement", "critical",
                     ("smb", "445", "null session", "ipc$", "ms17-010", "空会话"),
                     "匿名连接列共享；MS17-010 只发检测包不投递 shell"),
    MechanismPattern("ldap-anon", "LDAP 匿名绑定", "protocol", "discovery", "medium",
                     ("ldap", "389", "anonymous bind", "匿名绑定"),
                     "匿名 bind 是否成功；成功后枚举 namingContexts"),
    MechanismPattern("snmp-public", "SNMP 默认 community", "protocol", "discovery", "medium",
                     ("snmp", "161", "community", "public", "sysdescr"),
                     "public/private 取 sysDescr，v3 认证不爆破"),
    MechanismPattern("mssql-weak", "MSSQL 弱口令", "credential", "credential-access", "high",
                     ("mssql", "1433", "sql server", "sa 账号"),
                     "sa 小字典 + 限速，验证登录与 xp_cmdshell 状态（不执行命令）"),
    MechanismPattern("rdp-weak", "RDP 弱口令", "credential", "lateral-movement", "high",
                     ("rdp", "3389", "remote desktop", "远程桌面"),
                     "NLA 握手后单次认证判定，避免触发账户锁定"),
    MechanismPattern("info-disclosure", "敏感信息泄露", "other", "discovery", "medium",
                     ("stack trace", "debug", "swagger", ".git", "备份文件", "源码泄露"),
                     "直接请求敏感路径，确认状态码与内容特征"),
)

PATTERN_INDEX = {p.pattern_id: p for p in PATTERNS}

# pattern_id → Finding.vulnType（写库归一化，避免前端出现 26 种碎片类型）
VULN_TYPE_BY_PATTERN = {
    "sqli-error": "sqli",
    "sqli-boolean": "sqli",
    "sqli-time": "sqli",
    "ssti": "ssti",
    "xss-reflect": "xss",
    "ssrf": "ssrf",
    "idor": "idor",
    "privilege-escalation": "privilege_escalation",
    "jwt-none": "jwt",
    "oauth-redirect": "oauth",
    "graphql-introspection": "graphql",
    "race-condition": "race_condition",
    "business-logic": "business_logic",
    "file-upload": "file_upload",
    "path-traversal": "path_traversal",
    "lfi": "lfi",
    "deserialization": "deserialization",
    "command-injection": "command_injection",
    "weak-password": "weak_password",
    "redis-unauth": "redis_unauth",
    "smb-null-session": "smb",
    "ldap-anon": "ldap_anon",
    "snmp-public": "snmp_public",
    "mssql-weak": "mssql_weak",
    "rdp-weak": "rdp_weak",
    "info-disclosure": "info_disclosure",
}


def vuln_type_for_pattern(pattern_id: str | None) -> str:
    return VULN_TYPE_BY_PATTERN.get(pattern_id or "", "unknown")


def match(signal: str | dict[str, Any], *, top_k: int = 3) -> list[dict[str, Any]]:
    """返回命中的机制模式（按命中关键词数降序）。"""
    text = signal if isinstance(signal, str) else str(signal)
    low = text.lower()
    hits: list[dict[str, Any]] = []
    for p in PATTERNS:
        matched = [k for k in p.keywords if k.lower() in low]
        if not matched:
            continue
        confidence = min(0.95, 0.6 + 0.05 * len(matched))
        hits.append({
            **p.to_dict(),
            "matched_keywords": matched,
            "rule_confidence": round(confidence, 3),
        })
    hits.sort(key=lambda h: (-len(h["matched_keywords"]), -h["rule_confidence"]))
    return hits[:top_k]


def rule_context_for(signal: str | dict[str, Any]) -> dict[str, Any]:
    """给 BranchIntegrator 的 rule_context：只取第一条命中，未命中返回 matched=False。"""
    hits = match(signal, top_k=1)
    if not hits:
        return {"matched": False}
    top = hits[0]
    return {
        "matched": True,
        "pattern_id": top["pattern_id"],
        "name": top["name"],
        "confidence": top["rule_confidence"],
        "branch_type": top["branch_type"],
        "tactic": top["tactic"],
    }


def branch_types_for(signal: str | dict[str, Any]) -> list[str]:
    """规划阶段用：按命中模式给出建议的分支类型（去重保序）。"""
    out: list[str] = []
    for h in match(signal, top_k=3):
        if h["branch_type"] not in out:
            out.append(h["branch_type"])
    return out or ["other"]


def all_pattern_ids() -> Iterable[str]:
    return (p.pattern_id for p in PATTERNS)
