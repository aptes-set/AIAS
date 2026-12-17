"""Verifier runtime 行为测试（新主路径：服务端 EvidenceProof → 只读重放 → backend 记录）。

这些用例走真实 ``invoke_tool("finding_create", ...)``，只 mock backend HTTP 与
只读重放工具 handler。``evidence_group`` 不再由调用方传入 main path；测试先向
服务端证明表登记一个真实 EvidenceGroup + 观测计划，再让 finding_create 只凭
proof_id 自动运行 Verifier。
"""
from __future__ import annotations

import asyncio
import json
import uuid
from typing import Sequence

import httpx
import pytest

from services.evidence_schema import (
    DeltaCriterion,
    DeltaJudge,
    EvidenceGroup,
    EvidenceRef,
    EvidenceType,
    ExpectedDelta,
    RefKind,
)

from app.kernel import InvocationContext, ToolSpec, invoke_tool
from app.kernel import registry
from app.runtime.evidence_proofs import get_evidence_proof_store
from app.runtime.verification_gate import (
    GateInputError,
    build_verification_request,
    claim_finding_id,
)
from app.runtime.verification_store import VerificationStore
from app.runtime.verifier import MAX_BUDGET, READ_ONLY_TOOLS

_REAL_ASYNC_CLIENT = httpx.AsyncClient
_TASK_ID = "11111111-1111-1111-1111-111111111111"
_REPLAY_TOOL = "response_diff"


@pytest.fixture(autouse=True)
def _isolated_verification_store(tmp_path, monkeypatch):
    """每条用例使用独立验证库，绝不写仓库 data/ 下的默认库。"""
    monkeypatch.setenv("AIAS_VERIFICATION_DB", str(tmp_path / "verifications.sqlite3"))
    yield


@pytest.fixture
def replay():
    """注册一个只读重放工具（response_diff 在 READ_ONLY_TOOLS 白名单里）。"""
    installed = {"flag": False}

    def install(result_or_facts, *, calls=None):
        assert _REPLAY_TOOL in READ_ONLY_TOOLS

        async def handler(args: dict) -> dict:
            if calls is not None:
                calls.append(dict(args))
            if callable(result_or_facts):
                return result_or_facts(args)
            return dict(result_or_facts[args.get("phase")])

        if installed["flag"]:
            registry.unregister(_REPLAY_TOOL)
        registry.register(ToolSpec(
            _REPLAY_TOOL, handler, side_effects="read", risk="low",
            domains=("utility",), description="read-only replay fixture",
        ))
        installed["flag"] = True
        return handler

    yield install
    registry.unregister(_REPLAY_TOOL)


def _group() -> EvidenceGroup:
    """非越权证据组：status_code 从 baseline 的 200 变成 payload 的 403 即成立。"""
    return EvidenceGroup(
        group_id="evg_runtime_0001",
        evidence_type=EvidenceType.HTTP_EXCHANGE,
        baseline_ref=EvidenceRef(
            ref_id="ev_base_rt", kind=RefKind.TOOL_CALL,
            locator="tool://replay/baseline"),
        payload_ref=EvidenceRef(
            ref_id="ev_pay_rt", kind=RefKind.TOOL_CALL,
            locator="tool://replay/payload"),
        expected_delta=ExpectedDelta(criteria=(
            DeltaCriterion(field="status_code", judge=DeltaJudge.CHANGED),)),
    )


def _observations() -> list[dict]:
    return [
        {"tool": _REPLAY_TOOL, "locator": "tool://replay/baseline", "phase": "baseline"},
        {"tool": _REPLAY_TOOL, "locator": "tool://replay/payload", "phase": "payload"},
    ]


def _proof(task_id: str, *, observations: Sequence[dict] | None = None):
    """真实登记服务端证明；返回 proof_id（不向 finding_create 传 evidence_group）。"""
    obs = list(observations or _observations())
    proof = get_evidence_proof_store().register(
        task_id=task_id, tool=_REPLAY_TOOL, evidence_group=_group(),
        observations=obs,
        replay_args={
            phase: {"phase": phase, "locator": locator}
            for phase, locator in (
                (item.get("phase"), item.get("locator")) for item in obs
            )
        },
        title="IDOR on /api/orders/9001",
        claim="IDOR on /api/orders/9001",
        severity="high",
    )
    return proof.proof_id


def _args(proof_id: str = "", **overrides) -> dict:
    args = {
        "title": "IDOR on /api/orders/9001",
        "vulnType": "idor",
        "severity": "high",
        "evidenceIds": ["ev-1"],
        "verification_proof_id": proof_id,
    }
    args.update(overrides)
    return args


