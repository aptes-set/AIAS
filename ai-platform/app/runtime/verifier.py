"""S5-04：独立 verifier —— 只读白名单 + 干净上下文重打 + confidence 写回。

主 agent 打完一轮不该自己给自己盖章：本模块拿一条 finding 的主张与证据组，在只读
白名单工具上用干净上下文重打一次，用 :func:`evaluate_group` 判 ``expected_delta``
是否复现，再把 confidence 写回 finding。四道硬闸：

① **只读白名单**（:data:`READ_ONLY_TOOLS`）：``file_upload`` / ``execute_code`` /
``sqlmap_scan`` 这类会改状态、会发攻击 payload 的工具即便被上游塞进计划，也在任何
观测发生**之前**被 :func:`assert_read_only` 拦下（:class:`NotReadOnlyError`）；写类
名单 :data:`WRITE_CAPABLE_TOOLS` 与白名单的交集在 import 期断言为空。
② **干净上下文**（:meth:`Verifier.clean_context`）：只投影该 finding 的 claim / 证据组
/ 观测计划 / 资产，丢掉历史、推测与别的 finding，并自检键集（:data:`CLEAN_CONTEXT_KEYS`）
与"除本 finding 的 id 外不出现任何 ``fnd_*`` id"。
③ **真重打**（:meth:`Verifier.verify`）：观测由注入的 ``observer(tool, args)`` 执行，
调用次数受 ``budget`` 硬上限约束。④ **可回溯**：每次 verify / write_back 留一条
:meth:`Verifier.audit_trail` 明细。

三态 + 一档拦截：``confirmed`` 判据全成立、confidence 上调；``refuted`` 判据不成立、
``failures`` 原文进 ``negative`` 且 confidence 下调；``candidate`` 只有一侧观测、判据
跑不了、封顶候选线；``blocked`` 没打成（非只读工具且未开严格模式 / observer 抛错），
一枪不放。底座是 :func:`app.services.finding_rules.confidence_of` 的结构分，再按结论做
有符号调整（:data:`CONFIRMED_BONUS` / :data:`REFUTED_FACTOR` 与三个封顶常量）。全模块
不读时钟、不用随机数：同一 request + 同一观测必然逐字段同结果（写回幂等靠它）。
"""
from __future__ import annotations
import copy
import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Mapping, Sequence
from services.evidence_schema import EvidenceGroup, RefKind, evaluate_group
from app.services.finding_rules import CANDIDATE_CONFIDENCE_CAP, confidence_of
__all__ = [
    "CLEAN_CONTEXT_KEYS", "CONTEXT_VERSION", "DEFAULT_BUDGET", "FORBIDDEN_CONTEXT_KEYS",
    "MAX_BUDGET", "Observation", "READ_ONLY_TOOLS", "VERDICTS", "WRITE_CAPABLE_TOOLS",
    "BudgetExceededError", "ContextLeakError", "NotReadOnlyError", "VerificationError",
    "VerificationRequest", "Verifier", "assert_clean_context", "assert_no_foreign_findings",
    "assert_read_only", "is_read_only", "observations_for_group",
]

# ---------------------------------------------------------------- 只读白名单常量
#: 允许的**重新观测 / 对比**类工具：跑一次不改目标状态，也不发攻击 payload。
READ_ONLY_TOOLS: frozenset[str] = frozenset({
    "http_request", "sandbox_http", "authz_compare", "jwt_inspect", "cookie_inspect",
    "header_probe", "status_probe", "timing_probe", "redirect_trace", "cors_probe",
    "csrf_token_probe", "dom_snapshot", "har_capture", "js_fetch", "resource_read",
    "response_diff", "body_diff", "hash_compare", "tls_probe", "dns_lookup",
    "dns_txt_read", "whois_lookup", "openapi_read", "graphql_introspect"})
