"""P8 知识治理：统一元数据 + 四条硬规则（trust / ttl / acl / conflict）。

为什么单独一层：
- 元数据散落在 loader（Markdown front matter）、Qdrant payload、SQLite 缓存三处，
  没有一处能回答"这条知识该不该给这个请求方看"；
- 把判定写在文档里等于没写。**判定必须挂在检索路径上**（见 ``app/kb/retriever.py``），
  本模块只提供纯函数 + 请求方上下文，方便单测穷举。

四条规则（契约见 docs/contracts/v8/P8-CONTRACT.md §2）：

    R-a  同 conflict_group 内按 trust 优先，低 trust 不得顶掉高 trust（剔除，不是降权）
    R-b  expires_at 到点不返回
    R-c  tenant / user / role 任一不匹配不返回
    R-d  同组多版本 → conflict=True + 候选清单（不静默择一）

迁移语义：读时兜底（``meta_from_payload`` 对缺失字段填默认值）+ 写时显式
（``migrate_payload`` 幂等回填）。老文档的默认值 = trust 50 / tenant public / version 1。
"""
from __future__ import annotations

import os
import re
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Iterator

__all__ = [
    "TRUST_MIN",
    "TRUST_MAX",
    "TRUST_DEFAULT",
    "TRUST_WORDS",
    "DEFAULT_TENANT",
    "PUBLIC_TENANT",
    "GOVERNANCE_KEYS",
    "KnowledgeMeta",
    "RetrievalActor",
    "GovernanceDecision",
    "Candidate",
    "normalize_trust",
    "normalize_expires",
    "normalize_tenant",
    "normalize_acl",
    "meta_from_payload",
    "meta_from_frontmatter",
    "payload_patch",
    "migrate_payload",
    "is_expired",
    "acl_allows",
    "apply_policy",
    "get_actor",
    "set_actor",
    "reset_actor",
    "acting_as",
    "actor_key",
    "default_actor",
    "current_actor",
    "require_actor",
    "resolve_actor",
    "tenant_for_engagement",
    "TenantRequired",
    "TENANT_PREFIX",
    "now_utc",
]

TRUST_MIN = 0
TRUST_MAX = 100
#: 老文档迁移后的默认信任级别（"中性"，既不被信任压制，也不能压制谁）
TRUST_DEFAULT = 50
#: 字符串信任级别的映射（契约 §1：high|medium|low → 85/50/20）
TRUST_WORDS = {
    "high": 85,
    "medium": 50,
    "low": 20,
    "critical": 95,
    "trusted": 85,
    "untrusted": 10,
}
PUBLIC_TENANT = "public"
#: 未声明租户的调用方/文档落到这里（公共知识，跨租户可见）
DEFAULT_TENANT = os.getenv("KB_DEFAULT_TENANT", PUBLIC_TENANT) or PUBLIC_TENANT
#: 任务租户前缀：task.engagement_id 非空时租户名 = "engagement:<id>"
TENANT_PREFIX = "engagement:"

#: 治理字段全集（写入 payload / front matter 都用这些名字）
GOVERNANCE_KEYS = (
    "doc_id",
    "trust_level",
    "expires_at",
    "tenant",
    "acl",
    "version",
    "conflict_group",
)

_CHUNK_SUFFIX = re.compile(r"_\d+$")
_ACL_PAIR = re.compile(r"(users|roles|tenants)\s*[:=]\s*\[?([^\]\[]*)\]?", re.I)
_ACL_SPLIT = re.compile(r"[,;|\s]+")


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


# =====================================================
# 规范化
# =====================================================


def normalize_trust(value: Any) -> int:
    """trust_level 归一化：接受 0-100 数字或 high|medium|low，越界夹紧，非法回落默认值。"""
    if isinstance(value, bool):
        return TRUST_DEFAULT
    if isinstance(value, (int, float)):
        return max(TRUST_MIN, min(TRUST_MAX, int(value)))
    if isinstance(value, str):
        text = value.strip().lower()
        if not text:
            return TRUST_DEFAULT
        if text in TRUST_WORDS:
            return TRUST_WORDS[text]
        try:
            return max(TRUST_MIN, min(TRUST_MAX, int(float(text))))
        except (TypeError, ValueError):
            return TRUST_DEFAULT
    return TRUST_DEFAULT


