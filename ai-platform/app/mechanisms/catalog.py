"""机制库目录：加载、规范化、按治理规则筛选。

为什么单独一套（而不是塞进 RAG 向量库）：
  机制是**结构化先验**（前置条件/证据类型/下一步），检索要按字段精确匹配，
  并且要能和 attack_chain 的“下一步该试什么”直接对齐；向量相似度在这里是干扰项。
  但治理字段与 P8 完全一致，避免出现第二套语义。
"""
from __future__ import annotations

import json
import pathlib
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterable

TRUST_ALIASES = {"high": 85, "medium": 50, "low": 20}

DEFAULT_CATALOG = pathlib.Path(__file__).resolve().parents[2] / "knowledge" / "mechanisms.json"


class MechanismError(ValueError):
    """机制定义不合法（缺字段/类型不对）。"""


@dataclass(frozen=True)
class Mechanism:
    id: str
    name: str
    domain: str
    signals: tuple[str, ...] = ()
    tools: tuple[str, ...] = ()
    preconditions: tuple[str, ...] = ()
    evidence_types: tuple[str, ...] = ()
    attack: tuple[str, ...] = ()
    next_hints: tuple[str, ...] = ()
    trust_level: int = 50
    ttl_days: int | None = None
    acl: dict[str, Any] = field(default_factory=dict)
    version: int = 1
    conflict_group: str = ""
    refs: tuple[str, ...] = ()
    updated_at: str = ""

    def expired(self, now: datetime | None = None) -> bool:
        if not self.ttl_days or not self.updated_at:
            return False
        try:
            stamp = datetime.fromisoformat(self.updated_at.replace("Z", "+00:00"))
        except ValueError:
            return False
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        now = now or datetime.now(timezone.utc)
        return (now - stamp).days > int(self.ttl_days)

    def allowed_for(self, tenant: str = "public", roles: Iterable[str] = ()) -> bool:
        """ACL：空 acl = 公共；否则 tenant 必须在 tenants 里或 roles 有交集。"""
        if not self.acl:
            return True
        tenants = set(self.acl.get("tenants") or [])
        acl_roles = set(self.acl.get("roles") or [])
        if not tenants and not acl_roles:
            return True
        if tenant and tenant in tenants:
            return True
        return bool(acl_roles & set(roles or ()))

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id, "name": self.name, "domain": self.domain,
            "signals": list(self.signals), "tools": list(self.tools),
            "preconditions": list(self.preconditions),
            "evidence_types": list(self.evidence_types),
            "attack": list(self.attack), "next_hints": list(self.next_hints),
            "trust_level": self.trust_level, "ttl_days": self.ttl_days,
            "acl": dict(self.acl), "version": self.version,
            "conflict_group": self.conflict_group, "refs": list(self.refs),
            "updated_at": self.updated_at,
        }


def normalize_mechanism(raw: dict[str, Any]) -> Mechanism:
    if not isinstance(raw, dict):
        raise MechanismError("mechanism must be an object")
    mid = str(raw.get("id") or "").strip()
    name = str(raw.get("name") or "").strip()
    if not mid or not name:
        raise MechanismError("mechanism requires id and name")
    trust = raw.get("trust_level", 50)
    if isinstance(trust, str):
        trust = TRUST_ALIASES.get(trust.lower(), 50)
    try:
        trust = int(trust)
    except (TypeError, ValueError):
        trust = 50

    def _tuple(key: str) -> tuple[str, ...]:
        value = raw.get(key) or ()
        if isinstance(value, str):
            value = [value]
        return tuple(str(v) for v in value if str(v).strip())

    acl = raw.get("acl") if isinstance(raw.get("acl"), dict) else {}
    return Mechanism(
        id=mid, name=name,
        domain=str(raw.get("domain") or "web"),
        signals=_tuple("signals"), tools=_tuple("tools"),
        preconditions=_tuple("preconditions"),
        evidence_types=_tuple("evidence_types"),
        attack=_tuple("attack"), next_hints=_tuple("next_hints"),
        trust_level=max(0, min(trust, 100)),
        ttl_days=int(raw["ttl_days"]) if raw.get("ttl_days") else None,
        acl={"tenants": list(acl.get("tenants") or []), "roles": list(acl.get("roles") or [])},
        version=int(raw.get("version") or 1),
        conflict_group=str(raw.get("conflict_group") or ""),
        refs=_tuple("refs"),
        updated_at=str(raw.get("updated_at") or ""),
    )


def load_catalog(path: str | pathlib.Path | None = None) -> list[Mechanism]:
    file = pathlib.Path(path) if path else DEFAULT_CATALOG
    if not file.is_file():
        return []
    data = json.loads(file.read_text(encoding="utf-8"))
    rows = data.get("mechanisms") if isinstance(data, dict) else data
    return [normalize_mechanism(row) for row in (rows or [])]


def select_mechanisms(mechanisms: list[Mechanism], *, signal: str = "", domain: str = "",
                      tool: str = "", tenant: str = "public", roles: Iterable[str] = (),
                      min_trust: int = 0, now: datetime | None = None) -> dict[str, Any]:
    """按四条治理规则筛选机制，并显式报告被丢弃的原因（可复核）。"""
    wanted_signal = (signal or "").lower().strip()
    wanted_domain = (domain or "").lower().strip()
    wanted_tool = (tool or "").lower().strip()
    kept: list[Mechanism] = []
    dropped: list[dict[str, Any]] = []
    groups: dict[str, list[Mechanism]] = {}

    for mech in mechanisms:
        if mech.expired(now):
            dropped.append({"id": mech.id, "reason": "expired"})
            continue
        if not mech.allowed_for(tenant, roles):
            dropped.append({"id": mech.id, "reason": "acl"})
            continue
        if mech.trust_level < min_trust:
            dropped.append({"id": mech.id, "reason": "low_trust", "trust_level": mech.trust_level})
            continue
        if wanted_domain and mech.domain.lower() != wanted_domain:
            continue
        if wanted_tool and wanted_tool not in {t.lower() for t in mech.tools}:
            continue
        if wanted_signal and wanted_signal not in {s.lower() for s in mech.signals}:
            continue
        kept.append(mech)
        if mech.conflict_group:
            groups.setdefault(mech.conflict_group, []).append(mech)

    conflicts = []
    winners: dict[str, Mechanism] = {}
    for group, rows in groups.items():
        best = max(rows, key=lambda m: (m.trust_level, m.version))
        winners[group] = best
        if len(rows) > 1:
            conflicts.append({
                "group": group,
                "winner": best.id,
                "candidates": [{"id": m.id, "trust_level": m.trust_level, "version": m.version}
                               for m in rows],
            })
    # 低 trust 不覆盖高 trust：同组内只保留 winner，其余记为 suppressed
    final: list[Mechanism] = []
    for mech in kept:
        if mech.conflict_group:
            if winners.get(mech.conflict_group) is not mech:
                dropped.append({"id": mech.id, "reason": "suppressed_by_trust",
                                "winner": winners[mech.conflict_group].id})
                continue
        final.append(mech)

    final.sort(key=lambda m: (-m.trust_level, m.id))
    return {
        "mechanisms": [m.to_dict() for m in final],
        "count": len(final),
        "dropped": dropped,
        "conflicts": conflicts,
        "rules": ["trust", "ttl", "acl", "conflict"],
        "tenant": tenant,
        "criteria": {"signal": signal, "domain": domain, "tool": tool, "min_trust": min_trust},
    }
