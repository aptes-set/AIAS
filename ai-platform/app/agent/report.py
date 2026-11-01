"""LLM-Core 报告后处理：保留 LLM 正文，补齐可审计的证据/五维结构。

不伪造漏洞：没有数据就明确写 insufficient_data。
"""
from __future__ import annotations

import json
import re
from typing import Any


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
    flag_re = re.compile(
        r"(?i)(?:DASCTF|CTF2|SXLAB)\{[A-Za-z0-9_\-+=]{4,}\}"
        r"|(?:[A-Za-z0-9_]{1,32})?flag\{[A-Za-z0-9_\-+=]{4,}\}"
    )
    scan_blob = [json.dumps(ev, ensure_ascii=False, default=str) for ev in events]
    scan_blob.append(json.dumps(tree, ensure_ascii=False, default=str))
    for blob in scan_blob:
        for value in flag_re.findall(blob):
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
    import re as _re

    blob = _json.dumps({"tree": tree, "events": events}, ensure_ascii=False,
                       default=str)
    flag_re = _re.compile(
        r"(?i)(?:DASCTF|CTF2|SXLAB)\{[A-Za-z0-9_\-+=]{4,}\}"
        r"|(?:[A-Za-z0-9_]{1,32})?flag\{[A-Za-z0-9_\-+=]{4,}\}"
    )
    flags = list(dict.fromkeys(flag_re.findall(blob)))
    if flags and not any(f in text for f in flags):
        text += "\n\n发现 flag 候选（来自任务树/事件）：\n" + "\n".join(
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
    return header + augment_report(text, task)
