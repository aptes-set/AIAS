"""批量结果归纳服务（模块七/十）。

- summarize_batch：通用批量归纳（条数+字符双阈值分批）；
- summarize_scan（模块十）：扫描任务结果归纳，按 scan_task_id 缓存，
  输出整体摘要/风险分布/重点发现/修复建议，每批不超过 20 条。
LLM 不可用时降级为"按风险等级 + 关键词分组统计"的规则归纳。
"""
from __future__ import annotations

import re
import time
from collections import Counter

from app.cache import cache
from app.concurrency import batch_semaphore
from app.config import settings
from app.llm import llm

# 每批条数上限与字符数上限：双阈值先到为准，控制单批 Token 体积
MAX_BATCH_ITEMS = 20
MAX_BATCH_CHARS = 6000

BATCH_SYSTEM_PROMPT = """你是安全运营分析专家。给定一批漏洞条目（名称/等级/描述），输出 JSON 归纳：
{
  "batch_summary": "本批漏洞的整体归纳（中文，2~4 句：主要漏洞类型分布、共性风险、优先处理建议）",
  "groups": [{"name": "漏洞类型/主题", "count": 数量}]
}
只输出 JSON。groups 覆盖本批全部条目的归类。"""

BATCH_SUMMARY_PROMPT = """你是渗透测试报告撰写专家。给定一批扫描发现的漏洞条目，输出 JSON：
{
  "batch_summary": "本批发现的整体归纳（中文，2~4 句）",
  "key_findings": ["重点发现（每条一句话，指出最值得关注的漏洞及原因）"],
  "recommendations": ["修复建议（每条一句话，按优先级排列）"]
}
只输出 JSON。key_findings 不超过 3 条，recommendations 不超过 3 条。"""

RISK_LEVEL_ORDER = ("严重", "高危", "中危", "低危", "信息")

# 兜底分组关键词（按顺序优先匹配）
_FALLBACK_GROUP_PATTERNS = [
    ("SQL 注入", r"sql\s*注入|sqli"),
    ("越权/IDOR", r"越权|idor|未授权|权限提升"),
    ("XSS", r"xss|跨站脚本"),
    ("敏感信息泄露", r"硬编码|密钥|敏感信息|泄露|accesskey|api\s*key"),
    ("业务逻辑", r"逻辑|支付|优惠券|前端校验|绕过"),
    ("其他", r""),
]


def _group_fallback(name: str, description: str) -> str:
    text = f"{name} {description}"
    for group, pattern in _FALLBACK_GROUP_PATTERNS:
        if group == "其他" or re.search(pattern, text, re.IGNORECASE):
            return group
    return "其他"


def _split_batches(items: list[dict]) -> list[list[dict]]:
    """按条数/字符数双阈值切批，防止单次 LLM 调用 Token 超限。"""
    batches: list[list[dict]] = []
    current: list[dict] = []
    current_chars = 0
    for item in items:
        line_chars = len(str(item.get("vuln_name", ""))) + len(str(item.get("description", ""))) + 20
        if current and (len(current) >= MAX_BATCH_ITEMS or current_chars + line_chars > MAX_BATCH_CHARS):
            batches.append(current)
            current, current_chars = [], 0
        current.append(item)
        current_chars += line_chars
    if current:
        batches.append(current)
    return batches


def _format_batch(items: list[dict], offset: int) -> str:
    lines = []
    for i, item in enumerate(items, offset):
        level = item.get("level") or "未分级"
        desc = str(item.get("description") or "")[:120]
        lines.append(f"{i}. [{level}] {item.get('vuln_name', '未命名')} — {desc}")
    return "\n".join(lines)


async def summarize_batch(items: list[dict], context: dict | None = None) -> dict:
    """批量归纳主入口：分批 → 逐批 LLM 归纳 → 合并总体摘要。

    Fallback 按 level 聚合分组；LLM 批次按 name 合并 count。
    """
    started = time.monotonic()
    if not items:
        return {
            "summary": "No data",
            "groups": [],
            "total": 0,
            "batch_count": 0,
            "model": "rule-engine",
            "fallback": True,
            "elapsed_ms": int((time.monotonic() - started) * 1000),
        }
    batches = _split_batches(items)
    batch_summaries: list[str] = []
    group_counter: Counter = Counter()
    fallback = False

    if llm.available:
        offset = 1
        for batch in batches:
            payload = {
                "漏洞条目": _format_batch(batch, offset),
                "总条数": len(items),
            }
            offset += len(batch)
            # 批间并发同样受限（模块七），批内一次调用
            async with batch_semaphore:
                raw = await llm.chat_json(BATCH_SYSTEM_PROMPT, payload)
            if raw is None:
                fallback = True
                break
            batch_summaries.append(str(raw.get("batch_summary") or "").strip())
            for g in raw.get("groups") or []:
                if isinstance(g, dict) and g.get("name"):
                    try:
                        group_counter[str(g["name"])] += int(g.get("count") or 0)
                    except (TypeError, ValueError):
                        continue
        if fallback:
            # 任一批失败即整体降级，保证输出完整
            batch_summaries, group_counter = [], Counter()
    else:
        fallback = True

    if fallback:
        # 降级分组按 level 聚合
        level_counter = Counter(_normalize_level(i.get("level")) for i in items)
        group_counter = level_counter
        level_desc = "、".join(f"{k} {v} 条" for k, v in level_counter.most_common())
        batch_summaries = [
            f"【规则引擎归纳】共 {len(items)} 条漏洞（{level_desc}）。"
            "建议优先处理高危与严重等级条目，并结合知识库修复建议逐项整改。"
        ]

    groups = [{"name": k, "count": v} for k, v in group_counter.most_common()]
    return {
        "summary": "\n".join(s for s in batch_summaries if s),
        "groups": groups,
        "total": len(items),
        "batch_count": len(batches),
        "model": settings.llm_model if not fallback else "rule-engine",
        "fallback": fallback,
        "elapsed_ms": int((time.monotonic() - started) * 1000),
    }


