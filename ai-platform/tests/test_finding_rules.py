"""S1-04 验收：``app/services/finding_rules.py`` 的确定性规则层行为测试。

覆盖（每条都是真断言，不是只让 gate 变绿）：

1. 正例：``evaluate_group`` 判 matched 的证据组 → ``status="confirmed"``，
   ``confidence`` 落在写死的窄区间里（并钉住精确值 0.924）；
2. 反例：``failures`` 非空 → ``status="refuted"``，``negative`` 逐条包含
   ``evaluate_group`` 返回的 ``failures`` 原文（与上游输出直接比对，不是抄字面量）；
3. 确定性：同一输入调两次，``Finding`` 全字段相等（含 ``confidence`` 精确相等），
   且 ``confidence_of`` 也相等；
4. 去重：``baseline_ref+payload_ref`` 相同的两条组 → 只出一条 finding，
   ``rationale`` 合并；
5. 非法输入：结构非法 / 缺字段 → 抛 ``FindingRuleError``（本测试固定"抛"这条
   路线，不返回 refuted，避免把"输入错"伪装成"结论被反驳"）；
6. 确定性回归：AST 扫描 ``finding_rules.py`` 源码，确认没有 ``llm`` 字样
   （大小写都不许），也没有 ``asyncio``/``random``/``time``/``uuid`` 这类
   会破坏确定性的导入。
"""
from __future__ import annotations

import ast
import dataclasses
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
    SECTION_EVIDENCE,
    SECTION_NEGATIVE,
    SECTION_REFUTED,
    Finding,
    FindingRuleError,
    classify,
    confidence_of,
    evidence_to_finding,
    evidence_to_findings,
    group_by_section,
)

BASELINE_REF_ID = "ev_base_0001"
PAYLOAD_REF_ID = "ev_pay_0001"


# --------------------------------------------------------------------- fixtures
def _authz_group(*, criteria: tuple[DeltaCriterion, ...]) -> EvidenceGroup:
    """越权类证据组（甲/乙两个身份，同一资源）。"""
    return EvidenceGroup(
        group_id="evg_authz_0001",
        evidence_type=EvidenceType.HTTP_EXCHANGE,
        baseline_ref=EvidenceRef(
            ref_id=BASELINE_REF_ID,
            kind=RefKind.HTTP_REQUEST,
            locator="req://GET /api/orders/9001 as role-a",
        ),
        payload_ref=EvidenceRef(
            ref_id=PAYLOAD_REF_ID,
            kind=RefKind.HTTP_REQUEST,
            locator="req://GET /api/orders/9001 as role-b",
        ),
        expected_delta=ExpectedDelta(criteria=criteria),
        identity_pair=IdentityPair(
            primary=IdentityRef(
                identity_id="acct_role_a", role=IdentityRole.ROLE_A, session_ref="sess_a_01"
            ),
            secondary=IdentityRef(
                identity_id="acct_role_b", role=IdentityRole.ROLE_B, session_ref="sess_b_01"
            ),
        ),
    )


def _group_a() -> EvidenceGroup:
    return _authz_group(
        criteria=(
            DeltaCriterion(field="authz.branch", judge=DeltaJudge.CHANGED),
            DeltaCriterion(field="body.length", judge=DeltaJudge.GREATER_THAN, operand="1024"),
        )
    )


def _group_b() -> EvidenceGroup:
    """同 baseline_ref+payload_ref，但判据不同（用于去重合并）。"""
    return _authz_group(
        criteria=(
            DeltaCriterion(field="authz.branch", judge=DeltaJudge.EQUALS, operand="cross_tenant"),
            DeltaCriterion(field="status.code", judge=DeltaJudge.UNCHANGED),
        )
    )


def _observations_cross_tenant() -> dict[str, dict]:
    """甲身份看自己的单，乙身份看同一单：分支出租户出现跨租户视图。"""
    return {
        "baseline": {
            "authz": {"branch": "owner"},
            "body": {"length": 512},
            "status": {"code": 200},
        },
        "payload": {
            "authz": {"branch": "cross_tenant"},
            "body": {"length": 4096},
            "status": {"code": 200},
        },
    }


def _group_dict(group: EvidenceGroup, observations: dict[str, dict] | None = None) -> dict:
    """``to_dict()`` + 平铺观测（真实调用方就是这样把请求对一起带进来的）。"""
    payload = group.to_dict()
    payload.update(observations if observations is not None else _observations_cross_tenant())
    return payload


