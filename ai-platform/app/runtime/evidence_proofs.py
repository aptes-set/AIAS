"""服务端证据证明存储：LLM 只能引用 proof_id，不能自报 EvidenceGroup。

结论型工具在真实执行后由 :mod:`app.runtime.evidence_producers` 生成本记录并
登记在这里。工具结果只公开 *proof_id*、EvidenceGroup 与一条不含凭据的可重放
观测计划；真正的重放参数（例如两套身份头、JWT）保存在服务端，由
:class:`app.runtime.verification_gate.KernelReadOnlyObserver` 按 proof_id 解析。

这样主确认路径不再读取调用方参数里的 ``evidence_group`` / ``verdict`` /
``confidence``：即使 LLM 伪造一个能通过 pydantic 校验的组，没有服务端登记的
proof_id 也不能进入独立验证。证明仅在本单机进程内使用，生命周期随 worker；
验证记录本身会写本地 SQLite 并提交 backend。
"""
from __future__ import annotations

import copy
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Sequence
from uuid import uuid4

from services.evidence_schema import EvidenceGroup

__all__ = [
    "EvidenceProof",
    "EvidenceProofStore",
    "bind_evidence_ids",
    "get_evidence_proof_store",
    "lookup_proof_for_evidence",
    "resolve_replay_args",
    "reset_evidence_proof_store",
]

MAX_PROOFS = 2048
MAX_BINDINGS_PER_TASK = 4096


class ProofError(ValueError):
    """证明不存在、跨任务或重放计划不匹配。"""


@dataclass(frozen=True)
class EvidenceProof:
    proof_id: str
    task_id: str
    tool: str
    evidence_group: dict[str, Any]
    observations: tuple[dict[str, Any], ...]
    replay_args: dict[str, dict[str, Any]]
    title: str = ""
    claim: str = ""
    severity: str = "medium"
    created_at: float = field(default_factory=time.time)

    def public(self) -> dict[str, Any]:
        return {
            "proof_id": self.proof_id,
            "task_id": self.task_id,
            "tool": self.tool,
            "evidence_group": copy.deepcopy(self.evidence_group),
            "verification_observations": copy.deepcopy(list(self.observations)),
            "title": self.title,
            "claim": self.claim,
            "severity": self.severity,
        }


