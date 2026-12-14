"""S8-01 通知域模型：事件、渠道配置、投递状态机、失败重试策略。

语义来源：``docs/PROMPT-FINAL-2026-12-14.md`` §8.5，对齐 ARTEX ``notify/``（2124 行）
与 ``server/notify_api``（485 行）。ARTEX 用 Go + Postgres 两张表（notify_event /
notify_delivery）实现「事件扇出 → 逐渠道投递 → 租约占位 → 指数退避 → 死信」，
本模块把同一套字段与状态机压成与数据库列**一一对应**的 dataclass：
``to_record()`` / ``from_record()`` 就是表的行结构，两个 store（内存 / SQLite）
共用同一份序列化，行为才可能真正一致。

本模块只放纯数据与纯函数：不联网、不落盘、不读时钟以外的环境。
投递状态机（重要，别改顺序）：

    queued ──claim(租约)──> leased ──send ok──> sent            (终态)
      ↑                        │
      │                        ├──send 可重试失败且未耗尽──> failed ──(退避到点)──┐
      │                        │                                                 │
      │                        └──send 不可重试 / 重试耗尽──> dead_letter (终态)  │
      └────────────────────────────── claim 接受 queued 与 failed ───────────────┘

``failed`` 是「已记一次失败、正在退避」的可再出队状态，``dead_letter`` 是终态；
``queued`` 与 ``failed`` 一起构成 claim 的可见集合，这样一次失败不会被悄悄丢掉。
``leased`` 不是终态：进程崩在这里，租约到期后 ``requeue_expired`` 把它放回 queued
（attempts 保留，所以「崩溃重投」不会变成无限循环）。
"""

from __future__ import annotations

import hashlib
import json
import time
import uuid
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Any, Mapping


# --------------------------------------------------------------------------- 错误


class NotifyError(RuntimeError):
    """通知链路的基类异常：配置错、模板错、投递不可用都从这里派生。"""


class ConfigError(NotifyError):
    """渠道配置不合法（缺目标地址、缺收件人、协议不支持……）。

    这类错误是**永久失败**：重试一百次也不会自愈，所以渠道在 send 之前就要抛。
    """


# ----------------------------------------------------------------------- 事件类型


class NotifyKind(str, Enum):
    """事件类型。值直接进数据库、进模板变量、进 URL，故全部为小写下划线。"""

    TASK_STARTED = "task_started"
    TASK_FINISHED = "task_finished"
    TASK_FAILED = "task_failed"
    FINDING_CREATED = "finding_created"
    APPROVAL_REQUESTED = "approval_requested"
    BUDGET_ALERT = "budget_alert"

    @classmethod
    def coerce(cls, value: Any) -> "NotifyKind":
        """把字符串/枚举统一成 NotifyKind；非法值显式报错，不做静默兜底。"""
        if isinstance(value, cls):
            return value
        try:
            return cls(str(value))
        except ValueError as exc:
            allowed = ", ".join(k.value for k in cls)
            raise ConfigError(f"未知通知事件类型 {value!r}（可选：{allowed}）") from exc

    @property
    def title(self) -> str:
        """中文短标题，用于 IM 卡片 header 与邮件主题前缀。"""
        return KIND_TITLES.get(self, self.value)


#: 事件 → 中文标题。放模块级字典而不是枚举属性，是为了允许运维侧覆盖文案。
KIND_TITLES: dict[NotifyKind, str] = {
    NotifyKind.TASK_STARTED: "任务开始",
    NotifyKind.TASK_FINISHED: "任务完成",
    NotifyKind.TASK_FAILED: "任务失败",
    NotifyKind.FINDING_CREATED: "新增发现",
    NotifyKind.APPROVAL_REQUESTED: "等待审批",
    NotifyKind.BUDGET_ALERT: "预算告警",
}


class Severity(str, Enum):
    """严重级别。与 app.models.Severity 的取值保持一致，避免跨模块比较时失真。"""

    INFO = "info"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"

    @classmethod
    def coerce(cls, value: Any, default: "Severity" = None) -> "Severity":  # type: ignore[assignment]
        """宽松解析：未知级别退到 default（默认 info），因为级别只影响配色与排序。"""
        if isinstance(value, cls):
            return value
        if value is None:
            return default or cls.INFO
        try:
            return cls(str(value).strip().lower())
        except ValueError:
            return default or cls.INFO

    @property
    def rank(self) -> int:
        return _SEVERITY_RANK[self]

    @property
    def color(self) -> str:
        """飞书卡片 header 配色模板名（官方允许 blue/turquoise/green/yellow/orange/red）。"""
        return _SEVERITY_COLOR[self]

    @property
    def label(self) -> str:
        return _SEVERITY_LABEL[self]


