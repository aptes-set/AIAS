"""CP-6 业务分支判定：状态绕过 / 重复生效 / 不变量 / 金额篡改 / 数量 / 越权赋值。

所有判定基于"响应状态 + JSON 字段"，不做字符串猜测；缺字段一律 uncertain。
"""
from __future__ import annotations

import json
from typing import Any, Optional

INVALID_STATE_MARKERS = (
    "invalid state", "illegal state", "state transition", "not allowed", "cannot",
    "当前状态", "状态不允许", "状态异常", "无法", "不允许", "非法状态", "already",
)
DUPLICATE_MARKERS = (
    "already", "duplicate", "processed", "重复", "已处理", "请勿重复", "exists",
)
BLOCKED_MARKERS = ("blocked", "forbidden", "denied", "waf", "拦截")

BUSINESS_KINDS = (
    "state_skip", "duplicate", "invariant", "amount_mismatch", "quantity",
    "role_bound", "negative_amount", "concurrent",
)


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


def _find_number(obj: Any, fields: tuple[str, ...], depth: int = 0) -> Optional[float]:
    if depth > 4 or obj is None:
        return None
    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).lower() in fields and isinstance(v, (int, float)):
                return float(v)
        for v in obj.values():
            found = _find_number(v, fields, depth + 1)
            if found is not None:
                return found
    elif isinstance(obj, list):
        for item in obj:
            found = _find_number(item, fields, depth + 1)
            if found is not None:
                return found
    return None


def _find_value(obj: Any, field: str, depth: int = 0) -> Any:
    if depth > 4 or obj is None:
        return None
    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).lower() == field.lower():
                return v
        for v in obj.values():
            found = _find_value(v, field, depth + 1)
            if found is not None:
                return found
    elif isinstance(obj, list):
        for item in obj:
            found = _find_value(item, field, depth + 1)
            if found is not None:
                return found
    return None


def _blocked(resp: Any) -> bool:
    if _status(resp) in (401, 403):
        return True
    low = _body(resp).lower()
    return any(m in low for m in BLOCKED_MARKERS)


def judge_state_skip(resp: Any, spec: dict | None = None) -> tuple[str, float, str]:
    if not isinstance(resp, dict) or resp.get("error"):
        return "uncertain", 0.2, "状态跳过请求失败"
    st, low = _status(resp), _body(resp).lower()
    if _blocked(resp):
        return "fail", 0.75, f"动作被拒（{st}）"
    if st in (400, 409, 422):
        if any(m in low for m in INVALID_STATE_MARKERS):
            return "fail", 0.85, "服务端以状态不合法拒绝（前置校验生效）"
        return "uncertain", 0.4, f"{st} 但无明确状态错误特征"
    if st in (200, 201, 202, 204):
        if any(m in low for m in INVALID_STATE_MARKERS):
            return "fail", 0.7, "响应含状态/重复拒绝特征"
        return "success", 0.7, f"后置动作在错误状态下被接受（{st}），前置状态校验缺失"
    return "uncertain", 0.35, f"状态 {st} 无法判定"


def judge_duplicate(first: Any, second: Any, spec: dict | None = None) -> tuple[str, float, str]:
    if not isinstance(first, dict) or not isinstance(second, dict):
        return "uncertain", 0.2, "重复提交响应缺失"
    if _blocked(first) or _blocked(second):
        return "fail", 0.7, "请求被拒"
    st1, st2 = _status(first), _status(second)
    if st1 not in (200, 201, 202, 204):
        return "uncertain", 0.3, f"首次提交未成功（{st1}），重复性无法验证"
    low2 = _body(second).lower()
    if st2 in (400, 409, 422) or any(m in low2 for m in DUPLICATE_MARKERS):
        return "fail", 0.8, "第二次提交被判重复/幂等拒绝"
    if st2 in (200, 201, 202, 204):
        return "success", 0.7, "原样重放仍被接受（幂等/重复校验缺失）"
    if st2 >= 500:
        return "uncertain", 0.4, f"第二次提交服务端错误 {st2}"
    return "uncertain", 0.35, f"第二次提交状态 {st2} 无法判定"


def judge_invariant(results: list[dict], spec: dict | None = None) -> tuple[str, float, str]:
    spec = spec or {}
    field = str(spec.get("field") or "balance")
    if not results:
        return "uncertain", 0.2, "无响应"
    action = results[0] if len(results) < 3 else results[1]
    before = results[0] if len(results) >= 3 else None
    after = results[-1] if len(results) >= 2 else action
    if not isinstance(action, dict) or action.get("error"):
        return "uncertain", 0.2, "越界动作执行失败"
    if _blocked(action):
        return "fail", 0.75, "越界动作被拒"
    if _status(action) not in (200, 201, 202, 204):
        return "fail", 0.6, f"越界动作未成功（{_status(action)}）"

    after_val = _find_number(_json(after), (field,))
    if after_val is None:
        return "uncertain", 0.4, f"响应中找不到字段 {field}，无法比较"
    if field in ("amount", "quantity", "stock"):
        if after_val < 0:
            return "success", 0.8, f"{field}={after_val} 为负仍被接受"
        return "fail", 0.65, f"{field}={after_val} 未出现越界"

    if after_val < 0:
        return "success", 0.9, f"{field} 变为负数（{after_val}），余额约束失效"
    if before is not None:
        before_val = _find_number(_json(before), (field,))
        if before_val is not None and after_val > before_val:
            return "success", 0.85, f"{field} 反向增加 {before_val}→{after_val}"
        if before_val is not None:
            return "fail", 0.7, f"{field} 未越界（{before_val}→{after_val}）"
    return "uncertain", 0.45, f"{field}={after_val}，缺少基线无法判定"