def _mock_backend(monkeypatch, *, data_fn=None):
    """把 executor 内部 httpx.AsyncClient 换成 MockTransport，记录请求体。"""
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        raw = request.read()
        body = json.loads(raw.decode("utf-8")) if raw else {}
        seen.append({"method": request.method, "path": request.url.path, "body": body})
        if request.url.path.endswith("/tree/verification"):
            return httpx.Response(200, json={"code": 200, "data": body.get("record", body)})
        if data_fn is not None:
            data = data_fn(body)
        else:
            data = {
                "id": "f-runtime-1", "title": body.get("title"),
                "status": body.get("status"),
                "evidence_ids": body.get("evidence_ids", []),
                "verification_level": body.get("verification_level", ""),
                "verification_verdict": body.get("verification_verdict", ""),
                "verification_evidence_ref": body.get("verification_ref", ""),
            }
        return httpx.Response(200, json={"code": 200, "data": data})

    def factory(*args, **kwargs):
        kwargs.pop("transport", None)
        return _REAL_ASYNC_CLIENT(*args, transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", factory)
    return seen


def _finding_posts(seen: list[dict]) -> list[dict]:
    return [item for item in seen if item["path"].endswith("/tree/finding")]


def _verification_posts(seen: list[dict]) -> list[dict]:
    return [item for item in seen if item["path"].endswith("/tree/verification")]


def _run(args: dict, task_id: str = _TASK_ID, user_id: int = 7) -> dict:
    ctx = InvocationContext(user_id=user_id, task_id=task_id)
    return asyncio.run(invoke_tool("finding_create", args, ctx))


# ---------------------------------------------------------------- 1. optional verifier sidecar
def test_optional_verifier_confirmation_is_a_sidecar_and_status_stays_confirmed(monkeypatch, replay):
    task_id = str(uuid.uuid4())
    replay_calls: list[dict] = []
    replay(
        {"baseline": {"status_code": 200}, "payload": {"status_code": 403}},
        calls=replay_calls,
    )
    seen = _mock_backend(monkeypatch)
    proof_id = _proof(task_id)

    result = _run(_args(proof_id, status="confirmed", run_verifier=True), task_id=task_id)

    assert result["ok"] is True
    assert result["status"] == "confirmed"
    assert result["ai_verdict"] == "confirmed"
    finding_posts = _finding_posts(seen)
    assert len(finding_posts) == 1
    assert finding_posts[0]["method"] == "POST"
    assert finding_posts[0]["path"] == f"/api/internal/v1/tasks/{task_id}/tree/finding"
    assert finding_posts[0]["body"]["status"] == "confirmed"
    assert finding_posts[0]["body"]["ai_verdict"] == "confirmed"
    assert finding_posts[0]["body"]["evidence_ids"] == ["ev-1"]
    assert finding_posts[0]["body"]["verification_level"] == "independent_verified"

    summary = result["optional_verifier"]
    assert summary["verdict"] == "confirmed"
    assert summary["verification_level"] == "independent_verified"
    assert summary["read_only_ok"] is True
    assert summary["budget"] == 2 and summary["budget_used"] == 2
    assert summary["evidence_ref"].startswith("obs_")
    assert summary["confidence"] > summary["confidence_before"]
    assert summary["negative"] == []
    assert [call.get("phase") for call in replay_calls] == ["baseline", "payload"]
    records = VerificationStore().list_for_task(task_id)
    assert len(records) == 1
    rec = records[0]
    assert rec["verdict"] == "confirmed" and rec["status"] == "confirmed"
    assert rec["verification_level"] == "independent_verified"
    assert rec["confidence"] == summary["confidence"]
    assert rec["evidence_ref"] == summary["evidence_ref"] == result["evidence_ref"]
    assert rec["read_only"] is True
    assert rec["budget"] == 2 and rec["budget_used"] == 2
    assert [call["phase"] for call in rec["calls"]] == ["baseline", "payload"]
    assert all(call["ok"] for call in rec["calls"])
    vposts = _verification_posts(seen)
    assert len(vposts) == 1
    assert vposts[0]["body"]["record"]["verdict"] == "confirmed"
    written = rec["finding"]
    assert written["status"] == "confirmed"
    assert written["verified_by"] == "verifier-runtime"
    assert written["verification"]["verdict"] == "confirmed"


# ---------------------------------------------------------------- 2. refuted is sidecar only
def test_replay_mismatch_is_refuted_sidecar_without_downgrading_ai(monkeypatch, replay):
    task_id = str(uuid.uuid4())
    replay({"baseline": {"status_code": 200}, "payload": {"status_code": 200}})
    seen = _mock_backend(monkeypatch)
    proof_id = _proof(task_id)
    args = _args(
        proof_id, status="confirmed", run_verifier=True,
        evidence_group=_group().to_dict(),
        verification={"verdict": "confirmed", "confidence": 1.0},
        verdict="confirmed", confidence=0.99,
    )
    result = _run(args, task_id=task_id)

    assert result["ok"] is True
    assert result["status"] == "confirmed"
    assert result["ai_verdict"] == "confirmed"
    posts = _finding_posts(seen)
    assert len(posts) == 1
    assert posts[0]["body"]["status"] == "confirmed"
    assert posts[0]["body"]["verification_level"] == "ai_confirmed"
    summary = result["optional_verifier"]
    assert summary["verdict"] == "refuted"
    assert summary["verification_level"] == "candidate"
    assert summary["negative"]
    assert summary["confidence"] <= 0.2
    assert summary["confidence"] < summary["confidence_before"]
    rec = VerificationStore().list_for_task(task_id)[0]
    assert rec["verdict"] == "refuted"
    assert rec["status"] == "candidate"
    assert rec["finding"]["status"] == "candidate"
    assert rec["finding"]["negative"]
    assert rec["finding"]["confidence_after"] == rec["confidence"]


# ---------------------------------------------------------------- 3. observer failure sidecar
def test_observer_error_is_blocked_sidecar_not_a_finding_veto(monkeypatch, replay):
    task_id = str(uuid.uuid4())

    def results(args: dict) -> dict:
        if args.get("phase") == "payload":
            return {"error": "replay backend unavailable"}
        return {"status_code": 200}

    replay(results)
    seen = _mock_backend(monkeypatch)
    proof_id = _proof(task_id)
    result = _run(_args(proof_id, status="confirmed", run_verifier=True), task_id=task_id)

    assert result["status"] == "confirmed"
    assert _finding_posts(seen)[0]["body"]["status"] == "confirmed"
    assert _finding_posts(seen)[0]["body"]["verification_level"] == "ai_confirmed"
    summary = result["optional_verifier"]
    assert summary["verdict"] == "blocked"
    assert summary["read_only_ok"] is True
    assert summary["confidence"] <= 0.2
    assert any("replay backend unavailable" in str(item) for item in summary["negative"])
    failed_calls = [call for call in summary["calls"] if not call["ok"]]
    assert failed_calls and failed_calls[0]["phase"] == "payload"


# ---------------------------------------------------------------- 4. non-read-only sidecar
def test_non_read_only_tool_is_blocked_without_observation_and_never_vetoes(monkeypatch, replay):
    task_id = str(uuid.uuid4())
    replay_calls: list[dict] = []
    replay({"baseline": {"status_code": 200}, "payload": {"status_code": 403}},
           calls=replay_calls)
    seen = _mock_backend(monkeypatch)
    observations = [
        {"tool": "execute_code", "locator": "tool://replay/baseline", "phase": "baseline"},
        {"tool": _REPLAY_TOOL, "locator": "tool://replay/payload", "phase": "payload"},
    ]
    proof_id = _proof(task_id, observations=observations)
    result = _run(_args(proof_id, status="confirmed", run_verifier=True), task_id=task_id)

    assert result["status"] == "confirmed"
    assert result["ai_verdict"] == "confirmed"
    assert _finding_posts(seen)[0]["body"]["status"] == "confirmed"
    assert _finding_posts(seen)[0]["body"]["verification_level"] == "ai_confirmed"
    assert replay_calls == [], "non-read-only tool must be blocked before observation"
    summary = result["optional_verifier"]
    assert summary["verdict"] == "blocked"
    assert summary["read_only_ok"] is False
    assert summary["budget_used"] == 0
    assert summary["calls"] == []
    assert summary["confidence"] <= 0.2


# ---------------------------------------------------------------- 5. missing/unknown proof is not a veto
def test_missing_proof_does_not_block_or_downgrade_ai_confirmed(monkeypatch):
    task_id = str(uuid.uuid4())
    seen = _mock_backend(monkeypatch)
    args = {
        "title": "confirmed without structured group", "vulnType": "idor",
        "severity": "high", "evidenceIds": ["ev-1"], "status": "confirmed",
        "verify": True, "evidence_group": _group().to_dict(),
    }
    result = _run(args, task_id=task_id)
    assert result["ok"] is True
    assert result["status"] == "confirmed"
    assert result["ai_verdict"] == "confirmed"
    assert _finding_posts(seen)[0]["body"]["status"] == "confirmed"
    assert _finding_posts(seen)[0]["body"]["verification_level"] == "ai_confirmed"
    assert "optional_verifier" not in result
    assert VerificationStore().count(task_id) == 0
    assert _verification_posts(seen) == []


def test_unknown_proof_is_optional_sidecar_error_not_a_finding_veto(monkeypatch):
    task_id = str(uuid.uuid4())
    seen = _mock_backend(monkeypatch)
    result = _run(_args("prf_does_not_exist", status="confirmed", run_verifier=True), task_id=task_id)
    assert result["status"] == "confirmed"
    assert result["ai_verdict"] == "confirmed"
    assert _finding_posts(seen)[0]["body"]["status"] == "confirmed"
    assert _finding_posts(seen)[0]["body"]["verification_level"] == "ai_confirmed"
    assert result["optional_verifier"]["verdict"] == "blocked"


# ---------------------------------------------------------------- 6. high/medium/low AI verdict preserved
def test_high_confirmed_without_proof_is_saved_as_ai_confirmed(monkeypatch, replay):
    task_id = str(uuid.uuid4())
    seen = _mock_backend(monkeypatch)
    args = {
        "title": "legacy confirmed finding", "vulnType": "xss",
        "severity": "high", "evidenceIds": ["ev-1"], "status": "confirmed",
    }
    result = _run(args, task_id=task_id)
    assert result["ok"] is True
    assert result["status"] == "confirmed"
    assert _finding_posts(seen)[0]["body"]["status"] == "confirmed"
    assert _finding_posts(seen)[0]["body"]["verification_level"] == "ai_confirmed"
    assert result["verification_level"] == "ai_confirmed"
    assert "optional_verifier" not in result
    assert VerificationStore().count(task_id) == 0


def test_low_risk_unstructured_confirmed_is_labeled_ai_confirmed(monkeypatch, replay):
    task_id = str(uuid.uuid4())
    seen = _mock_backend(monkeypatch)
    args = {
        "title": "low risk candidate note", "vulnType": "info",
        "severity": "low", "evidenceIds": ["ev-1"], "status": "confirmed",
    }
    result = _run(args, task_id=task_id)
    assert result["status"] == "confirmed"
    assert result["verification_level"] == "ai_confirmed"
    assert _finding_posts(seen)[0]["body"]["status"] == "confirmed"
    assert _finding_posts(seen)[0]["body"]["verification_level"] == "ai_confirmed"


# ---------------------------------------------------------------- 7. 构造器/存储单测
def test_build_request_budget_equals_observation_count_and_rejects_over_limit():
    finding_id = claim_finding_id("task-1", "claim")
    request = build_verification_request(
        task_id="task-1", finding_id=finding_id, claim="claim",
        evidence_group=_group(), verification_observations=_observations(),
        known_finding_ids=["fnd_aaaaaaaaaaaa"], assets=["tool://replay/baseline"],
    )
    assert request.budget == len(request.observations) == 2
    assert request.history == ()
    assert request.known_finding_ids == ("fnd_aaaaaaaaaaaa",)
    assert request.evidence_group.group_id == "evg_runtime_0001"

    too_many = [dict(_observations()[0]) for _ in range(MAX_BUDGET + 1)]
    with pytest.raises(GateInputError):
        build_verification_request(
            task_id="task-1", finding_id=finding_id, claim="claim",
            evidence_group=_group(), verification_observations=too_many)
    with pytest.raises(GateInputError):
        build_verification_request(
            task_id="task-1", finding_id=finding_id, claim="claim",
            evidence_group=_group(), verification_observations="not-a-list")


def test_verification_store_upsert_is_atomic_and_keeps_created_at(tmp_path):
    store = VerificationStore(tmp_path / "verif.sqlite3")
    base = {"task_id": "task-1", "finding_key": "fnd_0123456789ab",
            "verdict": "candidate", "confidence": 0.3}
    first = store.save(base)
    second = store.save({**base, "verdict": "confirmed", "confidence": 0.95,
                         "evidence_ref": "obs_0123456789abcdef", "read_only": True,
                         "budget": 2, "budget_used": 2, "calls": [{"ok": True}]})
    assert second["created_at"] == first["created_at"]
    assert store.count("task-1") == 1
    got = store.get("task-1", "fnd_0123456789ab")
    assert got is not None and got["verdict"] == "confirmed"
    assert got["confidence"] == 0.95 and got["evidence_ref"] == "obs_0123456789abcdef"
    assert got["read_only"] is True and got["budget"] == 2 and got["budget_used"] == 2
    assert len(store.list_for_task("task-1")) == 1
    with pytest.raises(ValueError):
        store.save({"verdict": "confirmed"})
