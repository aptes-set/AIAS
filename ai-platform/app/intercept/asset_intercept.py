"""资产级人工干预（A4「人工干预补齐」· 对等 ARTEX ``asset_intercept.go``）。

**它补的是哪一层**

``intercept_rules``（:class:`DangerClassifier`）的判定粒度是"**这一次调用**"
（工具 + 参数 + 目标）；``intercept_gate``（:class:`InterceptGate`）的粒度是
"**这一个挂起请求**"。两者都回答不了"**这批资产整体不要碰**"：一次侦察扫出 300 个
endpoint，人不该逐条点批准，也不该靠参数级正则去猜每个 URL。ARTEX 的
``asset_intercept.go``（``assetInterceptListRules / CreateRule / UpdateRule /
DeleteRule / ToggleRule`` + ``assetInterceptRuleReq`` 6 个符号）就是给
"按资产 / 按资产类型 / 按归属公司"下**整体策略**的那一层。

    AssetRule(target_kind, target, mode, reason, expires_at)
    AssetInterceptPolicy.add_rule / remove_rule / list_rules
    AssetInterceptPolicy.check(asset) -> Decision
    AssetInterceptPolicy.handoff(decision, tool, args, target) -> GateOutcome | None

**与既有闸门的边界（不造第二套）**

本模块**不替换** :mod:`app.intercept.intercept_gate`，也**不**自己做挂起/超时/三选一。
它只是 ``ApprovalPolicy.check`` **之前**的一层粗筛，结论只有三种：

    deny     直接拒（不挂起、不打扰人、不消耗审批的人力）
    ask      交还既有 gate 挂起（``handoff`` → ``InterceptGate.before_call``）
    allow    放行，继续走既有 policy 链

``KERNEL_APPROVAL_ENABLED=0`` 时的降级口径**照抄** ``app.kernel.policy.ApprovalPolicy``
（单一真源：:func:`approval_gate_enabled` 读的就是它的 ``enabled``）：

- ``deny`` 仍生效 —— 安全默认不能因为关了审批就消失；
- ``ask`` 退化为放行 —— 没有审批闸门时"等人批准"没有落点，与既有 policy 一致，
  决策上标 ``degraded=True`` 并写审计，避免"看起来被拦过"。

**审计**：规则的新增 / 删除 / 每次命中都写 :class:`app.intercept.intercept_audit.InterceptAudit`
（append-only，用的是现有 ``append``，没有新表、没有 UPDATE/DELETE）。审计表没有
"规则 id 列"，规则事件统一把 rule id 放进 ``request_id``，规则快照放进 ``diff['rule']``，
因此 ``audit.query(request_id=rule.id)`` 就是这条规则的全部履历。

**时间可注入**：构造收 ``clock``、方法收 ``now=``，过期判定不需要真等
（``expires_at`` 到点自动失效，测试把 clock 推过去即可）。
"""
from __future__ import annotations

import fnmatch
import threading
import time
import uuid
from dataclasses import dataclass, replace
from typing import Any, Callable, Iterable, Mapping

from app.intercept.intercept_audit import (
    InterceptAudit,
    make_audit,
)

# --------------------------------------------------------------------- 常量
MODE_ALLOW = "allow"
MODE_DENY = "deny"
MODE_ASK = "ask"
#: 规则动作全集（ARTEX ``block | allow`` 的两档 + 本仓 gate 已有的"挂起问人"）。
MODES: tuple[str, ...] = (MODE_ALLOW, MODE_DENY, MODE_ASK)

TARGET_KIND_ASSET = "asset"
TARGET_KIND_ASSET_TYPE = "asset_type"
TARGET_KIND_COMPANY = "company"
TARGET_KINDS: tuple[str, ...] = (
    TARGET_KIND_ASSET,
    TARGET_KIND_ASSET_TYPE,
    TARGET_KIND_COMPANY,
)

#: 具体度：单个资产 > 一类资产 > 归属公司。"越具体越优先"就靠这张表排序。
SPECIFICITY: dict[str, int] = {
    TARGET_KIND_ASSET: 3,
    TARGET_KIND_ASSET_TYPE: 2,
    TARGET_KIND_COMPANY: 1,
}