# ------------------------------------------------------------------- 正例
def test_matched_group_becomes_confirmed_with_pinned_confidence():
    group = _group_a()
    observations = _observations_cross_tenant()
    verdict = evaluate_group(group, observations["baseline"], observations["payload"])
    assert verdict.matched is True, "前置条件：本 fixture 的 expected_delta 必须成立"
    assert verdict.failures == ()

    finding = evidence_to_finding(_group_dict(group), task_id="task-1")

    assert finding.status == "confirmed"
    assert finding.severity == "critical"
    assert finding.cwe == "CWE-639"
    assert classify(finding) == SECTION_EVIDENCE
    # confidence 写死期望区间 + 精确值（权重改了就红，不会悄悄漂移）。
    assert 0.85 <= finding.confidence <= 1.0
    assert finding.confidence == 0.924
    # 引用来自 to_digest 口径（group_id / ref_id / locator 都可审计）。
    assert f"group:{group.to_digest()['group_id']}" in finding.evidence_refs
    assert f"baseline:{BASELINE_REF_ID}@req://GET /api/orders/9001 as role-a" in finding.evidence_refs
    assert f"payload:{PAYLOAD_REF_ID}@req://GET /api/orders/9001 as role-b" in finding.evidence_refs
    assert group.to_digest()["type"] in finding.title
    # rationale 逐条对应判据，不是自由文本。
    assert any("authz.branch/changed" in line for line in finding.rationale)
    assert any("body.length/greater_than" in line for line in finding.rationale)
    assert finding.negative == ()


def test_scope_argument_overrides_and_matches_group_embedding():
    """观测放在 scope 里与平铺在组 dict 里，必须得到同一条 finding。"""
    group = _group_a()
    observations = _observations_cross_tenant()
    flat = evidence_to_finding(_group_dict(group), task_id="task-1")
    via_scope = evidence_to_finding(group.to_dict(), scope=observations, task_id="task-1")
    assert flat == via_scope


# ------------------------------------------------------------------- 反例（负结论）
def test_unmatched_group_becomes_refuted_and_keeps_every_failure():
    group = _group_a()
    # 乙身份拿到的和甲完全一样 → 差异判据不成立。
    same_view = {
        "baseline": {"authz": {"branch": "owner"}, "body": {"length": 512}},
        "payload": {"authz": {"branch": "owner"}, "body": {"length": 512}},
    }
    verdict = evaluate_group(group, same_view["baseline"], same_view["payload"])
    assert verdict.matched is False
    assert len(verdict.failures) == 2, "前置条件：两条判据都该失败"

    finding = evidence_to_finding(_group_dict(group, same_view), task_id="task-1")

    assert finding.status == "refuted"
    assert finding.severity == "info", "被反驳的结论不构成风险等级"
    assert finding.cwe is None
    assert classify(finding) == SECTION_REFUTED
    # 逐条比对上游 failures 原文（不是抄一份字面量）。
    assert finding.negative == verdict.failures
    for failure in verdict.failures:
        assert failure in finding.negative
    assert "未满足 authz.branch/changed" in finding.negative
    assert finding.confidence == 0.924, "负结论同样是结论：证据齐全则置信度不被压"


def test_missing_observations_is_candidate_not_refuted():
    Finding_ = evidence_to_finding(_group_a().to_dict(), task_id="task-1")
    assert Finding_.status == "candidate"
    assert classify(Finding_) == SECTION_NEGATIVE
    assert 0.0 < Finding_.confidence <= CANDIDATE_CONFIDENCE_CAP
    assert Finding_.confidence == 0.49
    assert len(Finding_.negative) == 2
    assert any("baseline" in line for line in Finding_.negative)
    assert any("payload" in line for line in Finding_.negative)


# ------------------------------------------------------------------- 确定性
def test_same_input_twice_yields_identical_finding():
    payload = _group_dict(_group_a())
    first = evidence_to_finding(payload, task_id="task-1")
    second = evidence_to_finding(dict(payload), task_id="task-1")

    assert first == second
    assert first.confidence == second.confidence  # 精确相等，不是近似
    assert dataclasses.asdict(first) == dataclasses.asdict(second)
    assert first.as_dict() == second.as_dict()
    assert confidence_of(payload) == confidence_of(dict(payload))
    for name in ("id", "title", "severity", "status", "evidence_refs", "rationale", "negative", "cwe"):
        assert getattr(first, name) == getattr(second, name), f"{name} 不确定"
    # 批量层同样确定。
    batch_payload = [_group_dict(_group_a()), _group_dict(_group_b())]
    assert evidence_to_findings(batch_payload, task_id="task-1") == evidence_to_findings(
        batch_payload, task_id="task-1"
    )


# ------------------------------------------------------------------- 去重
def test_same_ref_pair_is_deduped_and_rationale_merged():
    merged = evidence_to_findings(
        [_group_dict(_group_a()), _group_dict(_group_b())], task_id="task-1"
    )
    assert len(merged) == 1, "同一 baseline_ref+payload_ref 只能出一条 finding"
    finding = merged[0]
    alone_a = evidence_to_finding(_group_dict(_group_a()), task_id="task-1")
    alone_b = evidence_to_finding(_group_dict(_group_b()), task_id="task-1")

    assert finding.id == alone_a.id, "id 只由 (task_id, baseline_ref, payload_ref) 决定"
    assert finding.status == "confirmed"
    assert finding.confidence == max(alone_a.confidence, alone_b.confidence)
    # rationale 真的合并了：包含两条组各自的判据说明，且比任何单条都长。
    assert len(finding.rationale) > len(alone_a.rationale)
    assert len(finding.rationale) > len(alone_b.rationale)
    for line in alone_a.rationale:
        assert line in finding.rationale
    for line in alone_b.rationale:
        assert line in finding.rationale
    assert any("status.code/unchanged" in line for line in finding.rationale)


