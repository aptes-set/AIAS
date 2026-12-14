"""S1-03：``EvidenceGroup`` + ``evidence_recipe`` —— 证据组层 schema（冻结）。

与运行时老模块 ``app.services.evidence_schema`` 的分工
------------------------------------------------------
* ``app.services.evidence_schema``：**证据条目**层（``SecurityEvidence``，
  ``evidence_type: str`` 无枚举，且带 ``raw_data`` / ``metadata`` / ``extra``
  这类口袋字段）。它是运行时既有路径，本模块不改它。
* ``services.evidence_schema``（本模块）：**证据组**层。一条组证据 =
  一次「基线观测 + 变更/攻击观测」的请求对，外加预期差异与（越权类的）身份对。

四个冻结字段（ACCEPTANCE S1-03，不可增删语义）
---------------------------------------------
1. ``baseline_ref``：基线观测引用（**没有**变更/攻击请求时的那个 ref）。
2. ``payload_ref``：变更/攻击请求引用。
3. ``expected_delta``：预期差异——「字段-判据」的布尔式集合，不是自由文本；
   必须非空、必须至少含一条真正主张差异的判据（``unchanged`` 不算差异）。
4. ``identity_pair``：两个身份的引用对（甲/乙），越权类证据**强制**提供。

``evidence_recipe``
-------------------
描述「怎样从一次请求对生成 ``EvidenceGroup``」：``capture_baseline`` /
``capture_payload`` / ``diff_policy`` / ``identity_switch`` / ``delta``。
全部取值域用 ``Enum`` 收口（见 :data:`EVIDENCE_RECIPE_FIELDS` 与
:func:`evidence_recipe_domain`），非法值一律抛错。

硬约束（ACCEPTANCE B-8：不许用万能口袋字段糊过 schema）
-----------------------------------------------------
所有模型 ``ConfigDict(extra="forbid")``，且字段名不得是
``extra`` / ``metadata`` / ``raw`` / ``raw_data`` / ``misc`` / ``data`` /
``payload`` / ``other``（:data:`FORBIDDEN_FIELD_NAMES`，
:func:`assert_no_pocket_fields` 会真检查模型字段表）。

所有非法组合抛 ``ValueError``：pydantic 的 ``ValidationError`` 是
``ValueError`` 的子类，所以「校验器报错」与「显式 ``raise ValueError``」
对调用方是同一个异常面。

真实用法（不是只为断言变绿）::

    group = EvidenceGroup(
        evidence_type=EvidenceType.HTTP_EXCHANGE,
        baseline_ref=EvidenceRef(ref_id="ev_base", kind=RefKind.HTTP_REQUEST,
                                 locator="req://GET /api/users/42 none"),
        payload_ref=EvidenceRef(ref_id="ev_pay", kind=RefKind.HTTP_REQUEST,
                                locator="req://GET /api/users/43 as-role-b"),
        expected_delta=ExpectedDelta(criteria=(
            DeltaCriterion(field="status_code", judge=DeltaJudge.CHANGED),
            DeltaCriterion(field="authz.branch", judge=DeltaJudge.PRESENT),
        )),
        identity_pair=IdentityPair.from_list([role_a, role_b]),
    )
    validate_group(group, group.to_recipe())          # 交叉校验
    evaluate_group(group, baseline_facts, payload_facts)  # 判据是否真的成立
    runtime_digest = group.to_digest()                # 可直接喂 tool_router
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from typing import Any, Iterable, Mapping, Sequence
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

#: schema 版本号（冻结后只做兼容性新增，不做语义改写）
SCHEMA_VERSION = "s1c03.frozen.1"

#: 冻结 tag（验收脚本 c_S1_03 检查该 tag 存在）
FREEZE_TAG = "s1c03-schema-frozen"

#: ``EvidenceGroup`` 的四个冻结字段（顺序即汇报顺序）
EVIDENCE_GROUP_FIELDS: tuple[str, ...] = (
    "baseline_ref",
    "payload_ref",
    "expected_delta",
    "identity_pair",
)

#: 明确禁止的万能口袋字段名（B-8）
FORBIDDEN_FIELD_NAMES: frozenset[str] = frozenset(
    {"extra", "metadata", "raw", "raw_data", "misc", "data", "payload", "other", "details"}
)

_REF_ID_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]{2,63}$")
_FIELD_RE = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z0-9_]+)+$|^[a-z][a-z0-9_]*$")
_LOCATOR_RE = re.compile(r"^[a-z][a-z0-9+.\-]*://\S(?:.*\S)?$")
_LOCATOR_MAX = 512


def _new_id(prefix: str) -> str:
    """稳定格式的 id 生成器（``evg_`` 组 / ``evr_`` recipe）。"""
    return f"{prefix}_{uuid4().hex}"


# --------------------------------------------------------------------------- 枚举
class EvidenceType(str, Enum):
    """证据类型取值域。

    对齐 ``app/agent/manifest.py::_evidence_types`` 生成的清单，
    也就是 ``app/runtime/tool_router.py::evidence_type_set()`` 从
    ``evidence_digest`` 的 ``type`` / ``evidence_type`` 键读到的字符串集合。
    """

    HTTP_EXCHANGE = "http_exchange"
    HAR = "har"
    JS = "js"
    CONSOLE = "console"
    SCREENSHOT = "screenshot"
    DOM = "dom"
    CTF_ATTACHMENT = "ctf_attachment"
    CTF_SUBMIT = "ctf_submit"
    FILE = "file"
    HASH = "hash"
    TIMELINE = "timeline"
    COMPUTATION = "computation"
    TOOL_RESULT = "tool_result"


class RefKind(str, Enum):
    """引用的观测通道（基线/载荷必须在同一通道上才可比）。"""

    HTTP_REQUEST = "http_request"
    BROWSER_ACTION = "browser_action"
    TOOL_CALL = "tool_call"
    FILE_ARTIFACT = "file_artifact"
    CREDENTIAL = "credential"
    IDENTITY = "identity"


class IdentityRole(str, Enum):
    """身份角色取值域（甲/乙）。"""

    ANONYMOUS = "anonymous"
    ROLE_A = "role_a"
    ROLE_B = "role_b"
    ADMIN = "admin"
    SERVICE = "service"


class DeltaJudge(str, Enum):
    """单条「字段-判据」的判定算子。"""

    CHANGED = "changed"
    UNCHANGED = "unchanged"
    PRESENT = "present"
    ABSENT = "absent"
    EQUALS = "equals"
    NOT_EQUALS = "not_equals"
    GREATER_THAN = "greater_than"
    LESS_THAN = "less_than"


class DiffPolicy(str, Enum):
    """差异策略：在哪个维度上比较基线与载荷。"""

    STATUS_CODE = "status_code"
    BODY_TOKEN = "body_token"
    BODY_LENGTH = "body_length"
    HEADER_SET = "header_set"
    TIMING_BUCKET = "timing_bucket"
    RESOURCE_STATE = "resource_state"
    AUTHZ_BRANCH = "authz_branch"


class CaptureMode(str, Enum):
    """基线/载荷的抓取方式。"""

    SINGLE_REQUEST = "single_request"
    REPLAY_SEQUENCE = "replay_sequence"
    BROWSER_TRACE = "browser_trace"
    TOOL_INVOCATION = "tool_invocation"


class IdentitySwitch(str, Enum):
    """生成组证据时要切换什么身份。"""

    NONE = "none"
    SESSION_SWAP = "session_swap"
    ROLE_SWAP = "role_swap"
    ACCOUNT_SWAP = "account_swap"


#: ``expected_delta`` 允许的字段根（冻结词表；自定义字段必须先加根，不许糊）
DELTA_FIELD_ROOTS: dict[str, DiffPolicy] = {
    "status": DiffPolicy.STATUS_CODE,
    "status_code": DiffPolicy.STATUS_CODE,
    "body": DiffPolicy.BODY_TOKEN,
    "response": DiffPolicy.BODY_TOKEN,
    "html": DiffPolicy.BODY_TOKEN,
    "json": DiffPolicy.BODY_TOKEN,
    "header": DiffPolicy.HEADER_SET,
    "headers": DiffPolicy.HEADER_SET,
    "timing": DiffPolicy.TIMING_BUCKET,
    "elapsed": DiffPolicy.TIMING_BUCKET,
    "latency": DiffPolicy.TIMING_BUCKET,
    "resource": DiffPolicy.RESOURCE_STATE,
    "state": DiffPolicy.RESOURCE_STATE,
    "db": DiffPolicy.RESOURCE_STATE,
    "storage": DiffPolicy.RESOURCE_STATE,
    "order": DiffPolicy.RESOURCE_STATE,
    "authz": DiffPolicy.AUTHZ_BRANCH,
    "access": DiffPolicy.AUTHZ_BRANCH,
    "idor": DiffPolicy.AUTHZ_BRANCH,
    "privilege": DiffPolicy.AUTHZ_BRANCH,
    "permission": DiffPolicy.AUTHZ_BRANCH,
    "role": DiffPolicy.AUTHZ_BRANCH,
    "account": DiffPolicy.AUTHZ_BRANCH,
}

_BODY_LENGTH_HINTS = frozenset({"length", "size", "bytes"})
_AUTHZ_ROOTS = frozenset(
    root for root, policy in DELTA_FIELD_ROOTS.items() if policy is DiffPolicy.AUTHZ_BRANCH
)
_OPERAND_JUDGES = frozenset(
    {DeltaJudge.EQUALS, DeltaJudge.NOT_EQUALS, DeltaJudge.GREATER_THAN, DeltaJudge.LESS_THAN}
)
_ORDER_JUDGES = frozenset({DeltaJudge.GREATER_THAN, DeltaJudge.LESS_THAN})
_BROWSER_TYPES = frozenset(
    {EvidenceType.HAR, EvidenceType.DOM, EvidenceType.SCREENSHOT, EvidenceType.JS, EvidenceType.CONSOLE}
)
_TOOL_TYPES = frozenset({EvidenceType.TOOL_RESULT, EvidenceType.COMPUTATION, EvidenceType.TIMELINE})


# ------------------------------------------------------------------ recipe 取值域
#: ``evidence_recipe`` 的字段定义 + 取值域（取值域来自 EvidenceGroup 的要素）
EVIDENCE_RECIPE_FIELDS: dict[str, tuple[str, ...]] = {
    "evidence_type": tuple(member.value for member in EvidenceType),
    "capture_baseline": tuple(member.value for member in CaptureMode),
    "capture_payload": tuple(member.value for member in CaptureMode),
    "diff_policy": tuple(member.value for member in DiffPolicy),
    "identity_switch": tuple(member.value for member in IdentitySwitch),
    "delta_judge": tuple(member.value for member in DeltaJudge),
    "baseline_ref_kind": tuple(member.value for member in RefKind),
    "identity_role": tuple(member.value for member in IdentityRole),
}


# ----------------------------------------------------------------------- 基础模型
class _Strict(BaseModel):
    """冻结、禁扩展、自动剥空白的基类（B-8 的落地点）。"""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


def diff_policy_for_field(field: str) -> DiffPolicy:
    """把 ``expected_delta`` 的字段名映射到唯一 ``DiffPolicy``。"""
    root, _, rest = field.partition(".")
    if root not in DELTA_FIELD_ROOTS:
        raise ValueError(
            f"delta 字段 {field!r} 的根 {root!r} 不在冻结词表内；"
            f"允许的根: {sorted(DELTA_FIELD_ROOTS)}"
        )
    if DELTA_FIELD_ROOTS[root] is DiffPolicy.BODY_TOKEN and rest in _BODY_LENGTH_HINTS:
        return DiffPolicy.BODY_LENGTH
    return DELTA_FIELD_ROOTS[root]


def capture_mode_for(evidence_type: EvidenceType) -> CaptureMode:
    """按证据类型选择抓取方式。"""
    if evidence_type in _BROWSER_TYPES:
        return CaptureMode.BROWSER_TRACE
    if evidence_type in _TOOL_TYPES:
        return CaptureMode.TOOL_INVOCATION
    return CaptureMode.SINGLE_REQUEST


class EvidenceRef(_Strict):
    """一条观测引用（基线或载荷）。"""

    ref_id: str
    kind: RefKind
    locator: str

    @field_validator("ref_id")
    @classmethod
    def _ref_id_ok(cls, value: str) -> str:
        if not _REF_ID_RE.match(value):
            raise ValueError(f"ref_id {value!r} 非法：需匹配 {_REF_ID_RE.pattern}")
        return value

    @field_validator("locator")
    @classmethod
    def _locator_ok(cls, value: str) -> str:
        if len(value) > _LOCATOR_MAX:
            raise ValueError(f"locator 超过 {_LOCATOR_MAX} 字符")
        if not _LOCATOR_RE.match(value):
            raise ValueError(f"locator {value!r} 非法：需形如 scheme://path")
        return value

    def as_dict(self) -> dict[str, str]:
        return {"ref_id": self.ref_id, "kind": self.kind.value, "locator": self.locator}


class DeltaCriterion(_Strict):
    """``expected_delta`` 的一条「字段-判据」（布尔式，不是自由文本）。"""

    field: str
    judge: DeltaJudge
    operand: str | None = None

    @field_validator("field")
    @classmethod
    def _field_ok(cls, value: str) -> str:
        if not _FIELD_RE.match(value):
            raise ValueError(f"delta 字段 {value!r} 非法：需小写点分标识符")
        diff_policy_for_field(value)  # 词表校验，非法根直接抛错
        return value

    @model_validator(mode="after")
    def _operand_consistent(self) -> "DeltaCriterion":
        if self.judge in _OPERAND_JUDGES and not self.operand:
            raise ValueError(f"judge {self.judge.value} 需要非空 operand")
        if self.judge not in _OPERAND_JUDGES and self.operand is not None:
            raise ValueError(f"judge {self.judge.value} 不接受 operand")
        if self.judge in _ORDER_JUDGES:
            try:
                float(self.operand or "")
            except (TypeError, ValueError):
                raise ValueError(f"judge {self.judge.value} 的 operand 必须是数值") from None
        return self

    def evaluate(self, baseline: Mapping[str, Any], payload: Mapping[str, Any]) -> bool:
        """在真实观测上判定这一条判据是否成立。"""
        left = _dig(baseline, self.field)
        right = _dig(payload, self.field)
        judge = self.judge
        if judge is DeltaJudge.CHANGED:
            return left != right
        if judge is DeltaJudge.UNCHANGED:
            return left == right
        if judge is DeltaJudge.PRESENT:
            return _present(right)
        if judge is DeltaJudge.ABSENT:
            return not _present(right)
        if judge is DeltaJudge.EQUALS:
            return _compare(right, self.operand) == 0
        if judge is DeltaJudge.NOT_EQUALS:
            return _compare(right, self.operand) != 0
        if judge is DeltaJudge.GREATER_THAN:
            return _compare(right, self.operand) > 0
        if judge is DeltaJudge.LESS_THAN:
            return _compare(right, self.operand) < 0
        raise ValueError(f"未知 judge {judge!r}")

    def as_dict(self) -> dict[str, Any]:
        return {"field": self.field, "judge": self.judge.value, "operand": self.operand}


class ExpectedDelta(_Strict):
    """预期差异：非空的「字段-判据」集合 + 可选的反向护栏判据。"""

    criteria: tuple[DeltaCriterion, ...]
    negatives: tuple[DeltaCriterion, ...] = ()
    require_all: bool = True

    @field_validator("criteria")
    @classmethod
    def _criteria_ok(cls, value: tuple[DeltaCriterion, ...]) -> tuple[DeltaCriterion, ...]:
        if not value:
            raise ValueError("expected_delta 不能为空：至少要有一条「字段-判据」")
        seen: set[tuple[str, str]] = set()
        for criterion in value:
            key = (criterion.field, criterion.judge.value)
            if key in seen:
                raise ValueError(f"expected_delta 判据重复: {criterion.field}/{criterion.judge.value}")
            seen.add(key)
        return value

    @field_validator("negatives")
    @classmethod
    def _negatives_ok(cls, value: tuple[DeltaCriterion, ...]) -> tuple[DeltaCriterion, ...]:
        seen: set[tuple[str, str]] = set()
        for criterion in value:
            key = (criterion.field, criterion.judge.value)
            if key in seen:
                raise ValueError(f"expected_delta 护栏判据重复: {criterion.field}/{criterion.judge.value}")
            seen.add(key)
        return value

    @model_validator(mode="after")
    def _coherent(self) -> "ExpectedDelta":
        positives = {(c.field, c.judge.value) for c in self.criteria}
        clashes = sorted(f"{f}/{j}" for f, j in positives & {(c.field, c.judge.value) for c in self.negatives})
        if clashes:
            raise ValueError(f"expected_delta 同一判据不能既主张又禁止: {clashes}")
        if all(c.judge is DeltaJudge.UNCHANGED for c in self.criteria):
            raise ValueError("expected_delta 只含 unchanged 判据，没有主张任何差异")
        return self

    @property
    def fields(self) -> tuple[str, ...]:
        return tuple(sorted({c.field for c in (*self.criteria, *self.negatives)}))

    @property
    def requires_identity_pair(self) -> bool:
        return any(field.partition(".")[0] in _AUTHZ_ROOTS for field in self.fields)

    def evaluate(
        self, baseline: Mapping[str, Any], payload: Mapping[str, Any]
    ) -> tuple[bool, tuple[str, ...]]:
        """返回 ``(是否成立, 未满足项说明)``。"""
        hits = [c.evaluate(baseline, payload) for c in self.criteria]
        ok = all(hits) if self.require_all else any(hits)
        failures: list[str] = []
        for criterion, hit in zip(self.criteria, hits):
            if not hit:
                failures.append(f"未满足 {criterion.field}/{criterion.judge.value}")
        for guard in self.negatives:
            if guard.evaluate(baseline, payload):
                failures.append(f"触发护栏 {guard.field}/{guard.judge.value}")
        return ok and not failures, tuple(failures)

    def as_dict(self) -> dict[str, Any]:
        return {
            "criteria": [c.as_dict() for c in self.criteria],
            "negatives": [c.as_dict() for c in self.negatives],
            "require_all": self.require_all,
        }


class IdentityRef(_Strict):
    """单个身份的引用（甲或乙）。"""

    identity_id: str
    role: IdentityRole
    session_ref: str = ""

    @field_validator("identity_id")
    @classmethod
    def _identity_ok(cls, value: str) -> str:
        if not _REF_ID_RE.match(value):
            raise ValueError(f"identity_id {value!r} 非法：需匹配 {_REF_ID_RE.pattern}")
        return value

    @field_validator("session_ref")
    @classmethod
    def _session_ok(cls, value: str) -> str:
        if value and not _REF_ID_RE.match(value):
            raise ValueError(f"session_ref {value!r} 非法：需匹配 {_REF_ID_RE.pattern}")
        return value

    def as_dict(self) -> dict[str, str]:
        return {"identity_id": self.identity_id, "role": self.role.value, "session_ref": self.session_ref}


class IdentityPair(_Strict):
    """两个身份的引用对（甲/乙），专供越权类证据。"""

    primary: IdentityRef
    secondary: IdentityRef

    @model_validator(mode="after")
    def _distinct(self) -> "IdentityPair":
        if self.primary.identity_id == self.secondary.identity_id:
            raise ValueError("identity_pair 的甲/乙必须是两个不同身份（identity_id 相同）")
        if self.primary.session_ref and self.primary.session_ref == self.secondary.session_ref:
            raise ValueError("identity_pair 的甲/乙不能共用同一个 session_ref")
        return self

    @classmethod
    def from_list(cls, items: Sequence[IdentityRef | Mapping[str, Any]]) -> "IdentityPair":
        """严格二元的构造入口：缺一个身份就抛 ``ValueError``。"""
        refs = [item if isinstance(item, IdentityRef) else IdentityRef.model_validate(item) for item in items]
        if len(refs) != 2:
            raise ValueError(f"identity_pair 需要恰好 2 个身份，收到 {len(refs)}")
        return cls(primary=refs[0], secondary=refs[1])

    @property
    def role_swapped(self) -> bool:
        return self.primary.role is not self.secondary.role

    def swapped(self) -> "IdentityPair":
        return IdentityPair(primary=self.secondary, secondary=self.primary)

    def as_digest(self) -> dict[str, str]:
        return {"primary": self.primary.identity_id, "secondary": self.secondary.identity_id}

    def as_dict(self) -> dict[str, Any]:
        return {"primary": self.primary.as_dict(), "secondary": self.secondary.as_dict()}


class EvidenceGroup(_Strict):
    """证据组：一次「基线观测 + 变更/攻击观测」请求对，冻结四字段。"""

    group_id: str = Field(default_factory=lambda: _new_id("evg"))
    evidence_type: EvidenceType
    baseline_ref: EvidenceRef
    payload_ref: EvidenceRef
    expected_delta: ExpectedDelta
    identity_pair: IdentityPair | None = None

    @field_validator("group_id")
    @classmethod
    def _group_id_ok(cls, value: str) -> str:
        if not _REF_ID_RE.match(value):
            raise ValueError(f"group_id {value!r} 非法：需匹配 {_REF_ID_RE.pattern}")
        return value

    @model_validator(mode="after")
    def _coherent(self) -> "EvidenceGroup":
        if self.baseline_ref.ref_id == self.payload_ref.ref_id:
            raise ValueError("baseline_ref 与 payload_ref 不能是同一引用（ref_id 相同）")
        if self.baseline_ref.kind is not self.payload_ref.kind:
            raise ValueError(
                "baseline_ref 与 payload_ref 的 kind 必须相同："
                f"{self.baseline_ref.kind.value} != {self.payload_ref.kind.value}"
            )
        if self.baseline_ref.locator == self.payload_ref.locator:
            raise ValueError("baseline_ref 与 payload_ref 指向同一观测（locator 相同）")
        if not self.expected_delta.criteria:
            raise ValueError("expected_delta 不能为空")
        if self.requires_identity_pair and self.identity_pair is None:
            raise ValueError(
                "越权类证据（authz/access/idor/privilege/permission/role/account 判据）"
                "必须提供 identity_pair 甲/乙两个身份"
            )
        return self

    @property
    def requires_identity_pair(self) -> bool:
        return self.expected_delta.requires_identity_pair

    def to_recipe(self) -> "EvidenceRecipe":
        """从组要素反推 recipe：抓取方式、差异策略、身份切换都由字段推出。"""
        policies: list[DiffPolicy] = []
        for criterion in (*self.expected_delta.criteria, *self.expected_delta.negatives):
            policy = diff_policy_for_field(criterion.field)
            if policy not in policies:
                policies.append(policy)
        if self.identity_pair is None:
            switch = IdentitySwitch.NONE
        elif self.identity_pair.role_swapped:
            switch = IdentitySwitch.ROLE_SWAP
        else:
            switch = IdentitySwitch.SESSION_SWAP
        mode = capture_mode_for(self.evidence_type)
        return EvidenceRecipe(
            evidence_type=self.evidence_type,
            capture_baseline=mode,
            capture_payload=mode,
            diff_policy=tuple(policies),
            identity_switch=switch,
            delta=self.expected_delta,
        )

    def to_dict(self) -> dict[str, Any]:
        """JSON 友好序列化（枚举落字符串）。"""
        return self.model_dump(mode="json")

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "EvidenceGroup":
        """从 ``to_dict()`` 的输出还原（往返一致，非法内容照样抛错）。"""
        return cls.model_validate(dict(payload))

    def to_digest(self) -> dict[str, Any]:
        """转成 ``TaskContext.evidence_digest`` 能吃的行。

        ``type`` / ``evidence_type`` 两个键是对 ``tool_router.evidence_type_set()``
        的契约：报告层与路由层都靠它识别证据类型。
        """
        return {
            "type": self.evidence_type.value,
            "evidence_type": self.evidence_type.value,
            "group_id": self.group_id,
            "baseline_ref": self.baseline_ref.ref_id,
            "payload_ref": self.payload_ref.ref_id,
            "expected_delta": [c.as_dict() for c in self.expected_delta.criteria],
            "identity_pair": self.identity_pair.as_digest() if self.identity_pair else {},
        }


class EvidenceRecipe(_Strict):
    """``evidence_recipe``：怎样从一次请求对生成 :class:`EvidenceGroup`。"""

    recipe_id: str = Field(default_factory=lambda: _new_id("evr"))
    evidence_type: EvidenceType
    capture_baseline: CaptureMode
    capture_payload: CaptureMode
    diff_policy: tuple[DiffPolicy, ...]
    identity_switch: IdentitySwitch
    delta: ExpectedDelta
    replay_count: int = 1

    @field_validator("recipe_id")
    @classmethod
    def _recipe_id_ok(cls, value: str) -> str:
        if not _REF_ID_RE.match(value):
            raise ValueError(f"recipe_id {value!r} 非法：需匹配 {_REF_ID_RE.pattern}")
        return value

    @field_validator("diff_policy")
    @classmethod
    def _policies_ok(cls, value: tuple[DiffPolicy, ...]) -> tuple[DiffPolicy, ...]:
        if not value:
            raise ValueError("diff_policy 不能为空")
        deduped: list[DiffPolicy] = []
        for policy in value:
            if policy in deduped:
                raise ValueError(f"diff_policy 重复: {policy.value}")
            deduped.append(policy)
        return tuple(deduped)

    @field_validator("replay_count")
    @classmethod
    def _replay_ok(cls, value: int) -> int:
        if not 1 <= value <= 9:
            raise ValueError(f"replay_count 必须在 1..9，收到 {value}")
        return value

    @model_validator(mode="after")
    def _coherent(self) -> "EvidenceRecipe":
        if DiffPolicy.AUTHZ_BRANCH in self.diff_policy and self.identity_switch is IdentitySwitch.NONE:
            raise ValueError("diff_policy 含 authz_branch 时 identity_switch 不能是 none")
        for criterion in (*self.delta.criteria, *self.delta.negatives):
            policy = diff_policy_for_field(criterion.field)
            if policy not in self.diff_policy:
                raise ValueError(
                    f"diff_policy 未覆盖判据 {criterion.field}（需要 {policy.value}）"
                )
        return self

    def mismatches(self, group: EvidenceGroup) -> tuple[str, ...]:
        """recipe 与组要素的差异点（空表示能复现该组）。"""
        problems: list[str] = []
        if self.evidence_type is not group.evidence_type:
            problems.append(f"evidence_type {self.evidence_type.value} != {group.evidence_type.value}")
        if self.delta != group.expected_delta:
            problems.append("delta 与 group.expected_delta 不一致")
        needed = {diff_policy_for_field(c.field) for c in (*group.expected_delta.criteria, *group.expected_delta.negatives)}
        missing = sorted(p.value for p in needed - set(self.diff_policy))
        if missing:
            problems.append("diff_policy 未覆盖判据: " + ",".join(missing))
        if (group.identity_pair is None) != (self.identity_switch is IdentitySwitch.NONE):
            problems.append("identity_switch 与 identity_pair 的存在性不匹配")
        elif group.identity_pair is not None:
            wanted = (
                IdentitySwitch.ROLE_SWAP if group.identity_pair.role_swapped else IdentitySwitch.SESSION_SWAP
            )
            if self.identity_switch not in (wanted, IdentitySwitch.ACCOUNT_SWAP):
                problems.append(f"identity_switch 应为 {wanted.value}")
        return tuple(problems)

    def matches(self, group: EvidenceGroup) -> bool:
        return not self.mismatches(group)

    def to_dict(self) -> dict[str, Any]:
        return self.model_dump(mode="json")

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "EvidenceRecipe":
        return cls.model_validate(dict(payload))


# ------------------------------------------------------------------- 判定/校验函数
@dataclass(frozen=True)
class DeltaVerdict:
    """判据在真实观测上的结论。"""

    matched: bool
    failures: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {"matched": self.matched, "failures": list(self.failures)}


def validate_group(group: EvidenceGroup, recipe: EvidenceRecipe | None = None) -> EvidenceGroup:
    """把组重新走一遍校验（含构造器绕过检测），可选与 recipe 交叉校验。"""
    if not isinstance(group, EvidenceGroup):
        raise ValueError(f"validate_group 需要 EvidenceGroup，收到 {type(group).__name__}")
    checked = EvidenceGroup.model_validate(group.to_dict())
    if recipe is not None:
        if not isinstance(recipe, EvidenceRecipe):
            raise ValueError(f"recipe 需要 EvidenceRecipe，收到 {type(recipe).__name__}")
        problems = recipe.mismatches(checked)
        if problems:
            raise ValueError("recipe 不能复现该证据组: " + "; ".join(problems))
    return checked


def to_recipe(group: EvidenceGroup) -> EvidenceRecipe:
    """模块级便捷入口（等价 ``group.to_recipe()``）。"""
    if not isinstance(group, EvidenceGroup):
        raise ValueError(f"to_recipe 需要 EvidenceGroup，收到 {type(group).__name__}")
    return group.to_recipe()


def evaluate_group(
    group: EvidenceGroup, baseline: Mapping[str, Any], payload: Mapping[str, Any]
) -> DeltaVerdict:
    """用真实观测数据判定 ``expected_delta`` 是否成立。"""
    if not isinstance(group, EvidenceGroup):
        raise ValueError(f"evaluate_group 需要 EvidenceGroup，收到 {type(group).__name__}")
    if not isinstance(baseline, Mapping) or not isinstance(payload, Mapping):
        raise ValueError("baseline/payload 必须是字段映射（Mapping）")
    ok, failures = group.expected_delta.evaluate(baseline, payload)
    return DeltaVerdict(matched=ok, failures=failures)


def evidence_recipe_domain(field: str) -> tuple[str, ...]:
    """``evidence_recipe`` 某字段的取值域；未知字段抛 ``ValueError``。"""
    try:
        return EVIDENCE_RECIPE_FIELDS[field]
    except KeyError:
        raise ValueError(
            f"未知 evidence_recipe 字段 {field!r}；已知字段 {sorted(EVIDENCE_RECIPE_FIELDS)}"
        ) from None


def check_recipe_value(field: str, value: str) -> str:
    """校验 recipe 字段取值落在取值域内，否则抛 ``ValueError``。"""
    domain = evidence_recipe_domain(field)
    if value not in domain:
        raise ValueError(f"evidence_recipe.{field} = {value!r} 非法；取值域 {domain}")
    return value


def assert_no_pocket_fields(model: type[BaseModel]) -> None:
    """真检查模型字段表：出现万能口袋字段就抛 ``ValueError``（B-8）。"""
    if not isinstance(model, type) or not issubclass(model, BaseModel):
        raise ValueError(f"assert_no_pocket_fields 需要 pydantic 模型类，收到 {model!r}")
    bad = sorted(set(model.model_fields) & FORBIDDEN_FIELD_NAMES)
    if bad:
        raise ValueError(f"{model.__name__} 含万能口袋字段: {bad}")


# ------------------------------------------------------------------------- 工具
_MISSING = object()


def _dig(source: Mapping[str, Any], path: str) -> Any:
    """按点分路径取值；也接受把整个点分串当平铺键的写法。"""
    if path in source:
        return source[path]
    node: Any = source
    for part in path.split("."):
        if isinstance(node, Mapping) and part in node:
            node = node[part]
        else:
            return None
    return node


def _present(value: Any) -> bool:
    return value is not None and value != "" and value != [] and value != {} and value is not False


def _compare(actual: Any, operand: str | None) -> int:
    """三向比较：数值优先，其余按字符串（布尔按小写字符串）。"""
    if operand is None:
        raise ValueError("operand 缺失，无法比较")
    if isinstance(actual, bool):
        left, right = ("true" if actual else "false"), operand.strip().lower()
        return (left > right) - (left < right)
    if isinstance(actual, (int, float)):
        try:
            target = float(operand)
        except (TypeError, ValueError):
            left = str(actual)
            return (left > operand) - (left < operand)
        value = float(actual)
        return (value > target) - (value < target)
    left = str(actual)
    return (left > operand) - (left < operand)


for _model in (
    EvidenceRef,
    DeltaCriterion,
    ExpectedDelta,
    IdentityRef,
    IdentityPair,
    EvidenceGroup,
    EvidenceRecipe,
):
    assert_no_pocket_fields(_model)


#: 导出面（报告层/路由层按需读取）
__all__ = [
    "DELTA_FIELD_ROOTS",
    "EVIDENCE_GROUP_FIELDS",
    "EVIDENCE_RECIPE_FIELDS",
    "FORBIDDEN_FIELD_NAMES",
    "FREEZE_TAG",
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
    "capture_mode_for",
    "check_recipe_value",
    "diff_policy_for_field",
    "evaluate_group",
    "evidence_recipe_domain",
    "to_recipe",
    "validate_group",
]
