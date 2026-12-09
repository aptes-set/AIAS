"""参数引导：把 input_schema 变成「模型能照着填」的东西（批 1B / 任务书 ⑤）。

旧行为：参数不对时只回 "参数不符合 input_schema: $.js_text: required"。
模型看到 required，但不知道"该填什么形状"，于是下一轮还是 `{}` ——
实测同一工具被空参调用 10~29 次（pivot_exec / js_api_extract）。

新行为：同一个失败里带上 hint（人话 + 示例）+ available（上一步可复用的 url/session/token）。

约束：
  · 纯函数、不联网、不看运行态；available 由调用方（service.step）喂进来；
  · 示例值只按「参数名 + 类型」推断，不猜业务语义；
  · 输出有界（hint ≤ 400 字符，available 每个值 ≤ 200 字符）。
"""
from __future__ import annotations

from typing import Any

# 参数名 → 示例值。没命中的按类型兜底。
_EXAMPLES: dict[str, Any] = {
    "url": "http://TARGET/path",
    "baseurl": "http://TARGET:8080",
    "entry_url": "http://TARGET/login",
    "loginurl": "http://TARGET/login",
    "targeturl": "http://TARGET/ctf",
    "authorize_url": "http://TARGET/oauth/authorize?client_id=...&redirect_uri=...",
    "rpcurl": "http://TARGET:8545",
    "host": "TARGET",
    "ports": [80, 443],
    "method": "GET",
    "path": "/app/data/sample.bin",
    "paths": ["/app/data"],
    "channel_id": "<pivot_open 返回的 channel_id>",
    "sessionid": "<session_create 返回的 sessionId>",
    "session_id": "<pivot_open/session_create 返回的 id>",
    "label": "baseline",
    "token": "<从响应/JS 里取到的 JWT>",
    "cve_id": "CVE-2021-44228",
    "query": "关键词",
    "keyword": "关键词",
    "js_text": "(function(){fetch('/api/v1/orders/'+id)})()",
    "text": "待分析文本",
    "code": "print(1)",
    "code_snippet": "const k = 'AES';",
    "content": "<html>...</html>",
    "data": "待处理数据",
    "pattern": "api/[a-z0-9_/]+",
    "name": "poc-name",
    "request": {"method": "GET", "url": "http://TARGET/api/orders/1"},
    "title": "标题",
    "vulntype": "IDOR",
    "severity": "medium",
    "findings": [{"title": "..."}],
    "steps": [{"method": "GET", "url": "http://TARGET/a"}],
    "entities": ["order"],
    "score": 7.5,
    "address": 0,
    "hex": "000100000001",
}

_TYPED: dict[str, Any] = {
    "string": "值",
    "integer": 1,
    "number": 1.0,
    "boolean": True,
    "array": ["值"],
    "object": {"key": "value"},
}


def _example_for(name: str, schema: dict[str, Any], available: dict[str, Any]) -> Any:
    """按"可复用值 > 名字表 > 类型兜底"的顺序给示例。"""
    key = str(name or "").lower()
    for avail_key, value in (available or {}).items():
        if value in (None, "", [], {}):
            continue
        if str(avail_key).lower() == key and isinstance(value, (str, int, float)):
            return value
    if key in _EXAMPLES:
        return _EXAMPLES[key]
    return _TYPED.get(str(schema.get("type") or "string"), "值")


def describe(tool: str, schema: dict[str, Any] | None,
             available: dict[str, Any] | None = None) -> dict[str, Any]:
    """返回 {required, optional, example, hint}（example 只含必填项）。"""
    schema = schema or {}
    props: dict[str, Any] = schema.get("properties") or {}
    required = [str(x) for x in (schema.get("required") or [])]
    available = available or {}
    example = {name: _example_for(name, props.get(name) or {}, available) for name in required}
    optional = [name for name in props if name not in required][:12]
    reusable = {str(k): (str(v)[:200]) for k, v in available.items()
                if v not in (None, "", [], {})}
    hint_bits = []
    if required:
        hint_bits.append("必填：" + "、".join(required))
    hint_bits.append("示例：" + _json(example))
    if reusable:
        hint_bits.append("可复用：" + _json(reusable))
    return {
        "required": required,
        "optional": optional,
        "example": example,
        "hint": ("；".join(hint_bits))[:400],
    }


def _json(value: Any) -> str:
    import json

    try:
        return json.dumps(value, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return str(value)


def invalid_args_payload(tool: str, schema: dict[str, Any] | None,
                         errors: list[str],
                         available: dict[str, Any] | None = None) -> dict[str, Any]:
    """invalid_args 的完整返回体（ok/summary/hint/available 都在这）。"""
    meta = describe(tool, schema, available)
    detail = "；".join(str(x) for x in errors[:4])
    return {
        "ok": False,
        "error": "invalid_args",
        "summary": f"{tool} 参数不符合 input_schema：{detail}",
        "hint": meta["hint"],
        "available": {k: v for k, v in (available or {}).items() if v not in (None, "", [], {})},
        "example": meta["example"],
        "required": meta["required"],
        "optional": meta["optional"],
    }
