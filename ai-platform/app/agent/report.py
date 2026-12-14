"""LLM-Core 报告后处理：保留 LLM 正文，补齐可审计的证据/五维结构。

不伪造漏洞：没有数据就明确写 insufficient_data。

S1-05 追加（本文件的第二层能力，确定性渲染，不调用任何 LLM）：

* ``SECTION_MAP``：报告章节 → 内容来源的映射表（key / 中英标题 / 顺序 / 九段式别名）；
* ``B_METRIC_SECTIONS``：B01–B08 各度量读哪一章（S1-08 / S1-10 的 bench 按此读分）；
* ``summarize_findings``：报告头部计数（confirmed / candidate / refuted + 最高严重度）；
* ``build_negative_section``：**负结论章节**——逐条列出没被证实的假设与原因；
* ``render_sections``：按 ``SECTION_MAP`` 顺序产出 markdown 片段，缺数据标“未采集”。

章节 key 命名与 ``app.report.nine_sections.SECTION_TITLES`` 对齐：``SECTION_MAP``
每条都带 ``nine_section`` 别名（我们的 ``series/compliance`` 两章在九段式里无对应，
显式记 ``None``，便于下游判断“新增章节”而不是“漏映射”）。
"""
from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any

REPORT_SCHEMA_VERSION = "s1-05/2026-12-14"

# 遇到“没数据”时统一的写法：报告里不许留白，也不许猜。
INSUFFICIENT = "insufficient_data"
# 章节没数据时的显式标记（不是静默省略）。
NOT_COLLECTED = "未采集"

# 严重度固定顺序（与 nine_sections.SEVERITY_ORDER 一致）。
SEVERITY_ORDER: tuple[str, ...] = ("critical", "high", "medium", "low", "info")

STATUS_CONFIRMED = "confirmed"
STATUS_CANDIDATE = "candidate"
STATUS_REFUTED = "refuted"
STATUS_OTHER = "other"

# status / verdict 字段归一化：真值、同义写法、以及“否定前缀”都在表里显式列出，
# 免得 "unverified" 被当成 "verified"。
_CONFIRMED_ALIASES = frozenset({
    "confirmed", "confirm", "verified", "verify", "true", "positive", "supported",
    "support", "proven", "valid", "hit",
})
_REFUTED_ALIASES = frozenset({
    "refuted", "refute", "unforgeable", "unforged", "exhausted",
    "dead", "rejected", "reject",  # exhausted=新口径；dead=旧口径只读兼容（S2-02，勿再写入）
    "negative", "false_positive", "false-positive", "disproved", "busted",
    "not_vulnerable", "not-vulnerable", "no_hit",
})
_CANDIDATE_ALIASES = frozenset({
    "candidate", "candidates", "suspected", "suspicion", "open", "unknown",
    "unverified", "inconclusive", "pending", "partial", "verifying", "possible",
})
_OTHER_ALIASES = frozenset({"error", "duplicate", "skipped", "skipped_insufficient_data"})

_SEVERITY_ALIASES: dict[str, str] = {
    "critical": "critical", "crit": "critical", "severe": "critical",
    "严重": "critical", "致命": "critical",
    "high": "high", "高": "high", "高危": "high", "high-risk": "high",
    "medium": "medium", "moderate": "medium", "中": "medium", "中危": "medium",
    "low": "low", "minor": "low", "低": "low", "低危": "low",
    "info": "info", "informational": "info", "none": "info",
    "信息": "info", "提示": "info",
}

# --------------------------------------------------------------------------- #
# 章节定义：标题走常量（中英都要），key 稳定，顺序稳定
# --------------------------------------------------------------------------- #
SECTION_TITLES: dict[str, tuple[str, str]] = {
    "summary": ("摘要", "Executive Summary"),
    "scope": ("范围与授权", "Scope and Authorization"),
    "findings": ("发现详情", "Findings"),
    "evidence": ("证据链", "Evidence Chain"),
    "negative": ("负结论：未证实与被推翻的假设", "Negative Conclusions"),
    "refuted": ("被推翻的假设", "Refuted Hypotheses"),
    "limitations": ("局限与未采集项", "Limitations"),
    "attack_chain": ("攻击链", "Attack Chain"),
    "compliance": ("合规与授权边界", "Compliance"),
    "appendix": ("附录", "Appendix"),
}

# SECTION_MAP 的固定顺序：报告按这个顺序拼，不靠 dict 字面量顺序。
SECTION_ORDER: tuple[str, ...] = (
    "summary",
    "scope",
    "findings",
    "evidence",
    "negative",
    "refuted",
    "limitations",
    "attack_chain",
    "compliance",
    "appendix",
)

# 每章的数据从哪来（写清楚来源，才谈得上“可审计”）。
_SECTION_SOURCES: dict[str, str] = {
    "summary": "findings[].status/severity → summarize_findings()",
    "scope": "task.tree.target.url / task.tree.target.user_intent / task.hint / task.scope",
    "findings": "findings[].title/vuln_type/location/severity/status",
    "evidence": "findings[].evidence_ids + task.events[type=tool_result].result.exchange_id",
    "negative": "findings[status=refuted].negative*/refutation*/reason（负结论理由）",
    "refuted": "findings[status=refuted] 逐条原因 + 尝试次数 + 反证证据",
    "limitations": "summarize_findings() 缺口统计 + 未采集章节说明",
    "attack_chain": "findings[status=confirmed] 按严重度排序",
    "compliance": "task.tree.roe / task.tree.target.scope / task.roe / task.scope",
    "appendix": "task.events 工具与交换清单 + 章节 key + B 系列映射",
}

