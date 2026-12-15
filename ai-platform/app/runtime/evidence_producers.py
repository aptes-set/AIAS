"""结论型工具的服务端 EvidenceGroup 生产器。

工具在**真实执行之后**调用这里：组由实际观测结果构造，重放参数留在服务端
:class:`app.runtime.evidence_proofs.EvidenceProofStore`，工具响应只公开
proof_id、可校验的 EvidenceGroup 与无凭据的观测计划。LLM 入参里的
``verdict`` / ``confidence`` / ``evidence_group`` 从不参与构造。
"""
from __future__ import annotations

import base64
import hashlib
import json
import time
from typing import Any, Mapping, Sequence

from services.evidence_schema import (
    DeltaCriterion,
    DeltaJudge,
    EvidenceGroup,
    EvidenceRef,
    EvidenceType,
    ExpectedDelta,
    IdentityPair,
    IdentityRef,
    IdentityRole,
    RefKind,
)

from app.runtime.evidence_proofs import EvidenceProof, ProofError, get_evidence_proof_store

__all__ = [
    "attach_proof_to_result",
    "build_authz_evidence_group",
    "build_jwt_evidence_group",
    "register_authz_proof",
    "register_jwt_proof",
    "safe_baseline_jwt",
    "PRODUCER_TOOLS",
    "PRODUCER_BEHAVIOR_TESTS",
]

MAX_REPLAY_ARGS_BYTES = 8192
PRODUCER_TOOLS: tuple[str, ...] = ("authz_compare", "jwt_inspect")
PRODUCER_BEHAVIOR_TESTS: dict[str, tuple[str, ...]] = {
    "authz_compare": (
        "tests/test_verifier_coverage.py::test_identities_authz_compare_emits_valid_group_and_verifies",
        "tests/test_verifier_coverage.py::test_sessions_authz_compare_emits_valid_group_and_verifies",
        "tests/test_verifier_coverage.py::test_flipping_target_response_downgrades_confirmed_to_candidate",
    ),
    "jwt_inspect": (
        "tests/test_verifier_coverage.py::test_jwt_inspect_is_second_group_producer_and_verifies",
    ),
}
_AUTHZ_REPLAY_KEYS = (
    "url", "method", "headers", "headers_a", "headers_b", "identity_a", "identity_b",
    "cookie_a", "cookie_b", "body", "params", "follow_redirects", "timeout",
    "identity_url", "markers_a", "markers_b", "expect_fields", "session_a", "session_b",
)