#: 前置层判定口径。``suspend`` 不是"已挂起"，是"该交给既有 gate 挂起"。
DECISION_ALLOW = "allow"
DECISION_DENY = "deny"
DECISION_SUSPEND = "suspend"
#: ``Decision.kind`` 的全集（意图级干预在同一份词表上追加 ``wait`` / ``report``）。
DECISION_KINDS: tuple[str, ...] = (DECISION_ALLOW, DECISION_DENY, DECISION_SUSPEND)

#: 规则维审计动作。``intercept_audit.ACTIONS`` 是**决策**动作表（suspend/approve/…），
#: 这里另立"规则事件"词表，不去改既有模块的常量（那个文件是别人的契约）。
AUDIT_RULE_ADD = "rule_add"
AUDIT_RULE_REMOVE = "rule_remove"
AUDIT_RULE_HIT = "rule_hit"
RULE_ACTIONS: tuple[str, ...] = (AUDIT_RULE_ADD, AUDIT_RULE_REMOVE, AUDIT_RULE_HIT)

#: 审计里的"谁"：没有显式 actor 时记策略自己，不冒充人。
DEFAULT_ACTOR = "policy:asset_intercept"

#: 资产上所有可能被当成"目标"的字段（按具体度从高到低）。
_ASSET_KEYS: tuple[str, ...] = (
    "ref", "id", "host", "domain", "root_domain", "url", "ip",
    "app_name", "bundle_id",
)
_COMPANY_KEYS: tuple[str, ...] = ("company_id", "company", "company_name", "company_ref")
#: 读资产对象时尝试的属性（``Asset.ref()`` / ``Asset.host()`` 是方法，会被调用）。
_ASSET_ATTRS: tuple[str, ...] = _ASSET_KEYS + _COMPANY_KEYS + ("type",)


class AssetRuleError(ValueError):
    """规则不合法（mode / target_kind / target 写错）——报错，不猜。"""


def approval_gate_enabled() -> bool:
    """``KERNEL_APPROVAL_ENABLED`` 的**现有**口径。

    单一真源：直接用 :class:`app.kernel.policy.ApprovalPolicy` 的 ``enabled``，
    不另写一份环境变量解析（少一处漂移）。
    """
    from app.kernel.policy import ApprovalPolicy

    return ApprovalPolicy().enabled


def _new_rule_id() -> str:
    return f"asr-{uuid.uuid4().hex[:10]}"


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    return text


def normalize_asset_type(value: Any) -> str:
    """资产类型归一（复用 ``asset_graph.coerce_asset_type`` 的别名表，不重复维护）。"""
    raw = _as_text(getattr(value, "value", value)).lower()
    if not raw:
        return ""
    try:  # 延迟导入：本模块在 policy 链上被引用，不牵连资产图
        from app.runtime.asset_graph import coerce_asset_type
    except Exception:  # pragma: no cover - 资产图不可用时退化为字面比较
        return raw
    try:
        return coerce_asset_type(raw)
    except Exception:  # 未知类型：按字面值比较，让"写错类型"退化为"不命中"而不是抛错
        return raw


# --------------------------------------------------------------------- 判定词表
@dataclass(frozen=True)
class Decision:
    """前置层的判定结果（资产级与意图级共用同一份词表）。

    ``kind``：

        allow     放行（继续走既有 policy 链 / 继续执行）
        deny      直接拒（不挂起、不打扰人）
        suspend   该交给既有 ``InterceptGate`` 挂起（资产级 ``ask`` 命中）
        wait      等待（意图级 ``pause``：本意图暂停，不消耗预算）
        report    强制造收（意图级 ``force_report``）

    ``degraded=True`` 表示命中的是 ``ask`` / ``pause`` 但 ``KERNEL_APPROVAL_ENABLED=0``，
    按既有属性降级成了放行 —— 审计里要留痕，否则看起来像"拦过"。
    """

    kind: str = DECISION_ALLOW
    reason: str = ""
    rule_id: str = ""
    action: str = ""
    scope: str = ""
    target: str = ""
    policy: str = ""
    degraded: bool = False

    @property
    def allowed(self) -> bool:
        """真的可以继续（``allow`` 才算）。"""
        return self.kind == DECISION_ALLOW

    @property
    def denied(self) -> bool:
        """硬拒（不挂起、不问人）。"""
        return self.kind == DECISION_DENY

    @property
    def suspended(self) -> bool:
        """需要挂起（``suspend`` / ``wait`` / ``report`` 都不是"直接放行"）。"""
        return self.kind in (DECISION_SUSPEND, "wait", "report")

    @property
    def asking(self) -> bool:
        """资产级 ``ask`` 命中：交给既有 gate 挂起。"""
        return self.kind == DECISION_SUSPEND

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "reason": self.reason,
            "rule_id": self.rule_id,
            "action": self.action,
            "scope": self.scope,
            "target": self.target,
            "policy": self.policy,
            "degraded": self.degraded,
        }