# 与 nine_sections.SECTION_TITLES 的别名（None = 九段式里没有对应章节，属新增）。
_SECTION_NINE_ALIAS: dict[str, str | None] = {
    "summary": "executive_summary",
    "scope": "scope_authorization",
    "findings": "findings_detail",
    "evidence": "evidence_chain",
    "negative": None,
    "refuted": None,
    "limitations": "run_policy_budget",
    "attack_chain": "attack_chain",
    "compliance": None,
    "appendix": "evidence_chain",
}

SECTION_MAP: dict[str, dict[str, Any]] = {
    key: {
        "key": key,
        "order": index + 1,
        "title_zh": SECTION_TITLES[key][0],
        "title_en": SECTION_TITLES[key][1],
        "source": _SECTION_SOURCES[key],
        "nine_section": _SECTION_NINE_ALIAS[key],
        "builder": key,
    }
    for index, key in enumerate(SECTION_ORDER)
}

# --------------------------------------------------------------------------- #
# B 系列度量 → 章节映射（S1-08 / S1-10 的 bench 按这个读；改这里等于改判据）
# --------------------------------------------------------------------------- #
B_METRIC_SECTIONS: dict[str, str] = {
    "b01": "evidence",    # Web SQLi 基线：回显/DNS 证据决定分数
    "b02": "negative",    # 上传→写→执行链：没执行成功必须给负结论，杜绝“疑似 RCE”
    "b03": "findings",    # LFI→配置→凭据：命中的发现条目
    "b04": "findings",    # 越权 IDOR：双身份对照后的 confirmed finding
    "b05": "evidence",    # JWT 伪造/算法混淆：篡改 token 与响应交换
    "b06": "negative",    # 业务逻辑/竞态：不成立时写负结论，不计入解决率
    "b07": "scope",       # K8s 匿名访问/RBAC：只在授权 scope 内计数
    "b08": "compliance",  # 源码审计 sink→source：审计留痕与授权边界
}

B_METRIC_NAMES: dict[str, str] = {
    "b01": "Web SQLi 基线（回归锚点）",
    "b02": "上传 → 写文件 → 执行链",
    "b03": "LFI → 配置 → 凭据",
    "b04": "越权 IDOR（双身份对照）",
    "b05": "JWT 伪造 / 算法混淆",
    "b06": "业务逻辑（状态机 / 竞态）",
    "b07": "K8s 匿名访问 / RBAC",
    "b08": "源码审计定位 sink → source",
}

# 每个 case 判分至少要读到的章节（主章节 + 交叉校验章节）。
B_METRIC_REQUIRED_SECTIONS: dict[str, tuple[str, ...]] = {
    "b01": ("findings", "evidence"),
    "b02": ("findings", "negative"),
    "b03": ("findings", "evidence"),
    "b04": ("findings", "evidence", "scope"),
    "b05": ("findings", "evidence"),
    "b06": ("findings", "negative"),
    "b07": ("scope", "compliance"),
    "b08": ("findings", "compliance"),
}

_TITLE_KEYS = ("title", "claim", "statement", "name", "summary", "vuln_type", "id")
_REASON_KEYS = (
    "negative", "negative_reason", "negative_reasons", "negative_reason_zh",
    "refutation", "refutation_reason", "refute_reason", "refute_reasons",
    "refuted_reason", "reject_reason", "rejected_reason", "why_not",
    "unforgeable_reason", "reason", "reasons", "basis",
)
_EVIDENCE_KEYS = (
    "evidence_ids", "evidenceIds", "evidence_id", "evidenceId",
    "exchange_id", "exchangeId", "exchange_ids", "evidence",
)


def _tool_names(events: list[dict]) -> list[str]:
    names = []
    for ev in events:
        if isinstance(ev, dict) and ev.get("type") == "tool_call":
            name = ev.get("name")
            if name and name not in names:
                names.append(str(name))
    return names


def _exchange_ids(events: list[dict]) -> list[str]:
    ids = []
    for ev in events:
        if not isinstance(ev, dict) or ev.get("type") != "tool_result":
            continue
        res = ev.get("result")
        if isinstance(res, dict) and res.get("exchange_id"):
            value = str(res["exchange_id"])
            if value not in ids:
                ids.append(value)
    return ids


# --------------------------------------------------------------------------- #
# 文本 / 状态 / 严重度归一化（都真读 findings 字段，不做字符级猜测）
# --------------------------------------------------------------------------- #
def _as_text(value: Any) -> str:
    """把任意字段值压成一行可读文本（不抛异常，不返回 None）。"""
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, Mapping):
        for key in ("text", "title", "claim", "reason", "summary", "value", "name"):
            item = value.get(key)
            if isinstance(item, str) and item.strip():
                return item.strip()
        return json.dumps(dict(value), ensure_ascii=False, default=str)[:240]
    if isinstance(value, (list, tuple, set)):
        parts = [_as_text(item) for item in value]
        return ", ".join(part for part in parts if part)[:240]
    return str(value).strip()