#: 会改状态 / 会发攻击 payload 的工具。它们永远不在白名单里；白名单被误改时
#: :func:`_assert_whitelist_sound` 在 import 阶段就炸。
WRITE_CAPABLE_TOOLS: frozenset[str] = frozenset({
    "file_upload", "upload_artifact", "file_write", "write_file", "delete_file",
    "execute_code", "shell_exec", "sqlmap_scan", "nuclei_scan", "brute_force",
    "credential_spray", "payload_send", "admin_action", "config_apply", "db_write",
    "account_create", "user_delete", "password_reset", "order_create", "payment_submit",
    "comment_post", "send_email", "sms_send", "dos_flood"})
PHASES: tuple[str, ...] = ("baseline", "payload")          #: 观测的合法侧别
VERDICTS: tuple[str, ...] = ("confirmed", "refuted", "candidate", "blocked")
MAX_BUDGET = 16          #: 单次验证允许的 observer 调用次数硬上限
DEFAULT_BUDGET = 4
CONTEXT_VERSION = "s5c04-clean-1"   #: 干净上下文的模式号（改结构必须改它）
CONFIDENCE_DECIMALS = 3
CONFIRMED_BONUS = 0.05
REFUTED_FACTOR = 0.30
REFUTED_CONFIDENCE_CAP = 0.20
BLOCKED_CONFIDENCE_CAP = 0.20
#: 干净上下文允许出现的键（白名单式投影，不靠"过滤脏键"）。
CLEAN_CONTEXT_KEYS: frozenset[str] = frozenset({
    "context_version", "scope", "finding_id", "claim", "evidence_group",
    "group_id", "observations", "assets", "budget", "dropped",
})
#: 主 agent 的会话态键名：一旦出现在干净上下文里就是泄漏。
FORBIDDEN_CONTEXT_KEYS: frozenset[str] = frozenset({
    "history", "session_history", "transcript", "thoughts", "speculation",
    "assumptions", "notes", "other_findings", "prior_findings",
})
_TOOL_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{2,63}$")
_ID_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.:-]{2,63}$")
_FINDING_ID_RE = re.compile(r"\bfnd_[0-9a-f]{12}\b")
_OBSERVER_ARGS_RESERVED: frozenset[str] = frozenset({"locator", "phase"})
#: ``EvidenceRef.kind`` → 默认用哪个只读工具重取观测。
_TOOL_FOR_KIND: dict[RefKind, str] = {
    RefKind.HTTP_REQUEST: "http_request", RefKind.BROWSER_ACTION: "dom_snapshot",
    RefKind.TOOL_CALL: "response_diff", RefKind.FILE_ARTIFACT: "resource_read",
    RefKind.CREDENTIAL: "jwt_inspect", RefKind.IDENTITY: "authz_compare",
}
_NEG_MISSING_BASELINE = "缺少基线观测：计划里没有 baseline 侧的有效观测，expected_delta 无法重打"
_NEG_MISSING_PAYLOAD = "缺少载荷观测：计划里没有 payload 侧的有效观测，expected_delta 无法重打"
_NEG_VERDICT_WITHOUT_DETAIL = "evaluate_group 返回 matched=False，但没给出 failures 明细"
_NEG_OBSERVER_ERROR = "重打失败：observer 在执行 {tool} 时抛出 {err}"
_NEG_NOT_READ_ONLY = "重打被拦：工具 {tool} 不在只读白名单内（会改状态 / 会发攻击 payload）"

# ------------------------------------------------------------------------- 异常

class NotReadOnlyError(ValueError):
    """工具不在只读白名单内（或工具名非法）。"""

class VerificationError(ValueError):
    """验证请求 / 结果结构非法（错的输入要炸，不许静默降级成 refuted）。"""

class BudgetExceededError(VerificationError):
    """观测计划超过本次验证的预算上限——一枪不放就拒绝。"""

class ContextLeakError(VerificationError):
    """干净上下文里混进了不该有的东西（历史、推测、别的 finding）。"""

def is_read_only(tool: Any) -> bool:
    """该工具名是否在白名单内（纯查询，不抛错）。"""
    return isinstance(tool, str) and tool in READ_ONLY_TOOLS