_SEVERITY_RANK = {
    Severity.INFO: 10,
    Severity.LOW: 20,
    Severity.MEDIUM: 30,
    Severity.HIGH: 40,
    Severity.CRITICAL: 50,
}

_SEVERITY_COLOR = {
    Severity.INFO: "blue",
    Severity.LOW: "turquoise",
    Severity.MEDIUM: "yellow",
    Severity.HIGH: "orange",
    Severity.CRITICAL: "red",
}

_SEVERITY_LABEL = {
    Severity.INFO: "信息",
    Severity.LOW: "低",
    Severity.MEDIUM: "中",
    Severity.HIGH: "高",
    Severity.CRITICAL: "严重",
}


# --------------------------------------------------------------------------- 渠道


class ChannelKind(str, Enum):
    """渠道类型。email/webhook 是通用通道，其余三家是国内 IM 群机器人。"""

    WEBHOOK = "webhook"
    EMAIL = "email"
    WECOM = "wecom"
    DINGTALK = "dingtalk"
    FEISHU = "feishu"

    @classmethod
    def coerce(cls, value: Any) -> "ChannelKind":
        if isinstance(value, cls):
            return value
        try:
            return cls(str(value).strip().lower())
        except ValueError as exc:
            allowed = ", ".join(k.value for k in cls)
            raise ConfigError(f"未知渠道类型 {value!r}（可选：{allowed}）") from exc


#: 每渠道的平台限流（条/分钟）。这不是我们发明的数字，是各平台文档的硬限制：
#: 企微群机器人 20/分、钉钉自定义机器人 20/分、飞书约 100/分。
#: 客户端不自己限流的话，平台会**静默丢弃**超发消息（HTTP 仍是 200），
#: 于是「投递成功」变成谎话——所以限流值必须随渠道一起配置。
CHANNEL_RATE_PER_MIN: dict[ChannelKind, int] = {
    ChannelKind.WEBHOOK: 120,
    ChannelKind.EMAIL: 30,
    ChannelKind.WECOM: 20,
    ChannelKind.DINGTALK: 20,
    ChannelKind.FEISHU: 100,
}

#: 哪些字段是凭据（日志/审计里必须掩码）。
CHANNEL_SECRET_FIELDS: dict[ChannelKind, tuple[str, ...]] = {
    ChannelKind.WEBHOOK: ("secret",),
    ChannelKind.EMAIL: ("secret",),  # 这里是 SMTP 口令
    ChannelKind.WECOM: ("target",),  # 企微只靠 URL 上的 key 鉴权，地址即凭据
    ChannelKind.DINGTALK: ("target", "secret"),
    ChannelKind.FEISHU: ("target", "secret"),
}


# ----------------------------------------------------------------------- 重试策略