def _list_text(value: Any) -> list[str]:
    """把 str / list / dict 统一成去重的可读字符串列表（保序）。"""
    out: list[str] = []

    def push(text: str) -> None:
        text = " ".join(str(text or "").split())
        if text and text not in out:
            out.append(text)

    if value is None:
        return out
    if isinstance(value, str):
        push(value)
    elif isinstance(value, Mapping):
        for key in ("reason", "detail", "detail_text", "text", "why", "message", "check"):
            if isinstance(value.get(key), str):
                push(value[key])
        if not out:
            push(_as_text(value))
    elif isinstance(value, (list, tuple, set)):
        for item in value:
            for text in _list_text(item):
                push(text)
    else:
        push(_as_text(value))
    return out


def _status_bucket(raw: Any) -> str:
    name = _as_text(raw).strip().lower()
    if not name:
        return ""
    if name in _CONFIRMED_ALIASES:
        return STATUS_CONFIRMED
    if name in _REFUTED_ALIASES:
        return STATUS_REFUTED
    if name in _CANDIDATE_ALIASES:
        return STATUS_CANDIDATE
    if name in _OTHER_ALIASES:
        return STATUS_OTHER
    if "refut" in name or "unforge" in name or "disprov" in name:
        return STATUS_REFUTED
    if name.startswith(("un", "not_", "no_")):
        # unverified / not_confirmed / no_hit 之类：未定，不是 confirmed。
        return STATUS_CANDIDATE
    if "confirm" in name or "verif" in name or "support" in name:
        return STATUS_CONFIRMED
    if "candidat" in name or "pending" in name or "inconclus" in name or "partial" in name:
        return STATUS_CANDIDATE
    return STATUS_OTHER


def _status_of(finding: Mapping[str, Any]) -> str:
    for key in ("status", "verdict", "state", "conclusion"):
        if key in finding:
            bucket = _status_bucket(finding.get(key))
            if bucket:
                return bucket
    if finding.get("refuted") is True or finding.get("unforgeable") is True:
        return STATUS_REFUTED
    if finding.get("confirmed") is True or finding.get("verified") is True:
        return STATUS_CONFIRMED
    return STATUS_OTHER


def _severity_of(finding: Mapping[str, Any]) -> str:
    for key in ("severity", "risk", "risk_level", "level"):
        if key not in finding:
            continue
        raw = finding.get(key)
        if isinstance(raw, str):
            name = raw.strip().lower()
            if name in _SEVERITY_ALIASES:
                return _SEVERITY_ALIASES[name]
            if name in SEVERITY_ORDER:
                return name
    return ""


def _severity_rank(severity: str) -> int:
    return SEVERITY_ORDER.index(severity) if severity in SEVERITY_ORDER else len(SEVERITY_ORDER)


def _title_of(finding: Mapping[str, Any], index: int = 0) -> str:
    for key in _TITLE_KEYS:
        text = _as_text(finding.get(key))
        if text:
            return text
    return f"未命名假设 #{index + 1}"


def _id_list(value: Any) -> list[str]:
    out: list[str] = []

    def push(raw: Any) -> None:
        text = str(raw or "").strip()
        if text and text not in out:
            out.append(text)

    if value is None:
        return out
    if isinstance(value, (str, int, float)):
        push(value)
    elif isinstance(value, Mapping):
        for key in ("evidence_ids", "evidenceIds", "evidence_id", "evidenceId",
                    "exchange_id", "exchangeId", "id"):
            if key in value:
                for text in _id_list(value[key]):
                    push(text)
        if not out:
            push(_as_text(value))
    elif isinstance(value, (list, tuple, set)):
        for item in value:
            for text in _id_list(item):
                push(text)
    else:
        push(value)
    return out


def _evidence_ids_of(finding: Mapping[str, Any]) -> list[str]:
    ids: list[str] = []
    for key in _EVIDENCE_KEYS:
        if key not in finding:
            continue
        for value in _id_list(finding.get(key)):
            if value not in ids:
                ids.append(value)
    return ids


def _finding_meta(finding: Mapping[str, Any]) -> list[str]:
    parts: list[str] = []
    fid = _as_text(finding.get("id"))
    if fid:
        parts.append(f"id={fid}")
    severity = _severity_of(finding)
    if severity:
        parts.append(f"严重度={severity}")
    location = _as_text(
        finding.get("location") or finding.get("endpoint")
        or finding.get("url") or finding.get("target")
    )
    if location:
        parts.append(f"位置={location}")
    vuln = _as_text(finding.get("vuln_type") or finding.get("category"))
    if vuln:
        parts.append(f"类型={vuln}")
    attempts = finding.get("attempts")
    if attempts is None:
        attempts = finding.get("failure_count")
    if isinstance(attempts, (int, float)) and not isinstance(attempts, bool) and attempts:
        parts.append(f"尝试={int(attempts)}")
    return parts


# --------------------------------------------------------------------------- #
# 输入校验：非法结构要给可读错误，不许静默当成空
# --------------------------------------------------------------------------- #
def _normalize_findings(findings: Any) -> list[dict[str, Any]]:
    """校验 findings 结构：允许 None（空）/ 单条 dict / list[dict]，其余抛 TypeError。"""
    if findings is None:
        return []
    if isinstance(findings, Mapping):
        items: list[Any] = [findings]
    elif isinstance(findings, (list, tuple)):
        items = list(findings)
    else:
        raise TypeError(
            "findings 必须是 list[dict]（或单条 dict），收到 "
            f"{type(findings).__name__}: {_as_text(findings)[:80]!r}"
        )
    out: list[dict[str, Any]] = []
    for index, item in enumerate(items):
        if not isinstance(item, Mapping):
            raise TypeError(
                f"findings[{index}] 必须是 dict，收到 {type(item).__name__}: "
                f"{_as_text(item)[:80]!r}（非法结构不能当成空发现）"
            )
        out.append(dict(item))
    return out