def _digest(value: Any, length: int = 24) -> str:
    blob = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:length]


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def safe_baseline_jwt(*, now: float | None = None) -> str:
    """构造一个确定性的“无结构风险”对照 JWT（alg=RS256，签名非空，claims 齐全）。

    它只用于验证器基线观测：不携带任何目标凭据，也不会触发弱口令/alg=none/kid
    穿越/无 exp 等结论。生产器不把这个 token 当作“安全的业务 token”，只把它作为
    jwt_inspect 的对照输入。
    """
    iat = int((time.time() if now is None else now) - 60)
    payload = {
        "sub": "verifier-baseline", "iat": iat, "nbf": iat,
        "exp": iat + 86400, "aud": "verifier-baseline", "iss": "verifier-baseline",
    }
    header = {"alg": "RS256", "typ": "JWT", "kid": "verifier-baseline"}
    head = _b64url(json.dumps(header, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    body = _b64url(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    return f"{head}.{body}.dmVyaWZpZXItYmFzZWxpbmU"


def _bounded_replay_args(raw: Mapping[str, Any], allowed: Sequence[str] | None = None) -> dict[str, Any]:
    if allowed is not None:
        source = {key: raw[key] for key in allowed if key in raw}
    else:
        source = dict(raw)
    source.pop("proof_id", None)
    source.pop("verification_proof_id", None)
    blob = json.dumps(source, ensure_ascii=False, sort_keys=True, default=str)
    if len(blob.encode("utf-8")) > MAX_REPLAY_ARGS_BYTES:
        raise ProofError("replay args exceed the bounded server-side proof budget")
    return source


def build_authz_evidence_group(result: Mapping[str, Any]) -> EvidenceGroup:
    """从 authz_compare 的真实结果构造严格 EvidenceGroup（不读调用方 verdict）。"""
    verdict = str(result.get("verdict") or "").strip().lower()
    if not verdict:
        raise ProofError("authz_compare result has no verdict")
    baseline = str(result.get("baseline_ref") or "").strip()
    payload = str(result.get("payload_ref") or "").strip()
    if not baseline or not payload:
        raise ProofError("authz_compare result is missing baseline_ref/payload_ref")
    url = str(result.get("url") or "")
    method = str(result.get("method") or "GET").upper()
    seed = f"{method} {url} {result.get('mode') or ''} {result.get('task_id') or ''}"
    token = _digest(seed)
    group = EvidenceGroup(
        group_id=f"evg_authz_{token}",
        evidence_type=EvidenceType.HTTP_EXCHANGE,
        baseline_ref=EvidenceRef(
            ref_id=f"authz_base_{token[:20]}", kind=RefKind.IDENTITY, locator=baseline),
        payload_ref=EvidenceRef(
            ref_id=f"authz_pay_{token[:20]}", kind=RefKind.IDENTITY, locator=payload),
        expected_delta=ExpectedDelta(criteria=(
            DeltaCriterion(field="authz.verdict", judge=DeltaJudge.EQUALS, operand=verdict),
        )),
        identity_pair=IdentityPair(
            primary=IdentityRef(identity_id="identity-a", role=IdentityRole.ROLE_A),
            secondary=IdentityRef(identity_id="identity-b", role=IdentityRole.ROLE_B),
        ),
    )
    # 走一遍公开校验入口，确保所有调用者拿到的都是合法组。
    EvidenceGroup.model_validate(group.to_dict())
    return group


def build_jwt_evidence_group(result: Mapping[str, Any]) -> EvidenceGroup:
    """从 jwt_inspect 的真实结果构造严格 EvidenceGroup。"""
    verdict = str(result.get("verdict") or "").strip().lower()
    if verdict not in ("low", "medium", "high", "critical"):
        raise ProofError("jwt_inspect result has no valid verdict")
    token = _digest({
        "header": result.get("header"), "payload": result.get("payload"),
        "signature_len": result.get("signature_len"), "verdict": verdict,
    })
    group = EvidenceGroup(
        group_id=f"evg_jwt_{token}",
        evidence_type=EvidenceType.TOOL_RESULT,
        baseline_ref=EvidenceRef(
            ref_id=f"jwt_base_{token[:20]}", kind=RefKind.TOOL_CALL,
            locator=f"jwt://{token}/baseline"),
        payload_ref=EvidenceRef(
            ref_id=f"jwt_pay_{token[:20]}", kind=RefKind.TOOL_CALL,
            locator=f"jwt://{token}/payload"),
        expected_delta=ExpectedDelta(criteria=(
            DeltaCriterion(field="json.verdict", judge=DeltaJudge.EQUALS, operand=verdict),
        )),
    )
    EvidenceGroup.model_validate(group.to_dict())
    return group


def attach_proof_to_result(result: dict[str, Any], proof: EvidenceProof) -> dict[str, Any]:
    """把服务端证明引用写进工具响应；不暴露原始身份凭据或重放 token。"""
    public = proof.public()
    result["proof_id"] = proof.proof_id
    result["evidence_group"] = public["evidence_group"]
    result["verification_observations"] = public["verification_observations"]
    result["verification"] = {
        "proof_id": proof.proof_id,
        "evidence_group": public["evidence_group"],
        "observations": public["verification_observations"],
        "title": proof.title,
        "claim": proof.claim,
        "severity": proof.severity,
        "source_tool": proof.tool,
    }
    return result


def register_authz_proof(*, task_id: str, result: Mapping[str, Any],
                         replay_args: Mapping[str, Any]) -> EvidenceProof:
    group = build_authz_evidence_group(result)
    baseline_locator = str(result.get("baseline_ref") or "")
    payload_locator = str(result.get("payload_ref") or "")
    observations = [
        {"tool": "authz_compare", "locator": baseline_locator, "phase": "baseline"},
        {"tool": "authz_compare", "locator": payload_locator, "phase": "payload"},
    ]
    args = _bounded_replay_args(replay_args, _AUTHZ_REPLAY_KEYS)
    proof = get_evidence_proof_store().register(
        task_id=task_id, tool="authz_compare", evidence_group=group,
        observations=observations,
        replay_args={"baseline": args, "payload": dict(args)},
        title=f"IDOR {result.get('verdict')}: {result.get('method') or 'GET'} {result.get('url') or ''}",
        claim=(f"authz_compare verdict={result.get('verdict')} for "
               f"{result.get('method') or 'GET'} {result.get('url') or ''}"),
        severity="high" if str(result.get("verdict")) == "bypass" else "medium",
    )
    return proof


def register_jwt_proof(*, task_id: str, result: Mapping[str, Any], token: str) -> EvidenceProof:
    group = build_jwt_evidence_group(result)
    observations = [
        {"tool": "jwt_inspect", "locator": group.baseline_ref.locator, "phase": "baseline"},
        {"tool": "jwt_inspect", "locator": group.payload_ref.locator, "phase": "payload"},
    ]
    baseline_token = safe_baseline_jwt()
    verdict = str(result.get("verdict") or "").lower()
    severity = verdict if verdict in ("low", "medium", "high", "critical") else "medium"
    proof = get_evidence_proof_store().register(
        task_id=task_id, tool="jwt_inspect", evidence_group=group,
        observations=observations,
        replay_args={
            "baseline": {"token": baseline_token},
            "payload": {"token": str(token or "")},
        },
        title=f"JWT inspection verdict={verdict}",
        claim=f"jwt_inspect verdict={verdict}: {str(result.get('reason') or '')[:600]}",
        severity=severity,
    )
    return proof
