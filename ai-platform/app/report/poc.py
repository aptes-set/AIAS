"""P5 PoC 纯函数：归一化 + Markdown 渲染（无 IO，可单测）。

PoC 是本项目的交付硬通货（契约 §1 `task_poc` / §3 第五段）：
``request_raw / response_raw / reproduce_steps / expected_result / confidence / evidence_ids``
一个都不能少。**缺什么写 insufficient_data，不补造。**

本模块只做三件事：
- 把工具入参/snake_case 与 camelCase 归一成 backend 能写的一层 dict（``build_poc_payload``）；
- 把 request/response 摘要成人类可读文本（``summarize_request`` / ``summarize_response``）；
- 把 PoC 渲染成报告里的固定小节（``build_poc_markdown``）。
"""
from __future__ import annotations

import json
from typing import Any, Iterable, Mapping

__all__ = [
    "MAX_RAW_CHARS",
    "POC_CONFIDENCES",
    "as_text",
    "truncate",
    "fence",
    "summarize_request",
    "summarize_response",
    "normalize_steps",
    "normalize_evidence_ids",
    "normalize_confidence",
    "build_poc_payload",
    "index_pocs_by_finding",
    "build_poc_markdown",
]

MAX_RAW_CHARS = 600
POC_CONFIDENCES = ("low", "medium", "high")


# --------------------------------------------------------------- 基础归一化

def as_text(value: Any) -> str:
    """任意值转稳定文本；dict/list 走 JSON，避免 ``str(dict)`` 的单引号噪音。"""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, (bytes, bytearray)):
        try:
            return value.decode("utf-8", "replace")
        except Exception:  # noqa: BLE001 解码失败不应打断报告
            return ""
    if isinstance(value, (dict, list, tuple)):
        try:
            return json.dumps(value, ensure_ascii=False, indent=2, default=str)
        except Exception:  # noqa: BLE001
            return str(value)
    return str(value)


def truncate(value: Any, limit: int = MAX_RAW_CHARS) -> str:
    body = as_text(value).strip()
    if limit <= 0 or len(body) <= limit:
        return body
    return body[:limit].rstrip() + f"\n…（已截断，原长 {len(body)} 字符）"


def fence(body: str, lang: str = "http") -> str:
    """生成围栏代码块；正文里的反引号不会破坏围栏。"""
    text = as_text(body)
    longest = 0
    run = 0
    for char in text:
        if char == "`":
            run += 1
            longest = max(longest, run)
        else:
            run = 0
    marker = "`" * max(3, longest + 1)
    return f"{marker}{lang}\n{text.rstrip()}\n{marker}"


def summarize_request(raw: Any, limit: int = MAX_RAW_CHARS) -> str:
    """请求摘要：首行（method/path）+ 截断后的全文。"""
    body = as_text(raw).strip()
    if not body:
        return "insufficient_data：poc.request_raw 为空"
    return truncate(body, limit)


def summarize_response(raw: Any, limit: int = MAX_RAW_CHARS) -> str:
    body = as_text(raw).strip()
    if not body:
        return "insufficient_data：poc.response_raw 为空（无回显漏洞请用 OOB 证据替代）"
    return truncate(body, limit)


def normalize_steps(value: Any) -> list[str]:
    """复现步骤归一化：接受 list / 多行字符串 / '1) xxx' 编号文本。"""
    items: list[str] = []
    if isinstance(value, (list, tuple)):
        raw_items = [as_text(item) for item in value]
    else:
        raw_items = as_text(value).replace("\r\n", "\n").replace("\r", "\n").split("\n")
    for item in raw_items:
        step = item.strip().lstrip("-*•").strip()
        if not step:
            continue
        # 去掉 "1)" / "1." / "步骤1:" 前缀，编号由渲染层统一生成
        for index in range(len(step)):
            if step[index] in ")）.：:":
                head = step[:index].lstrip("步骤 ")
                if head.isdigit():
                    step = step[index + 1:].strip()
                break
        if step:
            items.append(step)
    return items


def normalize_evidence_ids(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (str, bytes)):
        raw = as_text(value)
        candidates: Iterable[Any] = [part for part in raw.replace(";", ",").split(",")]
    else:
        candidates = value if isinstance(value, (list, tuple, set)) else [value]
    ids: list[str] = []
    for item in candidates:
        text = as_text(item).strip()
        if text and text not in ids:
            ids.append(text)
    return ids


def normalize_confidence(value: Any) -> str:
    text = as_text(value).strip().lower()
    return text if text in POC_CONFIDENCES else "medium"


# --------------------------------------------------------------- 写库 payload