# --------------------------------------------------------------------- 规则
@dataclass(frozen=True)
class AssetRule:
    """一条资产级规则：对"某个资产 / 某类资产 / 某个公司"整体下策略。

    ``target`` 支持直接等值匹配，也支持 ``*`` / ``?`` 通配（例如
    ``AssetRule("company", "acme*", "deny", "客户禁止扫描")``）。``expires_at`` 是
    绝对时间戳（None = 永不过期），过期后这条规则**自动不参与匹配**——回收站是
    ``remove_rule``，过期只是"到期失效"，两者都写审计。
    """

    target_kind: str
    target: str
    mode: str
    reason: str = ""
    expires_at: float | None = None
    id: str = ""
    created_at: float = 0.0
    enabled: bool = True

    def __post_init__(self) -> None:
        kind = _as_text(self.target_kind).lower()
        if kind not in TARGET_KINDS:
            raise AssetRuleError(
                f"未知 target_kind {self.target_kind!r}，合法值 {TARGET_KINDS}"
            )
        mode = _as_text(self.mode).lower()
        if mode not in MODES:
            raise AssetRuleError(f"未知 mode {self.mode!r}，合法值 {MODES}")
        if not _as_text(self.target):
            raise AssetRuleError("target 不能为空（写清命中的资产 / 类型 / 公司）")
        if self.expires_at is not None:
            try:
                float(self.expires_at)
            except (TypeError, ValueError):
                raise AssetRuleError(f"expires_at 必须是时间戳，收到 {self.expires_at!r}")

    # -- 归一化读取（构造参数大小写宽松，比较时统一） --------------------
    @property
    def kind(self) -> str:
        return _as_text(self.target_kind).lower()

    @property
    def action(self) -> str:
        return _as_text(self.mode).lower()

    @property
    def specificity(self) -> int:
        return SPECIFICITY[self.kind]

    def expired(self, now: float) -> bool:
        """到点即失效（``>=`` 与 gate 的 deadline 判定同口径）。"""
        if self.expires_at is None:
            return False
        return float(now) >= float(self.expires_at)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "target_kind": self.kind,
            "target": _as_text(self.target),
            "mode": self.action,
            "reason": self.reason,
            "enabled": bool(self.enabled),
            "expires_at": self.expires_at,
            "created_at": self.created_at,
        }


# --------------------------------------------------------------------- 资产视图
def asset_view(asset: Any) -> dict[str, Any]:
    """把"资产"摊平成可匹配的字段表。

    接受三种输入，同一套匹配逻辑：

    - ``app.runtime.asset_graph.Asset``（``ref()`` / ``host()`` 是方法，会调用）；
    - ``Mapping``（编目/接口传来的资产字典）；
    - ``str``（只有 ref 或 host 的简写）。
    """
    if isinstance(asset, str):
        text = _as_text(asset)
        return {"ref": text, "host": text, "url": text, "domain": text, "id": text}
    if isinstance(asset, Mapping):
        return {str(key): value for key, value in asset.items()}
    view: dict[str, Any] = {}
    for name in _ASSET_ATTRS:
        try:
            value = getattr(asset, name, None)
        except Exception:  # pragma: no cover - 属性取不到就当没有
            value = None
        if callable(value):  # Asset.ref() / Asset.host()
            try:
                value = value()
            except Exception:  # pragma: no cover
                value = None
        if value is None or value == "":
            continue
        view[name] = value
    return view


