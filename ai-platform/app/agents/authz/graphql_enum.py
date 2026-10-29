"""GraphQL 内省驱动的字段枚举（CP-4 补强）。

流程（运行时）：
1. 发最小内省查询，拿到 `__schema`；
2. 解析 Query 类型字段，过滤掉需要参数的字段（避免误伤业务）；
3. 用别名批量查询**真实字段**（最多 N 个）；
4. 判定：内省成功 + 至少一个真实字段返回 data → success。

安全边界：只查 Query 上**无参数**的字段；不猜参数、不递归、不查 Mutation。
"""
from __future__ import annotations

import json
from typing import Any, Optional

INTROSPECTION_QUERY = (
    "{__schema{queryType{name} mutationType{name} "
    "types{name kind fields{name args{name type{name kind ofType{name kind}}}}}}}"
)

MAX_FIELDS = 8


def _status(resp: Any) -> int:
    try:
        return int((resp or {}).get("status") or 0)
    except (TypeError, ValueError):
        return 0


def _body(resp: Any) -> str:
    if not isinstance(resp, dict):
        return ""
    return str(resp.get("body") or resp.get("body_preview") or "")


def _json(resp: Any) -> Optional[dict]:
    body = _body(resp).strip()
    if not body:
        return None
    try:
        data = json.loads(body)
        return data if isinstance(data, dict) else None
    except (json.JSONDecodeError, ValueError):
        return None


def parse_introspection(resp: Any) -> Optional[dict[str, Any]]:
    """把内省响应解析成 {query_type, types, query_fields}。"""
    data = _json(resp)
    if not isinstance(data, dict):
        return None
    schema = (data.get("data") or {}).get("__schema") if isinstance(data.get("data"), dict) else None
    if not isinstance(schema, dict):
        return None
    query_type = ((schema.get("queryType") or {}).get("name") or "").strip()
    types: dict[str, list[dict]] = {}
    for t in schema.get("types") or []:
        if not isinstance(t, dict) or not t.get("name"):
            continue
        types[str(t["name"])] = [f for f in (t.get("fields") or []) if isinstance(f, dict)]
    query_fields = types.get(query_type, [])
    return {
        "query_type": query_type,
        "types": types,
        "query_fields": query_fields,
        "type_count": len(types),
    }


def enumeration_fields(schema: dict[str, Any], max_fields: int = MAX_FIELDS) -> list[str]:
    """Query 上无参数的字段（可安全枚举）。"""
    out: list[str] = []
    for field in schema.get("query_fields") or []:
        name = str(field.get("name") or "").strip()
        if not name or name.startswith("__"):
            continue
        if field.get("args"):
            continue
        if name not in out:
            out.append(name)
        if len(out) >= max(1, max_fields):
            break
    return out


def enumeration_query(fields: list[str]) -> str:
    """用别名把多个真实字段放进一次查询。"""
    parts = [f"f{i}:{name}" for i, name in enumerate(fields)]
    return "{" + " ".join(parts) + "}"


async def run_enum(execute_tool_fn, base_args: dict[str, Any], *,
                   max_fields: int = MAX_FIELDS,
                   user_id: int = 0, task_id: str = "") -> tuple[list[Any], Optional[dict]]:
    """执行内省 + 真实字段枚举；返回 (results, schema)。"""
    base = dict(base_args or {})
    base.setdefault("method", "POST")
    headers = {"Content-Type": "application/json", "Accept": "application/json",
               **(base.get("headers") or {})}

    async def _post(query: str, label: str) -> Any:
        args = {**base, "headers": headers, "body": json.dumps({"query": query}),
                "bodyEncoding": "raw", "label": label}
        return await execute_tool_fn("http_request", args, user_id=user_id, task_id=task_id)

    intro = await _post(INTROSPECTION_QUERY, "graphql:introspection")
    results: list[Any] = [intro]
    schema = parse_introspection(intro)
    if not schema:
        return results, None
    fields = enumeration_fields(schema, max_fields)
    if fields:
        results.append(await _post(enumeration_query(fields), "graphql:enum"))
        schema["enum_fields"] = fields
    return results, schema


def judge_enum(results: list[Any], schema: Optional[dict]) -> tuple[str, float, str]:
    if not results:
        return "uncertain", 0.2, "无响应"
    intro = results[0]
    if isinstance(intro, dict) and intro.get("error"):
        return "uncertain", 0.2, f"内省执行失败: {str(intro.get('error'))[:120]}"
    if _status(intro) in (401, 403):
        return "fail", 0.7, f"内省被拒（{_status(intro)}）"
    if not schema:
        low = _body(intro).lower()
        if "introspection" in low and any(k in low for k in ("disabled", "not allowed")):
            return "fail", 0.85, "内省被禁用"
        return "uncertain", 0.35, "内省未返回可用 schema"

    fields = schema.get("enum_fields") or enumeration_fields(schema)
    if not fields:
        return "uncertain", 0.4, "schema 中没有可安全枚举的无参字段"
    if len(results) < 2:
        return "uncertain", 0.4, "字段枚举请求未执行"
    enum_resp = results[1]
    if _status(enum_resp) in (401, 403):
        return "fail", 0.7, f"字段枚举被拒（{_status(enum_resp)}）"
    data = _json(enum_resp)
    payload = data.get("data") if isinstance(data, dict) else None
    if _status(enum_resp) == 200 and isinstance(payload, dict) and payload:
        got = [k for k in payload if k not in ("__typename",)]
        if got:
            return "success", 0.75, f"内省开放且真实字段可枚举：{', '.join(got[:6])}"
    errors = (data or {}).get("errors") if isinstance(data, dict) else None
    if errors:
        return "fail", 0.6, f"字段枚举返回 errors: {json.dumps(errors, ensure_ascii=False)[:160]}"
    return "uncertain", 0.4, "枚举请求 200 但未返回真实字段数据"
