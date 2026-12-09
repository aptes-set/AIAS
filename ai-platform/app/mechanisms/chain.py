"""攻击链构建（P12-D）：用机制库把**已确认**的发现串成可解释的链。

与旧实现（`app.agents.attack_chain`）的区别：

1. **不 import 旧栈**：纯新代码，只依赖机制库与传入的 findings；
2. **只接受有证据的 confirmed 发现**：status 不是 confirmed、或没有 evidence_ids 的条目
   一律拒绝（这是“为什么 confirmed”的硬门槛，不是提示）；
3. 每一步都带机制 id / 前置条件 / 证据类型 / 下一步提示，报告能直接引用；
4. 输出 `gaps`：链条断开时告诉模型“缺哪类证据、下一步该试哪个机制”。

findings 形如::

    {"id": "f1", "title": "JWT kid 目录遍历", "status": "confirmed",
     "evidence_ids": ["e1"], "mechanism": "jwt_kid_traversal",
     "url": "https://t/jwt/admin", "severity": "high"}
"""
from __future__ import annotations

from typing import Any, Iterable

from .catalog import Mechanism

CONFIRMED = {"confirmed", "verified", "true"}


def _norm(findings: Iterable[dict[str, Any]]) -> tuple[list[dict], list[dict]]:
    accepted, rejected = [], []
    for index, raw in enumerate(findings or []):
        if not isinstance(raw, dict):
            rejected.append({"index": index, "reason": "not an object"})
            continue
        status = str(raw.get("status") or "").lower()
        evidence = raw.get("evidence_ids") or raw.get("evidence") or []
        if isinstance(evidence, str):
            evidence = [evidence]
        if status not in CONFIRMED:
            rejected.append({"index": index, "id": raw.get("id"),
                             "reason": f"status={status or 'missing'} (need confirmed)"})
            continue
        if not evidence:
            rejected.append({"index": index, "id": raw.get("id"),
                             "reason": "no evidence_ids"})
            continue
        accepted.append({**raw, "evidence_ids": [str(e) for e in evidence]})
    return accepted, rejected


def _match_mechanism(finding: dict, mechanisms: list[Mechanism]) -> Mechanism | None:
    wanted = str(finding.get("mechanism") or "").strip().lower()
    if wanted:
        for mech in mechanisms:
            if mech.id.lower() == wanted:
                return mech
    blob = f"{finding.get('title', '')} {finding.get('url', '')}".lower()
    for mech in mechanisms:
        if any(sig.lower() in blob for sig in mech.signals):
            return mech
    return None


def build_chain(findings: Iterable[dict[str, Any]], mechanisms: list[Mechanism],
                target: str = "") -> dict[str, Any]:
    accepted, rejected = _norm(findings)
    if not accepted:
        return {
            "ok": False,
            "error": "no_confirmed_findings",
            "reason": (
                "没有任何 confirmed 且带 evidence_ids 的发现：链不能凭空构造"
                "（未确认的条目一律拒绝，避免报告里出现“疑似”攻击链）"
            ),
            "rejected": rejected,
            "chain": {"target": target, "steps": [], "gaps": []},
        }

    steps: list[dict[str, Any]] = []
    gaps: list[dict[str, Any]] = []
    used: set[int] = set()
    remaining = list(accepted)

    # 贪心：优先把“前置条件已被前面步骤满足”的机制排前面
    satisfied: set[str] = {str(target)} if target else set()
    while remaining:
        best_index, best_score = 0, -1
        for index, finding in enumerate(remaining):
            mech = _match_mechanism(finding, mechanisms)
            pre = set(mech.preconditions) if mech else set()
            score = len(pre & satisfied) - len(pre - satisfied)
            if score > best_score:
                best_index, best_score = index, score
        finding = remaining.pop(best_index)
        mech = _match_mechanism(finding, mechanisms)
        if mech is None:
            gaps.append({"finding": finding.get("id"),
                         "gap": "no_mechanism_matched",
                         "hint": "机制库里没有匹配的机制：先补机制或人工确认利用路径"})
        else:
            missing = [p for p in mech.preconditions if p not in satisfied]
            if missing:
                gaps.append({"finding": finding.get("id"), "mechanism": mech.id,
                             "gap": "precondition_missing", "missing": missing,
                             "hint": list(mech.next_hints)[:3]})
            satisfied.update(mech.preconditions)
            satisfied.update(mech.next_hints)
        steps.append({
            "order": len(steps) + 1,
            "finding": finding.get("id"),
            "title": finding.get("title") or "",
            "mechanism": mech.id if mech else "",
            "mechanism_name": mech.name if mech else "",
            "tools": list(mech.tools) if mech else [],
            "evidence_types": list(mech.evidence_types) if mech else [],
            "evidence_ids": finding.get("evidence_ids") or [],
            "attack": list(mech.attack) if mech else [],
            "severity": finding.get("severity") or "info",
        })

    score = 0
    for step in steps:
        score += 3 if step["severity"] in ("critical", "high") else 2 if step["severity"] == "medium" else 1
    return {
        "ok": True,
        "target": target,
        "chain": {
            "target": target,
            "steps": steps,
            "gaps": gaps,
            "length": len(steps),
            "score": score,
            "mechanisms": sorted({s["mechanism"] for s in steps if s["mechanism"]}),
        },
        "rejected": rejected,
        "next_targets": sorted({h for m in mechanisms for h in m.next_hints})[:5],
    }