def assert_read_only(tool: Any) -> None:
    """只读闸门：非白名单工具一律 ``NotReadOnlyError``，且在任何观测发生之前拦。"""
    if not isinstance(tool, str) or not tool.strip():
        raise NotReadOnlyError(f"工具名必须是非空字符串，收到 {tool!r}")
    name = tool.strip()
    if name in WRITE_CAPABLE_TOOLS:
        raise NotReadOnlyError(f"工具 {name!r} 属于写操作类（会改状态 / 会发攻击 payload），禁止用于验证重打")
    if name not in READ_ONLY_TOOLS:
        raise NotReadOnlyError(f"工具 {name!r} 不在只读白名单内；允许的重新观测/对比类工具见 READ_ONLY_TOOLS")

def _assert_whitelist_sound() -> None:
    """import 期自检：白名单与写类名单不许有交集，工具名与默认映射必须合法。"""
    checks = {
        "只读白名单与写类名单冲突": sorted(READ_ONLY_TOOLS & WRITE_CAPABLE_TOOLS),
        "只读白名单里工具名非法": sorted(n for n in READ_ONLY_TOOLS if not _TOOL_NAME_RE.match(n)),
        "默认观测工具不在只读白名单内": sorted(set(_TOOL_FOR_KIND.values()) - READ_ONLY_TOOLS),
    }
    broken = {label: bad for label, bad in checks.items() if bad}
    if broken:
        raise RuntimeError(f"只读白名单自检失败: {broken}")

@dataclass(frozen=True, slots=True)
class Observation:
    """一次只读观测：用哪个工具、打哪个 locator、取哪一侧（基线 / 载荷）。"""
    tool: str
    locator: str
    phase: str
    params: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for name in ("tool", "locator"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise VerificationError(f"Observation.{name} 必须是非空字符串，收到 {value!r}")
        if self.phase not in PHASES:
            raise VerificationError(f"Observation.phase={self.phase!r} 非法；取值域 {PHASES}")
        if not isinstance(self.params, Mapping):
            raise VerificationError(f"Observation.params 必须是映射，收到 {type(self.params).__name__}")
        clash = sorted(_OBSERVER_ARGS_RESERVED & set(self.params))
        if clash:
            raise VerificationError(f"Observation.params 不许覆盖保留键: {clash}")

    def as_dict(self) -> dict[str, Any]:
        return {"tool": self.tool, "locator": self.locator, "phase": self.phase, "params": dict(self.params)}

    def as_args(self) -> dict[str, Any]:
        """交给 ``observer`` 的实参：params 打底，locator / phase 是保留键。"""
        return {**dict(self.params), "locator": self.locator, "phase": self.phase}

def observations_for_group(group: EvidenceGroup) -> tuple[Observation, ...]:
    """从证据组反推默认观测计划：基线引用 + 载荷引用各做一次只读重取。"""
    checked = _as_group(group)
    return tuple(
        Observation(tool=_TOOL_FOR_KIND[ref.kind], locator=ref.locator, phase=phase)
        for ref, phase in ((checked.baseline_ref, "baseline"), (checked.payload_ref, "payload")))

@dataclass(frozen=True, slots=True)
class VerificationRequest:
    """一条待验证的主张 + 证据组 + 重打计划 + 预算。
    ``history`` 是主 agent 带进来的会话态（历史、推测、其它 finding 摘要），只用于
    "被丢掉多少条"的计数，绝不进干净上下文；``known_finding_ids`` 是隔离自检的对照表：
    干净上下文里除 ``finding_id`` 外不许出现其中任何一个 id。
    """
    finding_id: str
    claim: str
    evidence_group: EvidenceGroup | Mapping[str, Any]
    observations: Sequence[Observation] = ()
    budget: int = DEFAULT_BUDGET
    assets: Sequence[str] = ()
    history: Sequence[Mapping[str, Any]] = ()
    known_finding_ids: Sequence[str] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.finding_id, str) or not _ID_RE.match(self.finding_id or ""):
            raise VerificationError(f"finding_id {self.finding_id!r} 非法：需匹配 {_ID_RE.pattern}")
        if not isinstance(self.claim, str) or not self.claim.strip():
            raise VerificationError("claim 必须是非空字符串：没有主张就没有可验证的东西")
        if len(self.claim) > 2000:
            raise VerificationError(f"claim 过长（{len(self.claim)} 字符，上限 2000）")
        if isinstance(self.evidence_group, (str, bytes)) or not isinstance(
                self.evidence_group, (EvidenceGroup, Mapping)):
            raise VerificationError(
                f"evidence_group 必须是 EvidenceGroup 或 dict，收到 {type(self.evidence_group).__name__}")
        _as_group(self.evidence_group)  # 结构非法当场炸，别拖到重打之后
        if isinstance(self.budget, bool) or not isinstance(self.budget, int) \
                or not 1 <= self.budget <= MAX_BUDGET:
            raise VerificationError(f"budget={self.budget!r} 非法；需为整数且落在 1..{MAX_BUDGET}")
        for name, kind in (("observations", Observation), ("assets", str),
                           ("history", Mapping), ("known_finding_ids", str)):
            _require_sequence(getattr(self, name), kind, name)
        if len(self.observations) > self.budget:
            raise BudgetExceededError(
                f"观测计划 {len(self.observations)} 次超过预算 {self.budget}：先放宽 budget 再验证")

