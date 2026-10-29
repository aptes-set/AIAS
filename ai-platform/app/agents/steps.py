"""多步分支的占位符解析（CP-6 状态遍历需要"上一步返回的 id"）。

支持：
    {{s1.json.id}}          第 1 步响应 body 的 JSON 字段
    {{s1.json.data.orderId}} 嵌套路径
    {{s1.status}}           响应状态码
    {{s1.headers.location}} 响应头

解析不到时替换为空字符串（让后续请求自然失败，而不是把占位符发到目标）。
"""
from __future__ import annotations

import json
import re
from typing import Any

_PLACEHOLDER_RE = re.compile(
    r"\{\{\s*s(\d+)(?:\.(json|body|status|headers))?((?:\.[A-Za-z0-9_\-]+)*)\s*\}\}"
)
_HTML_PLACEHOLDER_RE = re.compile(r"\{\{\s*s(\d+)\.html:([A-Za-z0-9_\-\[\]]+)\s*\}\}")


def _as_dict(value: Any) -> dict:
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value.strip():
        try:
            data = json.loads(value)
            return data if isinstance(data, dict) else {}
        except (json.JSONDecodeError, ValueError):
            return {}
    return {}


def _walk(obj: Any, path: list[str]) -> Any:
    cur = obj
    for key in path:
        if isinstance(cur, dict):
            cur = cur.get(key)
        elif isinstance(cur, list):
            try:
                cur = cur[int(key)]
            except (ValueError, IndexError):
                return None
        else:
            return None
        if cur is None:
            return None
    return cur


def resolve_value(result: Any, accessor: str, path: list[str]) -> Any:
    if not isinstance(result, dict):
        return None
    if accessor == "status":
        return result.get("status")
    if accessor == "headers":
        return _walk(result.get("headers") or {}, path)
    payload = _as_dict(result.get("body") or result.get("body_preview"))
    return _walk(payload, path)


def _html_input_value(html: str, name: str) -> str:
    """从 HTML input 里取 name 对应的 value（兼容 name/value 顺序）。"""
    if not html or not name:
        return ""
    tag_re = re.compile(r"<input\b[^>]*>", re.I)
    name_re = re.compile(rf"name\s*=\s*[\"']{re.escape(name)}[\"']", re.I)
    value_re = re.compile(r"value\s*=\s*[\"']([^\"']*)[\"']", re.I)
    for tag in tag_re.findall(html):
        if name_re.search(tag):
            m = value_re.search(tag)
            return m.group(1) if m else ""
    return ""


def resolve_string(text: str, results: list[Any]) -> str:
    def repl_html(match: re.Match) -> str:
        index = int(match.group(1)) - 1
        if index < 0 or index >= len(results):
            return ""
        result = results[index]
        body = str(result.get("body") or result.get("body_preview") or "") if isinstance(result, dict) else ""
        return _html_input_value(body, match.group(2))

    def repl(match: re.Match) -> str:
        index = int(match.group(1)) - 1
        accessor = match.group(2) or "json"
        path = [p for p in (match.group(3) or "").split(".") if p]
        if index < 0 or index >= len(results):
            return ""
        value = resolve_value(results[index], accessor, path)
        if value is None:
            return ""
        if isinstance(value, (dict, list)):
            return json.dumps(value, ensure_ascii=False)
        return str(value)

    text = _HTML_PLACEHOLDER_RE.sub(repl_html, text)
    return _PLACEHOLDER_RE.sub(repl, text)


def resolve_args(obj: Any, results: list[Any]) -> Any:
    """递归替换 args 里的占位符（str/dict/list）。"""
    if isinstance(obj, str):
        return resolve_string(obj, results)
    if isinstance(obj, dict):
        return {k: resolve_args(v, results) for k, v in obj.items()}
    if isinstance(obj, list):
        return [resolve_args(v, results) for v in obj]
    return obj


def has_placeholder(obj: Any) -> bool:
    if isinstance(obj, str):
        return bool(_PLACEHOLDER_RE.search(obj) or _HTML_PLACEHOLDER_RE.search(obj))
    if isinstance(obj, dict):
        return any(has_placeholder(v) for v in obj.values())
    if isinstance(obj, list):
        return any(has_placeholder(v) for v in obj)
    return False
