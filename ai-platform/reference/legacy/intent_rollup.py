"""S2.5-05：token / 审计归集到 **intent 级**，再汇总到 task。

一张任务卡说的是这件事：别把整条任务的 token 记成一个数。记成 task 一把梭之后，
「哪个 intent 烧钱、哪个 intent 该收」就永远看不出来了，成本墙也只能整任务一起停。

所以归集维度是 `(task_id, intent_id)`：

- `IntentRollup.record()` 必须带 intent 才能记；只给 task 直接抛 `IntentScopeError`，
  不允许悄悄记到任务上（那等于把精度永久丢了）。
- `by_intent()` 按 intent 出账；`by_task()` 是**先按 intent 归集、再对 intent 求和**
  汇总到 task，不是另起一本账（否则两边永远对不上）。
- `top_intents()` 按总量排序，用来找烧钱的 intent；`audit_trail()` 保留每次调用的
  provider / model 明细，审计能追到「哪个 intent 用哪个模型烧了多少」。
- `to_dict()` / `from_dict()` 往返：快照能落盘、能搬到别的进程再接着记。

纯进程内实现，不依赖 redis / 网络（生产换成 redis 版只需实现同一组方法）。
只用标准库。
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

__all__ = [
    "IntentScopeError", "TokenBucket", "InMemoryTokenLedger", "IntentRollup",
    "intent_token_rollup", "shared_ledger",
]


class IntentScopeError(RuntimeError):
    """归集维度不合法（例如只给 task 不给 intent）。"""


def _amount(value: Any, name: str) -> int:
    """token 计数必须是非负整数；负数/布尔/字符串一律报错，不静默归零。"""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} 必须是整数，拿到 {type(value).__name__}")
    if value < 0:
        raise ValueError(f"{name} 不能为负: {value}")
    return value


@dataclass
class TokenBucket:
    """单个 (task, intent) 的账：进出 token、调用次数、按 provider/model 的明细。"""

    task_id: str
    intent_id: str
    tokens_in: int = 0
    tokens_out: int = 0
    calls: int = 0
    by_provider: Dict[str, int] = field(default_factory=dict)
    by_model: Dict[str, int] = field(default_factory=dict)

    @property
    def total(self) -> int:
        return self.tokens_in + self.tokens_out

    def add(self, tokens_in: int, tokens_out: int, provider: str, model: str) -> None:
        self.tokens_in += tokens_in
        self.tokens_out += tokens_out
        self.calls += 1
        used = tokens_in + tokens_out
        self.by_provider[provider] = self.by_provider.get(provider, 0) + used
        self.by_model[model] = self.by_model.get(model, 0) + used

    def to_dict(self) -> Dict[str, Any]:
        return {"task_id": self.task_id, "intent_id": self.intent_id,
                "tokens_in": self.tokens_in, "tokens_out": self.tokens_out,
                "total": self.total, "calls": self.calls,
                "by_provider": dict(self.by_provider), "by_model": dict(self.by_model)}

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "TokenBucket":
        return cls(task_id=str(data.get("task_id", "")),
                   intent_id=str(data.get("intent_id", "")),
                   tokens_in=int(data.get("tokens_in", 0)),
                   tokens_out=int(data.get("tokens_out", 0)),
                   calls=int(data.get("calls", 0)),
                   by_provider=dict(data.get("by_provider") or {}),
                   by_model=dict(data.get("by_model") or {}))


class InMemoryTokenLedger:
    """进程内账本：`(task_id, intent_id)` 为键，附一条审计流水。"""

    def __init__(self) -> None:
        self._buckets: Dict[tuple, TokenBucket] = {}
        self._audit: List[Dict[str, Any]] = []
        self._lock = threading.Lock()

    def add(self, task_id: str, intent_id: str, tokens_in: int, tokens_out: int,
            provider: str, model: str) -> TokenBucket:
        key = (task_id, intent_id)
        with self._lock:
            bucket = self._buckets.get(key)
            if bucket is None:
                bucket = self._buckets[key] = TokenBucket(task_id=task_id, intent_id=intent_id)
            bucket.add(tokens_in, tokens_out, provider, model)
            self._audit.append({"task_id": task_id, "intent_id": intent_id,
                                "provider": provider, "model": model,
                                "tokens_in": tokens_in, "tokens_out": tokens_out,
                                "total": bucket.total})
            return bucket

    def bucket(self, task_id: str, intent_id: str) -> Optional[TokenBucket]:
        with self._lock:
            found = self._buckets.get((task_id, intent_id))
            return TokenBucket.from_dict(found.to_dict()) if found else None

    def buckets(self) -> List[TokenBucket]:
        with self._lock:
            return [TokenBucket.from_dict(b.to_dict()) for b in self._buckets.values()]

    def audit(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [dict(row) for row in self._audit]

    def to_dict(self) -> Dict[str, Any]:
        with self._lock:
            return {"buckets": [b.to_dict() for b in self._buckets.values()],
                    "audit": [dict(row) for row in self._audit]}

    def load(self, data: Dict[str, Any]) -> "InMemoryTokenLedger":
        """用快照覆盖当前账本（往返测试与跨进程续记用）。"""
        with self._lock:
            self._buckets = {(b.task_id, b.intent_id): b
                             for b in (TokenBucket.from_dict(d)
                                       for d in (data or {}).get("buckets") or [])}
            self._audit = [dict(row) for row in (data or {}).get("audit") or []]
            return self


_SHARED_LEDGER = InMemoryTokenLedger()


def shared_ledger() -> InMemoryTokenLedger:
    """进程默认账本；`intent_token_rollup()` 与默认构造的 IntentRollup 都用它。"""
    return _SHARED_LEDGER


class IntentRollup:
    """intent 级归集器：一个实例绑定 (task_id, intent_id)，可派生同账本的子句柄。"""

    def __init__(self, task_id: Optional[str] = None, intent_id: Optional[str] = None,
                 *, ledger: Optional[InMemoryTokenLedger] = None) -> None:
        self.task_id = (str(task_id).strip() if task_id is not None else None) or None
        self.intent_id = (str(intent_id).strip() if intent_id is not None else None) or None
        self._ledger = ledger if ledger is not None else _SHARED_LEDGER

    @property
    def ledger(self) -> InMemoryTokenLedger:
        return self._ledger

    def for_intent(self, intent_id: str, task_id: Optional[str] = None) -> "IntentRollup":
        """派生一个共享同一账本、换绑到别的 intent 的句柄（并行 worker 各自一份）。"""
        return IntentRollup(task_id or self.task_id, intent_id, ledger=self._ledger)

    def record(self, tokens_in: int, tokens_out: int,
               provider: str = "", model: str = "") -> Dict[str, Any]:
        """记一次调用：维度是 (task_id, intent_id, provider, model)。

        只绑了 task 没绑 intent 就抛 `IntentScopeError`——这是本卡的硬约束：
        宁可不记，也不把精度丢成 task 一把梭。
        """
        if not self.task_id:
            raise IntentScopeError("record 需要 task_id")
        if not self.intent_id:
            raise IntentScopeError("record 需要 intent_id（禁止只记 task）")
        tin = _amount(tokens_in, "tokens_in")
        tout = _amount(tokens_out, "tokens_out")
        prov = (provider or "unknown").strip().lower() or "unknown"
        mod = (model or "unknown").strip() or "unknown"
        bucket = self._ledger.add(self.task_id, self.intent_id, tin, tout, prov, mod)
        return bucket.to_dict()

    def by_intent(self) -> Dict[str, Dict[str, Any]]:
        """按 intent 出账；绑定 task 时只看本任务。"""
        return {b.intent_id: b.to_dict() for b in self._ledger.buckets()
                if self.task_id is None or b.task_id == self.task_id}

    def by_task(self) -> Dict[str, Dict[str, Any]]:
        """先按 intent 归集、再对 intent 求和汇总到 task（不是另起一本账）。"""
        out: Dict[str, Dict[str, Any]] = {}
        for bucket in self._ledger.buckets():
            row = out.setdefault(bucket.task_id, {"task_id": bucket.task_id,
                                                 "tokens_in": 0, "tokens_out": 0,
                                                 "total": 0, "calls": 0, "intents": 0})
            row["tokens_in"] += bucket.tokens_in
            row["tokens_out"] += bucket.tokens_out
            row["total"] += bucket.total
            row["calls"] += bucket.calls
            row["intents"] += 1
        return out

    def top_intents(self, limit: int = 5) -> List[Dict[str, Any]]:
        """按总量倒序的 intent 榜（找烧钱的 intent 用）。"""
        rows = [{"intent_id": k, "task_id": v["task_id"], "total": v["total"],
                 "calls": v["calls"]} for k, v in self.by_intent().items()]
        rows.sort(key=lambda r: (-r["total"], r["intent_id"]))
        return rows[: max(0, int(limit))]

    def total(self) -> Dict[str, int]:
        rows = self.by_intent().values()
        return {"tokens_in": sum(r["tokens_in"] for r in rows),
                "tokens_out": sum(r["tokens_out"] for r in rows),
                "total": sum(r["total"] for r in rows),
                "calls": sum(r["calls"] for r in rows)}

    def audit_trail(self) -> List[Dict[str, Any]]:
        """每次调用的明细流水（按绑定维度过滤）。"""
        return [row for row in self._ledger.audit()
                if (self.task_id is None or row["task_id"] == self.task_id)
                and (self.intent_id is None or row["intent_id"] == self.intent_id)]

    def to_dict(self) -> Dict[str, Any]:
        return {"task_id": self.task_id, "intent_id": self.intent_id,
                "ledger": self._ledger.to_dict()}

    @classmethod
    def from_dict(cls, data: Dict[str, Any],
                  ledger: Optional[InMemoryTokenLedger] = None) -> "IntentRollup":
        """从快照恢复（默认灌进一个新账本，避免污染进程共享账本）。"""
        target = ledger if ledger is not None else InMemoryTokenLedger()
        target.load((data or {}).get("ledger") or {})
        return cls((data or {}).get("task_id"), (data or {}).get("intent_id"), ledger=target)


def intent_token_rollup(task_id: str, intent_id: Optional[str] = None) -> Dict[str, Any]:
    """按 intent 取 token 归集（门禁与审计都认这个名字）。

    - 给 `intent_id`：只返回这一个 intent 的账（没有记录则全 0，不返回 None）；
    - 不给：返回该任务下所有 intent 的账，并附 `intents` 明细，便于看谁在烧钱。
    """
    rollup = IntentRollup(task_id, ledger=_SHARED_LEDGER)
    if intent_id is not None:
        found = rollup.by_intent().get(str(intent_id))
        if found is None:
            return {"task_id": rollup.task_id, "intent_id": str(intent_id),
                    "tokens_in": 0, "tokens_out": 0, "total": 0, "calls": 0}
        return found
    intents = rollup.by_intent()
    return {"task_id": rollup.task_id, "tokens_in": sum(v["tokens_in"] for v in intents.values()),
            "tokens_out": sum(v["tokens_out"] for v in intents.values()),
            "total": sum(v["total"] for v in intents.values()),
            "calls": sum(v["calls"] for v in intents.values()),
            "intents": intents}
