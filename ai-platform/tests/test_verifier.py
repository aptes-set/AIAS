"""S5-04 验收：``app/runtime/verifier.py`` 的独立验证器行为测试。

覆盖（每条都是真断言，不是只让 gate 变绿）：

1. **只读白名单**：重新观测/对比类工具放行；``file_upload`` / ``execute_code`` /
   ``sqlmap_scan`` 等写类工具抛 ``NotReadOnlyError``，且白名单与写类名单零交集；
2. **干净上下文**：输入带 3 条历史 finding（其中 id 形态是 ``fnd_*``）时，输出只含
   本 finding；键集被钉死；脏上下文（多一个键 / 混进 history）自检抛 ``ContextLeakError``；
3. **observer 注入**：fake observer 被真调用，调用次数 = 计划长度，实参逐字段对得上
   （locator / phase），且顺序与计划一致；
4. **confidence 真变**：matched → 上调且 ``adjustments`` 里出现正的 delta；refuted →
   下调、``negative`` 非空且逐条来自 ``evaluate_group`` 的 failures；
5. **三态边界**：只有一侧观测 → ``candidate`` 且封顶候选线；observer 抛错 → ``blocked``
   且一枪不放（调用数停在出错那一发）；非只读工具在严格模式下抛错、非严格模式下
   ``read_only_ok=False`` 且零调用；
6. **写回幂等**：同一 result 写两次逐字段相同，``confidence_before`` 保持首次写回前的值；
   refuted 时 negative 理由合并写回；
7. **审计**：``audit_trail()`` 条数 = verify + write_back 次数，``seq`` 单调递增，返回
   的是拷贝（外部改不到内部）；
8. **非法输入**：坏 request / 坏 result / 预算越界一律抛 ``VerificationError`` 家族，
   不静默降级成 refuted；
9. **端到端**：与 ``finding_rules.evidence_to_finding`` 串起来，写回后的 finding 既保留
   原字段又被 verifier 盖章。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

_AI_PLATFORM = Path(__file__).resolve().parents[1]
if str(_AI_PLATFORM) not in sys.path:
    sys.path.insert(0, str(_AI_PLATFORM))

from services.evidence_schema import (  # noqa: E402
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
    evaluate_group,
)
from app.services.finding_rules import (  # noqa: E402
    CANDIDATE_CONFIDENCE_CAP,
    confidence_of,
    evidence_to_finding,
)
from app.runtime.verifier import (  # noqa: E402
    CLEAN_CONTEXT_KEYS,
    FORBIDDEN_CONTEXT_KEYS,
    MAX_BUDGET,
    READ_ONLY_TOOLS,
    VERDICTS,
    WRITE_CAPABLE_TOOLS,
    BudgetExceededError,
    ContextLeakError,
    NotReadOnlyError,
    Observation,
    VerificationError,
    VerificationRequest,
    Verifier,
    assert_clean_context,
    assert_no_foreign_findings,
    assert_read_only,
    is_read_only,
)

FINDING_ID = "fnd_0123456789ab"
OTHER_IDS = ("fnd_aaaaaaaaaaaa", "fnd_bbbbbbbbbbbb", "fnd_cccccccccccc")
BASELINE_REF_ID = "ev_base_0001"
PAYLOAD_REF_ID = "ev_pay_0001"


# --------------------------------------------------------------------- fixtures
def _simple_group(*, group_id: str = "evg_s5c04_0001") -> EvidenceGroup:
    """非越权证据组：状态码变了即成立（无需 identity_pair）。"""
    return EvidenceGroup(
        group_id=group_id,
        evidence_type=EvidenceType.HTTP_EXCHANGE,
        baseline_ref=EvidenceRef(
            ref_id=BASELINE_REF_ID, kind=RefKind.HTTP_REQUEST,
            locator="req://GET /api/orders/9001 as role-a"),
        payload_ref=EvidenceRef(
            ref_id=PAYLOAD_REF_ID, kind=RefKind.HTTP_REQUEST,
            locator="req://GET /api/orders/9001 as role-b"),
        expected_delta=ExpectedDelta(
            criteria=(DeltaCriterion(field="status_code", judge=DeltaJudge.CHANGED),)),
    )


def _authz_group() -> EvidenceGroup:
    """越权证据组：甲/乙两个身份 + 两条判据（含一条护栏式的数值判据）。"""
    return EvidenceGroup(
        group_id="evg_s5c04_authz",
        evidence_type=EvidenceType.HTTP_EXCHANGE,
        baseline_ref=EvidenceRef(
            ref_id=BASELINE_REF_ID, kind=RefKind.HTTP_REQUEST,
            locator="req://GET /api/orders/9001 as role-a"),
        payload_ref=EvidenceRef(
            ref_id=PAYLOAD_REF_ID, kind=RefKind.HTTP_REQUEST,
            locator="req://GET /api/orders/9001 as role-b"),
        expected_delta=ExpectedDelta(criteria=(
            DeltaCriterion(field="authz.branch", judge=DeltaJudge.CHANGED),
            DeltaCriterion(field="body.length", judge=DeltaJudge.GREATER_THAN, operand="1024"),
        )),
        identity_pair=IdentityPair(
            primary=IdentityRef(identity_id="acct_role_a", role=IdentityRole.ROLE_A,
                                session_ref="sess_a_01"),
            secondary=IdentityRef(identity_id="acct_role_b", role=IdentityRole.ROLE_B,
                                  session_ref="sess_b_01"),
        ),
    )


def _cross_tenant_facts() -> dict[str, dict]:
    return {
        "baseline": {"authz": {"branch": "owner"}, "body": {"length": 512},
                     "status": {"code": 200}},
        "payload": {"authz": {"branch": "cross_tenant"}, "body": {"length": 4096},
                    "status": {"code": 200}},
    }


class Recorder:
    """假 observer：记录每次 (tool, args)，按 phase 返回预置观测。"""

    def __init__(self, facts: dict[str, dict] | None = None) -> None:
        self.facts = facts if facts is not None else {
            "baseline": {"status_code": 200}, "payload": {"status_code": 403}}
        self.calls: list[tuple[str, dict]] = []

    def __call__(self, tool: str, args: dict) -> dict:
        self.calls.append((tool, dict(args)))
        return dict(self.facts[args["phase"]])


def _request(*, group: EvidenceGroup | None = None, observations=(), budget: int = 4,
             history=(), known=(), assets=()) -> VerificationRequest:
    return VerificationRequest(
        finding_id=FINDING_ID,
        claim="乙身份可直接读取甲的订单（越权读）",
        evidence_group=group if group is not None else _simple_group(),
        observations=observations,
        budget=budget,
        assets=assets,
        history=history,
        known_finding_ids=known,
    )


# ----------------------------------------------------------------- 1. 只读白名单
def test_read_only_whitelist_contains_observation_tools_only():
    """白名单里必须有重观测/对比类工具，且绝不与写类名单有交集。"""
    for name in ("http_request", "sandbox_http", "authz_compare", "jwt_inspect"):
        assert name in READ_ONLY_TOOLS
        assert is_read_only(name) is True
    for name in ("file_upload", "execute_code", "sqlmap_scan"):
        assert name in WRITE_CAPABLE_TOOLS
        assert name not in READ_ONLY_TOOLS
        assert is_read_only(name) is False
    assert READ_ONLY_TOOLS & WRITE_CAPABLE_TOOLS == frozenset(), "只读白名单不得混进写操作"
    assert len(READ_ONLY_TOOLS) >= 10 and len(WRITE_CAPABLE_TOOLS) >= 10


@pytest.mark.parametrize("tool", ["http_request", "sandbox_http", "authz_compare", "jwt_inspect"])
def test_assert_read_only_allows_whitelisted_tools(tool):
    """白名单工具放行：返回 None（不抛错）。"""
    assert assert_read_only(tool) is None


@pytest.mark.parametrize(
    "tool",
    ["file_upload", "execute_code", "sqlmap_scan", "shell_exec", "db_write", "dos_flood"],
)
def test_assert_read_only_rejects_write_capable_tools(tool):
    """写类工具必须抛 NotReadOnlyError，且报错里带工具名（可审计）。"""
    assert tool in WRITE_CAPABLE_TOOLS
    with pytest.raises(NotReadOnlyError) as excinfo:
        assert_read_only(tool)
    assert tool in str(excinfo.value)


@pytest.mark.parametrize("tool", ["", "   ", None, 42, "curl_post", "HTTP_REQUEST "])
def test_assert_read_only_rejects_bad_names(tool):
    """空名 / 非字符串 / 白名单外的名字一律拒绝（"HTTP_REQUEST " 也不放行）。"""
    with pytest.raises(NotReadOnlyError):
        assert_read_only(tool)


# ------------------------------------------------------------- 2. 干净上下文隔离
def test_clean_context_drops_history_and_keeps_one_finding():
    """带 3 条历史 finding 的请求 → 干净上下文只含本 finding，历史只留计数。"""
    history = tuple({"id": fid, "claim": f"历史结论 {index}"} for index, fid in enumerate(OTHER_IDS))
    request = _request(history=history, known=OTHER_IDS + (FINDING_ID,))
    context = Verifier().clean_context(request)

    assert set(context) == set(CLEAN_CONTEXT_KEYS), "干净上下文键集必须被钉死"
    assert context["finding_id"] == FINDING_ID
    assert context["claim"] == request.claim
    assert context["scope"] == "verifier-clean"
    assert context["dropped"] == {"history_entries": 3, "foreign_finding_ids": 3}

    blob = json.dumps(context, ensure_ascii=False, sort_keys=True)
    for foreign in OTHER_IDS:
        assert foreign not in blob, "别的 finding id 一个都不许落进干净上下文"
    assert FINDING_ID in blob
    # 观察计划从证据组反推：两个 ref 各一次只读重取
    assert [item["phase"] for item in context["observations"]] == ["baseline", "payload"]
    assert {item["tool"] for item in context["observations"]} == {"http_request"}


def test_clean_context_carries_assets_and_evidence_group():
    """资产面与证据组都必须在干净上下文里（重打要用的东西一样不能少）。"""
    request = _request(assets=("https://target.example:8443",))
    context = Verifier().clean_context(request)
    assert context["assets"][0] == "https://target.example:8443"
    assert "req://GET /api/orders/9001 as role-a" in context["assets"]
    assert EvidenceGroup.from_dict(context["evidence_group"]) == _simple_group()


def test_assert_clean_context_rejects_dirty_context():
    """脏上下文（多一个顶层键 / 混进 history 键）自检必须炸，不许"过滤后放行"。"""
    clean = Verifier().clean_context(_request())
    with pytest.raises(ContextLeakError):
        assert_clean_context({**clean, "other_findings": [{"id": OTHER_IDS[0]}]})
    with pytest.raises(ContextLeakError):
        assert_clean_context({**clean, "context_version": "s5c04-clean-0"})
    nested = dict(clean)
    nested["dropped"] = {"history_entries": 1, "note": {"history": ["x"]}}
    with pytest.raises(ContextLeakError):
        assert_clean_context(nested)
    assert FORBIDDEN_CONTEXT_KEYS & {"history", "other_findings"} == {"history", "other_findings"}


def test_assert_no_foreign_findings_rejects_leak():
    """一行泄漏的 finding id 都不能留：自检要标出具体是哪个 id。"""
    clean = Verifier().clean_context(_request())
    with pytest.raises(ContextLeakError) as excinfo:
        assert_no_foreign_findings({**clean, "claim": f"顺手带上 {OTHER_IDS[1]}"},
                                   allowed=(FINDING_ID,))
    assert OTHER_IDS[1] in str(excinfo.value)
    assert assert_no_foreign_findings(clean, allowed=(FINDING_ID,))["finding_id"] == FINDING_ID


# ------------------------------------------------------------ 3. observer 注入/重打
def test_observer_injected_and_called_with_plan_args():
    """fake observer 被真调用：次数 = 计划长度，参数逐字段对得上。"""
    group = _simple_group()
    plan = (
        Observation("http_request", group.baseline_ref.locator, "baseline"),
        Observation("authz_compare", group.payload_ref.locator, "payload", {"note": "role-b"}),
    )
    recorder = Recorder()
    result = Verifier().verify(_request(group=group, observations=plan), recorder)

    assert len(recorder.calls) == 2, "计划里两次观测就得调两次，不多不少"
    first_tool, first_args = recorder.calls[0]
    assert first_tool == "http_request"
    assert first_args == {"locator": group.baseline_ref.locator, "phase": "baseline"}
    second_tool, second_args = recorder.calls[1]
    assert second_tool == "authz_compare"
    assert second_args == {"note": "role-b", "locator": group.payload_ref.locator,
                           "phase": "payload"}
    assert result["budget_used"] == 2 and result["budget"] == 4
    assert [call["tool"] for call in result["calls"]] == ["http_request", "authz_compare"]
    assert all(call["ok"] is True for call in result["calls"])


def test_verify_uses_clean_context_not_history():
    """历史里即便塞了"看起来像观测"的东西，也不影响重打（计划只从干净上下文读）。"""
    history = ({"id": OTHER_IDS[0], "baseline": {"status_code": 999}, "payload": {"status_code": 403}},)
    recorder = Recorder()
    result = Verifier().verify(_request(history=history, known=OTHER_IDS), recorder)
    assert result["verdict"] == "confirmed"
    # 观测值来自 observer（200 → 403），不是历史里的 999
    assert result["calls"][0]["args"]["phase"] == "baseline"
    assert "999" not in json.dumps(result["calls"], ensure_ascii=False)


# --------------------------------------------------------------- 4. confidence 真变
def test_matched_raises_confidence_with_positive_adjustment():
    """matched → confirmed：confidence 上调，调整项里有正 delta，negative 为空。"""
    group = _simple_group()
    result = Verifier().verify(_request(group=group), Recorder())
    assert result["verdict"] == "confirmed"
    assert result["matched"] is True
    assert result["confidence"] > result["confidence_before"], "观测成立必须抬高置信度"
    assert result["confidence"] == pytest.approx(
        min(1.0, confidence_of(group, scope={"baseline": {"status_code": 200},
                                             "payload": {"status_code": 403}}) + 0.05), abs=1e-3)
    assert any(item["delta"] > 0 for item in result["adjustments"])
    assert result["negative"] == []
    assert result["read_only_ok"] is True


def test_mismatched_lowers_confidence_and_fills_negative():
    """refuted → 下降：negative 逐条等于 evaluate_group 的 failures 原文。"""
    group = _simple_group()
    same = {"baseline": {"status_code": 200}, "payload": {"status_code": 200}}
    verdict = evaluate_group(group, same["baseline"], same["payload"])
    assert verdict.matched is False and verdict.failures, "前置条件：判据必须不成立"

    result = Verifier().verify(_request(group=group), Recorder(same))
    assert result["verdict"] == "refuted"
    assert result["matched"] is False
    assert result["confidence"] < result["confidence_before"], "被反驳必须压低置信度"
    assert result["negative"] == list(verdict.failures)
    assert any(item["delta"] < 0 for item in result["adjustments"])
    assert any(item["reason"] == "criterion_failed" for item in result["adjustments"])


# ------------------------------------------------------------- 5. 三态边界与拦截
def test_missing_side_yields_candidate_capped():
    """只有一侧观测 → candidate，不越候选线，缺口写进 negative。"""
    plan = (Observation("http_request", "req://GET /api/x", "baseline"),)
    result = Verifier().verify(_request(observations=plan), Recorder())
    assert result["verdict"] == "candidate"
    assert result["matched"] is None
    assert result["confidence"] <= CANDIDATE_CONFIDENCE_CAP
    assert any("payload" in line for line in result["negative"])
    assert result["budget_used"] == 1


def test_observer_error_blocks_without_changing_direction():
    """observer 抛错 → blocked：错误进 negative 与 calls，不伪装成 refuted。"""
    def boom(tool: str, args: dict) -> dict:
        raise RuntimeError("工具通道超时")

    result = Verifier().verify(_request(), boom)
    assert result["verdict"] == "blocked"
    assert result["matched"] is None
    assert result["read_only_ok"] is True
    assert result["calls"][0]["ok"] is False
    assert "工具通道超时" in result["calls"][0]["error"]
    assert any("工具通道超时" in line for line in result["negative"])
    assert result["confidence"] <= result["confidence_before"]


def test_non_read_only_plan_raises_before_any_call():
    """严格模式（默认）：计划里有写类工具 → 抛错，且 observer 一次都没被调。"""
    plan = (
        Observation("http_request", "req://GET /api/x", "baseline"),
        Observation("sqlmap_scan", "req://POST /api/x", "payload"),
    )
    recorder = Recorder()
    verifier = Verifier()
    with pytest.raises(NotReadOnlyError):
        verifier.verify(_request(observations=plan), recorder)
    assert recorder.calls == [], "被只读闸门拦下时一枪都不能放"
    rejections = [e for e in verifier.audit_trail() if e["action"] == "read_only_reject"]
    assert len(rejections) == 1 and rejections[0]["tool"] == "sqlmap_scan"


def test_non_strict_mode_returns_blocked_result():
    """非严格模式：同一个计划不抛错，返回 blocked + read_only_ok=False，仍然零调用。"""
    plan = (Observation("file_upload", "req://POST /api/x", "baseline"),)
    recorder = Recorder()
    result = Verifier(strict_read_only=False).verify(_request(observations=plan), recorder)
    assert result["verdict"] == "blocked"
    assert result["read_only_ok"] is False
    assert recorder.calls == []
    assert any("file_upload" in line for line in result["negative"])


def test_budget_exceeded_before_calls():
    """预算上限：计划超预算 → BudgetExceededError，且一枪不放。"""
    plan = tuple(Observation("http_request", f"req://GET /api/{i}", "baseline") for i in range(3))
    recorder = Recorder()
    with pytest.raises(BudgetExceededError):
        VerificationRequest(finding_id=FINDING_ID, claim="c", evidence_group=_simple_group(),
                            observations=plan, budget=2)
    with pytest.raises(BudgetExceededError):
        VerificationRequest(finding_id=FINDING_ID, claim="c", evidence_group=_simple_group(),
                            observations=plan, budget=2)
    assert recorder.calls == []
    # 预算合法时同样的计划可以跑（证明上面的失败来自预算，不是计划本身非法）
    result = Verifier().verify(
        VerificationRequest(finding_id=FINDING_ID, claim="c", evidence_group=_simple_group(),
                            observations=plan, budget=3), recorder)
    assert result["verdict"] == "candidate" and result["budget_used"] == 3


# ----------------------------------------------------------------- 6. 写回幂等
def test_write_back_is_idempotent_and_keeps_original_before():
    """同一 result 写两次逐字段相同；confidence_before 永远是首次写回前的值。"""
    finding = {"id": FINDING_ID, "confidence": 0.62, "status": "candidate", "negative": []}
    result = Verifier().verify(_request(), Recorder())
    verifier = Verifier()

    once = verifier.write_back(finding, result)
    twice = verifier.write_back(once, result)

    assert once == twice, "同一 result 写两次必须逐字段相同"
    assert once["confidence_before"] == 0.62, "首次写回前的值不能被自己覆盖"
    assert once["confidence_after"] == once["confidence"] == result["confidence"]
    assert once["verified_by"] == "verifier"
    assert once["evidence_ref"] == result["evidence_ref"]
    assert once["verification"]["verdict"] == "confirmed"
    assert once["status"] == "candidate", "写回只动 confidence 与验证字段，不改原状态"
    assert once is not finding and "confidence_after" not in finding, "不许就地改入参"


def test_write_back_merges_negative_when_refuted():
    """refuted → negative 理由写回（保序去重），原有 negative 不被冲掉。"""
    finding = {"id": FINDING_ID, "confidence": 0.8, "negative": ["历史理由 A"]}
    same = {"baseline": {"status_code": 200}, "payload": {"status_code": 200}}
    result = Verifier().verify(_request(), Recorder(same))
    written = Verifier().write_back(finding, result)

    assert written["negative"][0] == "历史理由 A"
    assert len(written["negative"]) == 1 + len(result["negative"])
    assert set(result["negative"]) <= set(written["negative"])
    again = Verifier().write_back(written, result)
    assert again["negative"] == written["negative"], "重复写回不许把理由再追加一遍"
    assert again["confidence_before"] == 0.8


def test_write_back_rejects_bad_result_and_refuted_without_negative():
    """坏 result / refuted 却没给理由 → 抛错（不写、不猜）。"""
    finding = {"id": FINDING_ID, "confidence": 0.5}
    with pytest.raises(VerificationError):
        Verifier().write_back(finding, {"verdict": "confirmed", "confidence": 0.9})
    with pytest.raises(VerificationError):
        Verifier().write_back(finding, {"verdict": "nope", "confidence": 0.9,
                                        "evidence_ref": "obs_x"})
    with pytest.raises(VerificationError):
        Verifier().write_back(finding, {"verdict": "refuted", "confidence": 0.1,
                                        "evidence_ref": "obs_x", "negative": []})
    with pytest.raises(VerificationError):
        Verifier().write_back({"confidence": 1.4}, {"verdict": "confirmed", "confidence": 0.9,
                                                    "evidence_ref": "obs_x"})
    with pytest.raises(VerificationError):
        Verifier().write_back("not-a-mapping", {"verdict": "confirmed", "confidence": 0.9,
                                                "evidence_ref": "obs_x"})


# --------------------------------------------------------------------- 7. 审计
def test_audit_trail_records_every_run_in_order():
    """audit_trail 条数 = verify + write_back 次数，seq 单调递增，返回值是拷贝。"""
    verifier = Verifier()
    first = verifier.verify(_request(), Recorder())
    second = verifier.verify(_request(), Recorder({"baseline": {"status_code": 200},
                                                   "payload": {"status_code": 200}}))
    verifier.write_back({"id": FINDING_ID, "confidence": 0.5}, first)
    verifier.write_back({"id": FINDING_ID, "confidence": 0.5}, second)

    trail = verifier.audit_trail()
    assert [entry["action"] for entry in trail] == ["verify", "verify", "write_back", "write_back"]
    assert [entry["seq"] for entry in trail] == [0, 1, 2, 3]
    assert [entry["verdict"] for entry in trail[:2]] == ["confirmed", "refuted"]
    assert trail[0]["budget_used"] == 2 and trail[0]["tools"] == ["http_request", "http_request"]
    assert trail[2]["confidence_before"] == 0.5
    assert trail[3]["negative_written"] >= 1

    trail.append({"action": "tampered"})
    assert len(verifier.audit_trail()) == 4, "外部改返回值不许影响内部审计"


# ---------------------------------------------------------------- 8. 非法输入
@pytest.mark.parametrize(
    "kwargs",
    [
        {"finding_id": "", "claim": "c"},
        {"finding_id": FINDING_ID, "claim": "  "},
        {"finding_id": FINDING_ID, "claim": "c", "budget": 0},
        {"finding_id": FINDING_ID, "claim": "c", "budget": MAX_BUDGET + 1},
        {"finding_id": FINDING_ID, "claim": "c", "observations": ["http_request"]},
        {"finding_id": FINDING_ID, "claim": "c", "history": ["oops"]},
        {"finding_id": FINDING_ID, "claim": "c", "evidence_group": {"bogus": 1}},
        {"finding_id": FINDING_ID, "claim": "c", "evidence_group": "evg_x"},
    ],
)
def test_invalid_request_rejected(kwargs):
    """非法请求必须炸，不许静默降级成 refuted（"输入错"≠"结论被反驳"）。"""
    payload = {"finding_id": FINDING_ID, "claim": "c", "evidence_group": _simple_group()}
    payload.update(kwargs)
    with pytest.raises(VerificationError):
        VerificationRequest(**payload)


def test_verify_rejects_non_request_and_non_callable():
    """verify / clean_context 的入参类型也要挡。"""
    verifier = Verifier()
    with pytest.raises(VerificationError):
        verifier.verify({"finding_id": FINDING_ID}, Recorder())
    with pytest.raises(VerificationError):
        verifier.clean_context({"finding_id": FINDING_ID})
    with pytest.raises(VerificationError):
        verifier.verify(_request(), "not-callable")


# ---------------------------------------------------------------- 9. 端到端
def test_end_to_end_with_finding_rules():
    """与 finding_rules 串起来：finding 被 verifier 盖章，原字段不丢。"""
    group = _authz_group()
    facts = _cross_tenant_facts()
    flat = group.to_dict()
    flat.update(facts)
    finding = evidence_to_finding(flat, task_id="task-s5c04").as_dict()
    assert finding["status"] == "confirmed", "前置条件：真实观测下 finding 应已确认"

    result = Verifier().verify(_request(group=group), Recorder({
        "baseline": {"authz": {"branch": "owner"}, "body": {"length": 512}},
        "payload": {"authz": {"branch": "cross_tenant"}, "body": {"length": 4096}}}))
    assert result["verdict"] == "confirmed"
    assert result["confidence"] > finding["confidence"], "重打完备后置信度应高于纯结构分"

    written = Verifier().write_back(finding, result)
    assert written["confidence"] == result["confidence"]
    assert written["confidence_before"] == finding["confidence"]
    assert written["id"] == finding["id"] and written["title"] == finding["title"]
    assert written["verification"]["evidence_ref"] == result["evidence_ref"]
    assert written["verification"]["verdict"] == "confirmed"
    assert written["verification"]["verdict"] in VERDICTS
    assert result["verdict"] == written["verification"]["verdict"]