def _require_sequence(value: Any, item_type: Any, name: str) -> None:
    if isinstance(value, (str, bytes)) or not isinstance(value, (tuple, list)):
        raise VerificationError(f"{name} 必须是 tuple/list，收到 {type(value).__name__}")
    for item in value:
        if not isinstance(item, item_type):
            raise VerificationError(
                f"{name} 只能包含 {getattr(item_type, '__name__', 'Mapping')}，收到 {type(item).__name__}")

def _as_group(value: Any) -> EvidenceGroup:
    """``EvidenceGroup`` 或其 ``to_dict()`` → ``EvidenceGroup``；非法结构抛错。"""
    if isinstance(value, EvidenceGroup):
        return value
    if not isinstance(value, Mapping):
        raise VerificationError(f"证据组必须是 EvidenceGroup 或 dict，收到 {type(value).__name__}")
    try:
        return EvidenceGroup.model_validate(dict(value))
    except ValueError as exc:  # pydantic.ValidationError 是 ValueError 子类
        raise VerificationError(f"证据组结构非法：{exc}") from exc

def _require_request(value: Any) -> VerificationRequest:
    if not isinstance(value, VerificationRequest):
        raise VerificationError(f"需要 VerificationRequest，收到 {type(value).__name__}")
    return value

def _related_assets(request: VerificationRequest, group: EvidenceGroup) -> tuple[str, ...]:
    """本次重打涉及的资产面：显式资产优先，再补两个观测地址（去重保序）。"""
    return tuple(dict.fromkeys(
        (*request.assets, group.baseline_ref.locator, group.payload_ref.locator)))

def _plan_from_context(context: Mapping[str, Any]) -> tuple[Observation, ...]:
    """重打计划只从干净上下文读——verify 不回头看 request 里的会话态。"""
    return tuple(Observation(**dict(item)) for item in context.get("observations", ()))

def _walk_keys(node: Any) -> Iterable[str]:
    if isinstance(node, Mapping):
        for key, value in node.items():
            yield str(key)
            yield from _walk_keys(value)
    elif isinstance(node, (list, tuple)):
        for value in node:
            yield from _walk_keys(value)