def _as_utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def normalize_expires(value: Any, *, now: datetime | None = None,
                      ttl_days: Any = None) -> str:
    """expires_at 归一化为 UTC ISO8601；空值返回 ""（永不过期）。

    接受：datetime、ISO8601 字符串（含 ``Z``）、日期字符串（``2020-01-01``）。
    另支持 ``ttl_days`` 相对写法（在 front matter 里更自然），换算成绝对时间。
    无法解析的非空值原样保留——判定阶段由 :func:`is_expired` fail-closed 处理。
    """
    if ttl_days not in (None, "", []):
        try:
            days = float(ttl_days)
        except (TypeError, ValueError):
            days = None
        if days is not None:
            base = _as_utc(now) if now else now_utc()
            return (base + timedelta(days=days)).isoformat(timespec="seconds")
    if value in (None, "", b""):
        return ""
    if isinstance(value, datetime):
        return _as_utc(value).isoformat(timespec="seconds")
    text = str(value).strip()
    if not text:
        return ""
    candidate = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        return _as_utc(datetime.fromisoformat(candidate)).isoformat(timespec="seconds")
    except ValueError:
        pass
    try:
        return _as_utc(datetime.strptime(text[:10], "%Y-%m-%d")).isoformat(timespec="seconds")
    except ValueError:
        return text


def normalize_tenant(value: Any) -> str:
    text = str(value or "").strip()
    return text or DEFAULT_TENANT


def _as_list(value: Any) -> list[str]:
    if value in (None, "", []):
        return []
    if isinstance(value, str):
        parts = [p for p in _ACL_SPLIT.split(value.strip().strip("[]")) if p]
        return [p.strip().strip("'\"") for p in parts if p.strip().strip("'\"")]
    if isinstance(value, (list, tuple, set)):
        out: list[str] = []
        for item in value:
            text = str(item or "").strip().strip("'\"")
            if text:
                out.append(text)
        return out
    return []


def normalize_acl(value: Any = None, *, users: Any = None, roles: Any = None,
                  tenants: Any = None) -> dict:
    """ACL 归一化为 ``{"users": [...], "roles": [...], "tenants": [...]}``。

    兼容三种写法：嵌套 dict、扁平分键（acl_users/…）、字符串
    （``roles=[a,b] users=c``）。非法形态按空列表处理（= 该维度不限制），
    是否放行由 :func:`acl_allows` fail-closed 兜底。
    """
    acl = {"users": [], "roles": [], "tenants": []}
    if isinstance(value, dict):
        for key in acl:
            acl[key] = _as_list(value.get(key))
    elif isinstance(value, str) and value.strip():
        text = value.strip()
        for dim, body in _ACL_PAIR.findall(text):
            acl[dim.lower()] = _as_list(body)
        if not any(acl.values()):
            # 只写了值没写维度的写法：按 roles 处理（最常见的误用）
            acl["roles"] = _as_list(text)
    for dim, raw in (("users", users), ("roles", roles), ("tenants", tenants)):
        if raw not in (None, "", []):
            acl[dim] = _as_list(raw)
    return acl


def _normalize_version(value: Any) -> int:
    if isinstance(value, bool):
        return 1
    try:
        version = int(value)
    except (TypeError, ValueError):
        return 1
    return version if version > 0 else 1


def _normalize_doc_id(value: Any, fallback: str = "") -> str:
    text = str(value or "").strip()
    if text:
        return text
    fallback = str(fallback or "").strip()
    if not fallback:
        return ""
    # loader 的 chunk id 形如 "<doc_id>_<index>"，迁移时剥掉分块后缀还原文档键
    stripped = _CHUNK_SUFFIX.sub("", fallback)
    return stripped or fallback


