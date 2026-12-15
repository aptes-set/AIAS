"""结论回注任务树（TREE-01..TREE-03）。

问题：判据类工具（``authz_compare.compare`` / ``mutate_compare`` / ``critic``）已经能
给出 ``confirmed`` / ``refuted``，但结论只落在 observation 里——下一步的决策上下文
看不到"这条假设已经被证实/证伪"，于是模型重新开一条一模一样的假设，任务原地打转。

本模块把"判定"翻成任务树上的**边**：

    confirmed  → 假设 → 机制/目标 的边，``status=confirmed``
    refuted    → 假设标 ``exhausted``，并写一条 ``pivot`` 边（``status=exhausted`` + 原因），
                 告诉下一步"这条路走不通，别再试了"
    partial / inconclusive → 不写边（证据不足不是结论），只记 reason

三条硬约束：

1. **无证据不写边**。``evidence_ids`` 为空 → 直接返回 ``rejected`` +
   ``reason=edge_without_evidence``，树一个字节都不动。这是负向用例，
   也是"模型自己说确认了"和"证据说确认了"的区别所在。
2. **幂等**。同一 ``(假设, 目标, 关系)`` 只保留一条边：重复判定更新 ``evidence_ids``
   与 ``status``，不新增重复边（否则树会被同一结论刷爆）。
3. **新发现回填目标模型**。judge 里新出现的 endpoint / actor 写进
   ``tree.target_model``（去重、有上限），并产生 ``target_model_updated`` 事件，
   让下游（projection / 报告）能看见"这个面是新发现的"。

纯函数：不联网、不写库、不读环境变量；``apply_verdict`` 返回新树与事件，
由调用方（service / worker）决定怎么落库。
"""
from __future__ import annotations

import copy
import hashlib
from typing import Any, Iterable

VERDICT_CONFIRMED = "confirmed"
VERDICT_REFUTED = "refuted"
VERDICT_PARTIAL = "partial"
VERDICT_INCONCLUSIVE = "inconclusive"

REASON_NO_EVIDENCE = "edge_without_evidence"
REASON_NO_HYPOTHESIS = "hypothesis_missing"
REASON_NOT_A_VERDICT = "not_a_verdict"

RELATION_CONFIRMS = "confirms"
RELATION_PIVOT = "pivot"

STATUS_CONFIRMED = "confirmed"
STATUS_EXHAUSTED = "exhausted"

EDGE_LIMIT = 40
ENDPOINT_LIMIT = 40
ACTOR_LIMIT = 20

_TARGET_MODEL_KEYS = ("endpoints", "actors")


# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
def _slug(value: Any, limit: int = 60) -> str:
    return " ".join(str(value or "").split())[:limit]


def node_id(kind: str, value: Any) -> str:
    """节点 id：同类同值稳定（重复判定不会造成节点漂移）。"""
    digest = hashlib.sha1(f"{kind}:{value}".encode("utf-8", "replace")).hexdigest()[:10]
    return f"{kind}:{digest}"


def _edge_id(source: str, target: str, relation: str) -> str:
    digest = hashlib.sha1(f"{source}|{target}|{relation}".encode("utf-8")).hexdigest()[:10]
    return f"e:{digest}"


def _dedupe(values: Iterable[Any], limit: int = EDGE_LIMIT) -> list[str]:
    out: list[str] = []
    for value in values or []:
        text = str(value or "").strip()
        if text and text not in out:
            out.append(text)
    return out[-limit:]


def normalize_verdict(verdict: Any) -> str:
    """接受字符串或判据工具原始结果（``{"verdict": ...}``）。"""
    if isinstance(verdict, dict):
        for key in ("verdict", "outcome", "result", "status"):
            value = verdict.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip().lower()
        return ""
    return str(verdict or "").strip().lower()


def evidence_of(verdict: Any) -> list[str]:
    """从判据结果里取证据 id（顶层或 ``evidence.evidence_ids``）。"""
    if not isinstance(verdict, dict):
        return []
    ids: list[str] = []
    for key in ("evidence_ids", "evidenceId", "exchangeId", "exchange_id"):
        value = verdict.get(key)
        if isinstance(value, str) and value.strip():
            ids.append(value.strip())
        elif isinstance(value, list):
            ids.extend(str(item).strip() for item in value if str(item or "").strip())
    evidence = verdict.get("evidence")
    if isinstance(evidence, dict):
        for key in ("evidence_ids", "exchange_id", "exchangeId"):
            value = evidence.get(key)
            if isinstance(value, str) and value.strip():
                ids.append(value.strip())
            elif isinstance(value, list):
                ids.extend(str(item).strip() for item in value if str(item or "").strip())
    return _dedupe(ids)


