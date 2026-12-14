"""P4-01 验收：payload 字典冻结（类别 / 五维语境 / ``evidence_recipe`` / 四维索引）。

断言的都是「真行为」，不是「名字出现过」：

* ``EVIDENCE_RECIPE`` 的四个键与 ``services.evidence_schema.EvidenceGroup`` 的
  冻结字段表逐个对齐，且能真的托住一次 ``to_recipe()``（构造真实证据组再反推）；
* 删掉/多出/写空字段时 :func:`recipe_matches_schema` 真抛错（改动只发生在副本上，
  真模块与真字典一律不动）；
* :func:`index_key` 对同一 (class, context, waf, target_fp) 稳定且与字典键序无关；
* :func:`lookup` 命中/不命中、只给部分语境维时的过滤、返回副本、坏索引键跳过；
* 三句定位用 ``inspect.getdoc`` 从 docstring 里取，不是 grep 文件。
"""
from __future__ import annotations

import copy
import inspect
import sys
from pathlib import Path

import pytest

_AI_PLATFORM = Path(__file__).resolve().parents[1]
if str(_AI_PLATFORM) not in sys.path:
    sys.path.insert(0, str(_AI_PLATFORM))

from app.payload import payload_dict as pd  # noqa: E402
from services.evidence_schema import (  # noqa: E402
    EVIDENCE_GROUP_FIELDS,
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


# ------------------------------------------------------------------ evidence_recipe
def test_recipe_matches_schema_against_live_model_fields() -> None:
    assert pd.recipe_matches_schema() is True
    live = pd.evidence_group_fields()
    assert set(pd.EVIDENCE_RECIPE_FIELDS) <= set(live)
    for name in pd.EVIDENCE_RECIPE_FIELDS:
        assert name in EvidenceGroup.model_fields, f"EvidenceGroup 缺字段 {name}"


def test_recipe_keys_equal_the_frozen_four() -> None:
    assert tuple(pd.EVIDENCE_RECIPE) == pd.EVIDENCE_RECIPE_FIELDS
    assert set(pd.EVIDENCE_RECIPE) == set(EVIDENCE_GROUP_FIELDS) == {
        "baseline_ref",
        "payload_ref",
        "expected_delta",
        "identity_pair",
    }
    assert set(EVIDENCE_GROUP_FIELDS) <= set(EvidenceGroup.model_fields)
    for name, how in pd.EVIDENCE_RECIPE.items():
        assert isinstance(how, str) and len(how) >= 20, f"{name} 的取值步骤太短，像占位"
        assert "取" in how, f"{name} 没说清从哪一步取"


def test_recipe_values_name_the_attempt_step() -> None:
    steps = [how.split("：", 1)[0] for how in pd.EVIDENCE_RECIPE.values()]
    assert steps == ["第 1 步「基线」", "第 3 步「载荷」", "第 4 步「差异」", "第 2 步「换身份」"]


def test_recipe_holds_a_real_group_and_to_recipe() -> None:
    """四个字段的取值步骤得真的能拼出一个组，并由 to_recipe 反推出取值域。"""
    group = EvidenceGroup(
        evidence_type=EvidenceType.HTTP_EXCHANGE,
        baseline_ref=EvidenceRef(
            ref_id="ev_base_a", kind=RefKind.HTTP_REQUEST, locator="req://GET /api/users/42 as-role-a"
        ),
        payload_ref=EvidenceRef(
            ref_id="ev_pay_a", kind=RefKind.HTTP_REQUEST, locator="req://GET /api/users/42 as-role-b"
        ),
        expected_delta=ExpectedDelta(
            criteria=(
                DeltaCriterion(field="status_code", judge=DeltaJudge.CHANGED),
                DeltaCriterion(field="authz.branch", judge=DeltaJudge.PRESENT),
            )
        ),
        identity_pair=IdentityPair.from_list(
            [
                IdentityRef(identity_id="acct_role_a", role=IdentityRole.ROLE_A, session_ref="sess_a_01"),
                IdentityRef(identity_id="acct_role_b", role=IdentityRole.ROLE_B, session_ref="sess_b_01"),
            ]
        ),
    )
    recipe = group.to_recipe()
    assert recipe.matches(group) is True
    # 字典侧只描述"取哪一步"，取值域确实来自 schema 的 recipe 模型
    assert set(pd.EVIDENCE_RECIPE) == set(EVIDENCE_GROUP_FIELDS)
    assert recipe.identity_switch.value == "role_swap"
    assert recipe.capture_baseline.value == "single_request"


def test_missing_field_copy_raises() -> None:
    broken = copy.deepcopy(pd.EVIDENCE_RECIPE)
    broken.pop("identity_pair")
    with pytest.raises(ValueError, match="缺字段"):
        pd.recipe_matches_schema(broken)
    # 真字典与真模块没被这次反例改动
    assert "identity_pair" in pd.EVIDENCE_RECIPE
    assert pd.recipe_matches_schema() is True


def test_extra_field_copy_raises() -> None:
    broken = dict(pd.EVIDENCE_RECIPE, raw_notes="万能口袋字段")
    with pytest.raises(ValueError, match="多出字段"):
        pd.recipe_matches_schema(broken)


def test_empty_step_copy_raises() -> None:
    broken = dict(pd.EVIDENCE_RECIPE, baseline_ref="   ")
    with pytest.raises(ValueError, match="取值步骤为空"):
        pd.recipe_matches_schema(broken)


# --------------------------------------------------------------------------- 索引
def test_index_key_is_stable_and_order_independent() -> None:
    item = dict(pd.SEED_ENTRIES[0])
    first = pd.index_key(item)

    reordered_fields = dict(reversed(list(item.items())))
    reordered_ctx = dict(item)
    reordered_ctx["context"] = dict(reversed(list(item["context"].items())))

    assert pd.index_key(dict(item)) == first
    assert pd.index_key(reordered_fields) == first
    assert pd.index_key(reordered_ctx) == first
    assert isinstance(first, tuple) and len(first) == len(pd.INDEX_AXES) == 4
    assert first[0] == "sqli"
    assert [dim for dim, _ in first[1]] == list(pd.CONTEXT_KEYS)
    assert first[2] == pd.WAF_UNKNOWN
    assert first[3] == ""


def test_index_key_normalizes_alias_and_context_values() -> None:
    base = {"class": "SQL_Injection", "context": {"sink": "SQL", "error_visible": True}}
    key = pd.index_key(base)
    assert key[0] == "sqli"
    dims = dict(key[1])
    assert dims["sink"] == "sql"
    assert dims["error_visible"] == "true"
    assert dims["quote"] == pd.CONTEXT_UNSET
    # 顶层 waf 覆盖语境里的 waf；都没有就落 unknown
    assert pd.index_key(dict(base, waf="CloudWAF"))[2] == "cloudwaf"
    assert pd.index_key({"class": "xss", "context": {"waf": "unknown"}})[2] == pd.WAF_UNKNOWN


def test_context_keys_are_the_p4_03_five_dims() -> None:
    assert pd.CONTEXT_KEYS == ("sink", "quote", "error_visible", "waf", "bypass_hint")
    assert set(pd.normalize_context(None)) == set(pd.CONTEXT_KEYS)
    assert pd.normalize_context({"error_visible": False})["error_visible"] == "false"
    assert pd.normalize_context({})["bypass_hint"] == pd.CONTEXT_UNSET


def test_payload_classes_cover_the_attack_surface() -> None:
    assert len(pd.PAYLOAD_CLASSES) >= 12
    assert len(set(pd.PAYLOAD_CLASSES)) == len(pd.PAYLOAD_CLASSES)
    must = {
        "sqli", "xss", "cmdi", "lfi", "ssrf", "xxe",
        "deserialization", "upload", "ssti", "path_traversal", "open_redirect", "log4j",
    }
    assert must <= set(pd.PAYLOAD_CLASSES)
    for name in pd.PAYLOAD_CLASSES:
        assert name in pd.PAYLOAD_CLASS_NOTES, f"{name} 没有攻面说明"
    covered = pd.coverage_by_class(pd.build_index(pd.SEED_ENTRIES))
    assert set(covered) == set(pd.PAYLOAD_CLASSES)
    assert all(count >= 1 for count in covered.values()), covered


# --------------------------------------------------------------------------- 查库
def test_lookup_hit_and_alias() -> None:
    index = pd.build_index(pd.SEED_ENTRIES)
    hits = pd.lookup(index, "sqli", {"sink": "sql", "quote": "single"})
    assert [h["id"] for h in hits] == ["seed-sqli-001"]
    assert all(h["class"] == "sqli" for h in hits)
    # 别名与冻结名等价
    assert len(pd.lookup(index, "command_injection", {"sink": "shell"})) == 2
    # 只给部分语境维时按维过滤，不是整体相等
    assert len(pd.lookup(index, "sqli", {"sink": "sql"})) == 2
    # 不给语境 = 该类全部候选
    assert len(pd.lookup(index, "sqli")) == 2


def test_lookup_miss_returns_empty_and_carries_fallback_hint() -> None:
    index = pd.build_index(pd.SEED_ENTRIES)
    assert pd.lookup(index, "sqli", {"sink": "shell"}) == []
    assert pd.lookup(index, "no_such_class", {}) == []
    # 空列表不是否决票：提示语必须把模型推回即兴
    assert "即兴" in pd.FALLBACK_HINT
    assert "回流" in pd.FALLBACK_HINT
    assert pd.hint_when_empty([]) == pd.FALLBACK_HINT
    assert pd.hint_when_empty(pd.lookup(index, "xss")) == ""


def test_lookup_returns_copies_not_index_rows() -> None:
    index = pd.build_index(pd.SEED_ENTRIES)
    hits = pd.lookup(index, "xss")
    assert hits
    hits[0]["payload"] = "MUTATED"
    hits[0]["note"] = "MUTATED"
    again = pd.lookup(index, "xss")
    assert all(h["payload"] != "MUTATED" for h in again)


def test_lookup_skips_malformed_index_keys() -> None:
    index = pd.build_index(pd.SEED_ENTRIES)
    index[("sqli", "not-a-context-tuple", pd.WAF_UNKNOWN, "")] = [{"id": "ghost"}]
    index[("sqli",)] = [{"id": "ghost-2"}]
    ids = [h.get("id") for h in pd.lookup(index, "sqli")]
    assert "ghost" not in ids and "ghost-2" not in ids
    assert ids == ["seed-sqli-001", "seed-sqli-002"]


# --------------------------------------------------------------- 定位（docstring）
def test_docstring_holds_the_three_positioning_lines() -> None:
    doc = inspect.getdoc(pd) or ""
    for line in (
        "本库是弹药与语境先验，不替代即兴构造。",
        "执行顺序：查库 → 不通则即兴变异 → 成功后回流（S5-06 ③）。",
        '"库里没有" ≠ "打不了"。',
        "任何把库里没有当成打不了判断都是错的",
    ):
        assert line in doc, f"模块 docstring 缺定位句: {line}"
    assert pd.is_ammo_only() is True
    assert pd.DICT_VERSION == "1.0"
    assert pd.FROZEN_AT.startswith("2026-")


# ------------------------------------------------------------------ pytest.raises 反例
def test_bad_inputs_raise() -> None:
    with pytest.raises(ValueError, match="未知攻击类别"):
        pd.describe_class("not_a_real_class")
    with pytest.raises(TypeError, match="Mapping"):
        pd.index_key(["sqli", "sql"])  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="Mapping"):
        pd.build_index([42])  # type: ignore[list-item]