@dataclass(frozen=True)
class RetryPolicy:
    """指数退避策略：``delay = base * multiplier ** (attempt - 1)``，上限 max_delay。

    默认 3 次机会（第 1 次是首发），退避 1s → 2s，与 ARTEX ``notifyBackoff``
    的 [1s, 5s, 30s] 同构，只是参数化后可配。这里**不含随机抖动**：
    抖动会让「按时间断言退避」的测试无法确定，需要抖动的部署自己在外层加。
    """

    max_attempts: int = 3
    base_delay: float = 1.0
    multiplier: float = 2.0
    max_delay: float = 300.0

    def __post_init__(self) -> None:
        if self.max_attempts < 1:
            raise ConfigError("retry.max_attempts 必须 >= 1")
        if self.base_delay < 0:
            raise ConfigError("retry.base_delay 不能为负")
        if self.multiplier < 1:
            raise ConfigError("retry.multiplier 必须 >= 1")

    def backoff_delay(self, attempt: int) -> float:
        """第 ``attempt`` 次尝试失败后应等待多久（attempt 从 1 开始）。

        指数用浮点算再截到 max_delay：attempt 很大时 2**n 会溢出成 inf，
        提前截断即可，不必关心溢出后的精确值。
        """
        if attempt < 1:
            attempt = 1
        delay = float(self.base_delay) * (float(self.multiplier) ** (attempt - 1))
        return min(delay, float(self.max_delay))

    def can_retry(self, attempts: int) -> bool:
        """已经尝试 ``attempts`` 次之后，还允许再试吗？"""
        return int(attempts) < int(self.max_attempts)

    def schedule(self, attempts: int, now: float) -> float:
        """距离下一次可出队的时间戳（供 ``next_attempt_at`` 使用）。"""
        return float(now) + self.backoff_delay(attempts)

    def to_record(self) -> dict[str, Any]:
        return {
            "max_attempts": self.max_attempts,
            "base_delay": self.base_delay,
            "multiplier": self.multiplier,
            "max_delay": self.max_delay,
        }

    @classmethod
    def from_record(cls, rec: Mapping[str, Any] | None) -> "RetryPolicy":
        if not rec:
            return cls()
        return cls(
            max_attempts=int(rec.get("max_attempts", 3)),
            base_delay=float(rec.get("base_delay", 1.0)),
            multiplier=float(rec.get("multiplier", 2.0)),
            max_delay=float(rec.get("max_delay", 300.0)),
        )

    def describe(self) -> str:
        return (f"最多 {self.max_attempts} 次，退避 {self.base_delay:g}s×"
                f"{self.multiplier:g}，上限 {self.max_delay:g}s")


DEFAULT_RETRY_POLICY = RetryPolicy()


# ----------------------------------------------------------------------- 事件对象


