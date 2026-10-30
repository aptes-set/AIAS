"""事实库（P3 第二波）：任务内的事实集合 + 否定事实（负经验）。

为什么需要它：
- 编排器每个分支都产出观测，但之前**没人把它们变成可推理的事实**；
- 失败也要记（``negated`` 事实），否则搜索会一遍遍重试同一条死路。

设计：
- 只保存"已确认"的事实；``negated=True`` 表示该动作在此目标上**已被证否**；
- 事实去重按 ``(predicate, args)``，但**通配与具体值视为同一条**（A5-6）：
  具体值升级通配、通配不降级具体；不同具体值才是两条；
- 全部可 JSON 序列化，便于写进报告 / DAG。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

from app.planner.graph import Fact, matches


def _covers(general: dict, specific: dict) -> bool:
    """``general`` 是否比 ``specific`` 更宽（通配 * 或值相同）。"""
    for key, value in general.items():
        if value == "*":
            continue
        if specific.get(key) != value:
            return False
    return True


@dataclass
class FactRecord:
    predicate: str
    args: dict[str, str] = field(default_factory=dict)
    confidence: float = 1.0
    negated: bool = False
    rule: str = ""
    evidence: str = ""

    @property
    def key(self) -> tuple:
        return (self.predicate, tuple(sorted(self.args.items())), self.negated)

    def to_fact(self) -> Fact:
        return Fact.of(self.predicate, **self.args)

    def as_dict(self) -> dict:
        return {
            "predicate": self.predicate,
            "args": dict(self.args),
            "confidence": round(float(self.confidence), 3),
            "negated": self.negated,
            "rule": self.rule,
            "evidence": self.evidence,
        }


class FactStore:
    """任务内事实集合（进程内，随任务生命周期）。"""

    def __init__(self) -> None:
        self._records: dict[tuple, FactRecord] = {}

    # ---------------------------------------------------------------- 写

    def add(self, predicate: str, args: dict | None = None, *,
            confidence: float = 1.0, rule: str = "", evidence: str = "") -> FactRecord:
        record = FactRecord(predicate, {str(k): str(v) for k, v in (args or {}).items()},
                            confidence, False, rule, evidence[:240])
        self._upsert(record)
        return record

    def negate(self, predicate: str, args: dict | None = None, *,
               confidence: float = 0.8, rule: str = "", evidence: str = "") -> FactRecord:
        """记一条否定事实：这个谓词（在该参数下）**已被证否**。"""
        record = FactRecord(predicate, {str(k): str(v) for k, v in (args or {}).items()},
                            confidence, True, rule, evidence[:240])
        self._upsert(record)
        return record

    def _upsert(self, record: FactRecord) -> None:
        # A5-6：同一谓词下，通配（*）与具体值不应算两条事实。
        # - 已有通配、来了具体值 → 用具体值**升级**（信息更多）；
        # - 已有具体值、来了通配 → 丢通配（不降级）；
        # - 两个不同的具体值 → 都保留（确实是两条事实）；
        # - 否定事实保持精确匹配（避免"一个否定覆盖全部"的误剪枝）。
        if not record.negated:
            for key, old in list(self._records.items()):
                if old.negated or old.predicate != record.predicate:
                    continue
                if set(old.args) != set(record.args):
                    continue
                old_covers = _covers(old.args, record.args)
                new_covers = _covers(record.args, old.args)
                if old_covers and new_covers:
                    # 同具体度（值相同或双方都通配）：置信度高者胜
                    if record.confidence >= old.confidence:
                        self._records[key] = record
                    return
                if old_covers:
                    # old 是通配、new 是具体：升级
                    del self._records[key]
                    break
                if new_covers:
                    # new 是通配、old 是具体：不降级，直接丢弃
                    return

        old = self._records.get(record.key)
        if old is None or record.confidence >= old.confidence:
            self._records[record.key] = record

    def extend(self, records) -> int:
        added = 0
        for item in records or []:
            if isinstance(item, FactRecord):
                before = len(self._records)
                self._upsert(item)
                added += 1 if len(self._records) > before else 0
        return added

    # ---------------------------------------------------------------- 读

    def positive(self) -> list[Fact]:
        return [r.to_fact() for r in self._records.values() if not r.negated]

    def negative(self) -> list[Fact]:
        return [r.to_fact() for r in self._records.values() if r.negated]

    def is_negated(self, clause: dict) -> bool:
        """某个（可能带变量的）条款是否已被证否。"""
        return any(matches(f, clause) for f in self.negative())

    def all(self) -> list[FactRecord]:
        return list(self._records.values())

    def __len__(self) -> int:
        return len(self._records)

    # ---------------------------------------------------------------- 序列化

    def as_list(self) -> list[dict]:
        return [r.as_dict() for r in self._records.values()]

    def dump(self) -> str:
        return json.dumps(self.as_list(), ensure_ascii=False)

    @classmethod
    def load(cls, payload: str | list) -> "FactStore":
        store = cls()
        items = json.loads(payload) if isinstance(payload, str) else (payload or [])
        for item in items:
            if not isinstance(item, dict):
                continue
            record = FactRecord(
                predicate=str(item.get("predicate") or ""),
                args={str(k): str(v) for k, v in (item.get("args") or {}).items()},
                confidence=float(item.get("confidence") or 0.8),
                negated=bool(item.get("negated")),
                rule=str(item.get("rule") or ""),
                evidence=str(item.get("evidence") or ""),
            )
            if record.predicate:
                store._upsert(record)
        return store
