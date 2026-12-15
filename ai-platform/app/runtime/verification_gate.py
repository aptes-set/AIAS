"""生产确认闸门：把独立 :class:`Verifier` 接到结构化 finding 的确认路径上。

调用契约（``finding_create``）
------------------------------
* ``status=confirmed`` **且** 调用方提供了结构化 ``evidence_group``（或显式 ``verify=true``）
  → 先跑独立验证器；只有 ``verdict == "confirmed"``、且验证记录成功落库之后，才把
  ``status=confirmed`` 发给 backend。其余结论（``refuted`` / ``candidate`` / ``blocked``）
  / 输入非法 / 验证器异常 / 持久化失败一律降级为 ``candidate``（fail-closed）。
* 没有 ``evidence_group`` 且未要求 ``verify`` 的调用保持原有路径，不做独立验证。
  **这一条要明确：无结构化证据组的 finding 不走本闸门**，仍只依赖既有 critic 与
  evidence-existence 校验。
* 调用方传入的 verdict / confidence 之类字段一律不读：结论与置信度只来自
  :meth:`Verifier.verify` 与 :meth:`Verifier.write_back`。

异步到同步桥
------------
``Verifier.verify`` 是同步函数；本模块用一次 ``asyncio.to_thread`` 把整次验证放进
worker 线程执行（所有观测复用这一个线程），同步 observer 在该线程里用
``asyncio.run(invoke_tool(...))`` 调只读 kernel 工具，因此不会在已运行的事件循环里
嵌套建 loop。observer 拿到的工具必须在 ``READ_ONLY_TOOLS`` 内；工具返回
``error`` / ``blocked`` / ``pending_approval`` / 非映射 / ``ok is False`` 都会被转成
异常，让 Verifier 返回 ``blocked``，绝不把错误字典当观测事实。

验证记录
--------
``Verifier.write_back`` 产出的 finding 连同原始 verify 结果（verdict / confidence /
evidence_ref / calls / read_only / budget / budget_used）写入 :class:`VerificationStore`
（默认 ``ai-platform/data/verifications.sqlite3``，可用 ``AIAS_VERIFICATION_DB`` 覆盖），
键为 ``task_id + finding_key``；finding_key 是由 task_id+claim 确定性派生的
``fnd_<12hex>``，同时作为干净上下文里的 ``finding_id``。
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from services.evidence_schema import EvidenceGroup

from app.kernel import InvocationContext, invoke_tool
from app.runtime.verification_store import VerificationStore
from app.runtime.verifier import (
    MAX_BUDGET,
    Observation,
    VerificationError,
    VerificationRequest,
    Verifier,
    is_read_only,
    observations_for_group,
)

logger = logging.getLogger(__name__)

__all__ = [
    "DEFAULT_VERIFIER_ID",
    "GateInputError",
    "ObserverError",
    "KernelReadOnlyObserver",
    "VerificationOutcome",
    "build_verification_request",
    "claim_finding_id",
    "parse_evidence_group",
    "parse_verification_observations",
    "verify_finding_claim",
    "record_backend_result",
    "verification_level_for_verdict",
]

DEFAULT_VERIFIER_ID = "verifier-runtime"
_ALLOWED_OBSERVATION_KEYS = frozenset({"tool", "locator", "phase", "params"})


class GateInputError(VerificationError):
    """闸门输入非法（证据组 / 观测计划 / 参数类型）——按 fail-closed 处理。"""


class ObserverError(VerificationError):
    """只读重放失败：工具不在白名单 / 调用出错 / 被拦截 / 返回错误形状。"""


# ---------------------------------------------------------------- 输入解析

def _as_str_tuple(value: Any, name: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, (str, bytes)) or not isinstance(value, (list, tuple)):
        raise GateInputError(f"{name} 必须是字符串列表，收到 {type(value).__name__}")
    out: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise GateInputError(f"{name} 只能包含字符串，收到 {type(item).__name__}")
        out.append(item)
    return tuple(out)


def parse_evidence_group(raw: Any) -> EvidenceGroup:
    """把 ``EvidenceGroup.to_dict()`` 形态的 dict 校验成 ``EvidenceGroup``。"""
    if isinstance(raw, EvidenceGroup):
        return raw
    if isinstance(raw, (str, bytes)) or not isinstance(raw, Mapping):
        raise GateInputError(
            f"evidence_group 必须是 EvidenceGroup 对象/字典，收到 {type(raw).__name__}")
    try:
        return EvidenceGroup.model_validate(dict(raw))
    except Exception as exc:  # pydantic.ValidationError / ValueError
        raise GateInputError(f"evidence_group 非法: {exc}") from exc


def parse_verification_observations(raw: Any) -> tuple[Observation, ...] | None:
    """校验调用方给的只读重放计划；``None`` 表示交给证据组默认推导。"""
    if raw is None:
        return None
    if isinstance(raw, (str, bytes)) or not isinstance(raw, (list, tuple)):
        raise GateInputError(
            f"verification_observations 必须是列表，收到 {type(raw).__name__}")
    out: list[Observation] = []
    for index, item in enumerate(raw):
        if not isinstance(item, Mapping):
            raise GateInputError(
                f"verification_observations[{index}] 必须是对象，收到 {type(item).__name__}")
        extra_keys = sorted(set(map(str, item)) - _ALLOWED_OBSERVATION_KEYS)
        if extra_keys:
            raise GateInputError(
                f"verification_observations[{index}] 含未知键: {extra_keys}")
        params = item.get("params")
        if params is None:
            params = {}
        if not isinstance(params, Mapping):
            raise GateInputError(f"verification_observations[{index}].params 必须是对象")
        try:
            out.append(Observation(
                tool=item.get("tool"), locator=item.get("locator"),
                phase=item.get("phase"), params=dict(params)))
        except VerificationError as exc:
            raise GateInputError(f"verification_observations[{index}] 非法: {exc}") from exc
    if len(out) > MAX_BUDGET:
        raise GateInputError(
            f"观测计划 {len(out)} 次超过验证器硬上限 {MAX_BUDGET}")
    return tuple(out)


def claim_finding_id(task_id: str, claim: str) -> str:
    """由 task_id + 规范化 claim 确定性派生 ``fnd_<12hex>``（存储键/干净上下文 id）。"""
    normalized = " ".join(str(claim or "").split())
    digest = hashlib.sha256(f"{task_id}\n{normalized}".encode("utf-8")).hexdigest()[:12]
    return f"fnd_{digest}"


def build_verification_request(
    *,
    task_id: str,
    finding_id: str,
    claim: str,
    evidence_group: Any,
    verification_observations: Any = None,
    known_finding_ids: Any = (),
    assets: Any = (),
) -> VerificationRequest:
    """构造 ``VerificationRequest``：budget 恒等于观测计划长度（Verifier 再校验上限）。"""
    if not isinstance(task_id, str) or not task_id.strip():
        raise GateInputError("task_id 必须是非空字符串")
    group = parse_evidence_group(evidence_group)
    plan = parse_verification_observations(verification_observations)
    if not plan:  # None 或空列表：按证据组默认推导两条只读重放
        plan = observations_for_group(group)
    budget = len(plan)
    if budget < 1 or budget > MAX_BUDGET:
        raise GateInputError(f"观测计划 {budget} 次非法；需落在 1..{MAX_BUDGET}")
    # 不接收调用方 history；干净上下文只投影本 finding。
    return VerificationRequest(
        finding_id=finding_id,
        claim=claim,
        evidence_group=group,
        observations=plan,
        budget=budget,
        assets=_as_str_tuple(assets, "assets"),
        history=(),
        known_finding_ids=_as_str_tuple(known_finding_ids, "known_finding_ids"),
    )


# ---------------------------------------------------------------- 只读 observer

class KernelReadOnlyObserver:
    """同步 observer：在 worker 线程里用 ``asyncio.run`` 调只读 kernel 工具。

    调用方必须保证 ``__call__`` 不在已运行事件循环的线程里执行——闸门通过
    ``asyncio.to_thread`` 满足这一点。
    """

    def __init__(self, *, user_id: int = 0, task_id: str = "",
                 extra: Mapping[str, Any] | None = None) -> None:
        self.user_id = user_id
        self.task_id = task_id
        self.extra = dict(extra or {})

    def __call__(self, tool: str, args: Mapping[str, Any]) -> dict[str, Any]:
        if not is_read_only(tool):
            raise ObserverError(f"工具 {tool!r} 不在只读白名单内，禁止用于验证重放")
        if not isinstance(args, Mapping):
            raise ObserverError(f"工具 {tool} 的观测实参必须是映射，收到 {type(args).__name__}")
        resolved = dict(args)
        proof_id = str(resolved.get("proof_id") or "").strip()
        if proof_id:
            # 公开计划只有 proof_id；真正的重放参数（身份头/JWT）由服务端证明表
            # 解析。locator/phase 必须与登记计划完全一致，跨任务或篡改一律失败。
            from app.runtime.evidence_proofs import (  # noqa: PLC0415
                ProofError,
                resolve_replay_args,
            )

            try:
                resolved = resolve_replay_args(
                    self.task_id, proof_id, tool=tool,
                    locator=str(resolved.get("locator") or ""),
                    phase=str(resolved.get("phase") or ""),
                )
            except ProofError as exc:
                raise ObserverError(f"证明重放参数不可用: {exc}") from exc
        try:
            outcome = asyncio.run(self._invoke(tool, resolved))
        except ObserverError:
            raise
        except Exception as exc:  # noqa: BLE001 - 重放失败转成 observer 异常 → blocked
            raise ObserverError(f"工具 {tool} 调用异常: {type(exc).__name__}: {exc}") from exc
        if not isinstance(outcome, Mapping):
            raise ObserverError(f"工具 {tool} 返回非映射: {type(outcome).__name__}")
        if outcome.get("error"):
            raise ObserverError(f"工具 {tool} 返回 error: {outcome.get('error')}")
        if outcome.get("blocked"):
            detail = outcome.get("rule") or outcome.get("reason") or "blocked"
            raise ObserverError(f"工具 {tool} 被策略拦截: {detail}")
        if outcome.get("pending_approval"):
            raise ObserverError(f"工具 {tool} 被挂起审批: {outcome.get('pending_approval')}")
        if outcome.get("ok") is False:
            raise ObserverError(f"工具 {tool} 返回 ok=false")
        return _project_replay_facts(tool, outcome)

    async def _invoke(self, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        extra = {**self.extra, "read_only": True}
        ctx = InvocationContext(user_id=self.user_id, task_id=self.task_id, extra=extra)
        return await invoke_tool(tool, args, ctx)


def _project_replay_facts(tool: str, outcome: Mapping[str, Any]) -> dict[str, Any]:
    """只做形状投影：把真实只读工具输出放到 EvidenceGroup 判据能读取的字段。

    这里不产生任何结论；verdict 仍是工具本次真实执行的返回值，随后交给
    :func:`services.evidence_schema.evaluate_group` 与组内 expected_delta 对照。
    """
    if tool == "authz_compare":
        return {"authz": {"verdict": str(outcome.get("verdict") or "").lower()},
                "responses": outcome.get("responses") or {}}
    if tool == "jwt_inspect":
        return {"json": dict(outcome)}
    return dict(outcome)


# ---------------------------------------------------------------- 结果

@dataclass
class VerificationOutcome:
    """一次闸门判定的结果（供 finding_create 组装后端请求与响应）。"""

    confirmed: bool
    status: str
    verdict: str
    reason: str
    task_id: str
    finding_id: str
    finding_key: str
    title: str
    claim: str
    group_id: str = ""
    result: dict[str, Any] | None = None
    finding: dict[str, Any] | None = None
    verification: dict[str, Any] = field(default_factory=dict)
    record: dict[str, Any] | None = None
    stored: bool = False
    error: str = ""
    verification_level: str = "candidate"


def verification_level_for_verdict(verdict: str, *, status: str = "",
                                   read_only_ok: bool = False) -> str:
    """Verifier 结论 → 对外验证级别语义（只有真通过才允许 independent_verified）。"""
    if str(verdict or "") == "confirmed" and str(status or "") == "confirmed" and read_only_ok:
        return "independent_verified"
    return "candidate"


def _verification_summary(result: Mapping[str, Any] | None, *, verdict: str,
                          reason: str) -> dict[str, Any]:
    """给工具响应 / 日志用的紧凑证据摘要（结论只来自 Verifier 结果）。"""
    if not isinstance(result, Mapping):
        return {"verdict": verdict, "reason": reason}
    effective_verdict = str(verdict or result.get("verdict") or "")
    level = verification_level_for_verdict(
        effective_verdict,
        status="confirmed" if effective_verdict == "confirmed" else "candidate",
        read_only_ok=bool(result.get("read_only_ok")),
    )
    summary: dict[str, Any] = {
        "verdict": str(result.get("verdict") or verdict),
        "verification_level": level,
        "confidence": result.get("confidence"),
        "confidence_before": result.get("confidence_before"),
        "evidence_ref": result.get("evidence_ref"),
        "group_id": result.get("group_id"),
        "verified_by": result.get("verified_by"),
        "matched": result.get("matched"),
        "read_only_ok": result.get("read_only_ok"),
        "budget": result.get("budget"),
        "budget_used": result.get("budget_used"),
        "negative": list(result.get("negative") or ()),
        "calls": [dict(call) for call in (result.get("calls") or ())],
        "adjustments": [dict(item) for item in (result.get("adjustments") or ())],
        "reason": reason,
    }
    if str(result.get("verdict") or "") != verdict:
        summary["gate_verdict"] = verdict
    return summary


def _build_record(*, task_id: str, finding_key: str, finding_id: str, group_id: str,
                  title: str, claim: str, requested_status: str, status: str,
                  result: Mapping[str, Any], written: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "task_id": task_id,
        "finding_key": finding_key,
        "finding_id": finding_id,
        "claim": claim,
        "group_id": group_id,
        "title": title,
        "status": status,
        "requested_status": requested_status,
        "verdict": result.get("verdict"),
        "confidence": result.get("confidence"),
        "confidence_before": result.get("confidence_before"),
        "evidence_ref": result.get("evidence_ref"),
        "calls": [dict(call) for call in (result.get("calls") or ())],
        "read_only": bool(result.get("read_only_ok")),
        "budget": result.get("budget"),
        "budget_used": result.get("budget_used"),
        "negative": list(result.get("negative") or ()),
        "adjustments": [dict(item) for item in (result.get("adjustments") or ())],
        "verified_by": result.get("verified_by"),
        "verification": dict(written.get("verification") or {}),
        "finding": dict(written),
        "backend": {},
        "verification_level": verification_level_for_verdict(
            str(result.get("verdict") or ""), status=str(status),
            read_only_ok=bool(result.get("read_only_ok"))),
    }


def _blocked_outcome(*, task_id: str, finding_id: str, finding_key: str, title: str,
                     claim: str, reason: str, group_id: str = "",
                     result: Mapping[str, Any] | None = None,
                     written: Mapping[str, Any] | None = None) -> VerificationOutcome:
    """fail-closed：任何失败路径都产出 candidate + blocked（不抛给工具层）。"""
    summary = _verification_summary(result, verdict="blocked", reason=reason)
    return VerificationOutcome(
        confirmed=False, status="candidate", verdict="blocked", reason=reason,
        task_id=task_id, finding_id=finding_id, finding_key=finding_key,
        title=title, claim=claim, group_id=group_id,
        result=dict(result) if isinstance(result, Mapping) else None,
        finding=dict(written) if isinstance(written, Mapping) else None,
        verification=summary, record=None, stored=False, error=reason,
        verification_level="candidate",
    )


def _run_verification_sync(
    *, task_id: str, user_id: int, title: str, claim: str, finding_id: str,
    finding_key: str, requested_status: str, request: VerificationRequest,
    verifier_id: str, store: VerificationStore,
) -> VerificationOutcome:
    """worker 线程里执行：干净上下文 → 只读重放 → write_back → 落库。"""
    group = request.evidence_group
    assert isinstance(group, EvidenceGroup)  # build_verification_request 已校验
    observer = KernelReadOnlyObserver(user_id=user_id, task_id=task_id)
    try:
        # strict_read_only=False：计划里出现写类工具时不抛错，而是零调用返回
        # verdict=blocked + read_only_ok=False，这样 blocked 结论也能 write_back/落库。
        verifier = Verifier(verifier_id=verifier_id, strict_read_only=False)
        result = verifier.verify(request, observer)
    except Exception as exc:  # noqa: BLE001 - 验证器异常 → fail-closed
        reason = f"验证器执行失败: {type(exc).__name__}: {exc}"
        logger.warning("verification failed task=%s finding=%s: %s", task_id, finding_id, reason)
        return _blocked_outcome(
            task_id=task_id, finding_id=finding_id, finding_key=finding_key,
            title=title, claim=claim, reason=reason, group_id=group.group_id)

    verdict = str(result.get("verdict") or "blocked")
    confirmed = verdict == "confirmed"
    status = "confirmed" if confirmed else "candidate"
    negative = [str(item) for item in (result.get("negative") or ())]
    reason = "独立验证通过" if confirmed else ("; ".join(negative) or f"验证结论为 {verdict}")

    finding_in = {
        "id": finding_id,
        "task_id": task_id,
        "title": title,
        "claim": claim,
        "status": status,
        "confidence": result.get("confidence_before"),
        "evidence_group": group.to_dict(),
    }
    try:
        written = verifier.write_back(finding_in, result)
    except Exception as exc:  # noqa: BLE001 - 写回失败绝不能放行 confirmed
        reason = f"验证结果写回失败: {type(exc).__name__}: {exc}"
        logger.warning("verification write_back failed task=%s finding=%s: %s",
                       task_id, finding_id, reason)
        return _blocked_outcome(
            task_id=task_id, finding_id=finding_id, finding_key=finding_key,
            title=title, claim=claim, reason=reason, group_id=group.group_id,
            result=result)

    summary = _verification_summary(result, verdict=verdict, reason=reason)
    record = _build_record(
        task_id=task_id, finding_key=finding_key, finding_id=finding_id,
        group_id=group.group_id, title=title, claim=claim,
        requested_status=requested_status, status=status,
        result=result, written=written)
    try:
        stored_record = store.save(record)
    except Exception as exc:  # noqa: BLE001 - 未落库的验证不得用于确认
        fail_reason = f"验证记录持久化失败: {type(exc).__name__}: {exc}"
        logger.error("verification persist failed task=%s finding=%s: %s",
                     task_id, finding_id, fail_reason)
        summary = _verification_summary(result, verdict="blocked", reason=fail_reason)
        return VerificationOutcome(
            confirmed=False, status="candidate", verdict="blocked", reason=fail_reason,
            task_id=task_id, finding_id=finding_id, finding_key=finding_key,
            title=title, claim=claim, group_id=group.group_id,
            result=dict(result), finding=dict(written), verification=summary,
            record=None, stored=False, error=fail_reason)

    return VerificationOutcome(
        confirmed=confirmed, status=status, verdict=verdict, reason=reason,
        task_id=task_id, finding_id=finding_id, finding_key=finding_key,
        title=title, claim=claim, group_id=group.group_id,
        result=dict(result), finding=dict(written), verification=summary,
        record=stored_record, stored=True,
        verification_level=str(stored_record.get("verification_level") or "candidate"),
    )


async def verify_finding_claim(
    *,
    task_id: str,
    user_id: int = 0,
    title: str = "",
    claim: str = "",
    evidence_group: Any = None,
    verification_observations: Any = None,
    known_finding_ids: Any = (),
    assets: Any = (),
    requested_status: str = "confirmed",
    verifier_id: str = DEFAULT_VERIFIER_ID,
    store: VerificationStore | None = None,
    proof_id: str = "",
) -> VerificationOutcome:
    """异步入口：一次 ``asyncio.to_thread`` 跑完整验证并落库（失败一律 fail-closed）。"""
    safe_title = str(title or "").strip() or "(untitled)"
    claim_text = str(claim or "").strip() or safe_title
    finding_id = claim_finding_id(str(task_id or ""), claim_text)
    finding_key = finding_id
    if not isinstance(task_id, str) or not task_id.strip():
        return _blocked_outcome(
            task_id=str(task_id or ""), finding_id=finding_id, finding_key=finding_key,
            title=safe_title, claim=claim_text, reason="缺少 task_id，无法验证")
    if str(proof_id or "").strip():
        try:
            from app.runtime.evidence_proofs import get_evidence_proof_store  # noqa: PLC0415

            proof = get_evidence_proof_store().get(task_id, proof_id)
        except Exception as exc:  # noqa: BLE001 - 证明不存在/跨任务 → fail-closed
            return _blocked_outcome(
                task_id=task_id, finding_id=finding_id, finding_key=finding_key,
                title=safe_title, claim=claim_text,
                reason=f"服务端证据证明不可用: {type(exc).__name__}: {exc}")
        # 主确认路径只采信服务端登记过的证明，不读调用方传入的 verdict / group。
        evidence_group = proof.evidence_group
        verification_observations = list(proof.observations)
        claim_text = proof.claim or claim_text
        safe_title = title or proof.title or safe_title
        finding_id = claim_finding_id(str(task_id or ""), claim_text)
        finding_key = finding_id
    if evidence_group is None:
        return _blocked_outcome(
            task_id=task_id, finding_id=finding_id, finding_key=finding_key,
            title=safe_title, claim=claim_text,
            reason="缺少服务端可验证证据证明（verification proof），按候选处理")
    try:
        request = build_verification_request(
            task_id=task_id, finding_id=finding_id, claim=claim_text,
            evidence_group=evidence_group,
            verification_observations=verification_observations,
            known_finding_ids=known_finding_ids, assets=assets)
    except Exception as exc:  # noqa: BLE001 - 输入非法 → candidate
        reason = f"验证请求非法: {type(exc).__name__}: {exc}"
        logger.warning("verification request rejected task=%s finding=%s: %s",
                       task_id, finding_id, reason)
        return _blocked_outcome(
            task_id=task_id, finding_id=finding_id, finding_key=finding_key,
            title=safe_title, claim=claim_text, reason=reason,
            group_id=getattr(evidence_group, "group_id", "") if isinstance(evidence_group, EvidenceGroup) else "")

    active_store = store or VerificationStore()
    verifier_ident = str(verifier_id or DEFAULT_VERIFIER_ID)
    try:
        return await asyncio.to_thread(
            _run_verification_sync,
            task_id=task_id, user_id=user_id, title=safe_title, claim=claim_text,
            finding_id=finding_id, finding_key=finding_key,
            requested_status=requested_status, request=request,
            verifier_id=verifier_ident, store=active_store,
        )
    except Exception as exc:  # noqa: BLE001 - to_thread 自身失败也 fail-closed
        reason = f"验证执行异常: {type(exc).__name__}: {exc}"
        logger.exception("verification thread failed task=%s finding=%s", task_id, finding_id)
        return _blocked_outcome(
            task_id=task_id, finding_id=finding_id, finding_key=finding_key,
            title=safe_title, claim=claim_text, reason=reason, group_id=request.evidence_group.group_id)


def record_backend_result(
    outcome: VerificationOutcome,
    finding: Mapping[str, Any] | None = None,
    *,
    error: str = "",
    store: VerificationStore | None = None,
) -> dict[str, Any] | None:
    """把 backend 返回的 finding（title/status/id）补写进验证记录（best-effort）。"""
    if outcome is None or not isinstance(outcome.record, Mapping):
        return None
    record = dict(outcome.record)
    written = dict(outcome.finding or {})
    record["finding"] = written
    backend: dict[str, Any] = {}
    if isinstance(finding, Mapping) and finding:
        backend_title = str(finding.get("title") or record.get("title") or "")
        backend_status = str(finding.get("status") or record.get("status") or "")
        backend_id = str(finding.get("id") or finding.get("finding_id") or "")
        backend = {"ok": True, "finding_id": backend_id, "title": backend_title, "status": backend_status}
        if backend_title:
            record["title"] = backend_title
            written["title"] = backend_title
        if backend_status:
            record["status"] = backend_status
            written["status"] = backend_status
        if backend_id:
            record["backend_finding_id"] = backend_id
        record["finding"] = written
    elif error:
        backend = {"ok": False, "error": str(error)[:500], "title": record.get("title") or "",
                   "status": record.get("status") or ""}
        record["finding"] = written
    record["backend"] = backend
    try:
        saved = (store or VerificationStore()).save(record)
    except Exception:  # noqa: BLE001 - 补写失败不改工具结果，原记录仍在库里
        logger.exception("verification record backend update failed task=%s key=%s",
                         outcome.task_id, outcome.finding_key)
        return None
    outcome.record = saved
    return saved
