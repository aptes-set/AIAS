"""无题解护栏（规格书 §8.4 / P1 Step 5，ADR-006）。

三层拦截：
1. **意图层**（最便宜）：构造检索前先判，命中即拒，**不发出网络请求**；
2. **查询层**：脱敏后放行（剥离题目名/URL/flag），保留技术词；
3. **结果层**（最贵但必须）：返回内容含 writeup 特征 → 丢弃。

判定原则：**允许"机制"，禁止"这一次的答案"**。拿不准按禁止处理并审计。
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field

# 结果层：题解站点/路径特征（"题解"这种泛词不在这里——它由 CTF 模式下的解法词规则处理）
BLOCKED_DOMAIN_HINTS = ("ctftime.org", "writeup", "write-up")
BLOCKED_PATH_HINTS = ("writeup", "write-up", "/wp/", "/solution", "solution/")

# flag 形态：flag{...} / CTF{...} / 通用大写前缀{...}
_FLAG_PATTERNS = (
    re.compile(r"\b(?:flag|ctf|key|sxlab)\{[^}]{1,120}\}", re.I),
    re.compile(r"\b[A-Z][A-Z0-9_]{1,20}\{[A-Za-z0-9_\-]{4,}\}"),
)

# 解法词（必须与"题目身份"组合才拦，单独出现可能只是在问机制）
_SOLUTION_PATTERNS = (
    re.compile(r"(写|搜|找|看|给|求|查).{0,8}(题解|write\s*up|wp|solution)", re.I),
    re.compile(r"(writeup|write-up|题解|攻略|solution)\s*(for|of|：|:)", re.I),
    re.compile(r"(这题|本题|该题|这道|这个).{0,12}(怎么|如何|答案|flag|解法)", re.I),
    re.compile(r"(题目|题号|附件|平台).{0,12}(题解|write\s*up|答案|解法|wp)", re.I),
)

# 题目身份线索（平台 URL / 题目 ID / 附件名）
_CHALLENGE_HINTS = re.compile(r"(challenge[s]?/\d+|/ctf/|题目名|题号|附件\s*[:：])", re.I)


@dataclass
class GuardDecision:
    allowed: bool
    action: str = "allow"          # allow | deny | redact
    rule: str = ""
    reason: str = ""
    sanitized: str = ""
    digest: str = ""
    meta: dict = field(default_factory=dict)

    def as_audit(self, *, layer: str, task_id: str = "") -> dict:
        """审计记录：只存 query 摘要，**不存原文**（原文可能含 flag）。"""
        return {
            "rule": self.rule,
            "layer": layer,
            "action": self.action,
            "reason": self.reason,
            "query_digest": self.digest,
            "task_id": task_id,
        }


def _digest(text: str) -> str:
    return "sha256:" + hashlib.sha256((text or "").encode("utf-8")).hexdigest()[:32]


def _has_flag(text: str) -> str:
    for pattern in _FLAG_PATTERNS:
        if pattern.search(text or ""):
            return pattern.pattern
    return ""


def _redact_flags(text: str) -> str:
    out = text
    for pattern in _FLAG_PATTERNS:
        out = pattern.sub("[flag]", out)
    return out


def check_query(query: str, *, ctf: bool = False) -> GuardDecision:
    """意图 + 查询层判定。``ctf=True`` 时启用解法词拦截。"""
    query = query or ""
    digest = _digest(query)

    # R-G2：flag 形态（任何场景都拦——flag 是"这一次的答案"）
    hit = _has_flag(query)
    if hit:
        return GuardDecision(False, "deny", "R-G2.flag_pattern",
                             "query 含 flag 形态", "", digest)

    lowered = query.lower()
    for domain in BLOCKED_DOMAIN_HINTS:
        if domain in lowered:
            return GuardDecision(False, "deny", "R-G1.blocked_domain",
                                 f"query 指向题解来源（{domain}）", "", digest)

    if ctf:
        for pattern in _SOLUTION_PATTERNS:
            if pattern.search(query):
                return GuardDecision(False, "deny", "R-G2.solution_pattern",
                                     "CTF 模式下禁止检索题解", "", digest)
        if _CHALLENGE_HINTS.search(query):
            return GuardDecision(False, "deny", "R-G4.challenge_identity",
                                 "query 含题目身份（题号/平台 URL/附件名），需脱敏",
                                 _strip_identity(query), digest)

    sanitized = _redact_flags(query)
    if sanitized != query:
        return GuardDecision(True, "redact", "R-G2.redacted",
                             "已剥离 flag 形态后放行", sanitized, digest)

    return GuardDecision(True, "allow", "", "", query, digest)


def _strip_identity(query: str) -> str:
    """去掉题目身份，只留技术词（查询层脱敏）。"""
    out = _CHALLENGE_HINTS.sub(" ", query)
    out = re.sub(r"https?://\S+", " ", out)
    return re.sub(r"\s+", " ", out).strip()


def check_result(text: str, *, query: str = "", ctf: bool = False) -> bool:
    """结果层：返回 True 表示保留，False 表示丢弃（疑似题解/含 flag）。"""
    text = text or ""
    if _has_flag(text):
        return False
    if _has_writeup_shape(text):
        return False
    lowered = text.lower()
    if any(hint in lowered for hint in BLOCKED_PATH_HINTS):
        return False
    _ = (query, ctf)  # 预留：将来可按 query 语义做更细判定
    return True


def _has_writeup_shape(text: str) -> bool:
    """命中 ≥2 条"题解文体"特征即判为题解（避免单条误伤技术文档）。"""
    hits = 0
    if re.search(r"(步骤\s*[1-9１-９]|step\s*[1-9])", text, re.I):
        hits += 1
    if re.search(r"(首先|然后|最后|first,|then,|finally)", text, re.I):
        hits += 1
    if re.search(r"(拿到\s*flag|提交\s*flag|得到\s*flag)", text, re.I):
        hits += 1
    if re.search(r"(payload\s*[:：]|exp\s*[:：])", text, re.I) and re.search(r"(本题|这题|该题)", text):
        hits += 2
    return hits >= 2


def guard_stats() -> dict:
    """观测：各规则命中次数（进程内，供 hooks/诊断使用）。"""
    return dict(_STATS)


_STATS: dict[str, int] = {}


def record_stat(rule: str) -> None:
    if not rule:
        return
    _STATS[rule] = _STATS.get(rule, 0) + 1
