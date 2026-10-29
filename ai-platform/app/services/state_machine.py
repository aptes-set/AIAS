"""业务状态机推导：从 API 列表 + 实体推导状态流转 + 风险假设。

策略：
- 优先 LLM（chat_json），失败降级到内置规则
- 内置规则覆盖电商/用户/支付 3 大高频实体，保证无 LLM key 也能产出结构化结果
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

# ---------- 内置规则 fallback ----------
_RULES = {
    "order": {
        "states": ["created", "paid", "shipped", "completed", "cancelled", "refunded"],
        "transitions": [
            {"from": "created", "to": "paid", "match": ["pay", "checkout"]},
            {"from": "paid", "to": "shipped", "match": ["ship", "deliver", "dispatch"]},
            {"from": "shipped", "to": "completed", "match": ["complete", "confirm", "done"]},
            {"from": "created", "to": "cancelled", "match": ["cancel"]},
            {"from": "paid", "to": "refunded", "match": ["refund", "return"]},
        ],
        "risks": [
            {"type": "state_bypass", "desc": "直接调 ship/complete 绕过 pay 状态，白嫖商品"},
            {"type": "amount_tamper", "desc": "pay 接口篡改 amount/price 字段，低价支付"},
            {"type": "race_condition", "desc": "并发 create 触发超卖（库存竞态）"},
            {"type": "idempotency_bypass", "desc": "pay/refund 重放，重复扣款或重复退款"},
        ],
    },
    "payment": {
        "states": ["pending", "succeeded", "failed", "refunded"],
        "transitions": [
            {"from": "pending", "to": "succeeded", "match": ["confirm", "callback", "notify"]},
            {"from": "pending", "to": "failed", "match": ["fail", "error"]},
            {"from": "succeeded", "to": "refunded", "match": ["refund"]},
        ],
        "risks": [
            {"type": "negative_amount", "desc": "amount=-1 导致余额反向增加"},
            {"type": "callback_forgery", "desc": "伪造支付回调将 pending 改 succeeded"},
            {"type": "race_condition", "desc": "并发退款重复出账"},
        ],
    },
    "user": {
        "states": ["registered", "active", "disabled", "deleted"],
        "transitions": [
            {"from": "registered", "to": "active", "match": ["activate", "verify", "confirm"]},
            {"from": "active", "to": "disabled", "match": ["disable", "ban", "lock"]},
            {"from": "active", "to": "deleted", "match": ["delete"]},
        ],
        "risks": [
            {"type": "idor", "desc": "改 userId 越权查/改他人资料"},
            {"type": "privilege_escalation", "desc": "篡改 role/isAdmin 字段提权"},
            {"type": "mass_assignment", "desc": "update 接口批量绑定敏感字段"},
        ],
    },
    "refund": {
        "states": ["requested", "approved", "rejected", "refunded"],
        "transitions": [
            {"from": "requested", "to": "approved", "match": ["approve", "confirm"]},
            {"from": "requested", "to": "rejected", "match": ["reject", "deny"]},
            {"from": "approved", "to": "refunded", "match": ["execute", "done", "finish"]},
        ],
        "risks": [
            {"type": "double_refund", "desc": "同一订单重复申请退款"},
            {"type": "amount_tamper", "desc": "退款金额大于支付金额"},
        ],
    },
    "balance": {
        "states": ["init", "deposited", "withdrawn"],
        "transitions": [
            {"from": "init", "to": "deposited", "match": ["deposit", "recharge", "topup"]},
            {"from": "deposited", "to": "withdrawn", "match": ["withdraw", "cashout"]},
        ],
        "risks": [
            {"type": "negative_amount", "desc": "withdraw 传负数实现反向充值"},
            {"type": "race_condition", "desc": "并发 withdraw 突破余额上限"},
        ],
    },
}


def _match_transition_api(transition: dict, actions: dict, apis: list) -> str | None:
    match_words = transition["match"]
    for action_name, paths in actions.items():
        for kw in match_words:
            if kw in action_name:
                return paths[0] if paths else None
    for api in apis:
        p = api["path"].lower()
        if any(kw in p for kw in match_words):
            return api["path"]
    return None


def _fallback_state_machine(entities: list[dict]) -> dict:
    results = []
    for e in entities:
        name = e["name"]
        rule = _RULES.get(name)
        if not rule:
            results.append({
                "name": name,
                "states": ["unknown"],
                "transitions": [],
                "risk_hypotheses": [],
                "note": "no built-in rule; skip",
            })
            continue
        transitions = []
        for t in rule["transitions"]:
            api = _match_transition_api(t, e.get("actions", {}), e.get("apis", []))
            transitions.append({
                "from": t["from"], "to": t["to"],
                "api": api or f"(undiscovered: {t['match']})",
            })
        results.append({
            "name": name,
            "states": rule["states"],
            "transitions": transitions,
            "risk_hypotheses": rule["risks"],
        })
    return {"entities": results, "source": "fallback_rule"}


async def infer_state_machine(entities: list[dict]) -> dict:
    """优先 LLM，失败降级到规则。"""
    if not entities:
        return {"entities": [], "source": "empty"}
    try:
        from app.llm import chat_json
        system = (
            "You are a senior application-security architect. "
            "Given a list of discovered business entities and their API endpoints, "
            "infer the business state machine for each entity, then list abuse hypotheses. "
            "Return STRICT JSON: "
            '{"entities":[{"name":"order","states":["created","paid",...],'
            '"transitions":[{"from":"created","to":"paid","api":"/order/pay"}],'
            '"risk_hypotheses":[{"type":"state_bypass","desc":"..."}]}]}. '
            "Always include states, transitions, risk_hypotheses for every entity. "
            "Prioritize risks exploitable via: state bypass, IDOR, amount tamper, race condition, "
            "idempotency bypass, callback forgery, mass assignment, privilege escalation."
        )
        payload = [{"name": e["name"], "actions": e.get("actions", {}),
                    "apis": [a["path"] for a in e.get("apis", [])]} for e in entities]
        raw = await chat_json(system, payload)
        if isinstance(raw, dict) and raw.get("entities"):
            raw["source"] = "llm"
            return raw
    except Exception as ex:
        logger.warning("state_machine LLM failed (%s), falling back to rule", ex)
    return _fallback_state_machine(entities)