# ---------------- 模块十：扫描任务归纳 ----------------

def _normalize_level(level: str | None) -> str:
    level = (level or "").strip()
    return level if level in RISK_LEVEL_ORDER else "未分级"


def _risk_distribution(items: list[dict]) -> dict[str, int]:
    counter = Counter(_normalize_level(i.get("level")) for i in items)
    # 按严重→信息顺序输出，未分级放最后
    ordered = {lv: counter[lv] for lv in RISK_LEVEL_ORDER if counter[lv]}
    if counter["未分级"]:
        ordered["未分级"] = counter["未分级"]
    return ordered


def _dedupe_cap(values: list[str], cap: int) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for v in values:
        v = str(v or "").strip()
        if v and v not in seen:
            seen.add(v)
            out.append(v)
        if len(out) >= cap:
            break
    return out


async def _summarize_chunk(batch: list[dict], offset: int, total: int) -> dict | None:
    """单批归纳：仅 llm.available 时调用 LLM；返回原始 dict，失败返回 None 由调用方降级。"""
    lines = []
    for i, item in enumerate(batch, offset):
        lines.append(
            f"{i}. [{_normalize_level(item.get('level'))}] {item.get('vuln_name', '未命名')} — {str(item.get('description') or '')[:120]}"
        )
    payload = {
        "扫描发现": "\n".join(lines),
        "起始序号": offset,
        "总条数": total,
    }
    async with batch_semaphore:
        return await llm.chat_json(BATCH_SUMMARY_PROMPT, payload)


def _fallback_summary(items: list[dict], risk_distribution: dict[str, int]) -> tuple[str, list[str], list[str]]:
    """规则引擎降级归纳：按 level 计数，保证 summary/key_findings/recommendations 非空。"""
    level_desc = "、".join(f"{k} {v} 条" for k, v in risk_distribution.items())
    group_counter: Counter = Counter()
    for item in items:
        group_counter[_group_fallback(str(item.get("vuln_name", "")), str(item.get("description", "")))] += 1
    summary = (
        f"【规则引擎归纳】扫描任务共 {len(items)} 条发现（{level_desc}）。"
        f"主要类型：{'、'.join(f'{k} {v} 条' for k, v in group_counter.most_common())}。"
        "建议优先处理严重与高危条目，并结合知识库修复建议逐项整改。"
    )
    key_findings = [
        f"{_normalize_level(i.get('level'))}｜{i.get('vuln_name', '未命名')}"
        for i in items if _normalize_level(i.get("level")) in ("严重", "高危")
    ]
    recommendations = [
        "优先修复严重与高危漏洞，验证修复后进行回归扫描",
        "对同类业务接口开展横向排查，确认是否复用相同缺陷模式",
        "将高频漏洞类型沉淀为检测规则与上线前门禁检查项",
    ]
    return [summary], key_findings, recommendations


async def summarize_scan(task_id: str, vulnerabilities: list[dict], context: dict | None = None) -> dict:
    """扫描任务归纳（模块十契约）：按 task_id 缓存，分批（≤20 条）LLM 归纳后合并。

    fallback = LLM 不可用或任一批归纳失败；缓存命中直接返回并置 cached=True。
    """
    started = time.monotonic()
    # task_id 规范化后作为缓存键的一部分（防过长/畸形 id）
    safe_id = re.sub(r"[^A-Za-z0-9_\-]", "_", str(task_id))[:64] or "unknown"

    cached = await cache.get(f"summarize:{safe_id}")
    if cached is not None:
        return {**cached, "cached": True, "elapsed_ms": int((time.monotonic() - started) * 1000)}

    batches = _split_batches(vulnerabilities)
    risk_distribution = _risk_distribution(vulnerabilities)
    batch_summaries: list[str] = []
    key_findings: list[str] = []
    recommendations: list[str] = []
    fallback = not llm.available

    if llm.available:
        offset = 1
        for batch in batches:
            raw = await _summarize_chunk(batch, offset, len(vulnerabilities))
            offset += len(batch)
            if raw is None:
                fallback = True
                break
            batch_summaries.append(str(raw.get("batch_summary") or "").strip())
            key_findings.extend(str(x) for x in (raw.get("key_findings") or []))
            recommendations.extend(str(x) for x in (raw.get("recommendations") or []))
        if fallback:
            batch_summaries, key_findings, recommendations = [], [], []

    if fallback:
        batch_summaries, key_findings, recommendations = _fallback_summary(vulnerabilities, risk_distribution)

    payload = {
        "scan_task_id": safe_id,
        "summary": "\n".join(s for s in batch_summaries if s),
        "risk_distribution": risk_distribution,
        "key_findings": _dedupe_cap(key_findings, 8),
        "recommendations": _dedupe_cap(recommendations, 8),
        "total": len(vulnerabilities),
        "batch_count": len(batches),
        "model": settings.llm_model if not fallback else "rule-engine",
        "fallback": fallback,
        "elapsed_ms": int((time.monotonic() - started) * 1000),
    }
    await cache.set(f"summarize:{safe_id}", {k: v for k, v in payload.items() if k not in ("cached", "elapsed_ms")})
    return payload
