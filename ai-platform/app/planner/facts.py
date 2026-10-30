"""事实库（P3 第二波）：任务内的事实集合 + 否定事实（负经验）。

为什么需要它：
- 编排器每个分支都产出观测，但之前**没人把它们变成可推理的事实**；
- 失败也要记（``negated`` 事实），否则搜索会一遍遍重试同一条死路。

设计：
- 只保存"已确认"的事实；``negated=True`` 表示该动作在此目标上**已被证否**；
- 事实去重按 ``(predicate, args)``；同键新事实以置信度更高者为准；
- 全部可 JSON 序列化，便于写进报告 / DAG。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

from app.planner.graph import Fact, matches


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