def _normalize_conflict_group(value: Any) -> str:
    if value in (None, "", []):
        return ""
    if isinstance(value, (list, tuple)):
        return ",".join(str(v).strip() for v in value if str(v).strip())
    return str(value).strip()


# =====================================================
# 元数据模型
# =====================================================


@dataclass(frozen=True)
class KnowledgeMeta:
    """一条知识的治理元数据（不可变；改动只走 dataclass.replace）。"""

    doc_id: str = ""
    source: str = ""
    trust_level: int = TRUST_DEFAULT
    expires_at: str = ""
    tenant: str = DEFAULT_TENANT
    acl: dict = field(default_factory=lambda: {"users": [], "roles": [], "tenants": []})
    version: int = 1
    conflict_group: str = ""

    # ---------------- 序列化 ----------------

    def as_payload(self) -> dict:
        """Qdrant payload / dict 文档用的扁平 + 嵌套 ACL 表示。"""
        return {
            "doc_id": self.doc_id,
            "trust_level": self.trust_level,
            "expires_at": self.expires_at,
            "tenant": self.tenant,
            "acl": {
                "users": list(self.acl.get("users") or []),
                "roles": list(self.acl.get("roles") or []),
                "tenants": list(self.acl.get("tenants") or []),
            },
            "version": self.version,
            "conflict_group": self.conflict_group,
        }

    def as_dict(self) -> dict:
        data = self.as_payload()
        data["source"] = self.source
        return data

    def patched(self, **changes: Any) -> "KnowledgeMeta":
        return replace(self, **changes)

    # ---------------- 读时兜底（老数据迁移） ----------------

    @classmethod
    def from_payload(cls, payload: dict | None, *, default_doc_id: str = "") -> "KnowledgeMeta":
        raw = payload or {}
        doc_id = _normalize_doc_id(raw.get("doc_id"), raw.get("chunk_id") or default_doc_id)
        acl = normalize_acl(
            raw.get("acl"),
            users=raw.get("acl_users"),
            roles=raw.get("acl_roles"),
            tenants=raw.get("acl_tenants"),
        )
        return cls(
            doc_id=doc_id,
            source=str(raw.get("source") or ""),
            trust_level=normalize_trust(raw.get("trust_level", raw.get("trust"))),
            expires_at=normalize_expires(raw.get("expires_at", raw.get("ttl"))),
            tenant=normalize_tenant(raw.get("tenant")),
            acl=acl,
            version=_normalize_version(raw.get("version")),
            conflict_group=_normalize_conflict_group(raw.get("conflict_group")),
        )

    @classmethod
    def from_frontmatter(cls, raw: dict | None, *, doc_id: str = "",
                         source: str = "") -> "KnowledgeMeta":
        """从 Markdown front matter 构造（loader 入库路径）。

        front matter 的值经过 loader 的弱 YAML 解析（标量或行内 list），
        因此 ``acl`` 既支持 ``acl: roles=[a,b]`` 字符串，也支持
        ``acl_roles: [a, b]`` 扁平分键。
        """
        data = raw or {}
        acl = normalize_acl(
            data.get("acl"),
            users=data.get("acl_users"),
            roles=data.get("acl_roles"),
            tenants=data.get("acl_tenants"),
        )
        return cls(
            doc_id=_normalize_doc_id(data.get("doc_id"), doc_id),
            source=str(data.get("source") or source or ""),
            trust_level=normalize_trust(data.get("trust_level", data.get("trust"))),
            expires_at=normalize_expires(
                data.get("expires_at") or data.get("ttl"),
                ttl_days=data.get("ttl_days"),
            ),
            tenant=normalize_tenant(data.get("tenant")),
            acl=acl,
            version=_normalize_version(data.get("version")),
            conflict_group=_normalize_conflict_group(data.get("conflict_group")),
        )


