"""S1-04：evidence → finding 的**确定性规则层**。

本模块只做一件事：把 :class:`services.evidence_schema.EvidenceGroup`（证据组）
与它对应的真实观测（基线观测 + 载荷观测）压成一条可审计的
:class:`Finding`。整层是纯函数：

- 不发起任何网络/磁盘/时间/随机调用（无 I/O、无 ``random``、无 ``time``、
  无 ``uuid``、无 ``asyncio``）；
- 不引入任何推理客户端/推理器（本文件里连相关字样都不出现，见
  ``tests/test_finding_rules.py`` 的源码回归断言）；
- 同样的输入必然得到逐字段相同（含 ``confidence`` 精确相等）的 ``Finding``。

三个结论状态（``status``）是本层的核心语义：

``confirmed``
    观测数据满足 ``expected_delta`` 的全部判据 → 漏洞/差异结论成立。
``refuted``
    ``evaluate_group`` 返回 ``matched=False``（``failures`` 非空）→ **负结论**，
    ``failures`` 的原文逐条落在 ``negative`` 里。"证据不足所以没漏洞" 这种
    糊法不被允许：只有真的跑过判据并失败才叫 refuted。
``candidate``
    结构合法但缺真实观测（或只给了单边观测）→ 没有判据可跑，既不能确认也不能
    反驳，只能降级为候选，并在 ``negative`` 里写清"缺什么"。

``confidence`` 的口径与 ``app/services/evidence_schema.py::SecurityEvidence.confidence``
（``float``，默认 ``0.0``，越大越可信）保持一致：取值 ``[0, 1]``，``0.0`` 表示
"没有任何可用证据"。区别只在于含义按 ``status`` 分化：

- ``confirmed``：该差异结论成立的置信度；
- ``refuted``：该**负结论**（"判据不成立"）的置信度，证据越齐全越高——
  "高置信度地排除" 同样是有价值的结论，不该被压成 0；
- ``candidate``：候选程度，硬上限 ``CANDIDATE_CONFIDENCE_CAP``，永不越过
  确认线，避免报告层把候选误读成确认。

字段表是冻结的（ACCEPTANCE B-8）：没有 ``extra`` / ``metadata`` / ``raw``
这类万能口袋字段，写入全靠 ``__post_init__`` 的类型与取值域校验。
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any, Iterable, Mapping

try:  # 正常路径：``ai-platform`` 在 sys.path 上（pytest 从 ai-platform/ 起跑）
    from services.evidence_schema import EvidenceGroup, evaluate_group
except ModuleNotFoundError:  # pragma: no cover - 兜底：只以 app 包导入时补挂根目录
    import pathlib as _pathlib
    import sys as _sys

    _PLATFORM_ROOT = _pathlib.Path(__file__).resolve().parents[2]
    if str(_PLATFORM_ROOT) not in _sys.path:
        _sys.path.insert(0, str(_PLATFORM_ROOT))
    from services.evidence_schema import EvidenceGroup, evaluate_group

from pydantic import ValidationError

__all__ = [
    "CANDIDATE_CONFIDENCE_CAP",
    "Finding",
    "FindingRuleError",
    "SECTION_EVIDENCE",
    "SECTION_NEGATIVE",
    "SECTION_ORDER",
    "SECTION_REFUTED",
    "SEVERITIES",
    "STATUSES",
    "classify",
    "confidence_of",
    "evidence_to_finding",
    "evidence_to_findings",
    "group_by_section",
]

# --------------------------------------------------------------------------- 取值域
#: ``Finding.severity`` 的冻结取值域，按"严重度从高到低"排序。
SEVERITIES: tuple[str, ...] = ("critical", "high", "medium", "low", "info")
#: ``Finding.status`` 的冻结取值域。
STATUSES: tuple[str, ...] = ("confirmed", "candidate", "refuted")

#: 报告章节 key：确认结论落 ``evidence``，反驳结论落 ``refuted``，
#: 无观测/不可判定落 ``negative``（负结论与"没结论"都必须有地方写）。
SECTION_EVIDENCE = "evidence"
SECTION_NEGATIVE = "negative"
SECTION_REFUTED = "refuted"
SECTION_ORDER: tuple[str, ...] = (SECTION_EVIDENCE, SECTION_NEGATIVE, SECTION_REFUTED)

_STATUS_SECTION: dict[str, str] = {
    "confirmed": SECTION_EVIDENCE,
    "candidate": SECTION_NEGATIVE,
    "refuted": SECTION_REFUTED,
}

#: 严重度排序权重（越大越严重），用于批量合并时取最重的一条。
_SEVERITY_RANK: dict[str, int] = {name: index for index, name in enumerate(reversed(SEVERITIES))}
#: 状态优先级：合并同一请求对的多条 finding 时，confirmed 压过 candidate 压过 refuted。
_STATUS_RANK: dict[str, int] = {"confirmed": 2, "candidate": 1, "refuted": 0}

# --------------------------------------------------------------- confidence 权重
# 置信度是**写死的纯算式**，没有随机、没有时间、没有模型：
#
#   confidence = W_REFS * refs_score
#              + W_DELTA * delta_score
#              + W_IDENTITY * identity_score
#              + W_OBSERVATION * observation_score
#
# 四个权重相加恰好 = 1.0，所以结果天然落在 [0, 1]；最后 round 到
# ``CONFIDENCE_DECIMALS`` 位小数，保证"同一输入两次调用精确相等"。
W_REFS = 0.28
W_DELTA = 0.34
W_IDENTITY = 0.20
W_OBSERVATION = 0.18
CONFIDENCE_DECIMALS = 3
#: ``candidate`` 的置信度硬上限：永远低于确认线。
CANDIDATE_CONFIDENCE_CAP = 0.49

#: 引用齐全度 ``refs_score`` 的分项权重（合计 1.0）。
_REF_WEIGHT_BASELINE = 0.25
_REF_WEIGHT_PAYLOAD = 0.25
_REF_WEIGHT_CRITERIA = 0.25
_REF_WEIGHT_GUARD = 0.15
_REF_WEIGHT_SAME_KIND = 0.10

#: 判据强度：同一个 "成立" 里，``changed`` 比 ``unchanged`` 说明力强得多。
_JUDGE_STRENGTH: dict[str, float] = {
    "changed": 1.0,
    "present": 0.95,
    "absent": 0.90,
    "equals": 0.85,
    "not_equals": 0.85,
    "greater_than": 0.80,
    "less_than": 0.80,
    "unchanged": 0.55,
}
#: ``require_all=False``（任一判据成立即可）时对 ``delta_score`` 的折扣。
_ANY_OF_DISCOUNT = 0.85
#: 身份对齐全时的 identity 分量。
_IDENTITY_FULL = 1.0
_IDENTITY_PAIR_NO_SESSION = 0.75
_IDENTITY_OPTIONAL_PRESENT = 0.90
_IDENTITY_OPTIONAL_ABSENT = 0.50
#: 观测缺失时的 observation 分量。
_OBSERVATION_BOTH = 1.0
_OBSERVATION_ONE = 0.45
_OBSERVATION_NONE = 0.0

# --------------------------------------------------------------- 语义映射（写死）
#: ``DiffPolicy`` → 基线严重度。越权与资源状态改变是"硬"漏洞，其余是差异信号。
_POLICY_SEVERITY: dict[str, str] = {
    "authz_branch": "high",
    "resource_state": "high",
    "body_token": "medium",
    "status_code": "medium",
    "header_set": "low",
    "body_length": "low",
    "timing_bucket": "low",
}
#: 退化一档（``candidate`` 用），``info`` 已经到底。
_SEVERITY_DOWNGRADE: dict[str, str] = {
    "critical": "high",
    "high": "medium",
    "medium": "low",
    "low": "info",
    "info": "info",
}
#: 升级一档（确认成立且满足升级条件时用）。
_SEVERITY_UPGRADE: dict[str, str] = {
    "critical": "critical",
    "high": "critical",
    "medium": "high",
    "low": "medium",
    "info": "low",
}
#: ``DiffPolicy`` → CWE 粗提示（只在 confirmed 时给出，且只给可靠映射）。
_POLICY_CWE: dict[str, str] = {
    "authz_branch": "CWE-639",
    "resource_state": "CWE-840",
}
#: 触发"确认即升级"的差异策略。
_ESCALATING_POLICIES = frozenset({"authz_branch", "resource_state"})

#: 观测缺失时写进 ``negative`` 的固定说明（顺序即输出顺序）。
_NEG_MISSING_BASELINE = "缺少真实基线观测：未提供 baseline 映射，expected_delta 无法判定"
_NEG_MISSING_PAYLOAD = "缺少真实载荷观测：未提供 payload 映射，expected_delta 无法判定"
#: 上游返回 matched=False 却没给失败明细时的兜底（正常路径不会走到）。
_NEG_VERDICT_WITHOUT_DETAIL = "expected_delta 未成立，但上游未给出失败明细"


class FindingRuleError(ValueError):
    """证据组结构非法时抛出（错误输入要炸，不许静默降级成 refuted）。"""


# --------------------------------------------------------------------- Finding
@dataclass(frozen=True, slots=True)
class Finding:
    """一条确定性 finding。

    ``slots=True`` + 冻结字段表，等于在类型层面关掉了 "随手塞一个 metadata" 的
    后门；要加字段必须改这个类，评审看得见。
    """

    id: str
    title: str
    severity: str
    confidence: float
    status: str
    evidence_refs: tuple[str, ...] = ()
    rationale: tuple[str, ...] = ()
    negative: tuple[str, ...] = ()
    cwe: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or not self.id:
            raise FindingRuleError("Finding.id 必须是非空字符串")
        if not isinstance(self.title, str) or not self.title.strip():
            raise FindingRuleError("Finding.title 必须是非空字符串")
        if self.severity not in SEVERITIES:
            raise FindingRuleError(f"Finding.severity={self.severity!r} 非法；取值域 {SEVERITIES}")
        if self.status not in STATUSES:
            raise FindingRuleError(f"Finding.status={self.status!r} 非法；取值域 {STATUSES}")
        if isinstance(self.confidence, bool) or not isinstance(self.confidence, (int, float)):
            raise FindingRuleError("Finding.confidence 必须是 0-1 之间的浮点数")
        value = float(self.confidence)
        if value < 0.0 or value > 1.0:
            raise FindingRuleError(f"Finding.confidence={value} 越界；必须落在 [0, 1]")
        object.__setattr__(self, "confidence", value)
        for name in ("evidence_refs", "rationale", "negative"):
            raw = getattr(self, name)
            if not isinstance(raw, tuple):
                object.__setattr__(self, name, tuple(raw or ()))
            for item in getattr(self, name):
                if not isinstance(item, str):
                    raise FindingRuleError(f"Finding.{name} 只能包含字符串，收到 {type(item).__name__}")
        if self.cwe is not None and not isinstance(self.cwe, str):
            raise FindingRuleError("Finding.cwe 只能是字符串或 None")

    def as_dict(self) -> dict[str, Any]:
        """JSON 友好字典（元组落列表），便于报告层直接消费。"""
        return {
            "id": self.id,
            "title": self.title,
            "severity": self.severity,
            "confidence": self.confidence,
            "status": self.status,
            "evidence_refs": list(self.evidence_refs),
            "rationale": list(self.rationale),
            "negative": list(self.negative),
            "cwe": self.cwe,
        }


# --------------------------------------------------------------- 输入归一化
def _raw_group_id(group: Any) -> str:
    """取输入里**显式**给出的 group_id。

    只在输入自带 group_id 时使用：``EvidenceGroup`` 的默认工厂会生成随机 id，
    那条路径不参与确定性 digest，免得同输入两次调用得到不同的引用列表。
    """
    if isinstance(group, EvidenceGroup):
        return group.group_id
    if isinstance(group, Mapping):
        value = group.get("group_id")
        return value if isinstance(value, str) else ""
    return ""


def _as_group(group: Any) -> EvidenceGroup:
    """把 ``EvidenceGroup`` 或其 ``to_dict()`` 结果归一成对象。

    结构非法（缺字段、枚举越界、口令字段）一律 :class:`FindingRuleError`，
    因为"错的输入"和"被反驳的结论"是两件事，不能混成一条 refuted。
    """
    if isinstance(group, EvidenceGroup):
        return group
    if not isinstance(group, Mapping):
        raise FindingRuleError(
            f"evidence 组必须是 EvidenceGroup 或 dict，收到 {type(group).__name__}"
        )
    payload = dict(group)
    # 观测数据可以平铺在组 dict 里（``baseline`` / ``payload`` / ``observations``），
    # 但 EvidenceGroup 是 extra="forbid" 的，先摘掉再校验。
    for key in ("baseline", "payload", "observations"):
        payload.pop(key, None)
    if not payload:
        raise FindingRuleError("evidence 组为空：至少要有 baseline_ref / payload_ref / expected_delta")
    try:
        return EvidenceGroup.model_validate(payload)
    except ValidationError as exc:
        raise FindingRuleError(f"证据组结构非法：{exc}") from exc


def _observations(group: Any, scope: Mapping[str, Any] | None) -> tuple[Mapping[str, Any] | None, Mapping[str, Any] | None]:
    """取（基线观测, 载荷观测）。

    优先级：``scope["baseline"/"payload"]`` → 组 dict 平铺键 → ``observations`` 子映射。
    缺失的一侧返回 ``None``（调用方据此降级为 candidate），不做任何补齐/猜测。
    """
    baseline: Any = None
    payload: Any = None
    if isinstance(scope, Mapping):
        baseline = scope.get("baseline")
        payload = scope.get("payload")
    if isinstance(group, Mapping):
        if baseline is None:
            baseline = group.get("baseline")
        if payload is None:
            payload = group.get("payload")
        nested = group.get("observations")
        if isinstance(nested, Mapping):
            if baseline is None:
                baseline = nested.get("baseline")
            if payload is None:
                payload = nested.get("payload")
    base = baseline if isinstance(baseline, Mapping) else None
    pay = payload if isinstance(payload, Mapping) else None
    return base, pay


def _dedupe_key(group: EvidenceGroup) -> tuple[str, str]:
    """去重键：同一 baseline_ref + payload_ref 的组只该出一条 finding。"""
    return (group.baseline_ref.ref_id, group.payload_ref.ref_id)


def _finding_id(key: tuple[str, str], task_id: str) -> str:
    """确定性 id：``fnd_`` + sha256(task_id|baseline|payload) 前 12 位。

    不用内建 ``hash()``（进程相关）、不用 uuid（随机），保证跨进程稳定。
    """
    blob = "|".join((task_id, key[0], key[1]))
    return "fnd_" + hashlib.sha256(blob.encode("utf-8")).hexdigest()[:12]


def _policies(group: EvidenceGroup) -> tuple[str, ...]:
    """该组涉及的 ``DiffPolicy`` 值（去重、按出现顺序）。"""
    from services.evidence_schema import diff_policy_for_field

    out: list[str] = []
    for criterion in (*group.expected_delta.criteria, *group.expected_delta.negatives):
        value = diff_policy_for_field(criterion.field).value
        if value not in out:
            out.append(value)
    return tuple(out)


# --------------------------------------------------------------- confidence
def _refs_score(group: EvidenceGroup) -> float:
    score = 0.0
    if group.baseline_ref.ref_id and group.baseline_ref.locator:
        score += _REF_WEIGHT_BASELINE
    if group.payload_ref.ref_id and group.payload_ref.locator:
        score += _REF_WEIGHT_PAYLOAD
    if group.expected_delta.criteria:
        score += _REF_WEIGHT_CRITERIA
    if group.expected_delta.negatives:
        score += _REF_WEIGHT_GUARD
    if group.baseline_ref.kind is group.payload_ref.kind:
        score += _REF_WEIGHT_SAME_KIND
    return round(min(1.0, score), CONFIDENCE_DECIMALS)


def _delta_score(group: EvidenceGroup) -> float:
    strengths = [_JUDGE_STRENGTH.get(c.judge.value, 0.5) for c in group.expected_delta.criteria]
    if not strengths:
        return 0.0
    score = sum(strengths) / len(strengths)
    if not group.expected_delta.require_all:
        score *= _ANY_OF_DISCOUNT
    return round(min(1.0, score), CONFIDENCE_DECIMALS)


def _identity_score(group: EvidenceGroup) -> float:
    pair = group.identity_pair
    required = group.requires_identity_pair
    if pair is None:
        return _IDENTITY_OPTIONAL_ABSENT if not required else 0.0
    has_sessions = bool(pair.primary.session_ref and pair.secondary.session_ref)
    if required:
        return _IDENTITY_FULL if has_sessions else _IDENTITY_PAIR_NO_SESSION
    return _IDENTITY_OPTIONAL_PRESENT


def _observation_score(group: Any, scope: Mapping[str, Any] | None) -> float:
    baseline, payload = _observations(group, scope)
    if baseline is not None and payload is not None:
        return _OBSERVATION_BOTH
    if baseline is not None or payload is not None:
        return _OBSERVATION_ONE
    return _OBSERVATION_NONE


def confidence_of(group: Any, *, scope: Mapping[str, Any] | None = None) -> float:
    """**纯算式**置信度，取值 ``[0, 1]``，保留 ``CONFIDENCE_DECIMALS`` 位小数。

    四个分量（权重写死在模块常量里、合计 1.0）：

    ``refs_score`` (0.28)
        基线引用 / 载荷引用 / 判据是否齐备、是否有护栏判据、两侧是否同通道。
    ``delta_score`` (0.34)
        ``expected_delta.criteria`` 各判据强度均值；``require_all=False`` 打 0.85 折。
    ``identity_score`` (0.20)
        越权类判据必须有甲/乙身份对；带 session_ref 才算齐全。
    ``observation_score`` (0.18)
        真实观测齐不齐：两侧映射都在 = 1.0，只有一侧 = 0.45，都没有 = 0.0。

    这里刻意**不看** matched/refuted：判据成立与否由 :func:`evidence_to_finding`
    决定，本函数只回答"这份证据结构上有多硬"。因此同结构的 confirmed 与
    refuted 会拿到相同数值，含义分别写在各自 ``status`` 上。
    """
    checked = _as_group(group)
    total = (
        W_REFS * _refs_score(checked)
        + W_DELTA * _delta_score(checked)
        + W_IDENTITY * _identity_score(checked)
        + W_OBSERVATION * _observation_score(group, scope)
    )
    return round(min(1.0, max(0.0, total)), CONFIDENCE_DECIMALS)


# --------------------------------------------------------------- 语义派生
def _severity_of(group: EvidenceGroup, status: str) -> str:
    """确定性严重度：策略 → 基线严重度 → 按状态升级/降级。"""
    policies = _policies(group)
    base = "info"
    for policy in policies:
        candidate = _POLICY_SEVERITY.get(policy, "info")
        if _SEVERITY_RANK.get(candidate, 0) > _SEVERITY_RANK.get(base, 0):
            base = candidate
    if status == "refuted":
        # 被观测反驳的结论不构成风险，只留一条可审计的负结论。
        return "info"
    if status == "candidate":
        return _SEVERITY_DOWNGRADE.get(base, base)
    escalated = any(policy in _ESCALATING_POLICIES for policy in policies)
    if escalated and group.identity_pair is not None and group.identity_pair.role_swapped:
        # 越权/状态类差异 + 真实的甲/乙角色切换 = 可按 critical 记。
        base = _SEVERITY_UPGRADE.get(base, base)
    return base


def _cwe_of(group: EvidenceGroup, status: str) -> str | None:
    if status != "confirmed":
        return None
    found = [value for policy in _policies(group) if (value := _POLICY_CWE.get(policy))]
    return found[0] if found else None


def _title_of(group: EvidenceGroup, status: str) -> str:
    label = {
        "confirmed": "证据成立",
        "refuted": "结论被反驳",
        "candidate": "待验证候选",
    }[status]
    delta_desc = "、".join(
        f"{c.field}/{c.judge.value}" for c in group.expected_delta.criteria
    ) or "无判据"
    return f"[{label}] {group.evidence_type.value}：{delta_desc}"


def _evidence_refs(group: EvidenceGroup, group_id: str) -> tuple[str, ...]:
    refs: list[str] = []
    if group_id:
        refs.append(f"group:{group_id}")
    refs.append(f"baseline:{group.baseline_ref.ref_id}@{group.baseline_ref.locator}")
    refs.append(f"payload:{group.payload_ref.ref_id}@{group.payload_ref.locator}")
    pair = group.identity_pair
    if pair is not None:
        refs.append(f"identity:{pair.primary.identity_id}/{pair.secondary.identity_id}")
    return tuple(refs)


def _matched_rationale(group: EvidenceGroup) -> tuple[str, ...]:
    """成立时逐条说明"哪个判据被满足"，全部来自证据组自身，不臆造。"""
    lines = [
        f"判据成立 {c.field}/{c.judge.value}"
        + (f"（operand={c.operand}）" if c.operand is not None else "")
        for c in group.expected_delta.criteria
    ]
    if group.expected_delta.negatives:
        guards = "、".join(f"{g.field}/{g.judge.value}" for g in group.expected_delta.negatives)
        lines.append(f"护栏判据未触发：{guards}")
    if group.identity_pair is not None:
        pair = group.identity_pair
        lines.append(
            "身份对可用："
            f"{pair.primary.identity_id}({pair.primary.role.value}) vs "
            f"{pair.secondary.identity_id}({pair.secondary.role.value})"
        )
    return tuple(lines)


# --------------------------------------------------------------- 主入口
def _build(
    group: Any, *, scope: Mapping[str, Any] | None = None, task_id: str = ""
) -> tuple[Finding, tuple[str, str]]:
    """构造单条 finding，并回带它的去重键（批量层要用）。"""
    raw_group_id = _raw_group_id(group) if isinstance(group, EvidenceGroup) else ""
    if isinstance(group, Mapping):
        explicit = group.get("group_id")
        raw_group_id = explicit if isinstance(explicit, str) else ""
    checked = _as_group(group)
    baseline, payload = _observations(group, scope)
    key = _dedupe_key(checked)
    structural = confidence_of(group, scope=scope)
    refs = _evidence_refs(checked, raw_group_id)

    if baseline is None or payload is None:
        # 没有真实观测 → 判据跑不了。既不确认也不反驳，降级候选并把缺口写死。
        negative: list[str] = []
        if baseline is None:
            negative.append(_NEG_MISSING_BASELINE)
        if payload is None:
            negative.append(_NEG_MISSING_PAYLOAD)
        finding = Finding(
            id=_finding_id(key, task_id),
            title=_title_of(checked, "candidate"),
            severity=_severity_of(checked, "candidate"),
            confidence=round(min(structural, CANDIDATE_CONFIDENCE_CAP), CONFIDENCE_DECIMALS),
            status="candidate",
            evidence_refs=refs,
            rationale=(
                f"结构已冻结：{len(checked.expected_delta.criteria)} 条判据、"
                f"{len(checked.expected_delta.negatives)} 条护栏",
                "未调用判据：缺真实观测，本次不做结论",
            ),
            negative=tuple(negative),
            cwe=None,
        )
        return finding, key

    verdict = evaluate_group(checked, baseline, payload)
    if verdict.matched:
        status = "confirmed"
        negative = ()
        rationale = _matched_rationale(checked)
    else:
        # 关键落点：判据不成立 = 负结论，failures 原文全部写进 negative，不许吞掉。
        status = "refuted"
        negative = tuple(verdict.failures) or (_NEG_VERDICT_WITHOUT_DETAIL,)
        rationale = (
            f"已对真实观测执行 {len(checked.expected_delta.criteria)} 条判据，"
            "expected_delta 未成立（明细见 negative）",
        )
    finding = Finding(
        id=_finding_id(key, task_id),
        title=_title_of(checked, status),
        severity=_severity_of(checked, status),
        confidence=round(structural, CONFIDENCE_DECIMALS),
        status=status,
        evidence_refs=refs,
        rationale=rationale,
        negative=negative,
        cwe=_cwe_of(checked, status),
    )
    return finding, key


def evidence_to_finding(
    group: Any, *, scope: Mapping[str, Any] | None = None, task_id: str = ""
) -> Finding:
    """把一条证据组压成 finding（纯函数，可重复调用）。

    参数
    ----
    group
        :class:`services.evidence_schema.EvidenceGroup` 对象，或它的 ``to_dict()``
        结果；观测数据可平铺在同 dict 的 ``baseline`` / ``payload`` 键上。
    scope
        外部观测容器：``{"baseline": {...}, "payload": {...}}``，优先级高于组 dict。
    task_id
        finding id 的命名空间（同一请求对不同任务不互相撞车）。

    行为
    ----
    - 结构非法 → :class:`FindingRuleError`（错的输入要炸）；
    - 观测齐全且判据成立 → ``status="confirmed"``；
    - 观测齐全但判据不成立 → ``status="refuted"``，``negative`` 逐条包含
      ``evaluate_group`` 返回的 ``failures`` 原文；
    - 观测缺失 → ``status="candidate"``，``negative`` 写清缺哪一侧，
      ``confidence`` 被压在 ``CANDIDATE_CONFIDENCE_CAP`` 以下。
    """
    return _build(group, scope=scope, task_id=task_id)[0]


def _merge(first: Finding, second: Finding) -> Finding:
    """合并同一去重键的两条 finding：rationale/negative 取并集，置信度取最大。

    ``rationale`` 只保留与最终状态一致的那一侧的说明（confirmed 的 finding 里
    不该出现"结论不成立"的自述）；被压掉那一侧的 ``negative`` 全部保留，
    再补一行冲突说明——合并可以强势，但不能抹掉反证。
    """
    refs = list(first.evidence_refs)
    for ref in second.evidence_refs:
        if ref not in refs:
            refs.append(ref)
    merged_status = (
        first.status if _STATUS_RANK[first.status] >= _STATUS_RANK[second.status] else second.status
    )
    rationale: list[str] = []
    for finding in (first, second):
        if finding.status != merged_status:
            continue
        for line in finding.rationale:
            if line not in rationale:
                rationale.append(line)
    if not rationale:  # pragma: no cover - 有判据的结论必然带说明，兜底不吞内容
        rationale = list(first.rationale)
    negative = list(first.negative)
    for line in second.negative:
        if line not in negative:
            negative.append(line)
    if first.status != second.status:
        # 同一请求对被两条组给出不同结论：合并成更强者，但冲突必须留痕。
        negative.append(
            f"判定冲突：{first.status} 与 {second.status} 指向同一 "
            "baseline_ref+payload_ref，已按 confirmed>candidate>refuted 合并"
        )
    severity = (
        first.severity
        if _SEVERITY_RANK[first.severity] >= _SEVERITY_RANK[second.severity]
        else second.severity
    )
    return Finding(
        # id 只由 (task_id, baseline_ref, payload_ref) 决定，两条件同键 → 同 id。
        id=first.id,
        title=(first if first.status == merged_status else second).title,
        severity=severity,
        confidence=max(first.confidence, second.confidence),
        status=merged_status,
        evidence_refs=tuple(refs),
        rationale=tuple(rationale),
        negative=tuple(negative),
        cwe=first.cwe or second.cwe,
    )


def evidence_to_findings(
    groups: Iterable[Any],
    *,
    scope: Mapping[str, Any] | None = None,
    task_id: str = "",
) -> list[Finding]:
    """批量转换 + 去重。

    去重键是 ``(baseline_ref.ref_id, payload_ref.ref_id)``：同一请求对只出一条
    finding，重复组的 ``rationale`` / ``negative`` 合并，``confidence`` 取最大值，
    ``status`` 按 ``confirmed > candidate > refuted`` 取强者并在 ``negative``
    留一行冲突说明。输出顺序 = 首次出现顺序（稳定）。
    """
    if isinstance(groups, (str, bytes, Mapping, EvidenceGroup)):
        raise FindingRuleError(
            "evidence_to_findings 需要证据组序列；单条请用 evidence_to_finding"
        )
    merged: list[Finding] = []
    index: dict[tuple[str, str], int] = {}
    for item in groups:
        finding, key = _build(item, scope=scope, task_id=task_id)
        position = index.get(key)
        if position is None:
            index[key] = len(merged)
            merged.append(finding)
            continue
        merged[position] = _merge(merged[position], finding)
    return merged


# --------------------------------------------------------------- 报告侧衔接
def classify(finding: Any) -> str:
    """把 finding 归到报告章节 key：``evidence`` / ``negative`` / ``refuted``。

    只认 ``status``（``confirmed`` → evidence，``candidate`` → negative，
    ``refuted`` → refuted），不做任何内容猜测；未知状态直接抛错，避免报告层
    把一条结论塞进错误章节。
    """
    status = finding.get("status") if isinstance(finding, Mapping) else getattr(finding, "status", None)
    section = _STATUS_SECTION.get(str(status))
    if section is None:
        raise FindingRuleError(f"未知 finding 状态 {status!r}；取值域 {STATUSES}")
    return section


def group_by_section(findings: Iterable[Any]) -> dict[str, tuple[Any, ...]]:
    """按章节聚合（章节顺序固定为 ``SECTION_ORDER``，空章节也保留键）。"""
    buckets: dict[str, list[Any]] = {section: [] for section in SECTION_ORDER}
    for finding in findings:
        buckets[classify(finding)].append(finding)
    return {section: tuple(items) for section, items in buckets.items()}