def assert_clean_context(context: Any) -> dict[str, Any]:
    """自检 1：顶层键集必须落在 :data:`CLEAN_CONTEXT_KEYS`，整棵树不含会话态键名。"""
    if not isinstance(context, Mapping):
        raise ContextLeakError(f"干净上下文必须是映射，收到 {type(context).__name__}")
    extra = sorted(set(map(str, context)) - CLEAN_CONTEXT_KEYS)
    dirty = sorted(FORBIDDEN_CONTEXT_KEYS & set(_walk_keys(context)))
    if extra or dirty:
        raise ContextLeakError(f"干净上下文泄漏：非法顶层键 {extra}，会话态键 {dirty}")
    if context.get("context_version") != CONTEXT_VERSION:
        raise ContextLeakError(f"context_version 必须是 {CONTEXT_VERSION}")
    return dict(context)

def assert_no_foreign_findings(context: Any, *, allowed: Iterable[str] = ()) -> dict[str, Any]:
    """自检 2：序列化后除 ``allowed`` 里的 id 外，不许出现任何 ``fnd_*`` 形态的 id。"""
    if not isinstance(context, Mapping):
        raise ContextLeakError(f"干净上下文必须是映射，收到 {type(context).__name__}")
    blob = json.dumps(context, ensure_ascii=False, sort_keys=True, default=str)
    foreign = sorted(set(_FINDING_ID_RE.findall(blob)) - {item for item in allowed if item})
    if foreign:
        raise ContextLeakError(f"干净上下文泄漏了其它 finding 的 id: {foreign}")
    return dict(context)

def _adjust(reason: str, delta: float, detail: str = "") -> dict[str, Any]:
    return {"reason": reason, "delta": round(float(delta), CONFIDENCE_DECIMALS), "detail": detail}

def _evidence_ref(finding_id: str, group: EvidenceGroup, plan: Sequence[Observation]) -> str:
    """确定性观测引用：同一 request + 同一计划必然同 ref（写回幂等靠它）。"""
    blob = "|".join([finding_id, group.group_id, *[f"{o.phase}:{o.tool}@{o.locator}" for o in plan]])
    return "obs_" + hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]

def _check_result(result: Any) -> tuple[str, float, str, list[str]]:
    """校验 verify 结果：结论 / 置信度 / 观测引用 / negative 都必须可用。"""
    if not isinstance(result, Mapping):
        raise VerificationError(f"result 必须是 dict，收到 {type(result).__name__}")
    verdict, confidence = result.get("verdict"), result.get("confidence")
    if verdict not in VERDICTS:
        raise VerificationError(f"result.verdict={verdict!r} 非法；取值域 {VERDICTS}")
    if isinstance(confidence, bool) or not isinstance(confidence, (int, float)) \
            or not 0.0 <= float(confidence) <= 1.0:
        raise VerificationError(f"result.confidence={confidence!r} 非法；需为 [0, 1] 浮点数")
    ref = result.get("evidence_ref")
    if not isinstance(ref, str) or not ref.strip():
        raise VerificationError("result.evidence_ref 必须是非空字符串（写回的审计锚点）")
    raw = result.get("negative", ()) or ()
    if isinstance(raw, (str, bytes)) or not isinstance(raw, (tuple, list)):
        raise VerificationError("result.negative 必须是字符串序列")
    negative = [item for item in raw if isinstance(item, str) and item.strip()]
    if verdict == "refuted" and not negative:
        raise VerificationError("refuted 结论必须带 negative 理由：被反驳要写清哪条判据没过")
    return verdict, round(float(confidence), CONFIDENCE_DECIMALS), ref.strip(), negative

# ------------------------------------------------------------------------ 验证器