def payload_patch(meta: KnowledgeMeta) -> dict:
    """只含治理字段的 payload 补丁（不含正文/embedding 签名）。"""
    return meta.as_payload()


def migrate_payload(payload: dict | None) -> tuple[dict, bool]:
    """回填治理字段。返回 ``(payload, changed)``；幂等：已迁移的 payload 再跑 changed=False。

    只补缺失/不一致的治理键，不动正文、不动 embedding 签名、不删既有键。
    """
    raw = dict(payload or {})
    meta = KnowledgeMeta.from_payload(raw)
    patch = payload_patch(meta)
    changed = False
    for key, value in patch.items():
        if raw.get(key) != value:
            raw[key] = value
            changed = True
    return raw, changed


# =====================================================
# 请求方（租户 / 用户 / 角色）
# =====================================================


@dataclass(frozen=True)
class RetrievalActor:
    """检索请求方身份。

    P14（多租户）后语义变化：本对象**只能由真实来源构造**（HTTP 头里的
    ``X-Tenant`` / ``X-Roles``，或已绑定 task 的交战 id），不再有"没身份就用
    public"的隐式兜底——没身份请用 :func:`require_actor` 触发 fail-closed。
    """

    tenant: str = DEFAULT_TENANT
    user_id: str = ""
    roles: tuple[str, ...] = ()

    def as_dict(self) -> dict:
        return {"tenant": self.tenant, "user_id": self.user_id, "roles": list(self.roles)}

    def cache_key(self) -> str:
        return f"{self.tenant}|{self.user_id}|{','.join(sorted(self.roles))}"


class TenantRequired(RuntimeError):
    """没有租户身份却走到了检索/机制查询路径（fail-closed，不降级成 public）。

    ``error`` 固定为 ``tenant_required``：HTTP 层据此返回 400，工具层据此返回
    ``{"ok": false, "error": "tenant_required", ...}``，两处口径一致。
    """

    error = "tenant_required"

    def __init__(self, reason: str = "", *, purpose: str = "") -> None:
        self.reason = reason or "missing_actor"
        self.purpose = purpose or ""
        detail = self.reason if not self.purpose else f"{self.reason} (purpose={self.purpose})"
        super().__init__(f"tenant_required: {detail}")

    def as_dict(self) -> dict:
        return {"ok": False, "error": self.error, "reason": self.reason}


def tenant_for_engagement(engagement_id: Any) -> str:
    """交战 id → 租户名；None/空/非法一律 public（"无交战的任务"是合法公共租户）。"""
    if engagement_id is None:
        return PUBLIC_TENANT
    text = str(engagement_id).strip()
    if not text:
        return PUBLIC_TENANT
    try:
        number = int(float(text))
    except (TypeError, ValueError):
        return PUBLIC_TENANT
    if number <= 0:
        return PUBLIC_TENANT
    return f"{TENANT_PREFIX}{number}"


def parse_roles(value: Any) -> tuple[str, ...]:
    """角色头/参数归一化：接受 "a,b"、["a","b"]、None；去空去重且保序。"""
    if value in (None, "", [], ()):
        return ()
    if isinstance(value, str):
        parts = [p.strip() for p in value.split(",")]
    elif isinstance(value, (list, tuple, set)):
        parts = [str(p or "").strip() for p in value]
    else:
        parts = [str(value).strip()]
    out: list[str] = []
    for part in parts:
        if part and part not in out:
            out.append(part)
    return tuple(out)


def resolve_actor(*, tenant: str = "", user_id: str = "", roles: Any = None,
                  engagement_id: Any = None) -> "RetrievalActor | None":
    """按优先级构造请求方：显式 tenant > task 的交战 → None（= 无身份）。

    注意：**没有第三档**。既没有 tenant 也没有 engagement 时返回 ``None``，
    由调用方走 :func:`require_actor` 的 fail-closed 分支，绝不返回 public。
    """
    text = str(tenant or "").strip()
    if text:
        return RetrievalActor(
            tenant=text,
            user_id=str(user_id or "").strip(),
            roles=parse_roles(roles),
        )
    if engagement_id not in (None, "", 0, "0"):
        return RetrievalActor(
            tenant=tenant_for_engagement(engagement_id),
            user_id=str(user_id or "").strip(),
            roles=parse_roles(roles),
        )
    return None


