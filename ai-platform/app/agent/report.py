"""LLM-Core 报告后处理：保留 LLM 正文，补齐可审计的证据/五维结构。

不伪造漏洞：没有数据就明确写 insufficient_data。
"""
from __future__ import annotations

import json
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
    flags = []
    for ev in events:
        if not isinstance(ev, dict):
            continue
        blob = json.dumps(ev, ensure_ascii=False, default=str)
        for candidate in ("DASCTF{", "flag{", "FLAG{"):
            start = blob.find(candidate)
            while start != -1:
                end = blob.find("}", start)
                if end != -1:
                    value = blob[start:end + 1]
                    if value not in flags:
                        flags.append(value)
                start = blob.find(candidate, start + 1)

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
