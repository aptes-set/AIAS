"""AI Platform 服务层（无 ``app.`` 前缀的独立 schema 包）。

S1-03：``services.evidence_schema`` 冻结「证据组」层 schema
（``EvidenceGroup`` + 4 字段 + ``evidence_recipe`` 取值域）。

与 ``app.services.evidence_schema`` 的分工：
- ``app.services.evidence_schema``：运行时老路径，描述**单条证据条目**
  （``SecurityEvidence``，``evidence_type: str`` 无枚举）。
- ``services.evidence_schema``（本包）：描述**证据组**——一次「基线观测 +
  变更/攻击观测」请求对能否构成一条可复现的差异证据；枚举化、可校验、
  可序列化，禁止万能口袋字段。
"""
from __future__ import annotations

from .evidence_schema import (
    DELTA_FIELD_ROOTS,
    EVIDENCE_GROUP_FIELDS,
    EVIDENCE_RECIPE_FIELDS,
    FORBIDDEN_FIELD_NAMES,
    SCHEMA_VERSION,
    CaptureMode,
    DeltaCriterion,
    DeltaJudge,
    DeltaVerdict,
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
    evaluate_group,
    evidence_recipe_domain,
    to_recipe,
    validate_group,
)

__all__ = [
    "DELTA_FIELD_ROOTS",
    "EVIDENCE_GROUP_FIELDS",
    "EVIDENCE_RECIPE_FIELDS",
    "FORBIDDEN_FIELD_NAMES",
    "SCHEMA_VERSION",
    "CaptureMode",
    "DeltaCriterion",
    "DeltaJudge",
    "DeltaVerdict",
    "DiffPolicy",
    "EvidenceGroup",
    "EvidenceRecipe",
    "EvidenceRef",
    "EvidenceType",
    "ExpectedDelta",
    "IdentityPair",
    "IdentityRef",
    "IdentityRole",
    "IdentitySwitch",
    "RefKind",
    "assert_no_pocket_fields",
    "evaluate_group",
    "evidence_recipe_domain",
    "to_recipe",
    "validate_group",
]