def default_actor() -> RetrievalActor:
    """显式 public 身份（只给"确实以公共身份运行"的脚本/单测用，检索路径不用它兜底）。"""
    return RetrievalActor(tenant=DEFAULT_TENANT, user_id="", roles=())


_actor: ContextVar[RetrievalActor | None] = ContextVar("sx_kb_actor", default=None)


def set_actor(actor: RetrievalActor | None):
    return _actor.set(actor)


def reset_actor(token) -> None:
    _actor.reset(token)


def current_actor() -> RetrievalActor | None:
    """当前上下文里的请求方；未设置时返回 None（**不**返回 public）。"""
    return _actor.get()


def require_actor(*, purpose: str = "") -> RetrievalActor:
    """取请求方；没有就抛 :class:`TenantRequired`（检索/机制查询的唯一入口）。"""
    who = _actor.get()
    if who is None:
        raise TenantRequired("missing_actor", purpose=purpose)
    return who


def get_actor() -> RetrievalActor:
    """兼容旧签名：语义等同 :func:`require_actor`（无身份不再静默降级 public）。"""
    return require_actor(purpose="get_actor")


@contextmanager
def acting_as(actor: RetrievalActor | None) -> Iterator[RetrievalActor | None]:
    """以指定身份检索：``with acting_as(actor): ...``。

    ``actor=None`` 是允许的（用于复现"无 actor"场景）；此时块内
    :func:`require_actor` 会抛 :class:`TenantRequired`。
    """
    token = set_actor(actor)
    try:
        yield _actor.get()
    finally:
        reset_actor(token)


def actor_key(actor: RetrievalActor | None = None) -> str:
    """缓存键：必须带身份，否则同 query 跨租户会串味。无身份 → 抛（fail-closed）。"""
    who = actor if actor is not None else require_actor(purpose="actor_key")
    return who.cache_key()


# =====================================================
# 单条判定
# =====================================================


def is_expired(meta: KnowledgeMeta, now: datetime | None = None) -> bool:
    """R-b：expires_at 到点 → True。空 = 无 TTL；解析失败 fail-closed（按过期处理）。"""
    raw = (meta.expires_at or "").strip()
    if not raw:
        return False
    candidate = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
    try:
        expires = datetime.fromisoformat(candidate)
    except ValueError:
        try:
            expires = datetime.strptime(raw[:10], "%Y-%m-%d")
        except ValueError:
            return True
    if now is None:
        return _as_utc(expires) <= now_utc()
    return _as_utc(expires) <= _as_utc(now)


def acl_allows(meta: KnowledgeMeta, actor: RetrievalActor | None = None) -> bool:
    """R-c：租户 + ACL 三维判定（AND 语义，空列表 = 该维度不限制）。"""
    who = actor or get_actor()
    doc_tenant = (meta.tenant or "").strip()
    # 1) 租户：public 对所有租户可见；其余必须精确匹配
    if doc_tenant and doc_tenant != PUBLIC_TENANT and doc_tenant != who.tenant:
        return False
    acl = meta.acl if isinstance(meta.acl, dict) else {}
    tenants = acl.get("tenants") or []
    if tenants and who.tenant not in tenants:
        return False
    users = acl.get("users") or []
    if users and who.user_id not in users:
        return False
    roles = acl.get("roles") or []
    if roles and not (set(roles) & set(who.roles or ())):
        return False
    return True


# =====================================================
# 批量判定（检索路径用）
# =====================================================