def test_conflicting_verdicts_are_merged_but_the_conflict_is_recorded():
    same_view = {
        "baseline": {"authz": {"branch": "owner"}, "body": {"length": 512}},
        "payload": {"authz": {"branch": "owner"}, "body": {"length": 512}},
    }
    confirmed = _group_dict(_group_a())
    refuted = _group_dict(_group_a(), same_view)

    merged = evidence_to_findings([confirmed, refuted], task_id="task-1")
    assert len(merged) == 1
    finding = merged[0]
    assert finding.status == "confirmed", "confirmed > candidate > refuted"
    assert any("判定冲突" in line for line in finding.negative)
    # 被压掉那一侧的反证仍然保留（不许被合并抹掉）。
    assert "未满足 authz.branch/changed" in finding.negative
    # 但 confirmed 的 finding 里不该出现"不成立"的自述。
    assert not any("expected_delta 未成立" in line for line in finding.rationale)


# ------------------------------------------------------------------- 非法输入
def test_structurally_invalid_group_raises():
    broken = _group_a().to_dict()
    broken.pop("expected_delta")

    with pytest.raises(FindingRuleError) as excinfo:
        evidence_to_finding(broken, task_id="task-1")
    assert "证据组结构非法" in str(excinfo.value)

    with pytest.raises(FindingRuleError):
        evidence_to_finding("not-a-group", task_id="task-1")

    with pytest.raises(FindingRuleError):
        # 批量入口只吃序列，单条踩进来要炸。
        evidence_to_findings(_group_a().to_dict(), task_id="task-1")

    with pytest.raises(FindingRuleError):
        # 越权判据缺身份对：上游 schema 自己会拦，本层统一转成 FindingRuleError。
        evidence_to_finding(
            {
                "evidence_type": "http_exchange",
                "baseline_ref": {
                    "ref_id": BASELINE_REF_ID,
                    "kind": "http_request",
                    "locator": "req://GET /api/orders/9001 as role-a",
                },
                "payload_ref": {
                    "ref_id": PAYLOAD_REF_ID,
                    "kind": "http_request",
                    "locator": "req://GET /api/orders/9001 as role-b",
                },
                "expected_delta": {
                    "criteria": [{"field": "authz.branch", "judge": "changed"}]
                },
            },
            task_id="task-1",
        )


@pytest.mark.parametrize(
    "field,value",
    [
        ("severity", "severe"),
        ("status", "maybe"),
        ("confidence", 1.5),
    ],
)
def test_finding_rejects_out_of_domain_values(field, value):
    kwargs = {
        "id": "fnd_000000000000",
        "title": "t",
        "severity": "high",
        "confidence": 0.5,
        "status": "confirmed",
    }
    kwargs[field] = value
    with pytest.raises(FindingRuleError):
        Finding(**kwargs)


# ------------------------------------------------------------------- 章节归类
def test_classify_covers_all_three_sections():
    confirmed = evidence_to_finding(_group_dict(_group_a()), task_id="task-1")
    candidate = evidence_to_finding(_group_a().to_dict(), task_id="task-1")
    same_view = {
        "baseline": {"authz": {"branch": "owner"}, "body": {"length": 512}},
        "payload": {"authz": {"branch": "owner"}, "body": {"length": 512}},
    }
    refuted = evidence_to_finding(_group_dict(_group_a(), same_view), task_id="task-1")

    assert classify(confirmed) == SECTION_EVIDENCE
    assert classify(candidate) == SECTION_NEGATIVE
    assert classify(refuted) == SECTION_REFUTED
    # dict 形态也认（报告层可能只拿到 as_dict() 的结果）。
    assert classify(confirmed.as_dict()) == SECTION_EVIDENCE
    with pytest.raises(FindingRuleError):
        classify({"status": "unknown-status"})

    sections = group_by_section([confirmed, candidate, refuted])
    assert set(sections) == {SECTION_EVIDENCE, SECTION_NEGATIVE, SECTION_REFUTED}
    assert sections[SECTION_EVIDENCE] == (confirmed,)
    assert sections[SECTION_NEGATIVE] == (candidate,)
    assert sections[SECTION_REFUTED] == (refuted,)


# ------------------------------------------------------------------- 源码回归
def test_source_is_free_of_model_calls_and_nondeterminism():
    """AST/源码扫描：这条把"确定性"从口头承诺变成可回归的断言。"""
    path = Path(sys.modules[Finding.__module__].__file__)
    source = path.read_text(encoding="utf-8")
    lowered = source.lower()
    assert "llm" not in lowered, "规则层不许出现任何模型调用痕迹"
    tree = ast.parse(source)

    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    banned = {"asyncio", "random", "time", "datetime", "uuid", "secrets", "socket", "requests", "httpx"}
    assert not (imported & banned), f"规则层引入了非确定性/网络依赖：{sorted(imported & banned)}"

    called = {
        node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
    }
    assert "random" not in called
    assert "now" not in called
