"""S1-03 验收：``EvidenceGroup`` + ``evidence_recipe`` 的冻结 schema 行为测试。

覆盖：
- 四个冻结字段真的在 ``model_fields`` 里（字段表断言，不是字符串搜索）；
- 正例：构造 → ``validate_group`` → ``to_dict``/``from_dict`` 往返一致；
- 反例（``pytest.raises``）：缺字段、非法 recipe 枚举、非法 delta、
  基线与载荷同一引用、身份对缺一个身份、越权组缺身份对、口袋字段；
- 真实联动：``EvidenceGroup.to_digest()`` 直接喂给
  ``app.runtime.tool_router.evidence_type_set()`` 能被识别。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

# pytest 从 ai-platform/ 起跑（pytest.ini 在那）；这里兜一层，免得 sys.path 缺失
_AI_PLATFORM = Path(__file__).resolve().parents[1]
if str(_AI_PLATFORM) not in sys.path:
    sys.path.insert(0, str(_AI_PLATFORM))

from services.evidence_schema import (  # noqa: E402
    EVIDENCE_GROUP_FIELDS,
    EVIDENCE_RECIPE_FIELDS,
    FORBIDDEN_FIELD_NAMES,
    SCHEMA_VERSION,
    CaptureMode,
    DeltaCriterion,
    DeltaJudge,
    DiffPolicy,
    EvidenceGroup,
    EvidenceRecipe,
    EvidenceRef,
    EvidenceType,
    ExpectedDelta,
    IdentityPair,
    IdentityRef,
    IdentityRole,
    IdentitySwitch,
    RefKind,
    assert_no_pocket_fields,
    check_recipe_value,
    evaluate_group,
    evidence_recipe_domain,
    to_recipe,
    validate_group,
)


def _baseline_ref() -> EvidenceRef:
    return EvidenceRef(
        ref_id="ev_baseline_42",
        kind=RefKind.HTTP_REQUEST,
        locator="req://GET /api/users/42 as-role-a",
    )


def _payload_ref() -> EvidenceRef:
    return EvidenceRef(
        ref_id="ev_payload_42b",
        kind=RefKind.HTTP_REQUEST,
        locator="req://GET /api/users/42 as-role-b",
    )


def _role_a() -> IdentityRef:
    return IdentityRef(identity_id="acct_role_a", role=IdentityRole.ROLE_A, session_ref="sess_a_01")


def _role_b() -> IdentityRef:
    return IdentityRef(identity_id="acct_role_b", role=IdentityRole.ROLE_B, session_ref="sess_b_01")


def _authz_delta() -> ExpectedDelta:
    return ExpectedDelta(
        criteria=(
            DeltaCriterion(field="status_code", judge=DeltaJudge.EQUALS, operand="200"),
            DeltaCriterion(field="body.token", judge=DeltaJudge.PRESENT),
            DeltaCriterion(field="authz.branch", judge=DeltaJudge.CHANGED),
        ),
        negatives=(DeltaCriterion(field="body.error", judge=DeltaJudge.PRESENT),),
    )


def _authz_group() -> EvidenceGroup:
    return EvidenceGroup(
        evidence_type=EvidenceType.HTTP_EXCHANGE,
        baseline_ref=_baseline_ref(),
        payload_ref=_payload_ref(),
        expected_delta=_authz_delta(),
        identity_pair=IdentityPair.from_list([_role_a(), _role_b()]),
    )


# --------------------------------------------------------------- 字段表（真断言）
def test_group_fields_are_the_frozen_four() -> None:
    fields = set(EvidenceGroup.model_fields)
    assert set(EVIDENCE_GROUP_FIELDS) == {
        "baseline_ref",
        "payload_ref",
        "expected_delta",
        "identity_pair",
    }
    for name in EVIDENCE_GROUP_FIELDS:
        assert name in fields, f"EvidenceGroup 缺字段 {name}"
    # 四个字段都必须是真字段（不是注释/字符串）
    assert EvidenceGroup.model_fields["baseline_ref"].annotation is EvidenceRef
    assert EvidenceGroup.model_fields["payload_ref"].annotation is EvidenceRef
    assert EvidenceGroup.model_fields["expected_delta"].annotation is ExpectedDelta
    # baseline/payload/delta 必填，没有默认值
    assert EvidenceGroup.model_fields["baseline_ref"].is_required()
    assert EvidenceGroup.model_fields["payload_ref"].is_required()
    assert EvidenceGroup.model_fields["expected_delta"].is_required()


def test_recipe_vocabulary_is_enum_closed() -> None:
    assert set(EVIDENCE_RECIPE_FIELDS) >= {
        "capture_baseline",
        "capture_payload",
        "diff_policy",
        "identity_switch",
    }
    assert evidence_recipe_domain("identity_switch") == tuple(m.value for m in IdentitySwitch)
    assert evidence_recipe_domain("diff_policy") == tuple(p.value for p in DiffPolicy)
    assert evidence_recipe_domain("capture_baseline") == tuple(m.value for m in CaptureMode)
    assert SCHEMA_VERSION.startswith("s1c03.frozen")


def test_no_pocket_fields_on_any_model() -> None:
    for model in (EvidenceGroup, EvidenceRecipe, ExpectedDelta, IdentityPair):
        assert_no_pocket_fields(model)
        assert not (set(model.model_fields) & FORBIDDEN_FIELD_NAMES)


# ------------------------------------------------------------------------- 正例
def test_valid_group_and_recipe_roundtrip() -> None:
    group = _authz_group()
    assert group.requires_identity_pair is True

    recipe = group.to_recipe()
    assert recipe.identity_switch is IdentitySwitch.ROLE_SWAP
    assert DiffPolicy.AUTHZ_BRANCH in recipe.diff_policy
    assert DiffPolicy.STATUS_CODE in recipe.diff_policy

    # 交叉校验：recipe 能复现该组
    checked = validate_group(group, recipe)
    assert checked == group
    assert recipe.matches(group) is True
    assert recipe.mismatches(group) == ()

    # 序列化往返一致
    again = EvidenceGroup.from_dict(group.to_dict())
    assert again == group
    assert again.to_dict() == group.to_dict()
    recipe_again = EvidenceRecipe.from_dict(recipe.to_dict())
    assert recipe_again == recipe
    # 真的能落 JSON（枚举落字符串，身份对保持结构）
    dumped = json.loads(json.dumps(group.to_dict()))
    assert dumped["evidence_type"] == "http_exchange"
    assert dumped["identity_pair"]["primary"]["identity_id"] == "acct_role_a"
    assert dumped["identity_pair"]["secondary"]["role"] == "role_b"
    assert dumped["expected_delta"]["criteria"][0]["judge"] == "equals"
    # 模块级便捷入口与组方法等价
    assert to_recipe(group).diff_policy == recipe.diff_policy


def test_non_authz_group_needs_no_identity_pair() -> None:
    group = EvidenceGroup(
        evidence_type=EvidenceType.HTTP_EXCHANGE,
        baseline_ref=EvidenceRef(ref_id="ev_b_500", kind=RefKind.HTTP_REQUEST, locator="req://GET /x?q=1"),
        payload_ref=EvidenceRef(ref_id="ev_p_500", kind=RefKind.HTTP_REQUEST, locator="req://GET /x?q=1%27"),
        expected_delta=ExpectedDelta(
            criteria=(DeltaCriterion(field="body.length", judge=DeltaJudge.CHANGED),)
        ),
    )
    assert group.requires_identity_pair is False
    recipe = group.to_recipe()
    assert recipe.identity_switch is IdentitySwitch.NONE
    assert recipe.diff_policy == (DiffPolicy.BODY_LENGTH,)
    validate_group(group, recipe)


# ---------------------------------------------------------------- 真实判定行为
def test_evaluate_group_returns_real_verdict() -> None:
    group = _authz_group()
    baseline = {"status_code": 403, "body": {"token": None}, "authz": {"branch": "deny"}}
    payload = {"status_code": 200, "body": {"token": "abc123"}, "authz": {"branch": "allow"}}
    verdict = evaluate_group(group, baseline, payload)
    assert verdict.matched is True
    assert verdict.failures == ()

    broken = {"status_code": 403, "body": {"token": None}, "authz": {"branch": "deny"}}
    failed = evaluate_group(group, baseline, broken)
    assert failed.matched is False
    assert any("status_code" in item for item in failed.failures)


def test_recipe_does_not_match_a_different_group() -> None:
    recipe = _authz_group().to_recipe()
    other = EvidenceGroup(
        evidence_type=EvidenceType.TOOL_RESULT,
        baseline_ref=EvidenceRef(ref_id="ev_b_nmap", kind=RefKind.HTTP_REQUEST, locator="tool://nmap baseline"),
        payload_ref=EvidenceRef(ref_id="ev_p_nmap", kind=RefKind.HTTP_REQUEST, locator="tool://nmap payload"),
        expected_delta=ExpectedDelta(
            criteria=(DeltaCriterion(field="body.length", judge=DeltaJudge.CHANGED),)
        ),
    )
    problems = recipe.mismatches(other)
    assert problems, "recipe 不该匹配另一种证据类型的组"
    with pytest.raises(ValueError):
        validate_group(other, recipe)


# ------------------------------------------------------------------------- 反例
def test_missing_field_on_group_raises() -> None:
    # 缺少 baseline_ref —— EvidenceGroup 自身的拒绝路径
    with pytest.raises(ValueError):
        EvidenceGroup(  # type: ignore[call-arg]
            evidence_type=EvidenceType.HTTP_EXCHANGE,
            payload_ref=_payload_ref(),
            expected_delta=_authz_delta(),
            identity_pair=IdentityPair.from_list([_role_a(), _role_b()]),
        )
    # 缺少 expected_delta
    with pytest.raises(ValueError):
        EvidenceGroup(  # type: ignore[call-arg]
            evidence_type=EvidenceType.HTTP_EXCHANGE,
            baseline_ref=_baseline_ref(),
            payload_ref=_payload_ref(),
        )


def test_baseline_and_payload_must_differ() -> None:
    same = _baseline_ref()
    with pytest.raises(ValueError):
        EvidenceGroup(
            evidence_type=EvidenceType.HTTP_EXCHANGE,
            baseline_ref=same,
            payload_ref=EvidenceRef(ref_id=same.ref_id, kind=same.kind, locator=same.locator),
            expected_delta=_authz_delta(),
            identity_pair=IdentityPair.from_list([_role_a(), _role_b()]),
        )
    # 同一 locator（同一观测）也不行
    with pytest.raises(ValueError):
        EvidenceGroup(
            evidence_type=EvidenceType.HTTP_EXCHANGE,
            baseline_ref=same,
            payload_ref=EvidenceRef(ref_id="ev_payload_x", kind=same.kind, locator=same.locator),
            expected_delta=_authz_delta(),
            identity_pair=IdentityPair.from_list([_role_a(), _role_b()]),
        )


def test_identity_pair_rejects_missing_or_identical_identity() -> None:
    with pytest.raises(ValueError):
        IdentityPair.from_list([_role_a()])  # 缺一个身份
    with pytest.raises(ValueError):
        IdentityPair.from_list([_role_a(), _role_a()])  # 甲=乙
    # 越权组缺身份对
    with pytest.raises(ValueError):
        EvidenceGroup(
            evidence_type=EvidenceType.HTTP_EXCHANGE,
            baseline_ref=_baseline_ref(),
            payload_ref=_payload_ref(),
            expected_delta=_authz_delta(),
        )


def test_illegal_recipe_enum_raises() -> None:
    delta = _authz_delta()
    with pytest.raises(ValueError):
        EvidenceRecipe(
            evidence_type=EvidenceType.HTTP_EXCHANGE,
            capture_baseline=CaptureMode.SINGLE_REQUEST,
            capture_payload=CaptureMode.SINGLE_REQUEST,
            diff_policy=("warp_speed",),  # type: ignore[arg-type]
            identity_switch=IdentitySwitch.ROLE_SWAP,
            delta=delta,
        )
    with pytest.raises(ValueError):
        EvidenceRecipe(
            evidence_type=EvidenceType.HTTP_EXCHANGE,
            capture_baseline=CaptureMode.SINGLE_REQUEST,
            capture_payload=CaptureMode.SINGLE_REQUEST,
            diff_policy=(DiffPolicy.AUTHZ_BRANCH, DiffPolicy.STATUS_CODE, DiffPolicy.BODY_TOKEN),
            identity_switch="teleport",  # type: ignore[arg-type]
            delta=delta,
        )
    # authz_branch 却没有身份切换
    with pytest.raises(ValueError):
        EvidenceRecipe(
            evidence_type=EvidenceType.HTTP_EXCHANGE,
            capture_baseline=CaptureMode.SINGLE_REQUEST,
            capture_payload=CaptureMode.SINGLE_REQUEST,
            diff_policy=(DiffPolicy.AUTHZ_BRANCH, DiffPolicy.STATUS_CODE, DiffPolicy.BODY_TOKEN),
            identity_switch=IdentitySwitch.NONE,
            delta=delta,
        )
    with pytest.raises(ValueError):
        evidence_recipe_domain("not_a_recipe_field")
    with pytest.raises(ValueError):
        check_recipe_value("identity_switch", "teleport")


def test_illegal_delta_raises() -> None:
    with pytest.raises(ValueError):
        ExpectedDelta(criteria=())  # 空 delta
    with pytest.raises(ValueError):
        ExpectedDelta(criteria=(DeltaCriterion(field="status_code", judge=DeltaJudge.UNCHANGED),))
    with pytest.raises(ValueError):
        ExpectedDelta(criteria=(DeltaCriterion(field="coupon.uses", judge=DeltaJudge.CHANGED),))
    with pytest.raises(ValueError):
        DeltaCriterion(field="status_code", judge=DeltaJudge.EQUALS)  # 缺 operand
    with pytest.raises(ValueError):
        DeltaCriterion(field="body.token", judge=DeltaJudge.PRESENT, operand="x")
    with pytest.raises(ValueError):
        DeltaCriterion(field="timing.elapsed", judge=DeltaJudge.GREATER_THAN, operand="slow")


def test_pocket_field_rejected() -> None:
    with pytest.raises(ValueError):
        EvidenceGroup(  # type: ignore[call-arg]
            evidence_type=EvidenceType.HTTP_EXCHANGE,
            baseline_ref=_baseline_ref(),
            payload_ref=_payload_ref(),
            expected_delta=_authz_delta(),
            identity_pair=IdentityPair.from_list([_role_a(), _role_b()]),
            raw={"anything": "goes"},  # B-8：口袋字段
        )


def test_validation_error_is_value_error() -> None:
    from pydantic import ValidationError

    assert issubclass(ValidationError, ValueError)
    with pytest.raises(ValueError):
        EvidenceRef(ref_id="!!", kind=RefKind.HTTP_REQUEST, locator="req://x")


# --------------------------------------------------------------- 与运行时层联动
def test_digest_feeds_tool_router_evidence_types() -> None:
    from app.runtime.tool_router import evidence_type_set

    group = _authz_group()
    digest_row = group.to_digest()
    assert digest_row["type"] == "http_exchange"
    assert digest_row["evidence_type"] == "http_exchange"
    # tool_router.evidence_type_set() 只读 context.evidence_digest 的 type/evidence_type
    kinds = evidence_type_set(SimpleNamespace(evidence_digest=[digest_row]))
    assert kinds == {"http_exchange"}
    # 报告层读到的身份对是甲/乙两个 id，不是口袋字典
    assert digest_row["identity_pair"] == {"primary": "acct_role_a", "secondary": "acct_role_b"}
