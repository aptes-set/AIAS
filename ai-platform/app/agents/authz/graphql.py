"""GraphQL 验证（CP-4 · 4.4）：内省开放 / 别名批量 / 深度查询。

只做低影响验证：
- 内省（introspection）只取 schema 类型名，不拉全量；
- 别名批量用 20 个 `__typename`，不针对业务字段做暴力枚举；
- 深度查询用 8 层 `__typename` 嵌套，验证深度限制，不碰真实数据。
"""
from __future__ import annotations

import json
import re
from typing import Any, Optional

INTROSPECTION_QUERY = "{__schema{queryType{name} mutationType{name} subscriptionType{name} types{name kind}}}"

ALIAS_COUNT = 20


def alias_query(field: str = "__typename", count: int = ALIAS_COUNT) -> str:
    count = max(1, min(int(count), 50))
    return "{" + " ".join(f"a{i}:{field}" for i in range(count)) + "}"


def depth_query(depth: int = 8) -> str:
    depth = max(2, min(int(depth), 20))
    node = "__typename"
    for _ in range(depth):
        node = "{__typename " + node + "}"
    return node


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


def _graphql_errors(resp: Any) -> list:
    data = _json(resp)
    if isinstance(data, dict):
        errs = data.get("errors")
        return errs if isinstance(errs, list) else []
    return []


def judge_introspection(resp: Any) -> tuple[str, float, str]:
    st, body = _status(resp), _body(resp)
    if isinstance(resp, dict) and resp.get("error"):
        return "uncertain", 0.2, f"请求失败: {str(resp.get('error'))[:120]}"
    if st in (401, 403):
        return "fail", 0.7, f"内省请求被拒（{st}）"
    if st == 200:
        low = body.lower()
        if "__schema" in low and ("querytype" in low or '"types"' in low):
            return "success", 0.9, "内省开放：返回 __schema 类型信息"
        if "introspection" in low and any(k in low for k in ("disabled", "not allowed", "forbidden")):
            return "fail", 0.85, "服务端明确禁用内省"
        errs = _graphql_errors(resp)
        if errs:
            return "fail", 0.6, "内省返回 GraphQL errors"
        return "uncertain", 0.4, "200 但未识别到内省结果"
    if st == 400:
        return "fail", 0.6, "请求被 400 拒绝（语法/策略）"
    return "uncertain", 0.3, f"状态 {st} 无法判定"


def judge_alias_batch(resp: Any, *, expect_aliases: int = ALIAS_COUNT) -> tuple[str, float, str]:
    st, body = _status(resp), _body(resp)
    if isinstance(resp, dict) and resp.get("error"):
        return "uncertain", 0.2, f"请求失败: {str(resp.get('error'))[:120]}"
    if st == 200:
        errs = _graphql_errors(resp)
        data = _json(resp)
        payload = data.get("data") if isinstance(data, dict) else None
        if isinstance(payload, dict):
            aliases = [k for k in payload if isinstance(k, str) and k.startswith("a")]
            if len(aliases) >= max(3, expect_aliases // 2) and not errs:
                return "success", 0.7, (
                    f"批量查询被接受：一次返回 {len(aliases)} 个别名结果（可放大爆破/枚举）"
                )
        low = body.lower()
        if low.count("__typename") >= max(3, expect_aliases // 2):
            return "success", 0.7, f"批量查询被接受：响应含 {low.count('__typename')} 个别名结果"
        if errs:
            msg = json.dumps(errs, ensure_ascii=False)[:160]
            return "fail", 0.65, f"批量查询被 GraphQL 错误拒绝: {msg}"
        return "uncertain", 0.4, "200 但未观察到批量结果"
    if st in (400, 429):
        return "fail", 0.6, f"批量查询被拒（{st}）"
    return "uncertain", 0.3, f"状态 {st} 无法判定"


def judge_depth(resp: Any, *, depth: int = 8) -> tuple[str, float, str]:
    st, body = _status(resp), _body(resp)
    if isinstance(resp, dict) and resp.get("error"):
        return "uncertain", 0.2, f"请求失败: {str(resp.get('error'))[:120]}"
    if st == 200:
        errs = _graphql_errors(resp)
        if errs:
            msg = json.dumps(errs, ensure_ascii=False).lower()
            if any(k in msg for k in ("depth", "complex", "max", "limit", "cost")):
                return "fail", 0.8, "深度查询被复杂度/深度限制拒绝"
            return "fail", 0.55, "深度查询返回 errors"
        data = _json(resp)
        if isinstance(data, dict) and isinstance(data.get("data"), dict):
            return "success", 0.65, f"{depth} 层嵌套查询返回数据，未见深度限制（DoS 攻击面）"
        return "uncertain", 0.4, "200 但未识别到嵌套结果"
    if st == 400:
        return "fail", 0.6, "深度查询被 400 拒绝"
    return "uncertain", 0.3, f"状态 {st} 无法判定"


def plan(signal: str, *, endpoint: Optional[str] = None,
         attacker_session: str = "attacker") -> dict[str, Any]:
    """给出内省/批量/深度三条分支骨架。endpoint 缺省时从信号里找 /graphql。"""
    url = endpoint or _find_graphql_endpoint(signal)
    if not url:
        return {"ok": False, "reason": "未找到 GraphQL 端点（URL 含 /graphql 或显式传入端点）"}

    def _post(query: str, label: str) -> dict[str, Any]:
        return {
            "method": "POST",
            "url": url,
            "headers": {"Content-Type": "application/json", "Accept": "application/json"},
            "body": json.dumps({"query": query}),
            "sessionId": attacker_session,
            "label": label,
        }

    return {
        "ok": True,
        "endpoint": url,
        "branches": [
            {
                "id": "graphql-introspection",
                "hypothesis": "GraphQL 内省开放，Schema 可被完整枚举",
                "args": _post(INTROSPECTION_QUERY, "graphql:introspection"),
                "judge": {"kind": "graphql_introspection"},
            },
            {
                "id": "graphql-alias-batch",
                "hypothesis": "别名批量查询未限流，可用于放大枚举/暴力破解",
                "args": _post(alias_query(), "graphql:alias"),
                "judge": {"kind": "graphql_alias", "expect_aliases": ALIAS_COUNT},
            },
            {
                "id": "graphql-depth",
                "hypothesis": "缺少查询深度/复杂度限制，可构造深嵌套查询消耗服务端资源",
                "args": _post(depth_query(), "graphql:depth"),
                "judge": {"kind": "graphql_depth", "depth": 8},
            },
        ],
    }


def _find_graphql_endpoint(text: Any) -> Optional[str]:
    if not isinstance(text, str):
        return None
    for m in re.finditer(r"https?://[^\s\"'<>\])]+", text):
        url = m.group(0)
        low = url.lower()
        if "graphql" in low or low.rstrip("/").endswith("/gql"):
            return url
    return None