@dataclass
class NotifyEvent:
    """一条待通知的业务事件。

    ``event_id`` 显式给（而不是每次随机）是刻意的：上游重放同一事件时，
    重复的 event_id 会被 store 的 events 表主键吃掉，扇出也就不会翻倍。
    """

    event_id: str
    kind: NotifyKind
    severity: Severity = Severity.INFO
    task_id: str = ""
    finding_id: str = ""
    payload: dict[str, Any] = field(default_factory=dict)
    created_at: float = field(default_factory=time.time)

    def __post_init__(self) -> None:
        self.kind = NotifyKind.coerce(self.kind)
        self.severity = Severity.coerce(self.severity)
        self.event_id = str(self.event_id or uuid.uuid4().hex)
        if not isinstance(self.payload, dict):
            raise ConfigError("payload 必须是 dict")

    # ------------------------------------------------------------ 构造便捷入口

    @classmethod
    def create(
        cls,
        kind: NotifyKind | str,
        *,
        severity: Severity | str = Severity.INFO,
        task_id: str = "",
        finding_id: str = "",
        payload: Mapping[str, Any] | None = None,
        event_id: str = "",
        created_at: float | None = None,
    ) -> "NotifyEvent":
        return cls(
            event_id=event_id or uuid.uuid4().hex,
            kind=NotifyKind.coerce(kind),
            severity=Severity.coerce(severity),
            task_id=str(task_id or ""),
            finding_id=str(finding_id or ""),
            payload=dict(payload or {}),
            created_at=float(created_at if created_at is not None else time.time()),
        )

    # ------------------------------------------------------------------ 指纹

    def fingerprint(self) -> str:
        """静默窗口用的内容指纹。

        刻意**不含 created_at / event_id**：否则「同一个 finding 刷 100 条」
        每条指纹都不同，去重永远不命中。含 severity 是刻意的——同一 finding
        从 high 升到 critical 属于新信息，值得再叫一次人。
        """
        hint = self.payload.get("fingerprint") or self.payload.get("dedupe_hint") or ""
        canonical = json.dumps(
            [
                self.kind.value,
                self.task_id,
                self.finding_id,
                self.severity.value,
                str(hint),
            ],
            ensure_ascii=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def dedupe_key(self) -> str:
        """静默键：``task_id | kind | fingerprint``（严格按 §8.5 的三元组）。"""
        return f"{self.task_id}|{self.kind.value}|{self.fingerprint()}"

    def short(self) -> str:
        """日志用短描述：不含 payload，避免把证据塞进日志。"""
        return (f"{self.kind.value}/{self.severity.value}"
                f" task={self.task_id or '-'} finding={self.finding_id or '-'}")

    def to_record(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "kind": self.kind.value,
            "severity": self.severity.value,
            "task_id": self.task_id,
            "finding_id": self.finding_id,
            "payload": json.dumps(self.payload, ensure_ascii=False, sort_keys=True),
            "created_at": float(self.created_at),
        }

    @classmethod
    def from_record(cls, rec: Mapping[str, Any]) -> "NotifyEvent":
        payload = rec.get("payload") or "{}"
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except json.JSONDecodeError:
                payload = {}
        return cls(
            event_id=str(rec["event_id"]),
            kind=NotifyKind.coerce(rec.get("kind")),
            severity=Severity.coerce(rec.get("severity")),
            task_id=str(rec.get("task_id") or ""),
            finding_id=str(rec.get("finding_id") or ""),
            payload=dict(payload or {}),
            created_at=float(rec.get("created_at") or 0.0),
        )


# --------------------------------------------------------------------- 渠道配置


@dataclass
class ChannelConfig:
    """一个渠道的完整配置。

    ``target`` 的含义按渠道解释：webhook/IM 是完整 URL，email 是收件人列表。
    凭据统一放 ``secret``（SMTP 口令、加签密钥），其余协议细节放 ``extra``，
    这样新增渠道不必改模型。
    """

    channel_id: str
    kind: ChannelKind
    enabled: bool = True
    target: str = ""
    secret: str = ""
    template: str = ""
    timeout: float = 10.0
    retry_policy: RetryPolicy = field(default_factory=RetryPolicy)
    dry_run: bool = False
    extra: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.kind = ChannelKind.coerce(self.kind)
        self.channel_id = str(self.channel_id)
        if not self.channel_id:
            raise ConfigError("channel_id 不能为空")
        self.timeout = float(self.timeout)
        if self.timeout <= 0:
            raise ConfigError("timeout 必须 > 0")
        if isinstance(self.retry_policy, Mapping):
            self.retry_policy = RetryPolicy.from_record(self.retry_policy)
        if not isinstance(self.extra, dict):
            raise ConfigError("extra 必须是 dict")

    # ---------------------------------------------------------------- 校验

    def validate(self) -> None:
        """静态校验；渠道实现会在 send 前再调一次（配置可能被热更新）。"""
        if self.kind is ChannelKind.EMAIL:
            if self.dry_run:
                return
            recipients = self.recipients()
            if not recipients:
                raise ConfigError(f"渠道 {self.channel_id} 缺少收件人")
            return
        if not self.target.strip():
            raise ConfigError(f"渠道 {self.channel_id} 缺少目标地址")

    def recipients(self) -> list[str]:
        """email 的收件人：target 里用逗号/分号/空白分隔。"""
        raw = self.target.replace(";", ",").replace(" ", ",")
        return [part.strip() for part in raw.split(",") if part.strip()]

    def masked(self) -> dict[str, Any]:
        """审计/日志专用视图：凭据与地址都掩码，返回值可以安全落盘。"""
        secret_fields = CHANNEL_SECRET_FIELDS.get(self.kind, ("secret",))
        out: dict[str, Any] = {
            "channel_id": self.channel_id,
            "kind": self.kind.value,
            "enabled": self.enabled,
            "dry_run": self.dry_run,
            "timeout": self.timeout,
            "retry": self.retry_policy.describe(),
        }
        for name in ("target", "secret"):
            value = getattr(self, name)
            out[name] = _mask(value) if name in secret_fields else value
        return out

    def to_record(self) -> dict[str, Any]:
        return {
            "channel_id": self.channel_id,
            "kind": self.kind.value,
            "enabled": bool(self.enabled),
            "target": self.target,
            "secret": self.secret,
            "template": self.template,
            "timeout": float(self.timeout),
            "retry_policy": self.retry_policy.to_record(),
            "dry_run": bool(self.dry_run),
            "extra": dict(self.extra),
        }

    @classmethod
    def from_record(cls, rec: Mapping[str, Any]) -> "ChannelConfig":
        return cls(
            channel_id=str(rec["channel_id"]),
            kind=ChannelKind.coerce(rec.get("kind")),
            enabled=bool(rec.get("enabled", True)),
            target=str(rec.get("target") or ""),
            secret=str(rec.get("secret") or ""),
            template=str(rec.get("template") or ""),
            timeout=float(rec.get("timeout") or 10.0),
            retry_policy=RetryPolicy.from_record(rec.get("retry_policy")),
            dry_run=bool(rec.get("dry_run", False)),
            extra=dict(rec.get("extra") or {}),
        )

    def clone(self, **changes: Any) -> "ChannelConfig":
        return replace(self, **changes)


def _mask(value: str, keep: int = 4) -> str:
    """掩码：短值全遮，长值留尾 4 位（够在日志里区分「哪把 key」而不泄露）。"""
    text = str(value or "")
    if not text:
        return ""
    if len(text) <= keep + 4:
        return "*" * len(text)
    return f"{'*' * 8}...{text[-keep:]}"


# --------------------------------------------------------------------- 投递状态


class DeliveryState(str, Enum):
    """投递状态。语义见模块头部状态机。"""

    QUEUED = "queued"
    LEASED = "leased"
    SENT = "sent"
    FAILED = "failed"
    DEAD_LETTER = "dead_letter"

    @classmethod
    def coerce(cls, value: Any) -> "DeliveryState":
        if isinstance(value, cls):
            return value
        return cls(str(value))

    @property
    def is_terminal(self) -> bool:
        return self in TERMINAL_STATES

    @property
    def is_claimable(self) -> bool:
        """claim 可见集合：queued（首发）+ failed（退避到点的重试）。"""
        return self in CLAIMABLE_STATES


#: claim 只捞这两个状态：queued 是新投递，failed 是退避到点该重试的。
CLAIMABLE_STATES = frozenset({DeliveryState.QUEUED, DeliveryState.FAILED})
TERMINAL_STATES = frozenset({DeliveryState.SENT, DeliveryState.DEAD_LETTER})
ALL_STATES = tuple(DeliveryState)


@dataclass
class DeliveryAttempt:
    """一次投递尝试的留痕（表 attempts 的一行）。"""

    attempt: int
    at: float
    ok: bool = False
    status: str = ""
    latency_ms: float = 0.0
    error: str = ""
    note: str = ""

    def to_record(self) -> dict[str, Any]:
        return {
            "attempt": int(self.attempt),
            "at": float(self.at),
            "ok": bool(self.ok),
            "status": str(self.status),
            "latency_ms": float(self.latency_ms),
            "error": str(self.error),
            "note": str(self.note),
        }

    @classmethod
    def from_record(cls, rec: Mapping[str, Any]) -> "DeliveryAttempt":
        return cls(
            attempt=int(rec.get("attempt") or 0),
            at=float(rec.get("at") or 0.0),
            ok=bool(rec.get("ok")),
            status=str(rec.get("status") or ""),
            latency_ms=float(rec.get("latency_ms") or 0.0),
            error=str(rec.get("error") or ""),
            note=str(rec.get("note") or ""),
        )


@dataclass
class Delivery:
    """一条「事件 × 渠道」的投递记录（表 deliveries 的一行）。

    ``context`` 是入队时冻结的模板上下文快照。冻结而不是发送时现算，
    是因为事件对象可能比投递活得短（队列落盘后进程重启），
    而「这条通知当时说要说什么」必须可复现。
    """

    delivery_id: str
    event_id: str
    channel_id: str
    channel_kind: ChannelKind
    event_kind: NotifyKind
    severity: Severity = Severity.INFO
    task_id: str = ""
    finding_id: str = ""
    state: DeliveryState = DeliveryState.QUEUED
    attempts: int = 0
    lease_owner: str = ""
    lease_until: float | None = None
    next_attempt_at: float = 0.0
    last_error: str = ""
    created_at: float = 0.0
    updated_at: float = 0.0
    sent_at: float | None = None
    latency_ms: float = 0.0
    dedupe_key: str = ""
    context: dict[str, Any] = field(default_factory=dict)
    history: list[DeliveryAttempt] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.channel_kind = ChannelKind.coerce(self.channel_kind)
        self.event_kind = NotifyKind.coerce(self.event_kind)
        self.severity = Severity.coerce(self.severity)
        self.state = DeliveryState.coerce(self.state)
        self.delivery_id = str(self.delivery_id or uuid.uuid4().hex)
        if not isinstance(self.context, dict):
            raise ConfigError("context 必须是 dict")
        self.history = [
            item if isinstance(item, DeliveryAttempt) else DeliveryAttempt.from_record(item)
            for item in self.history
        ]

    # ------------------------------------------------------------ 租约语义

    def lease_is_live(self, now: float) -> bool:
        """租约还有效吗？（leased 且未过期）"""
        if self.state is not DeliveryState.LEASED:
            return False
        if self.lease_until is None:
            return False
        return float(now) < float(self.lease_until)

    def lease_expired(self, now: float) -> bool:
        """租约泄漏了吗？（leased 但 lease_until 已过）"""
        return self.state is DeliveryState.LEASED and not self.lease_is_live(now)

    def held_by(self, owner: str, now: float) -> bool:
        """当前是否由 ``owner`` 合法持有（未过期）。"""
        return self.lease_is_live(now) and self.lease_owner == owner

    def claimable(self, now: float) -> bool:
        """是否该被 claim 捞走：可见状态 + 退避已到点。"""
        return self.state.is_claimable and float(self.next_attempt_at) <= float(now)

    # ------------------------------------------------------------ 状态迁移

    def with_attempt(self, attempt: DeliveryAttempt) -> "Delivery":
        self.history.append(attempt)
        return self

    # ------------------------------------------------------------ 序列化

    def to_record(self) -> dict[str, Any]:
        return {
            "delivery_id": self.delivery_id,
            "event_id": self.event_id,
            "channel_id": self.channel_id,
            "channel_kind": self.channel_kind.value,
            "event_kind": self.event_kind.value,
            "severity": self.severity.value,
            "task_id": self.task_id,
            "finding_id": self.finding_id,
            "state": self.state.value,
            "attempts": int(self.attempts),
            "lease_owner": self.lease_owner,
            "lease_until": self.lease_until,
            "next_attempt_at": float(self.next_attempt_at),
            "last_error": self.last_error,
            "created_at": float(self.created_at),
            "updated_at": float(self.updated_at),
            "sent_at": self.sent_at,
            "latency_ms": float(self.latency_ms),
            "dedupe_key": self.dedupe_key,
            "context": json.dumps(self.context, ensure_ascii=False, sort_keys=True),
            "history": json.dumps([a.to_record() for a in self.history], ensure_ascii=False),
        }

    @classmethod
    def from_record(cls, rec: Mapping[str, Any]) -> "Delivery":
        context = rec.get("context") or "{}"
        if isinstance(context, str):
            try:
                context = json.loads(context)
            except json.JSONDecodeError:
                context = {}
        history = rec.get("history") or "[]"
        if isinstance(history, str):
            try:
                history = json.loads(history)
            except json.JSONDecodeError:
                history = []
        return cls(
            delivery_id=str(rec["delivery_id"]),
            event_id=str(rec.get("event_id") or ""),
            channel_id=str(rec.get("channel_id") or ""),
            channel_kind=ChannelKind.coerce(rec.get("channel_kind")),
            event_kind=NotifyKind.coerce(rec.get("event_kind")),
            severity=Severity.coerce(rec.get("severity")),
            task_id=str(rec.get("task_id") or ""),
            finding_id=str(rec.get("finding_id") or ""),
            state=DeliveryState.coerce(rec.get("state") or "queued"),
            attempts=int(rec.get("attempts") or 0),
            lease_owner=str(rec.get("lease_owner") or ""),
            lease_until=None if rec.get("lease_until") is None else float(rec["lease_until"]),
            next_attempt_at=float(rec.get("next_attempt_at") or 0.0),
            last_error=str(rec.get("last_error") or ""),
            created_at=float(rec.get("created_at") or 0.0),
            updated_at=float(rec.get("updated_at") or 0.0),
            sent_at=None if rec.get("sent_at") is None else float(rec["sent_at"]),
            latency_ms=float(rec.get("latency_ms") or 0.0),
            dedupe_key=str(rec.get("dedupe_key") or ""),
            context=dict(context or {}),
            history=[DeliveryAttempt.from_record(a) for a in (history or [])],
        )

    def redacted(self) -> dict[str, Any]:
        """审计视图：不带 context/history 的正文，避免二次泄露证据。"""
        return {
            "delivery_id": self.delivery_id,
            "event_id": self.event_id,
            "channel_id": self.channel_id,
            "channel_kind": self.channel_kind.value,
            "event_kind": self.event_kind.value,
            "severity": self.severity.value,
            "state": self.state.value,
            "attempts": self.attempts,
            "latency_ms": self.latency_ms,
            "last_error": self.last_error,
        }