def build_poc_payload(args: Mapping[str, Any] | None, *, task_id: str = "",
                      finding_id: str = "") -> tuple[dict[str, Any], str]:
    """把工具入参归一成 backend ``POST /pocs`` 的 body。

    返回 ``(payload, error)``：error 非空表示不可写入（缺必填），此时 payload 为空 dict。
    字段名按契约 §1 的列名（snake_case），不做静默改名。
    """
    raw = dict(args or {})
    name = as_text(raw.get("name")).strip()
    request_raw = as_text(raw.get("request") if raw.get("request") is not None
                          else raw.get("request_raw")).strip()
    if not name:
        return {}, "poc_create 需要 name（PoC 名称不能为空）"
    if not request_raw:
        return {}, "poc_create 需要 request（task_poc.request_raw 非空，禁止空 PoC）"

    payload: dict[str, Any] = {
        "name": name,
        "request_raw": request_raw,
        "response_raw": as_text(raw.get("response") if raw.get("response") is not None
                                else raw.get("response_raw")),
        "reproduce_steps": "\n".join(normalize_steps(
            raw.get("reproduce_steps") if raw.get("reproduce_steps") is not None
            else raw.get("reproduce"))),
        "expected_result": as_text(raw.get("expected") if raw.get("expected") is not None
                                   else raw.get("expected_result")),
        "evidence_ids": normalize_evidence_ids(
            raw.get("evidence_ids") if raw.get("evidence_ids") is not None
            else raw.get("evidenceIds")),
        "confidence": normalize_confidence(raw.get("confidence")),
    }
    if finding_id:
        payload["finding_id"] = as_text(finding_id)
    elif raw.get("finding_id") or raw.get("findingId"):
        payload["finding_id"] = as_text(raw.get("finding_id") or raw.get("findingId"))
    if task_id:
        payload["task_id"] = as_text(task_id)
    return payload, ""


def index_pocs_by_finding(pocs: Iterable[Any]) -> dict[str, list[dict[str, Any]]]:
    """finding_id -> [poc]；同时按 poc id 建立索引供 finding.poc_id 反查。"""
    index: dict[str, list[dict[str, Any]]] = {}
    for item in pocs or []:
        if not isinstance(item, Mapping):
            continue
        poc = dict(item)
        keys: list[str] = []
        finding_id = as_text(poc.get("finding_id") or poc.get("findingId")).strip()
        if finding_id:
            keys.append("finding:" + finding_id)
        poc_id = as_text(poc.get("id") or poc.get("poc_id") or poc.get("pocId")).strip()
        if poc_id:
            keys.append("poc:" + poc_id)
        for key in keys:
            index.setdefault(key, []).append(poc)
    return index


# --------------------------------------------------------------- 报告渲染

def build_poc_markdown(poc: Mapping[str, Any], *, level: int = 4,
                       ordinal: int = 0) -> list[str]:
    """渲染单个 PoC 小节：request/response 摘要 + 复现步骤 + 期望结果 + confidence + evidence_ids。"""
    head = min(6, max(3, level))
    name = as_text(poc.get("name")).strip() or "(未命名 PoC)"
    confidence = normalize_confidence(poc.get("confidence"))
    verified = poc.get("verified")
    verified_text = "已复现（verified=1）" if str(verified) in ("1", "True", "true") \
        else "未验证（verified=0）"
    prefix = f"{ordinal}. " if ordinal else ""
    lines: list[str] = [f"{'#' * head} {prefix}PoC：{name}", ""]
    poc_id = as_text(poc.get("id") or poc.get("poc_id") or poc.get("pocId")).strip()
    if poc_id:
        lines.append(f"- PoC id：`{poc_id}`")
    lines.append(f"- 验证状态：{verified_text}")
    lines.append(f"- confidence：{confidence}")
    steps = normalize_steps(poc.get("reproduce_steps") or poc.get("reproduce"))
    evidence_ids = normalize_evidence_ids(
        poc.get("evidence_ids") if poc.get("evidence_ids") is not None else poc.get("evidenceIds"))
    lines += ["", "**request 摘要**", "", fence(summarize_request(
        poc.get("request_raw") if poc.get("request_raw") is not None
        else poc.get("request")), "http"), ""]
    lines += ["**response 摘要**", "", fence(summarize_response(
        poc.get("response_raw") if poc.get("response_raw") is not None
        else poc.get("response")), "http"), ""]
    if steps:
        lines.append("**复现步骤**")
        lines.append("")
        for index, step in enumerate(steps, start=1):
            lines.append(f"{index}. {step}")
        lines.append("")
    else:
        lines += ["**复现步骤**：insufficient_data：PoC 未记录 reproduce_steps", ""]
    expected = as_text(poc.get("expected_result") if poc.get("expected_result") is not None
                       else poc.get("expected")).strip()
    lines.append("**期望结果**：" + (expected or "insufficient_data：PoC 未记录 expected_result"))
    if evidence_ids:
        lines.append("**evidence_ids**：" + ", ".join(f"`{item}`" for item in evidence_ids))
    else:
        lines.append("**evidence_ids**：insufficient_data：PoC 未绑定证据")
    lines.append("")
    return lines
