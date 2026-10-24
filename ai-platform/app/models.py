"""Sentinel-X 6.0 领域模型（阶段 0：0.1 / 0.2 / 0.3 的纯数据层）。

约束来源：v1.2 施工图 §5.1、§3.2 + migration/V7.1–V7.3。
本模块不依赖 ORM / pydantic，只做三件事：
  1. 与 DDL 列一一对应的 dataclass（列名即字段名，方便 to_row/from_row）
  2. 唯一键指纹（finding 去重、经验跨目标复用）
  3. 乐观锁与状态机（version 显式递增；Finding 只能按合法边迁移）

设计取舍：
  · target_hash 存裸 64 位 hex，不含 "sha256:" 前缀（VARCHAR(64) 装不下 71 字符）。
  · URL 先规范化再取 hash，否则 http://a.com 与 http://a.com/ 会生成两份画像。
  · 指纹里不放时间戳/随机数，保证同一事实重复写入命中同一唯一键（幂等）。
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass, field, replace
from enum import Enum
from typing import Any, Iterable, Mapping, Sequence
from urllib.parse import urlsplit, urlunsplit

_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_DEFAULT_PORTS = {"http": "80", "https": "443"}


class OptimisticLockError(RuntimeError):
    """写入时 version 不匹配：调用方应重读后重试，而不是盲写。"""

    def __init__(self, expected: int, actual: int) -> None:
        super().__init__(f"version conflict: expected {expected}, actual {actual}")
        self.expected = expected
        self.actual = actual


class Severity(str, Enum):
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    INFO = "info"


class NodeType(str, Enum):
    FACT = "fact"
    INTENT = "intent"


class IntentStatus(str, Enum):
    PENDING = "pending"
    VERIFYING = "verifying"
    CONFIRMED = "confirmed"
    REJECTED = "rejected"
    NEEDS_HUMAN = "needs_human"


class FactType(str, Enum):
    OBSERVATION = "observation"
    CONFIRMED_VULN = "confirmed_vuln"
    NEGATIVE = "negative"


class FindingStatus(str, Enum):
    # candidate 是 Review 的输入态；v1.0 缺这个状态，导致 Review 无处落脚
    CANDIDATE = "candidate"
    CONFIRMED = "confirmed"
    NEEDS_HUMAN = "needs_human"
    FALSE_POSITIVE = "false_positive"


class EvidenceSource(str, Enum):
    """与 V8 的 ck_exch_source 严格一致，新增来源必须同时改约束。"""

    ENGINE = "engine"
    NUCLEI = "nuclei"
    SQLMAP = "sqlmap"
    NIKTO = "nikto"
    MANUAL = "manual"
    IMPORT = "import"


#: Finding 状态机。false_positive 是终态：误报被推翻应新建 finding，不复活旧记录。
ALLOWED_FINDING_TRANSITIONS: Mapping[FindingStatus, frozenset[FindingStatus]] = {
    FindingStatus.CANDIDATE: frozenset(
        {FindingStatus.CONFIRMED, FindingStatus.NEEDS_HUMAN, FindingStatus.FALSE_POSITIVE}
    ),
    FindingStatus.NEEDS_HUMAN: frozenset(
        {FindingStatus.CONFIRMED, FindingStatus.FALSE_POSITIVE}
    ),
    FindingStatus.CONFIRMED: frozenset({FindingStatus.FALSE_POSITIVE}),
    FindingStatus.FALSE_POSITIVE: frozenset(),
}


class IllegalTransition(ValueError):
    pass


def canonical_url(url: str) -> str:
    """规范化目标 URL，让同一目标的多种写法落到同一个 hash 上。

    只做无损规范化：小写 scheme/host、去默认端口、去 fragment、空路径补 "/"。
    查询串保持原样（顺序可能影响语义，不能排序）。
    """
    raw = (url or "").strip()
    if not raw:
        raise ValueError("empty url")
    parts = urlsplit(raw)
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    if not host:
        raise ValueError(f"url without host: {url!r}")
    try:
        port = parts.port
    except ValueError as exc:  # 非法端口串（如 :99999）
        raise ValueError(f"bad port in url: {url!r}") from exc
    netloc = host
    if port is not None and str(port) != _DEFAULT_PORTS.get(scheme):
        netloc = f"{host}:{port}"
    # 注意：显式丢弃 user:pass@，凭据既不进画像也不进 hash
    path = parts.path or "/"
    return urlunsplit((scheme, netloc, path, parts.query, ""))


def target_hash(url: str) -> str:
    """sha256(canonical_url) 的裸 hex，64 位。"""
    digest = hashlib.sha256(canonical_url(url).encode("utf-8")).hexdigest()
    return digest


def _require_hex64(value: str, name: str) -> str:
    if not isinstance(value, str) or not _HEX64.match(value):
        raise ValueError(f"{name} must be 64 lowercase hex chars, got {value!r}")
    return value


def finding_fingerprint(task_id: str, vuln_type: str, url: str, param: str | None) -> str:
    """Finding 去重键：同任务 + 同类型 + 同位置 + 同参数 = 同一条。

    刻意不含 severity/confidence —— 同一漏洞被判重判轻不该产生两条记录。
    """
    try:
        norm_url = canonical_url(url)
    except ValueError:
        norm_url = (url or "").strip()
    material = "|".join(
        [
            (task_id or "").strip(),
            (vuln_type or "").strip().lower(),
            norm_url,
            (param or "").strip(),
        ]
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def tech_fingerprint(tech_stack: Mapping[str, Any] | None,
                     versions: Mapping[str, Any] | None = None) -> str:
    """技术栈指纹：让"Spring Boot 2.6.3 + jQuery 1.12"跨目标复用经验。

    不含 target_url —— 那正是 v1.0 每个客户各存一份、永不互通的原因。
    """
    payload = {"tech_stack": _sorted_jsonable(tech_stack or {}),
               "versions": _sorted_jsonable(versions or {})}
    blob = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _sorted_jsonable(obj: Any) -> Any:
    if isinstance(obj, Mapping):
        return {str(k): _sorted_jsonable(v) for k, v in sorted(obj.items(), key=lambda kv: str(kv[0]))}
    if isinstance(obj, (list, tuple, set)):
        return sorted((_sorted_jsonable(v) for v in obj), key=lambda v: json.dumps(v, sort_keys=True, ensure_ascii=False))
    return obj


@dataclass(slots=True)
class TargetProfile:
    """对应 target_profile 表。一任务一行；JSON 大字段整行覆盖必须走乐观锁。"""

    task_id: str
    user_id: int
    target_url: str
    target_hash: str
    id: int | None = None
    tech_stack: dict[str, Any] = field(default_factory=dict)
    versions: dict[str, Any] = field(default_factory=dict)
    endpoints: list[dict[str, Any]] = field(default_factory=list)
    auth_flow: dict[str, Any] = field(default_factory=dict)
    business_flows: list[dict[str, Any]] = field(default_factory=list)  # 阶段 0 恒为空，阶段 3 回填
    waf_fingerprint: dict[str, Any] = field(default_factory=dict)
    middleware: dict[str, Any] = field(default_factory=dict)
    data_flow: list[dict[str, Any]] = field(default_factory=list)
    findings_summary: dict[str, int] = field(default_factory=dict)  # 派生缓存，禁止当数据源
    recon_rounds: int = 0
    version: int = 0

    def __post_init__(self) -> None:
        _require_hex64(self.target_hash, "target_hash")
        if not self.task_id:
            raise ValueError("task_id required")

    @classmethod
    def new(cls, task_id: str, user_id: int, target_url: str, **kwargs: Any) -> "TargetProfile":
        return cls(task_id=task_id, user_id=user_id, target_url=target_url,
                   target_hash=target_hash(target_url), **kwargs)

    def bump(self, expected_version: int, **changes: Any) -> "TargetProfile":
        """乐观锁写入：version 不匹配抛 OptimisticLockError，成功则 version+1。"""
        if expected_version != self.version:
            raise OptimisticLockError(expected_version, self.version)
        merged = replace(self, **changes, version=self.version + 1)
        merged.__post_init__()
        return merged

    def add_endpoint(self, endpoint: dict[str, Any]) -> bool:
        """按 (path, method) 去重追加；返回是否新增。"""
        key = (endpoint.get("path"), endpoint.get("method"))
        for existing in self.endpoints:
            if (existing.get("path"), existing.get("method")) == key:
                return False
        self.endpoints.append(dict(endpoint))
        return True

    def to_row(self) -> dict[str, Any]:
        row = asdict(self)
        for json_col in ("tech_stack", "versions", "endpoints", "auth_flow", "business_flows",
                         "waf_fingerprint", "middleware", "data_flow", "findings_summary"):
            row[json_col] = json.dumps(row[json_col], ensure_ascii=False, sort_keys=True)
        row.pop("id", None)
        return row


@dataclass(slots=True)
class Fact:
    task_id: str
    fact_id: str
    fact_type: FactType
    content: str
    source: str = "recon"
    confidence: float = 0.5
    parent_ids: list[str] = field(default_factory=list)
    evidence_ids: list[int] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError("confidence must be within [0,1]")
        if not self.fact_id:
            raise ValueError("fact_id required")

    def to_node_row(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "node_type": NodeType.FACT.value,
            "node_id": self.fact_id,
            "parent_ids": json.dumps(self.parent_ids),
            "content": self.content,
            "fact_type": self.fact_type.value,
            "source": self.source,
            "confidence": self.confidence,
            "evidence_ids": json.dumps(self.evidence_ids),
            "status": IntentStatus.PENDING.value,
            "attempts": 0,
            "max_attempts": 1,
        }


@dataclass(slots=True)
class Intent:
    task_id: str
    intent_id: str
    attack_pattern_id: str
    hypothesis: str
    verification_plan: list[dict[str, Any]] = field(default_factory=list)
    parent_fact_ids: list[str] = field(default_factory=list)
    status: IntentStatus = IntentStatus.PENDING
    attempts: int = 0
    max_attempts: int = 20  # 与 DDL 默认值一致，三处引用同一常量
    confidence: float | None = None
    token_spent: int = 0
    version: int = 0

    def can_claim(self) -> bool:
        return self.status in (IntentStatus.PENDING, IntentStatus.VERIFYING) and self.attempts < self.max_attempts

    def claim(self, expected_version: int) -> "Intent":
        """CAS 语义：与 claim 接口的 UPDATE ... WHERE version=? AND attempts<max 对应。"""
        if expected_version != self.version:
            raise OptimisticLockError(expected_version, self.version)
        if not self.can_claim():
            raise IllegalTransition(f"intent {self.intent_id} not claimable (status={self.status.value}, attempts={self.attempts})")
        return replace(self, status=IntentStatus.VERIFYING, attempts=self.attempts + 1, version=self.version + 1)


@dataclass(slots=True)
class Finding:
    task_id: str
    user_id: int
    vuln_type: str
    severity: Severity
    location_url: str
    location_method: str
    title: str
    description: str
    id: int | None = None
    intent_id: str | None = None
    report_id: int | None = None
    confidence: float | None = None  # Review 研判前允许为空
    location_param: str | None = None
    injection_point: str | None = None
    attack_chain: list[dict[str, Any]] = field(default_factory=list)
    evidence_ids: list[int] = field(default_factory=list)
    poc_curl: str | None = None
    fix_suggestion: str | None = None
    reference_urls: list[str] = field(default_factory=list)  # 列名避开保留字 REFERENCES
    fingerprint: str = ""
    status: FindingStatus = FindingStatus.CANDIDATE
    verified_by: str = "auto"

    def __post_init__(self) -> None:
        if self.confidence is not None and not 0.0 <= self.confidence <= 1.0:
            raise ValueError("confidence must be within [0,1]")
        if not self.fingerprint:
            self.fingerprint = finding_fingerprint(
                self.task_id, self.vuln_type, self.location_url, self.location_param
            )
        _require_hex64(self.fingerprint, "fingerprint")
        if self.verified_by not in ("auto", "human"):
            raise ValueError("verified_by must be auto|human")

    def transition(self, to: FindingStatus, *, verified_by: str | None = None,
                   confidence: float | None = None) -> "Finding":
        if to not in ALLOWED_FINDING_TRANSITIONS[self.status]:
            raise IllegalTransition(f"{self.status.value} -> {to.value} not allowed")
        if to is FindingStatus.CONFIRMED and not self.evidence_ids and confidence is None:
            # 无证据又不给置信度的"确认"是不允许的：宁可 needs_human
            raise IllegalTransition("cannot confirm without evidence or explicit confidence")
        return replace(
            self,
            status=to,
            verified_by=verified_by or self.verified_by,
            confidence=self.confidence if confidence is None else confidence,
        )


def summarize_findings(findings: Iterable[Finding]) -> dict[str, int]:
    """findings_summary 的派生实现：只统计 confirmed，候选不计入对外数字。"""
    summary = {s.value: 0 for s in Severity}
    for f in findings:
        if f.status is FindingStatus.CONFIRMED:
            summary[f.severity.value] += 1
    return summary


def next_pending(intents: Sequence[Intent]) -> Intent | None:
    """取下一个可领取的 intent：pending 优先，其次 verifying（断点恢复）。"""
    for status in (IntentStatus.PENDING, IntentStatus.VERIFYING):
        for it in intents:
            if it.status is status and it.can_claim():
                return it
    return None