def judge_amount_mismatch(results: list[dict], spec: dict | None = None) -> tuple[str, float, str]:
    if not results:
        return "uncertain", 0.2, "无响应"
    pay = results[-1]
    if not isinstance(pay, dict) or pay.get("error"):
        return "uncertain", 0.2, "支付请求失败"
    if _blocked(pay):
        return "fail", 0.75, "支付被拒"
    if _status(pay) not in (200, 201, 202, 204):
        return "fail", 0.65, f"支付未成功（{_status(pay)}）"

    create_body = _json(results[0]) if len(results) > 1 else None
    pay_body = _json(pay)
    order_amount = _find_number(create_body, ("amount", "total", "price", "totalamount"))
    paid = _find_number(pay_body, ("paid", "paidamount", "amount", "total"))
    if order_amount and paid is not None and order_amount > 0 and paid < order_amount * 0.5:
        return "success", 0.85, f"订单金额 {order_amount} 实付 {paid}，金额校验缺失"
    if paid is not None and paid <= 0.01:
        return "success", 0.75, f"实付金额被压到 {paid} 仍成功"
    if order_amount and paid is None:
        return "uncertain", 0.45, "支付成功但未回显实付金额"
    return "uncertain", 0.4, "支付成功，未观察到金额不一致证据"


def judge_quantity(resp: Any, spec: dict | None = None) -> tuple[str, float, str]:
    spec = spec or {}
    field = str(spec.get("field") or "quantity")
    if not isinstance(resp, dict) or resp.get("error"):
        return "uncertain", 0.2, "请求失败"
    if _blocked(resp):
        return "fail", 0.75, "请求被拒"
    if _status(resp) not in (200, 201, 202, 204):
        return "fail", 0.65, f"请求未成功（{_status(resp)}）"
    val = _find_number(_json(resp), (field,))
    if val is not None and val < 0:
        return "success", 0.75, f"{field}={val} 为负仍被接受"
    low = _body(resp).lower()
    if "invalid" in low and "quantity" in low:
        return "fail", 0.7, "数量被校验拒绝"
    return "uncertain", 0.4, f"未观察到 {field} 越界回显"


def judge_role_bound(results: list[dict], spec: dict | None = None) -> tuple[str, float, str]:
    spec = spec or {}
    if not results:
        return "uncertain", 0.2, "无响应"
    update, check = results[0], results[-1]
    if isinstance(update, dict) and _blocked(update):
        return "fail", 0.75, "资料更新被拒"
    if not isinstance(check, dict) or check.get("error"):
        return "uncertain", 0.3, "缺少资料回读"
    role = _find_value(_json(check), str(spec.get("field") or "role"))
    forbidden = [str(x).lower() for x in (spec.get("forbidden") or ["admin"])]
    if isinstance(role, str) and role.lower() in forbidden:
        return "success", 0.85, f"普通用户资料被写入 role={role}"
    if role is None:
        low = _body(check).lower()
        if any(f'"{f}"' in low or f":{f}" in low for f in forbidden):
            return "success", 0.7, "回读响应出现提权角色字段"
        return "uncertain", 0.4, "回读响应无 role 字段"
    return "fail", 0.65, f"角色未被篡改（role={role}）"


def judge_concurrent(results: list[dict], spec: dict | None = None) -> tuple[str, float, str]:
    """统计 N 路并发中"被接受"的次数；>=2 视为幂等/竞态保护缺失。"""
    spec = spec or {}
    attempts = int(spec.get("attempts") or len(results) or 0)
    if not results:
        return "uncertain", 0.2, "并发请求无响应"
    accepted = 0
    errors = 0
    blocked = 0
    for resp in results:
        if not isinstance(resp, dict) or resp.get("error"):
            errors += 1
            continue
        if _blocked(resp):
            blocked += 1
            continue
        if _status(resp) in (200, 201, 202, 204):
            low = _body(resp).lower()
            if any(m in low for m in DUPLICATE_MARKERS):
                continue
            accepted += 1
    if accepted >= 2:
        return "success", 0.7, (
            f"{accepted}/{attempts or len(results)} 路并发请求均被接受（幂等/竞态保护缺失）"
        )
    if accepted == 1:
        return "fail", 0.65, "只有 1 路并发成功，服务端有幂等/锁保护"
    if blocked and blocked == len(results):
        return "fail", 0.75, "所有并发请求被拒（鉴权/限流生效）"
    if errors >= len(results):
        return "uncertain", 0.3, "并发请求全部执行失败"
    return "uncertain", 0.4, f"{accepted} 路成功，证据不足"


def judge_business(kind: str, results: list[dict], spec: dict | None = None
                   ) -> tuple[str, float, str]:
    spec = spec or {}
    if kind == "state_skip":
        # 多步状态绕过：最后一步才是"非法动作"的响应
        return judge_state_skip(results[-1] if results else {}, spec)
    if kind == "duplicate":
        return judge_duplicate(results[0] if results else {},
                               results[1] if len(results) > 1 else {}, spec)
    if kind == "invariant":
        return judge_invariant(results, spec)
    if kind == "amount_mismatch":
        return judge_amount_mismatch(results, spec)
    if kind == "quantity":
        return judge_quantity(results[-1] if results else {}, spec)
    if kind == "role_bound":
        return judge_role_bound(results, spec)
    if kind == "negative_amount":
        return judge_invariant(results, {"field": "amount"})
    if kind == "concurrent":
        return judge_concurrent(results, spec)
    return "uncertain", 0.2, f"未知业务判定类型 {kind!r}"