def _hypotheses(tree: dict[str, Any]) -> list[dict[str, Any]]:
    items = tree.get("hypotheses")
    if not isinstance(items, list):
        items = []
        tree["hypotheses"] = items
    return items


def _edges(tree: dict[str, Any]) -> list[dict[str, Any]]:
    items = tree.get("edges")
    if not isinstance(items, list):
        items = []
        tree["edges"] = items
    return items


def _target_model(tree: dict[str, Any]) -> dict[str, Any]:
    model = tree.get("target_model")
    if not isinstance(model, dict):
        model = {}
        tree["target_model"] = model
    return model


def _find_hypothesis(tree: dict[str, Any], *, hypothesis_id: str, claim_key: str) -> dict[str, Any] | None:
    for item in _hypotheses(tree):
        if not isinstance(item, dict):
            continue
        if hypothesis_id and str(item.get("id") or "") == hypothesis_id:
            return item
        if claim_key and str(item.get("claim_key") or "") == claim_key:
            return item
    return None


# --------------------------------------------------------------------------- #
# 目标模型回填
# --------------------------------------------------------------------------- #
def update_target_model(
    tree: dict[str, Any],
    *,
    endpoints: Iterable[Any] | None = None,
    actors: Iterable[Any] | None = None,
    sources: Iterable[Any] | None = None,
) -> dict[str, Any] | None:
    """把新发现的 endpoint / actor 写进 ``tree.target_model``。

    :return: 事件 payload（有新东西）或 ``None``（没有变化，不写事件）
    """
    model = _target_model(tree)
    added: dict[str, list[str]] = {}
    sources_list = _dedupe(sources or [], 10)
    for key, values, limit in (
        ("endpoints", endpoints, ENDPOINT_LIMIT),
        ("actors", actors, ACTOR_LIMIT),
    ):
        incoming = _dedupe(values or [], limit)
        if not incoming:
            continue
        current = model.get(key)
        current_list = [str(item) for item in current] if isinstance(current, list) else []
        fresh = [item for item in incoming if item not in current_list]
        if not fresh:
            continue
        model[key] = (current_list + fresh)[-limit:]
        added[key] = fresh
    if not added:
        return None
    return {
        "type": "target_model_updated",
        "added": added,
        "target_model": {key: model.get(key) for key in _TARGET_MODEL_KEYS},
        "sources": sources_list,
    }