class EvidenceProofStore:
    """线程安全、按 task 隔离的证明表。

    ``_proofs`` 保存服务端真值；``_bindings`` 把 runtime 写入 backend 后拿到的
    真实 evidence id 关联到 proof_id，供 ``finding_create`` 自动取用，不需要 LLM
    传 ``verify=true`` 或手工证明 id。
    """

    def __init__(self, *, max_proofs: int = MAX_PROOFS,
                 max_bindings_per_task: int = MAX_BINDINGS_PER_TASK) -> None:
        self._lock = threading.RLock()
        self._proofs: dict[str, EvidenceProof] = {}
        self._order: list[str] = []
        self._bindings: dict[str, dict[str, str]] = {}
        self._max_proofs = max(1, int(max_proofs))
        self._max_bindings_per_task = max(1, int(max_bindings_per_task))

    @staticmethod
    def _task(task_id: Any) -> str:
        text = str(task_id or "").strip()
        if not text:
            raise ProofError("evidence proof requires task_id")
        return text

    def register(self, *, task_id: Any, tool: str, evidence_group: EvidenceGroup | Mapping[str, Any],
                 observations: Sequence[Mapping[str, Any]],
                 replay_args: Mapping[str, Mapping[str, Any]],
                 title: str = "", claim: str = "", severity: str = "medium") -> EvidenceProof:
        task = self._task(task_id)
        group = evidence_group if isinstance(evidence_group, EvidenceGroup) else \
            EvidenceGroup.model_validate(dict(evidence_group))
        clean_observations: list[dict[str, Any]] = []
        clean_args: dict[str, dict[str, Any]] = {}
        for raw in observations:
            if not isinstance(raw, Mapping):
                raise ProofError("observation must be a mapping")
            phase = str(raw.get("phase") or "")
            tool_name = str(raw.get("tool") or "")
            locator = str(raw.get("locator") or "")
            if phase not in ("baseline", "payload") or not tool_name or not locator:
                raise ProofError("observation requires tool/locator/phase")
            args = replay_args.get(phase)
            if not isinstance(args, Mapping):
                raise ProofError(f"replay args missing for phase {phase}")
            clean_args[phase] = copy.deepcopy(dict(args))
            # 公开计划里禁止出现原始凭据参数；重放参数只留在服务端。
            clean_observations.append({
                "tool": tool_name, "locator": locator, "phase": phase,
                "params": {},
            })
        if set(clean_args) != {"baseline", "payload"}:
            raise ProofError("proof replay requires both baseline and payload args")
        proof_id = "prf_" + uuid4().hex[:20]
        for item in clean_observations:
            # 服务端证明 id 是公开观测计划唯一需要的重放句柄；原始参数仍留在
            # replay_args 中，LLM 看不到，也无法用调用方自报的组替换。
            item["params"] = {"proof_id": proof_id}
        proof = EvidenceProof(
            proof_id=proof_id, task_id=task, tool=str(tool or ""),
            evidence_group=group.to_dict(), observations=tuple(clean_observations),
            replay_args=clean_args, title=str(title or "")[:240],
            claim=str(claim or "")[:2000], severity=str(severity or "medium").lower(),
        )
        with self._lock:
            self._proofs[proof_id] = proof
            self._order.append(proof_id)
            while len(self._order) > self._max_proofs:
                stale = self._order.pop(0)
                self._proofs.pop(stale, None)
                for task_bindings in self._bindings.values():
                    for evidence_id, bound in list(task_bindings.items()):
                        if bound == stale:
                            task_bindings.pop(evidence_id, None)
        return proof

    def get(self, task_id: Any, proof_id: Any) -> EvidenceProof:
        task = self._task(task_id)
        pid = str(proof_id or "").strip()
        with self._lock:
            proof = self._proofs.get(pid)
        if proof is None:
            raise ProofError(f"unknown evidence proof: {pid or '(empty)'}")
        if proof.task_id != task:
            raise ProofError("evidence proof belongs to another task")
        return proof

    def bind(self, task_id: Any, proof_id: Any, evidence_ids: Iterable[Any]) -> list[str]:
        task = self._task(task_id)
        pid = str(proof_id or "").strip()
        with self._lock:
            proof = self._proofs.get(pid)
            if proof is None or proof.task_id != task:
                raise ProofError(f"unknown evidence proof for task: {pid}")
            bucket = self._bindings.setdefault(task, {})
            bound: list[str] = []
            for raw in evidence_ids or ():
                evidence_id = str(raw or "").strip()
                if not evidence_id:
                    continue
                bucket[evidence_id] = pid
                bound.append(evidence_id)
            if len(bucket) > self._max_bindings_per_task:
                # 只删除最旧加入键，保证有界；SQLite/backend 是正式验证事实。
                overflow = len(bucket) - self._max_bindings_per_task
                for stale in list(bucket)[:overflow]:
                    bucket.pop(stale, None)
            return bound

    def lookup_by_evidence(self, task_id: Any, evidence_ids: Iterable[Any]) -> EvidenceProof | None:
        task = self._task(task_id)
        with self._lock:
            bucket = self._bindings.get(task) or {}
            for raw in evidence_ids or ():
                evidence_id = str(raw or "").strip()
                proof_id = bucket.get(evidence_id)
                if proof_id:
                    proof = self._proofs.get(proof_id)
                    if proof is not None and proof.task_id == task:
                        return proof
        return None

    def resolve_replay_args(self, task_id: Any, proof_id: Any, *, tool: str,
                            locator: str, phase: str) -> dict[str, Any]:
        proof = self.get(task_id, proof_id)
        if tool != proof.tool:
            raise ProofError("replay tool does not match the proof producer")
        if phase not in proof.replay_args:
            raise ProofError(f"replay phase {phase!r} is not in the proof")
        public = [item for item in proof.observations if item.get("phase") == phase]
        if not public or public[0].get("locator") != locator or public[0].get("tool") != tool:
            raise ProofError("replay locator does not match the registered plan")
        return copy.deepcopy(proof.replay_args[phase])

    def count(self) -> int:
        with self._lock:
            return len(self._proofs)


_STORE_LOCK = threading.RLock()
_STORE: EvidenceProofStore | None = None


def get_evidence_proof_store() -> EvidenceProofStore:
    global _STORE
    with _STORE_LOCK:
        if _STORE is None:
            _STORE = EvidenceProofStore()
        return _STORE


def reset_evidence_proof_store() -> None:
    global _STORE
    with _STORE_LOCK:
        _STORE = None


def bind_evidence_ids(task_id: Any, proof_id: Any, evidence_ids: Iterable[Any]) -> list[str]:
    return get_evidence_proof_store().bind(task_id, proof_id, evidence_ids)


def lookup_proof_for_evidence(task_id: Any, evidence_ids: Iterable[Any]) -> EvidenceProof | None:
    try:
        return get_evidence_proof_store().lookup_by_evidence(task_id, evidence_ids)
    except ProofError:
        return None


def resolve_replay_args(task_id: Any, proof_id: Any, *, tool: str,
                        locator: str, phase: str) -> dict[str, Any]:
    return get_evidence_proof_store().resolve_replay_args(
        task_id, proof_id, tool=tool, locator=locator, phase=phase)