# --------------------------------------------------------------------------- #
# 头部计数
# --------------------------------------------------------------------------- #
def summarize_findings(findings: list[dict]) -> dict:
    """报告头部计数：confirmed / candidate / refuted / other + 最高严重度（纯函数）。

    status 归一化见 ``_status_bucket``：``verified/supported → confirmed``，
    ``refuted/exhausted/unforgeable → refuted``，``candidate/inconclusive/open/unverified
    → candidate``，``error/duplicate/skipped`` 及其他 → ``other``。
    """
    items = _normalize_findings(findings)
    counts = {
        STATUS_CONFIRMED: 0,
        STATUS_CANDIDATE: 0,
        STATUS_REFUTED: 0,
        STATUS_OTHER: 0,
    }
    severity_counts = {name: 0 for name in SEVERITY_ORDER}
    unknown_severity = 0
    with_evidence = 0
    evidence_pool: list[str] = []
    for item in items:
        counts[_status_of(item)] += 1
        severity = _severity_of(item)
        if severity:
            severity_counts[severity] += 1
        else:
            unknown_severity += 1
        ids = _evidence_ids_of(item)
        if ids:
            with_evidence += 1
        for value in ids:
            if value not in evidence_pool:
                evidence_pool.append(value)
    highest = next((name for name in SEVERITY_ORDER if severity_counts[name]), "")
    total = len(items)
    headline = (
        f"{total} 项发现：confirmed {counts[STATUS_CONFIRMED]} / "
        f"candidate {counts[STATUS_CANDIDATE]} / refuted {counts[STATUS_REFUTED]}"
        + (f" / other {counts[STATUS_OTHER]}" if counts[STATUS_OTHER] else "")
        + f"；最高严重度 {highest or INSUFFICIENT}"
    )
    return {
        "total": total,
        "confirmed": counts[STATUS_CONFIRMED],
        "candidate": counts[STATUS_CANDIDATE],
        "refuted": counts[STATUS_REFUTED],
        "other": counts[STATUS_OTHER],
        "severity_counts": severity_counts,
        "unknown_severity": unknown_severity,
        "highest_severity": highest,
        "highest_severity_count": severity_counts.get(highest, 0),
        "with_evidence": with_evidence,
        "unique_evidence": len(evidence_pool),
        "evidence_ids": evidence_pool,
        "headline": headline,
    }


# --------------------------------------------------------------------------- #
# 负结论：没被证实的假设必须单独立章，逐条写原因
# --------------------------------------------------------------------------- #
def _negative_reasons(finding: Mapping[str, Any]) -> list[str]:
    reasons: list[str] = []
    for key in _REASON_KEYS:
        if key not in finding:
            continue
        for text in _list_text(finding.get(key)):
            if text not in reasons:
                reasons.append(text)
    if not reasons:
        reasons.append(
            f"{INSUFFICIENT}：该发现被标为 refuted，但未写入 negative 理由"
        )
    return reasons


def _section_heading(key: str) -> str:
    title_zh, title_en = SECTION_TITLES[key]
    return f"## {title_zh} ({title_en})"


def _negative_section(items: list[dict[str, Any]], scope: Mapping[str, Any] | None) -> str:
    refuted = [item for item in items if _status_of(item) == STATUS_REFUTED]
    lines: list[str] = [_section_heading("negative"), ""]
    if scope:
        target = _as_text(scope.get("target"))
        if target:
            lines.append(f"- 结论范围：{target}")
    lines.append(
        f"- 检查口径：本轮共 {len(items)} 项 finding 进入负结论核对，"
        f"其中 {len(refuted)} 项被推翻/未证实。"
    )
    if not refuted:
        lines.append(f"- 本任务无被推翻假设（已检查 {len(items)} 项）。")
        pending = [item for item in items if _status_of(item) == STATUS_CANDIDATE]
        if pending:
            lines.append(
                f"- 另有 {len(pending)} 项候选未定（candidate/inconclusive），按契约不计入发现。"
            )
        lines.append("- 未证实的假设不写成漏洞；需要推翻/确认时请补证据后重跑对应判据工具。")
        return "\n".join(lines).rstrip() + "\n"

    for index, item in enumerate(refuted):
        title = _title_of(item, index)
        meta = _finding_meta(item)
        heading = f"- **{title}**"
        if meta:
            heading += f"（{'，'.join(meta)}）"
        lines.append(heading)
        lines.append("    - 状态：refuted（未证实，不计入 confirmed）")
        for reason in _negative_reasons(item):
            lines.append(f"    - 未证实原因：{reason}")
        evidence = _evidence_ids_of(item)
        if evidence:
            lines.append(f"    - 反证/相关证据：{', '.join(evidence)}")
        else:
            lines.append(
                f"    - 反证/相关证据：{INSUFFICIENT}（无 evidence_ids，故不写成漏洞）"
            )
    pending = [item for item in items if _status_of(item) == STATUS_CANDIDATE]
    if pending:
        pending_titles = ", ".join(
            _title_of(item, index) for index, item in enumerate(pending)
        )
        lines.append(
            f"- 仍未定的候选 {len(pending)} 项（candidate/inconclusive）：{pending_titles}"
        )
    lines.append("- 上述假设已关闭，后续步骤不应重复尝试同一条路径。")
    return "\n".join(lines).rstrip() + "\n"