def _asset_targets(view: Mapping[str, Any]) -> list[str]:
    """"单个资产"维度的候选串（小写）。"""
    out: list[str] = []
    for key in _ASSET_KEYS:
        text = _as_text(view.get(key)).lower()
        if text:
            out.append(text)
    return out


def _company_targets(view: Mapping[str, Any]) -> list[str]:
    """"公司"维度的候选串（小写）：公司 id 与公司名都认。"""
    out: list[str] = []
    for key in _COMPANY_KEYS:
        text = _as_text(view.get(key)).lower()
        if text:
            out.append(text)
    return out


def _match_text(pattern: Any, candidates: Iterable[str]) -> bool:
    """等值优先，含通配符时再做 ``fnmatch``（``*`` / ``?`` / ``[a-z]``）。"""
    pat = _as_text(pattern).lower()
    if not pat:
        return False
    wildcard = any(ch in pat for ch in "*?[")
    for cand in candidates:
        if cand == pat:
            return True
        if wildcard and fnmatch.fnmatchcase(cand, pat):
            return True
    return False


def _describe(kind: str, target: Any) -> str:
    return f"{kind}={_as_text(target)}"


# --------------------------------------------------------------------- 策略
class AssetInterceptPolicy:
    """资产级规则表 + 判定 + 审计（进程内、可注入时钟与审计后端）。"""

    name = "asset_intercept"

    def __init__(
        self,
        *,
        audit: InterceptAudit | None = None,
        gate: Any = None,
        clock: Callable[[], float] | None = None,
        task_id: str = "",
        actor: str = DEFAULT_ACTOR,
        approval_enabled: bool | None = None,
    ) -> None:
        self.audit: InterceptAudit = audit if audit is not None else make_audit(None)
        self._gate = gate
        self._clock = clock
        self.task_id = _as_text(task_id)
        self.actor = _as_text(actor) or DEFAULT_ACTOR
        #: ``None`` = 每次判定都按环境变量现读（单一真源见 approval_gate_enabled）
        self._approval_enabled = approval_enabled
        self._rules: dict[str, AssetRule] = {}
        self._seq: dict[str, int] = {}
        self._seq_no = 0
        self._lock = threading.RLock()

    # ------------------------------------------------------------------ 时间
    def now(self) -> float:
        return float(self._clock()) if self._clock is not None else time.time()

    def _at(self, now: float | None) -> float:
        return self.now() if now is None else float(now)

    def _approval_on(self, explicit: bool | None) -> bool:
        if explicit is not None:
            return bool(explicit)
        if self._approval_enabled is not None:
            return bool(self._approval_enabled)
        return approval_gate_enabled()

    # ------------------------------------------------------------------ 闸门
    @property
    def gate(self):
        """既有 :class:`InterceptGate`：注入优先，否则用进程级单例（懒建）。"""
        if self._gate is not None:
            return self._gate
        from app.kernel.policy import get_intercept_gate

        return get_intercept_gate()

    # ------------------------------------------------------------------ 规则
    def add_rule(
        self,
        rule: AssetRule,
        *,
        actor: str | None = None,
        now: float | None = None,
    ) -> AssetRule:
        """登记一条规则（补 id / created_at），并写一条 ``rule_add`` 审计。"""
        stamp = self._at(now)
        prepared = rule
        if not _as_text(prepared.id):
            prepared = replace(prepared, id=_new_rule_id())
        if not prepared.created_at:
            prepared = replace(prepared, created_at=stamp)
        with self._lock:
            self._rules[prepared.id] = prepared
            self._seq_no += 1
            self._seq[prepared.id] = self._seq_no
        self._audit_rule(
            AUDIT_RULE_ADD,
            rule_id=prepared.id,
            payload=prepared.to_dict(),
            result="added",
            actor=actor,
            reason=prepared.reason or f"新增资产级规则 {prepared.id}",
            now=stamp,
        )
        return prepared

    def remove_rule(
        self,
        rule_id: str,
        *,
        actor: str | None = None,
        now: float | None = None,
        reason: str = "",
    ) -> bool:
        """删一条规则（删除也写审计；没找到同样留痕 ``not_found``）。"""
        key = _as_text(rule_id)
        with self._lock:
            rule = self._rules.pop(key, None)
            self._seq.pop(key, None)
        self._audit_rule(
            AUDIT_RULE_REMOVE,
            rule_id=key,
            payload=(rule.to_dict() if rule is not None else {"id": key}),
            result=("removed" if rule is not None else "not_found"),
            actor=actor,
            reason=reason or (f"删除资产级规则 {key}" if rule is not None
                              else f"删除不存在的规则 {key}"),
            now=now,
        )
        return rule is not None

    def list_rules(self, include_expired: bool = False) -> list[AssetRule]:
        """按"越具体越优先、同具体度最新的在前"列规则（默认滤掉已过期）。"""
        at = self.now()
        with self._lock:
            rows = list(self._rules.values())
            seq = dict(self._seq)
        if not include_expired:
            rows = [rule for rule in rows if not rule.expired(at)]
        return sorted(rows, key=lambda rule: self._sort_key(rule, seq), reverse=True)

    def get_rule(self, rule_id: str) -> AssetRule | None:
        with self._lock:
            return self._rules.get(_as_text(rule_id))

    def _sort_key(self, rule: AssetRule, seq: Mapping[str, int] | None = None) -> tuple:
        table = self._seq if seq is None else seq
        return (rule.specificity, float(rule.created_at or 0.0),
                int(table.get(rule.id, 0)))

    # ------------------------------------------------------------------ 判定
    def match(self, asset: Any, *, now: float | None = None) -> AssetRule | None:
        """命中的规则（``None`` = 没有规则管这条资产）。"""
        at = self._at(now)
        view = asset_view(asset)
        with self._lock:
            rows = list(self._rules.values())
            seq = dict(self._seq)
        alive = [
            rule for rule in rows
            if rule.enabled and not rule.expired(at) and self._matches(rule, view)
        ]
        if not alive:
            return None
        return max(alive, key=lambda rule: self._sort_key(rule, seq))

    def check(
        self,
        asset: Any,
        *,
        tool: str = "",
        actor: str | None = None,
        approval_enabled: bool | None = None,
        now: float | None = None,
    ) -> Decision:
        """资产级判定：``deny`` 直拒 / ``ask`` 交还既有 gate / ``allow`` 放行。

        没有规则命中 → 放行（``rule_id=""``），不写审计（没命中不算"命中"）。
        """
        at = self._at(now)
        view = asset_view(asset)
        rule = self.match(asset, now=at)
        if rule is None:
            return Decision(
                kind=DECISION_ALLOW,
                reason="无资产级规则命中，放行",
                target=_as_text(view.get("ref") or view.get("host") or view.get("id")),
                policy=self.name,
            )
        return self._decide(
            rule,
            view,
            tool=tool,
            actor=actor,
            approval_on=self._approval_on(approval_enabled),
            now=at,
        )

    def _matches(self, rule: AssetRule, view: Mapping[str, Any]) -> bool:
        if rule.kind == TARGET_KIND_ASSET:
            return _match_text(rule.target, _asset_targets(view))
        if rule.kind == TARGET_KIND_ASSET_TYPE:
            asset_type = normalize_asset_type(view.get("type"))
            return bool(asset_type) and asset_type == normalize_asset_type(rule.target)
        return _match_text(rule.target, _company_targets(view))

    def _decide(
        self,
        rule: AssetRule,
        view: Mapping[str, Any],
        *,
        tool: str,
        actor: str | None,
        approval_on: bool,
        now: float,
    ) -> Decision:
        target = _as_text(view.get("ref") or view.get("host") or view.get("id"))
        if rule.action == MODE_DENY:
            kind = DECISION_DENY
            head = f"资产级 deny 规则 {rule.id} 命中 {_describe(rule.kind, rule.target)}"
        elif rule.action == MODE_ASK:
            kind = DECISION_SUSPEND if approval_on else DECISION_ALLOW
            head = f"资产级 ask 规则 {rule.id} 命中 {_describe(rule.kind, rule.target)}"
        else:
            kind = DECISION_ALLOW
            head = f"资产级 allow 规则 {rule.id} 命中 {_describe(rule.kind, rule.target)}"

        degraded = rule.action == MODE_ASK and not approval_on
        reason = f"{head}：{rule.reason}" if rule.reason else head
        if degraded:
            reason += "（KERNEL_APPROVAL_ENABLED=0：ask 退化为放行）"
        elif kind == DECISION_SUSPEND:
            reason += "（交给既有 intercept_gate 挂起，等人决策）"

        decision = Decision(
            kind=kind,
            reason=reason,
            rule_id=rule.id,
            action=rule.action,
            scope=rule.kind,
            target=target,
            policy=self.name,
            degraded=degraded,
        )
        self._audit_hit(decision, rule, view, tool=tool, actor=actor, now=now)
        return decision

    # ------------------------------------------------------------------ 交接
    def handoff(
        self,
        decision: Decision,
        tool: str,
        args: Mapping[str, Any] | None = None,
        target: str = "",
        *,
        task_id: str | None = None,
        evidence_ids: Iterable[str] | None = None,
        now: float | None = None,
    ):
        """``ask`` 命中 → 交给**既有** ``InterceptGate.before_call`` 挂起。

        非 ``suspend`` 的决策返回 ``None``（拒绝不挂起、放行不用问）。挂起对象、
        三选一决策、30 分钟超时、gate 自己的审计全部仍由 gate 负责——本模块只把
        "该问人"这个结论递过去。
        """
        if decision.kind != DECISION_SUSPEND:
            return None
        return self.gate.before_call(
            tool,
            dict(args or {}),
            target or decision.target,
            evidence_ids=list(evidence_ids or ()),
            task_id=(self.task_id if task_id is None else task_id),
            now=now,
        )

    # ------------------------------------------------------------------ 审计
    def _audit_rule(
        self,
        action: str,
        *,
        rule_id: str,
        payload: Mapping[str, Any],
        result: str,
        actor: str | None = None,
        reason: str = "",
        now: float | None = None,
    ) -> None:
        self.audit.append(
            action=action,
            actor=_as_text(actor) or self.actor,
            request_id=rule_id,
            task_id=self.task_id,
            result=result,
            reason=reason,
            at=self._at(now),
            diff={"rule": dict(payload)},
        )

    def _audit_hit(
        self,
        decision: Decision,
        rule: AssetRule,
        view: Mapping[str, Any],
        *,
        tool: str,
        actor: str | None,
        now: float,
    ) -> None:
        self.audit.append(
            action=AUDIT_RULE_HIT,
            actor=_as_text(actor) or self.actor,
            request_id=rule.id,
            task_id=self.task_id,
            tool=_as_text(tool),
            target=decision.target,
            result=decision.kind,
            reason=decision.reason,
            at=now,
            diff={"rule": rule.to_dict()},
            args_before={
                "target_kind": rule.kind,
                "target": _as_text(rule.target),
                "mode": rule.action,
                "asset": {key: view.get(key) for key in _ASSET_KEYS if view.get(key)},
                "kind": decision.kind,
                "degraded": decision.degraded,
            },
        )

    # ------------------------------------------------------------------ 查询
    def history(self, **filters: Any) -> list[dict[str, Any]]:
        """审计查询透传（与 gate.history 同一形状）。"""
        return [record.to_dict() for record in self.audit.query(**filters)]

    def close(self) -> None:
        self.audit.close()


def install_asset_intercept(**kwargs: Any) -> AssetInterceptPolicy:
    """构造默认资产级策略（编排器/测试接线用）。"""
    return AssetInterceptPolicy(**kwargs)


__all__ = [
    "MODE_ALLOW",
    "MODE_ASK",
    "MODE_DENY",
    "MODES",
    "AUDIT_RULE_ADD",
    "AUDIT_RULE_HIT",
    "AUDIT_RULE_REMOVE",
    "AssetInterceptPolicy",
    "AssetRule",
    "AssetRuleError",
    "DEFAULT_ACTOR",
    "DECISION_ALLOW",
    "DECISION_DENY",
    "DECISION_KINDS",
    "DECISION_SUSPEND",
    "Decision",
    "RULE_ACTIONS",
    "SPECIFICITY",
    "TARGET_KINDS",
    "TARGET_KIND_ASSET",
    "TARGET_KIND_ASSET_TYPE",
    "TARGET_KIND_COMPANY",
    "approval_gate_enabled",
    "asset_view",
    "install_asset_intercept",
    "normalize_asset_type",
]