# --------------------------------------------------------------------------- #
# 主入口
# --------------------------------------------------------------------------- #
def apply_verdict(
    tree: dict[str, Any] | None,
    verdict: Any,
    *,
    evidence_ids: Iterable[Any] | None = None,
    hypothesis_id: str = "",
    claim_key: str = "",
    target: str = "",
    endpoint: str = "",
    actor: str = "",
    reason: str = "",
    step: int = 0,
) -> dict[str, Any]:
    """把一条判定写进任务树。

    :return: ``{"tree": 新树, "edge": 边或 None, "rejected": bool,
                "reason": str, "events": [payload...]}``
    """
    new_tree = copy.deepcopy(tree) if isinstance(tree, dict) else {}
    events: list[dict[str, Any]] = []
    result: dict[str, Any] = {
        "tree": new_tree,
        "edge": None,
        "rejected": False,
        "reason": "",
        "events": events,
    }

    verdict_name = normalize_verdict(verdict)
    if not verdict_name:
        result["rejected"] = True
        result["reason"] = REASON_NOT_A_VERDICT
        return result

    health = _dedupe(list(evidence_ids or []) + evidence_of(verdict))

    # TREE-02：没有证据的结论不生成边（负向用例；树不动）。
    if not health:
        result["rejected"] = True
        result["reason"] = REASON_NO_EVIDENCE
        return result

    # TREE-03：新发现的 endpoint / actor 先回填目标模型（与是否有边无关）。
    model_event = update_target_model(
        new_tree, endpoints=[endpoint] if endpoint else [],
        actors=[actor] if actor else [], sources=health[:4],
    )
    if model_event:
        events.append(model_event)

    hypothesis = _find_hypothesis(new_tree, hypothesis_id=hypothesis_id, claim_key=claim_key)
    if hypothesis is None:
        # 没有对应假设：记一条"孤儿结论"，但不造边
        result["rejected"] = True
        result["reason"] = REASON_NO_HYPOTHESIS
        return result

    hyp_node = str(hypothesis.get("id") or node_id("hyp", claim_key or hypothesis_id))
    hypothesis["id"] = hyp_node
    target_label = target or endpoint or str(hypothesis.get("target") or "")
    target_node = node_id("target", target_label or hyp_node)
    edges = _edges(new_tree)

    if verdict_name == VERDICT_CONFIRMED:
        relation, status = RELATION_CONFIRMS, STATUS_CONFIRMED
        hypothesis["status"] = "verified"
    elif verdict_name == VERDICT_REFUTED:
        # 证伪：假设直接标 exhausted，并写 pivot 边（下一步别再开同一条）
        relation, status = RELATION_PIVOT, STATUS_EXHAUSTED
        hypothesis["status"] = "exhausted"
    else:
        # partial / inconclusive：证据不足不是结论，不造边
        result["rejected"] = False
        result["reason"] = f"no_edge_for_{verdict_name}"
        return result

    edge_id = _edge_id(hyp_node, target_node, relation)
    existing = next((item for item in edges if item.get("id") == edge_id), None)
    if existing is not None:
        # 幂等：同一结论重复回注只更新证据与原因
        existing["evidence_ids"] = _dedupe(list(existing.get("evidence_ids") or []) + health)
        existing["status"] = status
        existing["reason"] = reason or existing.get("reason") or ""
        existing["step"] = int(step or existing.get("step") or 0)
        edge = existing
    else:
        edge = {
            "id": edge_id,
            "from": hyp_node,
            "to": target_node,
            "relation": relation,
            "status": status,
            "evidence_ids": health,
            "reason": reason or "",
            "step": int(step or 0),
            "claim": _slug(hypothesis.get("claim") or hypothesis.get("statement") or "", 120),
            "target": _slug(target_label, 120),
        }
        edges.append(edge)
        if len(edges) > EDGE_LIMIT:
            del edges[: len(edges) - EDGE_LIMIT]

    hypothesis["evidence_ids"] = _dedupe(
        list(hypothesis.get("evidence_ids") or []) + health
    )
    result["edge"] = edge
    events.append({
        "type": "tree_edge_" + status,
        "edge_id": edge["id"],
        "from": edge["from"],
        "to": edge["to"],
        "relation": relation,
        "evidence_ids": health,
    })
    return result


def summarize(tree: dict[str, Any] | None) -> dict[str, Any]:
    """树的紧凑视图（给 projection / 报告用）：只有带证据的边。"""
    tree = tree if isinstance(tree, dict) else {}
    edges = [
        {
            "id": str(item.get("id") or ""),
            "from": str(item.get("from") or ""),
            "to": str(item.get("to") or ""),
            "status": str(item.get("status") or ""),
            "relation": str(item.get("relation") or ""),
            "evidence_ids": list(item.get("evidence_ids") or []),
        }
        for item in tree.get("edges") or []
        if isinstance(item, dict) and item.get("evidence_ids")
    ]
    exhausted = [
        str(item.get("id") or "")
        for item in tree.get("hypotheses") or []
        if isinstance(item, dict) and str(item.get("status") or "") in ("exhausted", "rejected")
    ]
    return {"edges": edges[-EDGE_LIMIT:], "exhausted_hypotheses": exhausted}


__all__ = [
    "EDGE_LIMIT",
    "REASON_NO_EVIDENCE",
    "REASON_NO_HYPOTHESIS",
    "RELATION_CONFIRMS",
    "RELATION_PIVOT",
    "STATUS_CONFIRMED",
    "STATUS_EXHAUSTED",
    "VERDICT_CONFIRMED",
    "VERDICT_INCONCLUSIVE",
    "VERDICT_PARTIAL",
    "VERDICT_REFUTED",
    "apply_verdict",
    "evidence_of",
    "node_id",
    "normalize_verdict",
    "summarize",
    "update_target_model",
]
