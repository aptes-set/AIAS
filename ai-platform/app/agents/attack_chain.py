"""AttackChainAgent（CP-5 · 5.4）：把已确认的 Finding 串成 ATT&CK 攻击链。

输入是 confirmed 的 finding 摘要（vuln_type / finding_id / title / location / confidence），
输出是按 kill-chain 战术顺序排列的步骤、边、覆盖度与缺口。

设计原则：
- **只串链、不升级**：链路不改变单条 Finding 的判定，也不产生新的 confirmed；
- 同一战术多条 finding 时全部保留，但顺序按置信度降序；
- 链路置信度取各步最小值（攻击链强度取决于最弱一环）；
- 缺口（missing tactics）显式列出，供 PlannerAgent 下一轮选目标。
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field, asdict
from typing import Any, Iterable, Optional

from app.agents.attack_tree import TACTICS, TACTIC_NAMES, VULN_TO_TACTIC, map_vuln_to_tactic

logger = logging.getLogger(__name__)

TACTIC_RANK = {t[0]: i for i, t in enumerate(TACTICS)}
TACTIC_ID = {t[0]: t[1] for t in TACTICS}

# 战术 → 建议尝试的漏洞类型（用于把链路缺口喂回 Planner）
TACTIC_SUGGESTIONS: dict[str, list[str]] = {}
for _vuln, _tactic in VULN_TO_TACTIC.items():
    TACTIC_SUGGESTIONS.setdefault(_tactic, []).append(_vuln)

MAX_STEPS = 12


@dataclass
class ChainStep:
    step: int
    tactic: str
    tactic_id: str
    tactic_name: str
    vuln_type: str
    finding_id: Optional[str] = None
    title: str = ""
    location: str = ""
    severity: Optional[str] = None
    confidence: float = 0.0
    intent_id: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class AttackChain:
    target: str = ""
    steps: list[ChainStep] = field(default_factory=list)
    edges: list[dict[str, str]] = field(default_factory=list)
    coverage: dict[str, int] = field(default_factory=dict)
    missing: list[str] = field(default_factory=list)
    confidence: float = 0.0
    entry_tactic: Optional[str] = None
    terminal_tactic: Optional[str] = None
    summary: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "target": self.target,
            "steps": [s.to_dict() for s in self.steps],
            "edges": self.edges,
            "coverage": self.coverage,
            "missing": self.missing,
            "confidence": self.confidence,
            "entry_tactic": self.entry_tactic,
            "terminal_tactic": self.terminal_tactic,
            "summary": self.summary,
        }


def _f(value: Any) -> float:
    try:
        return max(0.0, min(1.0, float(value or 0.0)))
    except (TypeError, ValueError):
        return 0.0


def _vuln_type(finding: dict[str, Any]) -> str:
    return str(finding.get("vuln_type") or finding.get("vulnType") or "").strip().lower()


def _normalize(findings: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for f in findings or []:
        if not isinstance(f, dict):
            continue
        vt = _vuln_type(f)
        if not vt:
            continue
        out.append({
            "vuln_type": vt,
            "finding_id": f.get("finding_id") or f.get("findingId") or f.get("id"),
            "intent_id": f.get("intent_id") or f.get("intentId") or f.get("nodeId"),
            "title": str(f.get("title") or f.get("hypothesis") or vt),
            "location": str(f.get("location") or f.get("location_url")
                            or f.get("locationUrl") or ""),
            "severity": f.get("severity"),
            "confidence": _f(f.get("confidence")),
        })
    return out


def build_chain(findings: Iterable[dict[str, Any]], *, target: str = "") -> AttackChain:
    items = _normalize(findings)

    # 同 (vuln_type, location) 去重，保留置信度更高的
    best: dict[tuple[str, str], dict[str, Any]] = {}
    for item in items:
        key = (item["vuln_type"], item["location"])
        if key not in best or item["confidence"] > best[key]["confidence"]:
            best[key] = item
    deduped = list(best.values())

    deduped.sort(key=lambda x: (TACTIC_RANK.get(map_vuln_to_tactic(x["vuln_type"]), 99),
                                -x["confidence"], x["vuln_type"]))
    deduped = deduped[:MAX_STEPS]

    steps: list[ChainStep] = []
    for i, item in enumerate(deduped, 1):
        tactic = map_vuln_to_tactic(item["vuln_type"])
        steps.append(ChainStep(
            step=i,
            tactic=tactic,
            tactic_id=TACTIC_ID.get(tactic, ""),
            tactic_name=TACTIC_NAMES.get(tactic, tactic),
            vuln_type=item["vuln_type"],
            finding_id=str(item["finding_id"]) if item["finding_id"] is not None else None,
            title=item["title"],
            location=item["location"],
            severity=item["severity"],
            confidence=item["confidence"],
            intent_id=str(item["intent_id"]) if item["intent_id"] is not None else None,
        ))

    edges = [
        {"from": f"s{steps[i].step}", "to": f"s{steps[i + 1].step}"}
        for i in range(len(steps) - 1)
    ]
    coverage: dict[str, int] = {}
    for s in steps:
        coverage[s.tactic] = coverage.get(s.tactic, 0) + 1
    missing = [t[0] for t in TACTICS if t[0] not in coverage]
    confidence = round(min((s.confidence for s in steps), default=0.0), 4)
    summary = (" → ".join(f"{s.tactic}({s.vuln_type})" for s in steps)
               if steps else "无 confirmed finding，未形成攻击链")

    return AttackChain(
        target=target,
        steps=steps,
        edges=edges,
        coverage=coverage,
        missing=missing,
        confidence=confidence,
        entry_tactic=steps[0].tactic if steps else None,
        terminal_tactic=steps[-1].tactic if steps else None,
        summary=summary,
    )


def next_targets(chain: Any, *, limit: int = 3) -> list[dict[str, Any]]:
    """从攻击链缺口生成下一轮建议（战术 + 漏洞类型），供 PlannerAgent 使用。"""
    if isinstance(chain, AttackChain):
        missing = chain.missing
        target = chain.target
    elif isinstance(chain, dict):
        missing = chain.get("missing") or []
        target = chain.get("target") or ""
    else:
        missing = []
        target = ""
    out: list[dict[str, Any]] = []
    for tactic in missing:
        suggestions = TACTIC_SUGGESTIONS.get(tactic) or []
        if not suggestions:
            continue
        out.append({
            "tactic": tactic,
            "tactic_name": TACTIC_NAMES.get(tactic, tactic),
            "vuln_types": suggestions[:5],
            "target": target,
            "rationale": f"攻击链缺少 {TACTIC_NAMES.get(tactic, tactic)} 战术节点",
        })
        if len(out) >= limit:
            break
    return out


class AttackChainAgent:
    """把一次任务里 confirmed 的 finding 串成链，并可选发事件。"""

    def __init__(self, event_bus: Any = None) -> None:
        self._event_bus = event_bus

    async def run(self, findings: Iterable[dict[str, Any]], *, target: str = "") -> dict[str, Any]:
        chain = build_chain(findings, target=target)
        payload = chain.to_dict()
        if self._event_bus is not None:
            try:
                self._event_bus.emit({
                    "type": "attack_chain_built",
                    "target": target,
                    "steps": len(chain.steps),
                    "summary": chain.summary,
                    "confidence": chain.confidence,
                })
            except Exception:  # noqa: BLE001
                logger.exception("attack_chain_built 事件发送失败")
        return payload
