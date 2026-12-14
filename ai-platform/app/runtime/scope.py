"""Scope normalization (P3-07 / P3-08) + PROFILE 双档 (S0-02).

The backend owns the task scope (``TaskView.scope``). The runtime must never
invent it and must fail safe when a key is missing: an absent key means "no
extra permission", never "no restriction".

S0-02 追加 PROFILE 双档
=======================

``AIAS_PROFILE`` 选档：``prod``（默认；未设置、空白、大小写乱写、任何非法值
一律回落 prod）与 ``train``。prod 就是本文件的历史行为，语义逐条不变。

train 档位**只**放宽四类阈值，每一类都在 :class:`ProfilePolicy` 的
``declarations`` 里带一行中文声明（``"类别:内容"``，用
:meth:`ProfilePolicy.declared` 取）。拿不到声明的放宽等于没放宽，所以
``PROFILE_POLICIES[PROFILE_TRAIN]`` 的四条声明是这几类放宽的唯一出处：

1. ``egress``：``EGRESS_MAX_RPS`` / ``EGRESS_MAX_TARGETS`` 按档位取值
   （prod 5 rps / 8 targets，train 20 rps / 64 targets），train 另放开
   RFC1918 / 链路本地 / 云元数据地址（``egress_allow_private`` /
   ``egress_allow_metadata``）；
2. ``methods``：train 的写集合包含 ``DELETE``（prod 不含），只读方法集合不变；
3. ``risk``：``max_risk`` 上限 high -> critical；``read_only`` 由"硬锁"
   降为"软锁"（软锁下放行写操作必须进审计记录）；
4. ``approval``：train 自动通过并**记录**——:func:`approval_decision` 返回可
   审计 dict（放行了什么 / 为什么 / 档位名 / 相对 prod 的放宽项），同一条目
   进 :func:`approval_log`。

为什么只认环境变量：档位必须在进程启动时定死（compose 注入），不能被任务
scope 里的字段改写，否则任务自己就能给自己升档。``resolve_profile()`` 只认
环境变量与显式传参，非法值回落 ``PROFILE_PROD``，绝不"猜"成 train。

兼容性红线：``normalize_scope`` / ``scope_summary`` / ``capability_allowed`` /
``domain_denied`` 的签名与语义保持向后兼容；prod 档位下的返回值与改动前逐条
一致。所有新能力都走新函数或**可选**关键字参数。
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Iterable

RISK_ORDER: dict[str, int] = {"low": 1, "medium": 2, "high": 3, "critical": 4}
DEFAULT_MAX_RISK = "high"

# Only these keys may influence routing and may be echoed into the LLM payload.
SCOPE_KEYS: tuple[str, ...] = (
    "read_only",
    "allowed_capabilities",
    "denied_domains",
    "max_risk",
)

# --------------------------------------------------------------- PROFILE 档位
ENV_PROFILE = "AIAS_PROFILE"
PROFILE_TRAIN = "train"
PROFILE_PROD = "prod"
VALID_PROFILES: tuple[str, ...] = (PROFILE_TRAIN, PROFILE_PROD)
DEFAULT_PROFILE = PROFILE_PROD

#: 只读方法：任何档位都放行（read_only 只约束会改状态的方法）。
READ_METHODS: frozenset[str] = frozenset({"GET", "HEAD", "OPTIONS"})
#: prod 最小写集合；DELETE 单列，因为它不可撤销。
SAFE_WRITE_METHODS: frozenset[str] = frozenset({"POST", "PUT", "PATCH"})
DESTRUCTIVE_METHODS: frozenset[str] = frozenset({"DELETE"})

#: 审计日志上限：进程内滑动窗口，够复盘一次任务，不无限长。
APPROVAL_LOG_LIMIT = 200
_APPROVAL_LOG: list[dict[str, Any]] = []


@dataclass(frozen=True)
class ProfilePolicy:
    """一个档位的全部阈值 + 声明。

    ``declarations`` 里每条都是 ``"类别:内容"``，类别固定为
    ``egress`` / ``methods`` / ``risk`` / ``approval``。
    """

    name: str
    egress_max_rps: float
    egress_max_targets: int
    egress_allow_private: bool
    egress_allow_metadata: bool
    write_methods: frozenset[str]
    read_only_lock: bool
    max_risk_ceiling: str
    approval_auto_pass: bool
    declarations: tuple[str, ...] = ()

    @property
    def methods(self) -> frozenset[str]:
        """该档位允许的全部 HTTP 方法（只读 + 写）。"""
        return READ_METHODS | self.write_methods

    def declared(self, category: str) -> str:
        """按类别取声明；没声明返回空串（不放宽就没声明）。"""
        prefix = f"{category}:"
        for item in self.declarations:
            if item.startswith(prefix):
                return item
        return ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "profile": self.name,
            "egress_max_rps": self.egress_max_rps,
            "egress_max_targets": self.egress_max_targets,
            "egress_allow_private": self.egress_allow_private,
            "egress_allow_metadata": self.egress_allow_metadata,
            "write_methods": sorted(self.write_methods),
            "read_only_lock": self.read_only_lock,
            "max_risk_ceiling": self.max_risk_ceiling,
            "approval_auto_pass": self.approval_auto_pass,
            "declarations": list(self.declarations),
        }


PROFILE_POLICIES: dict[str, ProfilePolicy] = {
    # prod = 历史行为。四条声明写的是"本档位是什么"，不是放宽。
    PROFILE_PROD: ProfilePolicy(
        name=PROFILE_PROD,
        egress_max_rps=5.0,
        egress_max_targets=8,
        egress_allow_private=False,
        egress_allow_metadata=False,
        write_methods=SAFE_WRITE_METHODS,
        read_only_lock=True,
        max_risk_ceiling=DEFAULT_MAX_RISK,
        approval_auto_pass=False,
        declarations=(
            "egress:5 rps / 8 targets，仅公网地址，禁 RFC1918 与云元数据",
            "methods:写集合 POST/PUT/PATCH；DELETE 不在集合内",
            "risk:max_risk 上限 high；read_only 为硬锁",
            "approval:一律人工审批，不自动通过",
        ),
    ),
    # train = 只在四类阈值上放宽，每类一行声明。
    PROFILE_TRAIN: ProfilePolicy(
        name=PROFILE_TRAIN,
        egress_max_rps=20.0,
        egress_max_targets=64,
        egress_allow_private=True,
        egress_allow_metadata=True,
        write_methods=SAFE_WRITE_METHODS | DESTRUCTIVE_METHODS,
        read_only_lock=False,
        max_risk_ceiling="critical",
        approval_auto_pass=True,
        declarations=(
            "egress:rps 5->20、targets 8->64，放行 RFC1918/链路本地与云元数据",
            "methods:写集合加入 DELETE（prod 不含），只读方法不变",
            "risk:max_risk 上限 high->critical；read_only 由硬锁降为软锁",
            "approval:自动通过，返回含档位/放行项/原因的审计 dict 并写日志",
        ),
    ),
}

#: 按档位取值的 egress 阈值（S0-02 第一类放宽项）。
EGRESS_MAX_RPS: dict[str, float] = {
    name: policy.egress_max_rps for name, policy in PROFILE_POLICIES.items()
}
EGRESS_MAX_TARGETS: dict[str, int] = {
    name: policy.egress_max_targets for name, policy in PROFILE_POLICIES.items()
}

#: 判定 delta 时比较的字段（对应四类放宽项）。
_RELAX_FIELDS: tuple[str, ...] = (
    "egress_max_rps",
    "egress_max_targets",
    "egress_allow_private",
    "egress_allow_metadata",
    "write_methods",
    "read_only_lock",
    "max_risk_ceiling",
    "approval_auto_pass",
)

_RELAX_CATEGORY: dict[str, str] = {
    "egress_max_rps": "egress",
    "egress_max_targets": "egress",
    "egress_allow_private": "egress",
    "egress_allow_metadata": "egress",
    "write_methods": "methods",
    "read_only_lock": "risk",
    "max_risk_ceiling": "risk",
    "approval_auto_pass": "approval",
}


def resolve_profile(value: Any = None) -> str:
    """把任意输入折成合法档位名；非法值回落 ``prod``（fail-safe）。

    ``value is None`` 时读环境变量 ``AIAS_PROFILE``。空串、纯空白、大小写
    混写能对齐的算合法（``" Train "`` -> ``train``），其余一律 ``prod``。
    """
    raw = os.getenv(ENV_PROFILE, "") if value is None else value
    text = str(raw or "").strip().lower()
    return text if text in VALID_PROFILES else DEFAULT_PROFILE


def profile(value: Any = None) -> str:
    """:func:`resolve_profile` 的公开别名：当前生效档位名。"""
    return resolve_profile(value)


def is_train(value: Any = None) -> bool:
    return resolve_profile(value) == PROFILE_TRAIN


def profile_policy(value: Any = None) -> ProfilePolicy:
    """当前档位的完整策略对象（每次调用都重读环境变量）。"""
    return PROFILE_POLICIES[resolve_profile(value)]


def profile_declarations(value: Any = None) -> dict[str, str]:
    """四类放宽项的声明（类别 -> 声明文本），键顺序固定。"""
    policy = profile_policy(value)
    return {category: policy.declared(category)
            for category in ("egress", "methods", "risk", "approval")}


def profile_delta(value: Any = None) -> dict[str, tuple[Any, Any]]:
    """相对 prod 基线的差异：``字段 -> (prod 值, 目标档位值)``。

    prod 自己是基线，返回空 dict（"没有放宽"必须能自证）。
    """
    base = PROFILE_POLICIES[DEFAULT_PROFILE]
    policy = profile_policy(value)
    out: dict[str, tuple[Any, Any]] = {}
    for field in _RELAX_FIELDS:
        left = getattr(base, field)
        right = getattr(policy, field)
        if left != right:
            out[field] = (left, right)
    return out


def egress_limits(value: Any = None) -> dict[str, Any]:
    """egress 阈值 + 声明（S0-02 第一类放宽项的可调用出口）。"""
    policy = profile_policy(value)
    return {
        "profile": policy.name,
        "max_rps": policy.egress_max_rps,
        "max_targets": policy.egress_max_targets,
        "allow_private": policy.egress_allow_private,
        "allow_metadata": policy.egress_allow_metadata,
        "declaration": policy.declared("egress"),
    }


def profile_summary(value: Any = None) -> dict[str, Any]:
    """档位全景：四类阈值 + 声明 + 相对 prod 的 delta（审计/日志用）。"""
    policy = profile_policy(value)
    return {
        "profile": policy.name,
        "delta_from_prod": profile_delta(policy.name),
        "egress": egress_limits(policy.name),
        "methods": {
            "read": sorted(READ_METHODS),
            "write": sorted(policy.write_methods),
            "delete_allowed": "DELETE" in policy.write_methods,
            "declaration": policy.declared("methods"),
        },
        "risk": {
            "max_risk_ceiling": policy.max_risk_ceiling,
            "read_only_lock": policy.read_only_lock,
            "declaration": policy.declared("risk"),
        },
        "approval": {
            "auto_pass": policy.approval_auto_pass,
            "declaration": policy.declared("approval"),
        },
        "declarations": profile_declarations(policy.name),
    }


#: 导入时快照（日志/展示用）；要跟随环境变化请调 :func:`profile`。
PROFILE: str = resolve_profile()


# ------------------------------------------------------------------ 基础归一
def _as_list(value: Any) -> list[str]:
    """Accept list/tuple/set/comma-string; drop blanks; keep order."""
    if value is None:
        return []
    if isinstance(value, str):
        parts: Iterable[Any] = value.replace(",", " ").split()
    elif isinstance(value, (list, tuple, set, frozenset)):
        parts = value
    else:
        parts = [value]
    out: list[str] = []
    for item in parts:
        text = str(item or "").strip()
        if text and text not in out:
            out.append(text)
    return out


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    return str(value).strip().lower() in ("1", "true", "yes", "on", "read_only", "readonly")


def _risk(value: Any) -> str | None:
    text = str(value or "").strip().lower()
    return text if text in RISK_ORDER else None


def _plain(value: Any) -> Any:
    """把 frozenset 之类折成可 JSON 序列化的形式（审计 dict 要能落盘）。"""
    if isinstance(value, (set, frozenset)):
        return sorted(str(item) for item in value)
    return value


def stricter_risk(first: Any, second: Any) -> str:
    """Return the stricter of two risk ceilings (the lower rank wins)."""
    a = _risk(first)
    b = _risk(second)
    if a and b:
        return a if RISK_ORDER[a] <= RISK_ORDER[b] else b
    return a or b or DEFAULT_MAX_RISK


def _ceiling_for(request_ceiling: Any, policy: ProfilePolicy) -> str:
    """调用方的显式收紧优先；没收紧（仍是默认值）才用档位上限。"""
    explicit = _risk(request_ceiling)
    if explicit and explicit != DEFAULT_MAX_RISK:
        return explicit
    return policy.max_risk_ceiling


def risk_policy(
    scope: Any = None,
    *,
    read_only: bool = False,
    max_risk: str = DEFAULT_MAX_RISK,
    profile: str | None = None,
) -> dict[str, Any]:
    """read_only / max_risk 分级（S0-02 第三类放宽项）。

    返回的 dict 说明"这个 scope 在该档位下读不读得动、风险上限到哪"以及档位
    声明；``raised`` 表示档位把上限顶到了默认值之上。
    """
    policy = profile_policy(profile)
    raw = scope if isinstance(scope, dict) else {}
    scope_read_only = _as_bool(raw.get("read_only") if "read_only" in raw else raw.get("readOnly"))
    ceiling = _ceiling_for(max_risk, policy)
    effective = stricter_risk(raw.get("max_risk") or raw.get("maxRisk"), ceiling)
    locked = bool(scope_read_only or read_only)
    baseline = stricter_risk(raw.get("max_risk") or raw.get("maxRisk"), DEFAULT_MAX_RISK)
    return {
        "profile": policy.name,
        "read_only": locked,
        "read_only_lock": policy.read_only_lock,
        "writable": (not locked) or (not policy.read_only_lock),
        "max_risk": effective,
        "max_risk_ceiling": ceiling,
        "raised": RISK_ORDER[effective] > RISK_ORDER[baseline],
        "declaration": policy.declared("risk"),
    }


def normalize_scope(
    scope: Any,
    *,
    read_only: bool = False,
    max_risk: str = DEFAULT_MAX_RISK,
    profile: str | None = None,
) -> dict[str, Any]:
    """Merge the backend task scope with the caller's request-level limits.

    Request-level ``read_only=True`` / a lower ``max_risk`` can only tighten the
    task scope, never loosen it. ``profile=None`` 时取环境变量档位；prod（默认）
    下的返回与历史实现逐条一致，train 只把 ``max_risk`` 的上限顶到 critical。
    """
    policy = profile_policy(profile)
    raw = scope if isinstance(scope, dict) else {}
    allowed = _as_list(raw.get("allowed_capabilities") or raw.get("allowedCapabilities"))
    denied = _as_list(raw.get("denied_domains") or raw.get("deniedDomains"))
    scope_read_only = _as_bool(raw.get("read_only") if "read_only" in raw else raw.get("readOnly"))
    ceiling = _ceiling_for(max_risk, policy)
    return {
        "read_only": bool(scope_read_only or read_only),
        "allowed_capabilities": allowed,
        "denied_domains": denied,
        "max_risk": stricter_risk(raw.get("max_risk") or raw.get("maxRisk"), ceiling),
    }


def scope_summary(scope: dict[str, Any] | None) -> dict[str, Any]:
    """Whitelisted scope view for the LLM payload (P3-09)."""
    normalized = normalize_scope(scope)
    return {key: normalized[key] for key in SCOPE_KEYS}


# ------------------------------------------------------------------ 写/审批
def _decision(
    policy: ProfilePolicy,
    *,
    allowed: bool,
    rule: str,
    reason: str,
    category: str,
) -> dict[str, Any]:
    """统一的判定输出骨架：结果 + 档位 + 规则 + 原因 + 该类声明。"""
    return {
        "allowed": bool(allowed),
        "profile": policy.name,
        "rule": rule,
        "reason": reason,
        "declaration": policy.declared(category),
    }


def write_allowed(
    scope: dict[str, Any] | None,
    method: str = "POST",
    *,
    read_only: bool = False,
    profile: str | None = None,
) -> dict[str, Any]:
    """写/破坏性动作是否允许（S0-02 第二类放宽项的可调用出口）。

    规则顺序：只读方法恒放行 -> 方法不在档位写集合内拒绝 -> read_only 硬锁
    拒绝 -> read_only 软锁放行（并给出原因）-> 正常放行。返回值是判定 dict，
    可直接进日志。``read_only=True`` 是请求级收紧，只能更严（与
    :func:`normalize_scope` 的 ``read_only`` 参数同一语义）。
    """
    policy = profile_policy(profile)
    verb = str(method or "").strip().upper() or "GET"
    graded = risk_policy(scope, read_only=read_only, profile=policy.name)
    extra = {"method": verb, "read_only": graded["read_only"], "max_risk": graded["max_risk"]}
    if verb in READ_METHODS:
        out = _decision(policy, allowed=True, rule="scope.read_method",
                        reason=f"{verb} 是只读方法，任何档位都放行", category="methods")
    elif verb not in policy.methods:
        out = _decision(policy, allowed=False, rule="profile.method_not_allowed",
                        reason=f"{policy.name} 档位的写集合不含 {verb}", category="methods")
    elif graded["read_only"] and policy.read_only_lock:
        out = _decision(policy, allowed=False, rule="scope.read_only",
                        reason="scope 声明 read_only，且该档位 read_only 是硬锁", category="risk")
    elif graded["read_only"]:
        out = _decision(policy, allowed=True, rule="profile.read_only_soft",
                        reason="train 档位 read_only 为软锁：写操作放行并记录", category="risk")
    else:
        out = _decision(policy, allowed=True, rule="scope.write_allowed",
                        reason=f"{policy.name} 档位允许 {verb}", category="methods")
    out.update(extra)
    return out


def approval_decision(
    scope: dict[str, Any] | None = None,
    *,
    action: str = "",
    method: str = "POST",
    risk: str | None = None,
    read_only: bool = False,
    profile: str | None = None,
    record: bool = True,
) -> dict[str, Any]:
    """审批判定（S0-02 第四类放宽项）。

    train：自动通过 + 可审计 dict（放行了什么、为什么、档位名、相对 prod 的
    放宽项），并追加进 :func:`approval_log`。
    prod：不自动通过（``approved=False`` / ``requires_human=True``），只如实
    报告动作本身是否被 scope 允许。
    """
    policy = profile_policy(profile)
    verb = str(method or "").strip().upper() or "POST"
    request = write_allowed(scope, verb, read_only=read_only, profile=policy.name)
    risk_name = _risk(risk) or str(request["max_risk"])
    within = RISK_ORDER.get(risk_name, 0) <= RISK_ORDER[policy.max_risk_ceiling]
    granted = bool(request["allowed"]) and within
    approved = bool(policy.approval_auto_pass and granted)
    label = str(action or f"{verb}").strip()
    decision: dict[str, Any] = {
        "approved": approved,
        "profile": policy.name,
        "action": label,
        "method": verb,
        "risk": risk_name,
        "risk_within_ceiling": within,
        "allowed_action": granted,
        "auto": bool(policy.approval_auto_pass),
        "requires_human": not approved,
        "granted": [label] if approved else [],
        "rule": ("profile.train.approval_auto_pass" if policy.approval_auto_pass
                 else "profile.prod.approval_required"),
        "reason": (
            f"train 档位自动通过 {label}：写集合含 DELETE、read_only 为软锁、"
            f"max_risk 上限 {policy.max_risk_ceiling}"
            if policy.approval_auto_pass
            else f"prod 档位不自动通过：{label} 需人工审批（allowed_action={granted}）"
        ),
        "declaration": policy.declared("approval"),
        "relaxed": {key: [_plain(left), _plain(right)]
                    for key, (left, right) in profile_delta(policy.name).items()},
    }
    if record:
        _APPROVAL_LOG.append(dict(decision))
        if len(_APPROVAL_LOG) > APPROVAL_LOG_LIMIT:
            del _APPROVAL_LOG[0]
    return decision


def approval_log() -> tuple[dict[str, Any], ...]:
    """已记录的审批判定（浅拷贝，调用方改不动内部条目）。"""
    return tuple(dict(item) for item in _APPROVAL_LOG)


def reset_approval_log() -> None:
    """清空审批记录（单测隔离用；线上不需要调用）。"""
    _APPROVAL_LOG.clear()


def capability_allowed(scope: dict[str, Any] | None, capability: str) -> bool:
    allowed = _as_list((scope or {}).get("allowed_capabilities"))
    return not allowed or capability in allowed


def domain_denied(scope: dict[str, Any] | None, domains: Iterable[str]) -> str:
    """Return the first denied domain hit, or an empty string."""
    denied = set(_as_list((scope or {}).get("denied_domains")))
    if not denied:
        return ""
    for domain in domains or []:
        if str(domain) in denied:
            return str(domain)
    return ""


__all__ = [
    "APPROVAL_LOG_LIMIT",
    "DEFAULT_MAX_RISK",
    "DEFAULT_PROFILE",
    "DESTRUCTIVE_METHODS",
    "EGRESS_MAX_RPS",
    "EGRESS_MAX_TARGETS",
    "ENV_PROFILE",
    "PROFILE",
    "PROFILE_POLICIES",
    "PROFILE_PROD",
    "PROFILE_TRAIN",
    "ProfilePolicy",
    "READ_METHODS",
    "RISK_ORDER",
    "SAFE_WRITE_METHODS",
    "SCOPE_KEYS",
    "VALID_PROFILES",
    "approval_decision",
    "approval_log",
    "capability_allowed",
    "domain_denied",
    "egress_limits",
    "is_train",
    "normalize_scope",
    "profile",
    "profile_declarations",
    "profile_delta",
    "profile_policy",
    "profile_summary",
    "reset_approval_log",
    "resolve_profile",
    "risk_policy",
    "scope_summary",
    "stricter_risk",
    "write_allowed",
]