class Verifier:
    """独立验证器：干净上下文 + 只读重打 + confidence 写回 + 审计留痕。
    一个实例一份审计（:meth:`audit_trail`），``seq`` 自增、不读时钟。``strict_read_only``
    为真（默认）时计划里出现写类工具直接抛 :class:`NotReadOnlyError` 且一枪不放；置假时
    退化为返回 ``verdict="blocked"`` + ``read_only_ok=False`` 的结果（仍然不放枪）。
    """

    def __init__(self, *, verifier_id: str = "verifier",
                 strict_read_only: bool = True, max_audit: int = 256) -> None:
        if not isinstance(verifier_id, str) or not verifier_id.strip():
            raise VerificationError("verifier_id 必须是非空字符串")
        if isinstance(max_audit, bool) or not isinstance(max_audit, int) or max_audit < 8:
            raise VerificationError("max_audit 必须是 >= 8 的整数")
        self.verifier_id = verifier_id.strip()
        self.strict_read_only = bool(strict_read_only)
        self.max_audit = max_audit
        self._audit: list[dict[str, Any]] = []
        self._seq = 0

    def _record(self, entry: Mapping[str, Any]) -> dict[str, Any]:
        record = copy.deepcopy({"seq": self._seq, "verifier_id": self.verifier_id, **dict(entry)})
        self._seq += 1
        self._audit.append(record)
        if len(self._audit) > self.max_audit:   # 审计有上限，长跑不撑爆内存
            del self._audit[: len(self._audit) - self.max_audit]
        return record

    def audit_trail(self) -> list[dict[str, Any]]:
        """每次验证 / 写回的明细（深拷贝，外部改不到内部状态）。"""
        return copy.deepcopy(self._audit)

    def clean_context(self, request: VerificationRequest) -> dict[str, Any]:
        """构造干净上下文：只投影该 finding 的 claim + 证据组 + 观测计划 + 资产。"""
        checked = _require_request(request)
        group = _as_group(checked.evidence_group)
        plan = tuple(checked.observations) or observations_for_group(group)
        context = {
            "context_version": CONTEXT_VERSION, "scope": "verifier-clean",
            "finding_id": checked.finding_id, "claim": checked.claim,
            "evidence_group": group.to_dict(), "group_id": group.group_id,
            "observations": [item.as_dict() for item in plan],
            "assets": list(_related_assets(checked, group)), "budget": checked.budget,
            "dropped": {   # 只记条数，不记 id：脏 id 一个都不许落进干净上下文
                "history_entries": len(checked.history),
                "foreign_finding_ids": len({i for i in checked.known_finding_ids
                                            if i != checked.finding_id})},
        }
        assert_clean_context(context)
        assert_no_foreign_findings(context, allowed=(checked.finding_id,))
        return context

    def verify(self, request: VerificationRequest,
               observer: Callable[[str, dict[str, Any]], Any]) -> dict[str, Any]:
        """干净上下文 → 只读重打 → ``evaluate_group`` → 带符号的 confidence 调整。"""
        checked = _require_request(request)
        if not callable(observer):
            raise VerificationError(f"observer 必须可调用，收到 {type(observer).__name__}")
        context = self.clean_context(checked)
        group = _as_group(context["evidence_group"])
        plan = _plan_from_context(context)
        if len(plan) > checked.budget:  # 双保险：上下文被改也不会超预算
            raise BudgetExceededError(f"观测计划 {len(plan)} 次超过预算 {checked.budget}：一枪未放")
        before = confidence_of(group, scope=None)
        ref = _evidence_ref(checked.finding_id, group, plan)
        for item in plan:  # 只读闸门：任何观测发生之前先拦
            try:
                assert_read_only(item.tool)
            except NotReadOnlyError as exc:
                self._record({"action": "read_only_reject", "finding_id": checked.finding_id,
                              "tool": item.tool, "phase": item.phase, "reason": str(exc)})
                if self.strict_read_only:
                    raise
                reason = _NEG_NOT_READ_ONLY.format(tool=item.tool)
                return self._finalize(checked, group, plan, calls=[], verdict="blocked", matched=None,
                                      confidence=min(before, BLOCKED_CONFIDENCE_CAP), before=before,
                                      adjustments=[_adjust("read_only_blocked", 0.0, reason)],
                                      negative=[reason], read_only_ok=False, evidence_ref=ref)
        facts = {"baseline": None, "payload": None}
        calls: list[dict[str, Any]] = []
        errors: list[str] = []
        for item in plan:
            args = item.as_args()
            try:
                observed = observer(item.tool, args)
            except Exception as exc:  # observer 的失败要记进审计，不许静默吞掉
                err = f"{type(exc).__name__}: {exc}"
                errors.append(_NEG_OBSERVER_ERROR.format(tool=item.tool, err=err))
                calls.append({"tool": item.tool, "phase": item.phase, "args": dict(args),
                              "ok": False, "error": err})
                continue
            mapping = observed if isinstance(observed, Mapping) else None
            calls.append({"tool": item.tool, "phase": item.phase, "args": dict(args),
                          "ok": mapping is not None,
                          "error": None if mapping is not None
                          else f"observer 返回非映射: {type(observed).__name__}"})
            if mapping is not None and facts[item.phase] is None:
                facts[item.phase] = dict(mapping)   # 同侧重复观测取第一次
        if errors:  # 没打成：不是"打不成"，不改结论方向
            return self._finalize(checked, group, plan, calls=calls, verdict="blocked", matched=None,
                                  confidence=min(before, BLOCKED_CONFIDENCE_CAP), before=before,
                                  adjustments=[_adjust("observer_failed", 0.0, errors[0])],
                                  negative=list(errors), read_only_ok=True, evidence_ref=ref)
        baseline, payload = facts["baseline"], facts["payload"]
        if baseline is None or payload is None:  # 缺一侧 → 判据跑不了，只能候选
            negative = ([_NEG_MISSING_BASELINE] if baseline is None else []) + (
                [_NEG_MISSING_PAYLOAD] if payload is None else [])
            partial = confidence_of(group, scope={k: v for k, v in
                                                 (("baseline", baseline), ("payload", payload)) if v is not None})
            capped = min(partial, CANDIDATE_CONFIDENCE_CAP)
            return self._finalize(checked, group, plan, calls=calls, verdict="candidate", matched=None,
                                  confidence=capped, before=before, negative=negative, read_only_ok=True,
                                  evidence_ref=ref, adjustments=[_adjust(
                                      "partial_observations", capped - before, "；".join(negative))])
        verdict = evaluate_group(group, baseline, payload)
        with_obs = confidence_of(group, scope={"baseline": baseline, "payload": payload})
        if verdict.matched:
            confidence = min(1.0, max(before, with_obs) + CONFIRMED_BONUS)
            return self._finalize(checked, group, plan, calls=calls, verdict="confirmed", matched=True,
                                  confidence=confidence, before=before, read_only_ok=True, negative=[],
                                  evidence_ref=ref, adjustments=[_adjust(
                                      "evaluate_group.matched", confidence - before, "判据全部成立，置信度上调")])
        failures = list(verdict.failures) or [_NEG_VERDICT_WITHOUT_DETAIL]
        confidence = min(before * REFUTED_FACTOR, REFUTED_CONFIDENCE_CAP)
        adjustments = [_adjust("evaluate_group.mismatched", confidence - before, "判据未成立，置信度下调")]
        adjustments.extend(_adjust("criterion_failed", 0.0, item) for item in failures)
        return self._finalize(checked, group, plan, calls=calls, verdict="refuted", matched=False,
                              confidence=confidence, before=before, negative=failures, read_only_ok=True,
                              evidence_ref=ref, adjustments=adjustments)

    def write_back(self, finding: Mapping[str, Any],
                   result: Mapping[str, Any]) -> dict[str, Any]:
        """把 confidence 写回 finding；同一 result 写两次结果逐字段相同（幂等）。"""
        if not isinstance(finding, Mapping):
            raise VerificationError(f"finding 必须是 dict，收到 {type(finding).__name__}")
        verdict, after, ref, negative = _check_result(result)
        raw_before = finding.get("confidence", 0.0)
        if isinstance(raw_before, bool) or not isinstance(raw_before, (int, float)) \
                or not 0.0 <= float(raw_before) <= 1.0:
            raise VerificationError(f"finding.confidence={raw_before!r} 非法；需为 [0, 1] 浮点数")
        resumed = (finding.get("evidence_ref") == ref
                   and isinstance(finding.get("confidence_before"), (int, float))
                   and not isinstance(finding.get("confidence_before"), bool))
        # 重复写同一 result 时，confidence_before 必须仍是**首次**写回前的那个值
        before = float(finding["confidence_before"]) if resumed else float(raw_before)
        out = dict(finding)
        out["confidence_before"] = round(before, CONFIDENCE_DECIMALS)
        out["confidence_after"] = out["confidence"] = after
        out["verified_by"] = self.verifier_id
        out["evidence_ref"] = ref
        out["verification"] = {
            "verdict": verdict, "verified_by": self.verifier_id, "evidence_ref": ref,
            "read_only_ok": bool(result.get("read_only_ok", True)),
            "budget_used": int(result.get("budget_used", 0) or 0),
            "adjustments": [dict(i) for i in result.get("adjustments", ()) or ()]}
        written = 0
        if verdict == "refuted":  # 被反驳：negative 理由一起写回（保序去重）
            merged = list(finding.get("negative", ()) or ())
            fresh = [item for item in negative if item not in merged]
            out["negative"] = merged + fresh
            written = len(fresh)
        self._record({"action": "write_back", "verdict": verdict, "resumed": resumed,
                      "finding_id": result.get("finding_id") or finding.get("id") or "",
                      "confidence_before": out["confidence_before"], "confidence_after": after,
                      "evidence_ref": ref, "negative_written": written})
        # S8-05 接线：写回成功后把这条 finding 登记为「复测候选」。
        # 旁路调用——登记失败（模块缺失 / 存储不可用 / 缺 id）绝不影响写回结果，
        # 也不改 out 本身（幂等断言要求同一 result 两次写回逐字段相同）。
        # 指纹关联由 retest_service 按 finding 字段自己算，verifier 不参与。
        try:
            from app.retest.retest_service import register_retest_candidate

            register_retest_candidate(out)
        except Exception:  # noqa: BLE001 - 复测登记是旁路，不能污染写回
            pass
        return out

    def _finalize(self, request: VerificationRequest, group: EvidenceGroup,
                  plan: Sequence[Observation], *, calls: Sequence[Mapping[str, Any]],
                  verdict: str, confidence: float, before: float, matched: bool | None,
                  adjustments: Sequence[Mapping[str, Any]], negative: Sequence[str],
                  read_only_ok: bool, evidence_ref: str) -> dict[str, Any]:
        """写审计 + 组装结果：confidence 一律 round 到 3 位并落在 [0, 1]。"""
        if verdict not in VERDICTS:
            raise VerificationError(f"verdict={verdict!r} 非法；取值域 {VERDICTS}")
        value = round(float(confidence), CONFIDENCE_DECIMALS)
        if not 0.0 <= value <= 1.0:
            raise VerificationError(f"confidence={value} 越界；取值域 [0, 1]")
        before_value = round(float(before), CONFIDENCE_DECIMALS)
        self._record({"action": "verify", "finding_id": request.finding_id, "verdict": verdict,
                      "group_id": group.group_id, "matched": matched, "confidence": value,
                      "confidence_before": before_value, "read_only_ok": read_only_ok,
                      "budget": request.budget, "budget_used": len(calls), "evidence_ref": evidence_ref,
                      "observation_count": len(plan), "negative_count": len(negative),
                      "tools": [call["tool"] for call in calls]})
        return {
            "finding_id": request.finding_id, "claim": request.claim, "group_id": group.group_id,
            "verdict": verdict, "matched": matched, "confidence": value,
            "confidence_before": before_value, "read_only_ok": read_only_ok,
            "adjustments": [dict(item) for item in adjustments], "verified_by": self.verifier_id,
            "negative": [str(item) for item in negative], "budget": request.budget,
            "evidence_ref": evidence_ref, "budget_used": len(calls),
            "calls": [copy.deepcopy(dict(call)) for call in calls],
        }
_assert_whitelist_sound()