@dataclass
class Candidate:
    """一条候选知识（key 由检索器给定，通常 ``id:<chunk_id>``）。"""

    key: str
    meta: KnowledgeMeta
    score: float = 0.0
    title: str = ""
    snippet: str = ""

    def as_candidate_dict(self) -> dict:
        return {
            "doc_id": self.meta.doc_id,
            "version": self.meta.version,
            "trust_level": self.meta.trust_level,
            "source": self.meta.source,
            "title": self.title,
            "snippet": self.snippet,
        }


@dataclass
class GovernanceDecision:
    """一次检索的治理结论（调用方可直接序列化进 API/证据）。"""

    kept: list[str] = field(default_factory=list)
    dropped: list[dict] = field(default_factory=list)
    conflict: bool = False
    conflicts: dict[str, list[dict]] = field(default_factory=dict)
    #: key -> 同组其它版本（给 Hit.alternatives 用）
    alternatives: dict[str, list[dict]] = field(default_factory=dict)
    actor: dict = field(default_factory=dict)

    def dropped_reasons(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for item in self.dropped:
            reason = str(item.get("reason") or "?")
            counts[reason] = counts.get(reason, 0) + 1
        return counts

    def as_dict(self) -> dict:
        return {
            "actor": dict(self.actor),
            "kept": list(self.kept),
            "dropped": list(self.dropped),
            "dropped_reasons": self.dropped_reasons(),
            "conflict": self.conflict,
            "conflicts": {k: list(v) for k, v in self.conflicts.items()},
        }


def apply_policy(candidates: Iterable[Candidate], actor: RetrievalActor | None = None,
                 now: datetime | None = None) -> GovernanceDecision:
    """对候选集执行 R-b → R-c → R-a → R-d，返回保留集合与冲突结论。

    顺序固定：先删过期/越权（便宜且不可挽救），再按 trust 压制，最后才判定冲突。
    """
    who = actor or get_actor()
    moment = now or now_utc()
    items = list(candidates or [])
    decision = GovernanceDecision(actor=who.as_dict())

    survived: list[Candidate] = []
    for item in items:
        if is_expired(item.meta, moment):
            decision.dropped.append({
                "key": item.key,
                "doc_id": item.meta.doc_id,
                "reason": "expired",
                "expires_at": item.meta.expires_at,
            })
            continue
        if not acl_allows(item.meta, who):
            decision.dropped.append({
                "key": item.key,
                "doc_id": item.meta.doc_id,
                "reason": "acl",
                "tenant": item.meta.tenant,
                "acl": item.meta.acl,
            })
            continue
        survived.append(item)

    # R-a：同 conflict_group 内按 trust 压制（严格小于胜出者即剔除）
    grouped: dict[str, list[Candidate]] = {}
    for item in survived:
        group = item.meta.conflict_group
        if group:
            grouped.setdefault(group, []).append(item)
    suppressed: set[str] = set()
    for group, members in grouped.items():
        top = max(member.meta.trust_level for member in members)
        for member in members:
            if member.meta.trust_level < top:
                suppressed.add(member.key)
                decision.dropped.append({
                    "key": member.key,
                    "doc_id": member.meta.doc_id,
                    "reason": "low_trust",
                    "trust_level": member.meta.trust_level,
                    "winner_trust": top,
                    "conflict_group": group,
                })
    kept = [item for item in survived if item.key not in suppressed]
    decision.kept = [item.key for item in kept]

    # R-d：同组多版本 → 显式冲突（不静默择一）
    kept_groups: dict[str, list[Candidate]] = {}
    for item in kept:
        group = item.meta.conflict_group
        if group:
            kept_groups.setdefault(group, []).append(item)
    for group, members in kept_groups.items():
        versions = {member.meta.version for member in members}
        if len(members) < 2 or len(versions) < 2:
            continue
        decision.conflict = True
        listing = [member.as_candidate_dict() for member in members]
        decision.conflicts[group] = listing
        for member in members:
            decision.alternatives[member.key] = [
                other for other in listing if other["doc_id"] != member.meta.doc_id
                or other["version"] != member.meta.version
            ]
    return decision