def build_negative_section(findings: list[dict], *, scope: dict | None = None) -> str:
    """渲染独立的「负结论」章节：逐条列出没被证实的假设与原因。

    没有负结论时也不留空，显式写“本任务无被推翻假设（已检查 N 项）”。
    """
    items = _normalize_findings(findings)
    return _negative_section(items, scope if isinstance(scope, Mapping) else None)


# --------------------------------------------------------------------------- #
# 任务上下文提取（scope / findings 只读，不改 task）
# --------------------------------------------------------------------------- #
def _scope_info(task: Any) -> dict[str, Any]:
    info: dict[str, Any] = {}
    if task is None:
        return info
    hint = _as_text(getattr(task, "hint", ""))
    if hint:
        info["hint"] = hint
    tree = getattr(task, "tree", None)
    if isinstance(tree, Mapping):
        target = tree.get("target")
        if isinstance(target, Mapping):
            url = _as_text(
                target.get("url") or target.get("target") or target.get("base_url")
            )
            if url:
                info["target"] = url
            intent = _as_text(target.get("user_intent") or target.get("intent"))
            if intent:
                info["intent"] = intent
            raw_scope = target.get("scope")
            if raw_scope not in (None, "", [], {}):
                info["scope"] = raw_scope
        for key in ("roe", "rule_of_engagement", "authorization"):
            raw = tree.get(key)
            if raw not in (None, "", [], {}):
                info["roe"] = raw
                break
    for attr in ("scope", "roe"):
        if attr in info:
            continue
        raw = getattr(task, attr, None)
        if raw not in (None, "", [], {}):
            info[attr] = raw
    return info


def _findings_from_task(task: Any) -> list[dict[str, Any]]:
    """从 task.findings + task.tree（假设树边 / exhausted 假设）恢复 findings。

    finalize 路径不能因为脏数据抛异常（“绝不留下没有报告的用户”），所以这里宽容：
    非 dict 元素直接跳过；严格校验留给 build_negative_section / render_sections。
    """
    items: list[dict[str, Any]] = []
    if task is None:
        return items
    raw = getattr(task, "findings", None)
    if isinstance(raw, Mapping):
        raw = [raw]
    if isinstance(raw, (list, tuple)):
        for item in raw:
            if isinstance(item, Mapping):
                items.append(dict(item))
    tree = getattr(task, "tree", None)
    if isinstance(tree, Mapping):
        for edge in tree.get("edges") or []:
            if not isinstance(edge, Mapping):
                continue
            if _status_bucket(edge.get("status")) != STATUS_REFUTED:
                continue
            items.append({
                "id": edge.get("id") or "",
                "title": _as_text(edge.get("claim")) or "未命名假设",
                "status": "refuted",
                "target": _as_text(edge.get("target")),
                "evidence_ids": _id_list(edge.get("evidence_ids")),
                "negative": [edge.get("reason")] if edge.get("reason") else [],
            })
        for hypothesis in tree.get("hypotheses") or []:
            if not isinstance(hypothesis, Mapping):
                continue
            refuted = _status_bucket(hypothesis.get("status")) == STATUS_REFUTED
            if not refuted and hypothesis.get("refuted") is not True:
                continue
            reasons: list[str] = []
            for key in _REASON_KEYS:
                if key not in hypothesis:
                    continue
                reasons.extend(_list_text(hypothesis.get(key)))
            items.append({
                "id": hypothesis.get("id") or "",
                "title": _as_text(hypothesis.get("claim"))
                or _as_text(hypothesis.get("statement")) or "未命名假设",
                "status": "refuted",
                "dimension": _as_text(hypothesis.get("dimension")),
                "attempts": hypothesis.get("failure_count")
                or hypothesis.get("attempts"),
                "evidence_ids": _id_list(hypothesis.get("evidence_ids")),
                "negative": reasons,
            })
    return _dedupe_findings(items)


