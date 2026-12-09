"""P12-D 机制库工具：按信号/领域/工具检索机制（带治理四规则）。

机制库本体在 ``app.mechanisms``（结构化先验），这里只做工具封装：
模型用 ``mechanism_lookup`` 拿“该试什么、需要什么前置条件、证据长什么样”。
"""
from __future__ import annotations

from typing import Any

from app.mechanisms.catalog import load_catalog, select_mechanisms


async def mechanism_lookup(args: dict, user_id: int = 0, task_id: str = "") -> dict:
    catalog_path = args.get("catalog_path")
    try:
        mechanisms = load_catalog(catalog_path)
    except Exception as exc:  # noqa: BLE001  目录坏了要显式说出来，不能当空库
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}",
                "reason": "机制库加载失败（JSON 不合法或字段类型不对）"}
    if not mechanisms:
        return {"ok": False, "error": "empty_catalog",
                "reason": "机制库为空：先补 knowledge/mechanisms.json"}
    roles = args.get("roles") if isinstance(args.get("roles"), list) else []
    result = select_mechanisms(
        mechanisms,
        signal=str(args.get("signal") or ""),
        domain=str(args.get("domain") or ""),
        tool=str(args.get("tool") or ""),
        tenant=str(args.get("tenant") or "public"),
        roles=roles,
        min_trust=int(args.get("min_trust") or 0),
    )
    return {
        "ok": True,
        "tool": "mechanism_lookup",
        "count": result["count"],
        "mechanisms": result["mechanisms"],
        "dropped": result["dropped"],
        "conflicts": result["conflicts"],
        "rules": result["rules"],
        "reason": (
            f"命中 {result['count']} 条机制（丢弃 {len(result['dropped'])} 条："
            f"{sorted({d['reason'] for d in result['dropped']}) or '无'}）"
        ),
    }


MECHANISM_TOOL_SCHEMAS = [
    {"type": "function", "function": {
        "name": "mechanism_lookup",
        "description": (
            "Look up attack mechanisms by signal/domain/tool. Each mechanism carries "
            "preconditions, expected evidence types, ATT&CK ids and next hints, plus "
            "governance fields (trust/ttl/acl/conflict). Dropped entries are reported "
            "with reasons."
        ),
        "parameters": {"type": "object", "properties": {
            "signal": {"type": "string", "description": "e.g. jwt / upload / race / ssrf"},
            "domain": {"type": "string", "enum": ["web", "authz", "business", "cloud", "network"]},
            "tool": {"type": "string", "description": "Tool name, e.g. jwt_forge"},
            "tenant": {"type": "string", "description": "Tenant for ACL, default public"},
            "roles": {"type": "array", "items": {"type": "string"}},
            "min_trust": {"type": "number", "description": "Drop mechanisms below this trust"},
            "catalog_path": {"type": "string", "description": "Override catalog file"},
        }, "required": []}}},
]

MECHANISM_HANDLERS = {"mechanism_lookup": mechanism_lookup}