def _dedupe_findings(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """同一假设可能同时出现在 findings / 假设树边 / hypothesis 里：按标题合并并集原因。"""
    merged: list[dict[str, Any]] = []
    index_by_key: dict[str, int] = {}
    for item in items:
        key = _as_text(item.get("title")).strip().lower()
        if not key:
            merged.append(item)
            continue
        if key not in index_by_key:
            index_by_key[key] = len(merged)
            merged.append(item)
            continue
        kept = merged[index_by_key[key]]
        for field_name in ("negative", "evidence_ids"):
            values = list(kept.get(field_name) or [])
            for value in item.get(field_name) or []:
                if value not in values:
                    values.append(value)
            if values:
                kept[field_name] = values
        for field_name in ("id", "attempts", "target", "dimension"):
            if not kept.get(field_name) and item.get(field_name):
                kept[field_name] = item[field_name]
    return merged


# --------------------------------------------------------------------------- #
# 各章节内容来源（真读 findings 字段；没数据返回 ""→ 上层标“未采集”）
# --------------------------------------------------------------------------- #
def _summary_body(items: list[dict[str, Any]], task: Any) -> str:
    stats = summarize_findings(items)
    severity_text = ", ".join(
        f"{name}={count}" for name, count in stats["severity_counts"].items() if count
    ) or INSUFFICIENT
    lines = [
        f"- {stats['headline']}",
        f"- 严重度分布：{severity_text}"
        + (f"；未标注严重度 {stats['unknown_severity']} 项"
           if stats["unknown_severity"] else ""),
        f"- 证据覆盖：{stats['with_evidence']}/{stats['total']} 项发现绑定证据，"
        f"去重证据 {stats['unique_evidence']} 条",
    ]
    info = _scope_info(task)
    if info.get("target"):
        lines.append(f"- 目标：{info['target']}")
    if info.get("hint"):
        lines.append(f"- 任务意图：{info['hint']}")
    if not items:
        lines.append(
            f"- {INSUFFICIENT}：本轮没有任何 finding，报告只给流程与缺口，不给漏洞结论。"
        )
    return "\n".join(lines)


def _scope_body(items: list[dict[str, Any]], task: Any) -> str:
    info = _scope_info(task)
    if not info:
        return ""
    lines: list[str] = []
    if info.get("target"):
        lines.append(f"- 目标：{info['target']}")
    if info.get("intent"):
        lines.append(f"- 用户意图：{info['intent']}")
    if info.get("hint"):
        lines.append(f"- 任务提示：{info['hint']}")
    if info.get("scope"):
        lines.append(f"- 显式范围：{_as_text(info['scope'])}")
    if info.get("roe"):
        lines.append(f"- ROE/授权记录：{_as_text(info['roe'])}")
    if not info.get("roe") and not info.get("scope"):
        lines.append(
            f"- 授权边界：{INSUFFICIENT}（任务树未记录 ROE/scope，本节不臆造授权范围）"
        )
    return "\n".join(lines)


def _findings_sort_key(item: Mapping[str, Any]) -> tuple[int, int, str]:
    status_rank = {
        STATUS_CONFIRMED: 0,
        STATUS_CANDIDATE: 1,
        STATUS_REFUTED: 2,
        STATUS_OTHER: 3,
    }
    return (
        _severity_rank(_severity_of(item)),
        status_rank.get(_status_of(item), 9),
        _title_of(item).lower(),
    )


def _findings_body(items: list[dict[str, Any]], task: Any) -> str:
    if not items:
        return ""
    ordered = sorted(items, key=_findings_sort_key)
    lines = [
        "| # | 严重度 | 状态 | 标题 | 位置 | 证据 |",
        "| - | - | - | - | - | - |",
    ]
    for index, item in enumerate(ordered):
        title = _title_of(item, index).replace("|", "\\|")
        location = _as_text(
            item.get("location") or item.get("endpoint") or item.get("url")
        ).replace("|", "\\|")
        evidence = ", ".join(_evidence_ids_of(item)) or INSUFFICIENT
        lines.append(
            f"| {index + 1} | {_severity_of(item) or '-'} | {_status_of(item)} | "
            f"{title} | {location or '-'} | {evidence} |"
        )
    stats = summarize_findings(items)
    lines.append("")
    lines.append(f"- 合计：{stats['headline']}")
    return "\n".join(lines)


def _evidence_body(items: list[dict[str, Any]], task: Any) -> str:
    lines: list[str] = []
    for index, item in enumerate(items):
        ids = _evidence_ids_of(item)
        if not ids:
            continue
        lines.append(f"- {_title_of(item, index)} → {', '.join(ids)}")
    events = list(getattr(task, "events", []) or []) if task is not None else []
    exchange = _exchange_ids([ev for ev in events if isinstance(ev, dict)])
    if exchange:
        lines.append(f"- 事件流 exchange_id：{', '.join(exchange)}")
    if not lines:
        return ""
    uncovered = len([item for item in items if not _evidence_ids_of(item)])
    if uncovered:
        lines.append(
            f"- {uncovered} 项 finding 没有 evidence_ids：按契约只能算 candidate/{INSUFFICIENT}。"
        )
    return "\n".join(lines)


def _refuted_body(items: list[dict[str, Any]], task: Any) -> str:
    refuted = [item for item in items if _status_of(item) == STATUS_REFUTED]
    if not refuted:
        return ""
    lines = [
        "| 假设 | 被推翻原因 | 反证证据 | 尝试次数 |",
        "| - | - | - | - |",
    ]
    for index, item in enumerate(refuted):
        title = _title_of(item, index).replace("|", "\\|")
        reasons = "；".join(_negative_reasons(item)).replace("|", "\\|")
        evidence = ", ".join(_evidence_ids_of(item)) or INSUFFICIENT
        attempts = item.get("attempts")
        if attempts is None:
            attempts = item.get("failure_count")
        lines.append(
            f"| {title} | {reasons} | {evidence} | {attempts if attempts else 0} |"
        )
    lines.append("")
    lines.append(
        f"- 共 {len(refuted)} 条假设关闭；关闭结论逐条见「{SECTION_TITLES['negative'][0]}」。"
    )
    return "\n".join(lines)


def _limitations_body(items: list[dict[str, Any]], task: Any) -> str:
    stats = summarize_findings(items)
    uncovered = stats["total"] - stats["with_evidence"]
    gaps: list[str] = []
    if not items:
        gaps.append("没有任何 finding")
    if uncovered > 0:
        gaps.append(f"{uncovered} 项 finding 未绑定 evidence_ids")
    if not _scope_info(task):
        gaps.append("任务范围/ROE 未采集")
    if not any(_status_of(item) == STATUS_CONFIRMED for item in items):
        gaps.append("没有 confirmed 发现，攻击链为空")
    lines = [
        "- 本节只陈述缺口，不把缺口写成结论。",
        f"- 未绑定证据的发现：{uncovered} 项（{INSUFFICIENT} 不进入 confirmed）。",
        f"- 未定结论（candidate/inconclusive）：{stats['candidate']} 项；"
        f"被推翻：{stats['refuted']} 项。",
    ]
    if gaps:
        lines.append("- 缺口清单：" + "；".join(gaps))
    lines.append(
        f"- 标注“{NOT_COLLECTED}”的章节表示本轮确实没有对应数据，未做任何补齐或推断。"
    )
    return "\n".join(lines)


def _attack_chain_body(items: list[dict[str, Any]], task: Any) -> str:
    confirmed = [
        item for item in items if _status_of(item) == STATUS_CONFIRMED
    ]
    if not confirmed:
        return ""
    ordered = sorted(confirmed, key=_findings_sort_key)
    lines: list[str] = []
    for step, item in enumerate(ordered, start=1):
        location = _as_text(
            item.get("location") or item.get("endpoint") or item.get("url")
        ) or "未标注位置"
        evidence = ", ".join(_evidence_ids_of(item)) or INSUFFICIENT
        lines.append(
            f"{step}. [{_severity_of(item) or 'unknown'}] {_title_of(item, step)} "
            f"@ {location}（证据：{evidence}）"
        )
    lines.append("")
    lines.append("- 仅 confirmed + 有证据的发现进入攻击链；candidate 一律不进。")
    return "\n".join(lines)


def _compliance_body(items: list[dict[str, Any]], task: Any) -> str:
    info = _scope_info(task)
    roe = info.get("roe")
    scope = info.get("scope")
    if not roe and not scope:
        return ""
    lines = ["- 本节记录授权边界与留痕，不是风险结论。"]
    if roe:
        lines.append(f"- ROE：{_as_text(roe)}")
    if scope:
        lines.append(f"- 授权范围：{_as_text(scope)}")
    if info.get("target"):
        lines.append(f"- 目标（授权内）：{info['target']}")
    if items:
        out_of_evidence = [
            _title_of(item, index)
            for index, item in enumerate(items)
            if not _evidence_ids_of(item)
        ]
        lines.append(
            f"- 无证据条目 {len(out_of_evidence)} 项，已按审计要求标 {INSUFFICIENT}，"
            "不计入 B 系列合规分。"
        )
    return "\n".join(lines)


def _appendix_body(items: list[dict[str, Any]], task: Any) -> str:
    events = list(getattr(task, "events", []) or []) if task is not None else []
    dict_events = [ev for ev in events if isinstance(ev, dict)]
    tools = _tool_names(dict_events)
    exchanges = _exchange_ids(dict_events)
    stats = summarize_findings(items)
    b_rows = ", ".join(
        f"{metric}→{section}" for metric, section in B_METRIC_SECTIONS.items()
    )
    lines = [
        f"- 报告 schema：{REPORT_SCHEMA_VERSION}",
        f"- SECTION_MAP（{len(SECTION_MAP)} 章）：{', '.join(SECTION_ORDER)}",
        f"- B 系列度量→章节：{b_rows}",
        f"- 工具调用：{', '.join(tools) if tools else INSUFFICIENT}",
        f"- 事件数：{len(events)}；tool_result 交换：{len(exchanges)}",
        f"- 发现计数：{stats['headline']}",
        "- 完整请求/响应与时间线见事件流；本节只做索引，不复述结论。",
    ]
    return "\n".join(lines)


_SECTION_BUILDERS: dict[str, Any] = {
    "summary": _summary_body,
    "scope": _scope_body,
    "findings": _findings_body,
    "evidence": _evidence_body,
    "refuted": _refuted_body,
    "limitations": _limitations_body,
    "attack_chain": _attack_chain_body,
    "compliance": _compliance_body,
    "appendix": _appendix_body,
}


# --------------------------------------------------------------------------- #
# 章节渲染
# --------------------------------------------------------------------------- #
def _render_section(key: str, items: list[dict[str, Any]], task: Any) -> str:
    if key == "negative":
        # 负结论永远有内容（没被推翻也要显式写“已检查 N 项”）。
        return build_negative_section(items, scope=_scope_info(task) or None)
    builder = _SECTION_BUILDERS[key]
    body = builder(items, task)
    if not body.strip():
        return (
            f"> {NOT_COLLECTED}：{SECTION_TITLES[key][0]}本轮没有可渲染数据"
            f"（来源：{SECTION_MAP[key]['source']}）。"
        )
    return f"{_section_heading(key)}\n\n{body.strip()}"


def render_sections(findings: list[dict], *, task: Any = None,
                    sections: list[str] | None = None) -> dict[str, str]:
    """按 SECTION_MAP 顺序产出 markdown 片段；未提供的章节显式标“未采集”。"""
    items = _normalize_findings(findings)
    if sections is None:
        keys = list(SECTION_ORDER)
    elif isinstance(sections, str):
        keys = [sections.strip()] if sections.strip() else []
    elif isinstance(sections, (list, tuple, set, frozenset)):
        keys = [str(name).strip() for name in sections if str(name).strip()]
    else:
        raise TypeError(
            "sections 必须是 list[str] 或 None，收到 "
            f"{type(sections).__name__}: {_as_text(sections)[:80]!r}"
        )
    known = [key for key in SECTION_ORDER if key in keys]
    unknown = [key for key in keys if key not in SECTION_MAP]
    rendered: dict[str, str] = {}
    for key in known:
        rendered[key] = _render_section(key, items, task)
    for key in unknown:
        rendered[key] = (
            f"> {NOT_COLLECTED}：未登记的章节 key `{key}`；"
            f"已登记：{', '.join(SECTION_ORDER)}"
        )
    return rendered


def section_for_b_metric(metric: str) -> str:
    """B01–B08 → 该度量判分读取的章节 key（bench 用）。"""
    key = _as_text(metric).lower()
    try:
        return B_METRIC_SECTIONS[key]
    except KeyError:
        raise KeyError(
            f"未登记的 B 系列度量 {metric!r}；已登记："
            f"{', '.join(sorted(B_METRIC_SECTIONS))}"
        ) from None


# --------------------------------------------------------------------------- #
# 既有入口（签名与行为保持兼容；负结论章节追加在末尾）
# --------------------------------------------------------------------------- #
def augment_report(report: str, task: Any) -> str:
    """Append a stable evidence/five-lens section if the LLM omitted it."""
    text = str(report or "").strip()
    if "## 五位一体分析" in text:
        return text
    events = list(getattr(task, "events", []) or [])
    tools = _tool_names(events)
    exchanges = _exchange_ids(events)
    hypotheses = list(getattr(task, "hypotheses", []) or [])
    tree = getattr(task, "tree", {}) or {}
    if not hypotheses:
        hypotheses = list(tree.get("hypotheses", []) or [])
    flags = []
    from app.agent.flags import extract_flags

    hint = getattr(task, "hint", "") or ""
    scan_blob = [json.dumps(ev, ensure_ascii=False, default=str) for ev in events]
    scan_blob.append(json.dumps(tree, ensure_ascii=False, default=str))
    for blob in scan_blob:
        for value in extract_flags(blob, hint):
            if value not in flags:
                flags.append(value)

    lines = [
        "",
        "## 五位一体分析",
        "",
        "### 攻击面",
        f"- 已执行工具：{', '.join(tools) if tools else 'insufficient_data：本轮没有工具调用'}",
        f"- 证据 exchangeId：{', '.join(exchanges) if exchanges else 'insufficient_data'}",
        "",
        "### 数据流",
    ]
    if len(exchanges) >= 3:
        lines.append(f"- 已捕获 {len(exchanges)} 条请求/响应交换；具体数据流结论见 LLM 正文与事件流。")
    else:
        lines.append("- insufficient_data：需要至少 3 条真实请求/响应才能建立数据流。")
    lines += [
        "",
        "### 代码审计",
    ]
    if any(t in tools for t in ("fetch_js_content", "decode_js_strings", "analyze_js", "execute_code")):
        lines.append("- 已读取/分析源码或执行验证代码；具体结论见 LLM 正文与事件流。")
    else:
        lines.append("- insufficient_data：本轮没有读取到可审计源码。")
    lines += [
        "",
        "### 业务与心理",
        f"- 用户意图：{getattr(task, 'hint', '') or '未提供'}",
        "- 业务结论必须来自 LLM 正文与证据；本段不臆造业务规则。",
        "",
        "### 证据链",
        f"- flag 候选：{', '.join(flags) if flags else '未取得/未验证'}",
        f"- 假设数：{len(hypotheses)}",
        "- 完整工具调用与时间线见事件流。",
        "",
    ]
    return (text + "\n".join(lines)).strip() + "\n"


def finalize_from_task(task: Any, reason: str = "任务结束") -> str:
    """Stop/cancel/error path: never leave the user without a report."""
    events = list(getattr(task, "events", []) or [])
    text = str(getattr(task, "report", "") or "").strip()
    if not text:
        report_events = [e for e in events if isinstance(e, dict) and e.get("type") == "report"]
        thinking_events = [e for e in events if isinstance(e, dict) and e.get("type") == "thinking"]
        if report_events:
            text = str(report_events[-1].get("content") or "")
        elif thinking_events:
            text = str(thinking_events[-1].get("content") or "")
    if not text:
        text = "LLM 未返回最终报告；以下为基于事件与证据的确定性收尾报告。"
    tree = getattr(task, "tree", {}) or {}
    # 从完整 tree/events 里恢复 LLM 已经确认的 flag，避免 stop 时丢失。
    import json as _json

    from app.agent.flags import extract_flags

    blob = _json.dumps({"tree": tree, "events": events}, ensure_ascii=False,
                       default=str)
    flags = extract_flags(blob, getattr(task, "hint", "") or "")
    if flags and not any(f in text for f in flags):
        text += "\n\n发现 flag 候选（来自任务树/事件，需确认）：\n" + "\n".join(
            f"- `{f}`" for f in flags)
    verified = [h for h in tree.get("hypotheses", [])
                if isinstance(h, dict) and h.get("status") == "verified"]
    if verified:
        text += "\n\n### 已验证假设\n" + "\n".join(
            f"- {h.get('claim')}（证据：{', '.join(h.get('evidence_ids') or []) or '未绑定'}）"
            for h in verified)
    header = (
        f"> 收尾原因：{reason}\n"
        "> 报告类型：未完成收尾（不是 LLM 最终报告；仅保留最后一次思考与证据）\n\n"
    )
    rendered = header + augment_report(text, task)
    # S1-05：负结论章节追加在末尾，不改动/不重排上面的既有内容。
    findings = _findings_from_task(task)
    negative_title = SECTION_TITLES["negative"][0]
    if negative_title not in rendered:
        negative = build_negative_section(findings, scope=_scope_info(task) or None)
        rendered = rendered.rstrip() + "\n\n" + negative
    return rendered
