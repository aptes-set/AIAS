"""S2.6-01 LLM 池 —— 多 provider / 多 key 注册、权重轮转、故障转移、配额排队。

构建单 §4（docs/PROMPT-FINAL-2026-12-14.md）语义落点：

1. 注册：``register_provider()`` / ``add_key()`` 支持配置期注册与运行时热加；同一
   ``key_id`` 重复注册幂等，同一 key 挂到不同 provider 是显式冲突（ProviderConflict）。
2. 负载均衡：``pick()`` 用平滑加权轮转（SWRR，nginx 同款）；权重相同即严格等量轮转。
3. 故障转移（failover / switch_provider）：401/403 → key 判死 + 整个 provider 隔离，
   立刻换 provider；429/5xx → 冷却 + 指数退避（2s/4s/8s…，有上限），冷却期内不被
   选中，连续失败继续降权；402 / 配额打穿 → rotate 下一个 key；其它 4xx 不重试。
4. 配额轮转（quota rotate）：token 与 rpm 双窗口；单 key 用尽 → 下一个 key；全部用尽
   不抛失败，``acquire()`` 返回 ``QUEUED`` + 最早可用 ETA，供 3 个并行 worker 排队。
5. 记账：token 一律挂 ``intent_id`` 维度（``usage_by_intent()``），另留 key 维度明细。
6. 快照：``to_dict()`` / ``from_dict()`` 持久化冷却、权重、配额窗口、用量、隔离期。

时钟可注入（``clock=``）：退避/冷却/窗口全是对 ``clock()`` 的纯函数比较，测试用假时钟
推进即可；本模块只用标准库，自身不 sleep、不发网络请求。
"""
from __future__ import annotations

import math
import os
import time
from dataclasses import dataclass, field, fields
from enum import Enum
from typing import Any, Callable, Iterable

from app.providers.shared_quota import ENV_QUOTA_PATH, SharedQuotaLedger

__all__ = ["Acquire", "AcquireStatus", "FailureDecision", "FailoverAction", "KeyHealth",
           "ProviderConflict", "ProviderEntry", "ProviderKey", "ProviderPool"]

DEFAULT_BACKOFF_BASE, DEFAULT_BACKOFF_CAP = 2.0, 300.0
DEFAULT_RPM_PERIOD, DEFAULT_TOKEN_PERIOD = 60.0, 86400.0
DEFAULT_AUTH_QUARANTINE = 900.0


class KeyHealth(str, Enum):
    """key 健康状态（跳过 / 降权的判据）。"""

    HEALTHY = "healthy"      # 正常
    DEGRADED = "degraded"    # 失败过 / 刚出冷却，权重被惩罚
    COOLING = "cooling"      # 429/5xx 退避中，pick 跳过
    EXHAUSTED = "exhausted"  # 配额打穿，等窗口重置
    INVALID = "invalid"      # 401/403，凭据失效，须换 provider


class FailoverAction(str, Enum):
    """一次失败之后调用方该做什么。"""

    ROTATE_KEY = "rotate"                # 同 provider 内换下一个 key
    SWITCH_PROVIDER = "switch_provider"  # 整个 provider 隔离，换 provider
    NO_RETRY = "no_retry"                # 客户端错误，重试无意义


class AcquireStatus(str, Enum):
    """``acquire()`` 的结果：给出 key，或者给出排队 ETA。"""

    READY = "ready"
    QUEUED = "queued"


class ProviderConflict(ValueError):
    """注册冲突：同一个 key_id 被挂到不同 provider（显式报错，不静默覆盖）。"""


@dataclass
class ProviderKey:
    """一条凭据：provider / key_id / 权重 / 双配额 / 已用 / 冷却 / 健康。

    ``token_quota`` / ``rpm_quota`` 为 ``None`` 表示该维度不限；两维度各有周期
    （``token_period`` / ``rpm_period``），窗口到期用量归零，也是排队 ETA 的来源。
    """

    provider: str
    key_id: str
    weight: float = 1.0
    token_quota: int | None = None
    rpm_quota: int | None = None
    token_period: float = DEFAULT_TOKEN_PERIOD
    rpm_period: float = DEFAULT_RPM_PERIOD
    tokens_used: int = 0
    requests_used: int = 0
    token_window_start: float = 0.0
    rpm_window_start: float = 0.0
    cooldown_until: float = 0.0
    health: KeyHealth = KeyHealth.HEALTHY
    consecutive_failures: int = 0
    last_status: int = 0
    last_error: str = ""
    leased_intent: str | None = None
    swrr: float = field(default=0.0, repr=False)

    @property
    def label(self) -> str:
        return f"{self.provider}/{self.key_id}"

    @property
    def effective_weight(self) -> float:
        """实际参与轮转的权重：连续失败按 1/(1+n) 降权，失效/用尽归零。"""
        if self.health in (KeyHealth.INVALID, KeyHealth.EXHAUSTED):
            return 0.0
        penalty = 1.0 / (1.0 + self.consecutive_failures)
        if self.health is KeyHealth.COOLING:
            penalty *= 0.25
        return max(self.weight, 0.0) * penalty

    def quota_exhausted(self) -> bool:
        """任一维度配额是否已经打穿。"""
        return ((self.token_quota is not None and self.tokens_used >= self.token_quota)
                or (self.rpm_quota is not None and self.requests_used >= self.rpm_quota))

    def refresh(self, now: float) -> None:
        """按注入时钟推进状态：窗口滚动 + 冷却到期 + 状态回迁。幂等，不 sleep。"""
        if (self.rpm_quota is not None and self.requests_used and self.rpm_window_start > 0.0
                and now - self.rpm_window_start >= self.rpm_period):
            self.requests_used, self.rpm_window_start = 0, now
        if (self.token_quota is not None and self.tokens_used and self.token_window_start > 0.0
                and now - self.token_window_start >= self.token_period):
            self.tokens_used, self.token_window_start = 0, now
        back = KeyHealth.DEGRADED if self.consecutive_failures else KeyHealth.HEALTHY
        if self.health is KeyHealth.EXHAUSTED and not self.quota_exhausted():
            self.health = back
        if self.health is KeyHealth.COOLING and now >= self.cooldown_until:
            self.health = back

    def is_available(self, now: float) -> bool:
        self.refresh(now)
        if self.health in (KeyHealth.INVALID, KeyHealth.EXHAUSTED) or now < self.cooldown_until:
            return False
        return not self.quota_exhausted() and self.effective_weight > 0.0

    def availability_eta(self, now: float) -> float:
        """距该 key 再次可用还差几秒：0 = 可用，``inf`` = 只能人工处理。"""
        self.refresh(now)
        if self.health is KeyHealth.INVALID:
            return math.inf
        waits = [self.cooldown_until - now if now < self.cooldown_until else 0.0]
        if self.rpm_quota is not None and self.requests_used >= self.rpm_quota:
            waits.append(max(self.rpm_period - (now - self.rpm_window_start), 1e-6))
        if self.token_quota is not None and self.tokens_used >= self.token_quota:
            waits.append(max(self.token_period - (now - self.token_window_start), 1e-6))
        return max(waits)


@dataclass
class ProviderEntry:
    """一个 provider 及其名下 key；认证失效时整机隔离（switch_provider 的依据）。"""

    name: str
    weight: float = 1.0
    quarantined_until: float = 0.0
    auth_failure: bool = False
    keys: dict[str, ProviderKey] = field(default_factory=dict)

    def is_quarantined(self, now: float) -> bool:
        return now < self.quarantined_until

    def available_keys(self, now: float) -> list[ProviderKey]:
        if self.is_quarantined(now):
            return []
        return [k for k in self.keys.values() if k.is_available(now)]


@dataclass(frozen=True)
class Acquire:
    """``acquire()`` 的返回值；``QUEUED`` 是正常排队信号，不是失败。"""

    status: AcquireStatus
    intent_id: str
    key: ProviderKey | None = None
    eta_seconds: float = 0.0
    reason: str = ""
    skipped: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return self.status is AcquireStatus.READY and self.key is not None

    @property
    def queued(self) -> bool:
        return self.status is AcquireStatus.QUEUED


@dataclass(frozen=True)
class FailureDecision:
    """``report_failure()`` 的判定：调用方照 action 走，不要自己猜。"""

    action: FailoverAction
    status: int
    reason: str = ""
    cooldown_seconds: float = 0.0
    eta_seconds: float = 0.0
    next_provider: str | None = None
    next_key: str | None = None
    retryable: bool = True


class ProviderPool:
    """LLM 池：注册 + 权重轮转 + 故障转移 + 配额排队 + 按 intent 记账。"""

    def __init__(self, *, clock: Callable[[], float] | None = None,
                 backoff_base: float = DEFAULT_BACKOFF_BASE,
                 backoff_cap: float = DEFAULT_BACKOFF_CAP,
                 auth_quarantine: float = DEFAULT_AUTH_QUARANTINE,
                 rpm_period: float = DEFAULT_RPM_PERIOD,
                 token_period: float = DEFAULT_TOKEN_PERIOD,
                 shared_quota_path: str | None = None) -> None:
        self._clock = clock or time.monotonic
        self._backoff_base, self._backoff_cap = float(backoff_base), float(backoff_cap)
        self._auth_quarantine = float(auth_quarantine)
        self._rpm_period, self._token_period = float(rpm_period), float(token_period)
        self._providers: dict[str, ProviderEntry] = {}
        self._usage: dict[str, dict[str, int]] = {}
        self._key_usage: dict[str, int] = {}
        self._picks = 0
        # B10-01：配置 AIAS_PROVIDER_QUOTA_DB 或显式路径时启用跨进程共享配额
        _quota_path = shared_quota_path or (os.getenv(ENV_QUOTA_PATH) or "").strip() or None
        self._shared_quota = SharedQuotaLedger(_quota_path)

    def _sync_shared_quota(self, key: ProviderKey, now: float) -> None:
        if self._shared_quota.path is None:
            return
        snap = self._shared_quota.snapshot(key.key_id, now=now,
                                           rpm_period=key.rpm_period,
                                           token_period=key.token_period)
        key.requests_used = int(snap["requests"])
        key.rpm_window_start = float(snap["rpm_start"])
        key.tokens_used = int(snap["tokens"])
        key.token_window_start = float(snap["token_start"])

    def now(self) -> float:
        return float(self._clock())

    def register_provider(self, provider: str, keys: Iterable[Any] | None = None,
                          *, weight: float = 1.0) -> ProviderEntry:
        """注册 / 热加 provider；``keys`` 给 key_id 字符串、dict 或 ProviderKey。幂等。"""
        name = (provider or "").strip()
        if not name:
            raise ValueError("provider 名不能为空")
        entry = self._providers.get(name)
        if entry is None:
            entry = self._providers[name] = ProviderEntry(name=name, weight=float(weight))
        elif weight != 1.0:
            entry.weight = float(weight)
        for spec in keys or ():
            if isinstance(spec, ProviderKey):
                if spec.provider != name:
                    raise ProviderConflict(f"key {spec.key_id!r} 属于 {spec.provider!r}，"
                                           f"不能注册到 {name!r}")
                entry.keys.setdefault(spec.key_id, spec)
            elif isinstance(spec, str):
                self.add_key(name, spec)
            elif isinstance(spec, dict):
                self.add_key(**{**spec, "provider": spec.get("provider", name)})
            else:
                raise TypeError(f"无法识别的 key 规格: {spec!r}")
        return entry

    def add_key(self, provider: str, key_id: str, *, weight: float = 1.0,
                token_quota: int | None = None, rpm_quota: int | None = None,
                token_period: float | None = None, rpm_period: float | None = None) -> ProviderKey:
        """热加单条 key；同 provider 同 key_id 幂等返回既有对象。"""
        name, kid = (provider or "").strip(), (key_id or "").strip()
        if not name or not kid:
            raise ValueError("provider / key_id 都不能为空")
        entry = self._providers.setdefault(name, ProviderEntry(name=name))
        if kid in entry.keys:
            return entry.keys[kid]
        for other in self._providers.values():
            if other.name != name and kid in other.keys:
                raise ProviderConflict(f"key_id={kid!r} 已注册在 provider {other.name!r}，冲突")
        key = ProviderKey(
            provider=name, key_id=kid, weight=float(weight),
            token_quota=token_quota, rpm_quota=rpm_quota,
            token_period=self._token_period if token_period is None else float(token_period),
            rpm_period=self._rpm_period if rpm_period is None else float(rpm_period))
        entry.keys[kid] = key
        return key

    def keys(self) -> list[ProviderKey]:
        return [k for entry in self._providers.values() for k in entry.keys.values()]

    def acquire(self, intent_id: str, *, exclude: Iterable[str] = ()) -> Acquire:
        """拿一个可用 key；拿不到时返回 ``QUEUED`` + 最早可用 ETA，**不抛异常**。

        ``exclude`` 传本轮已尝试过的 key label / key_id，避免同一轮原地打转。
        """
        now = self.now()
        excluded = {str(x) for x in (exclude or ())}
        skipped: list[str] = []
        candidates: list[ProviderKey] = []
        for entry in self._providers.values():
            if entry.is_quarantined(now):
                skipped.append(f"{entry.name}:quarantined")
                continue
            for key in entry.keys.values():
                self._sync_shared_quota(key, now)
                if key.label in excluded or key.key_id in excluded:
                    skipped.append(f"{key.label}:excluded")
                elif key.is_available(now):
                    candidates.append(key)
                else:
                    skipped.append(f"{key.label}:{key.health.value}")
        if not candidates:
            return Acquire(status=AcquireStatus.QUEUED, intent_id=intent_id,
                           eta_seconds=self.queue_eta(now),
                           reason="全部 key 用尽或冷却中：排队等最早可用，不判失败",
                           skipped=tuple(skipped))
        key = self._swrr_pick(candidates)
        key.leased_intent = intent_id
        key.requests_used += 1
        if key.rpm_quota is not None and key.requests_used <= 1:
            key.rpm_window_start = now
        self._shared_quota.record_request(key.key_id, now=now,
                                         rpm_period=key.rpm_period)
        self._picks += 1
        if key.quota_exhausted():
            key.health = KeyHealth.EXHAUSTED
        return Acquire(status=AcquireStatus.READY, intent_id=intent_id, key=key,
                       reason="rotate", skipped=tuple(skipped))

    def pick(self, intent_id: str, *, exclude: Iterable[str] = ()) -> Acquire:
        """``acquire()`` 的同义入口（轮转选点的公开名字）。"""
        return self.acquire(intent_id, exclude=exclude)

    def _swrr_pick(self, candidates: list[ProviderKey]) -> ProviderKey:
        """平滑加权轮转：每轮给候选加权、取最大、再减去总权重。"""
        total, best = 0.0, candidates[0]
        for key in candidates:
            key.swrr += key.effective_weight
            total += key.effective_weight
            if key.swrr > best.swrr:
                best = key
        if total > 0.0:
            best.swrr -= total
        return best

    def queue_eta(self, now: float | None = None) -> float:
        """全部不可用时最早恢复的那条还差几秒（可能为 ``inf``）。"""
        ts = self.now() if now is None else now
        best = math.inf
        for entry in self._providers.values():
            if not entry.keys:
                continue
            quarantine = max(entry.quarantined_until - ts, 0.0)
            for key in entry.keys.values():
                eta = key.availability_eta(ts)
                if not math.isinf(eta):
                    best = min(best, eta + quarantine)
                elif quarantine > 0.0:
                    best = min(best, quarantine)
        return best

    def report_success(self, key: ProviderKey, tokens: int = 0,
                       *, intent_id: str | None = None) -> ProviderKey:
        """成功回报：清零连续失败、累加 token，并**按 intent 记账**。

        ``intent_id`` 省略时用 ``pick()`` 挂上的 ``leased_intent``（最后一次租约，
        下次 pick 才替换）—— 记账永远落在 intent 维度，不会退化成「只挂 task」。
        异步回报晚于下一次 pick 时请显式传 ``intent_id``，别让 token 记到邻居头上。
        """
        if tokens < 0:
            raise ValueError("tokens 不能为负：用量必须单调累加")
        now = self.now()
        intent = intent_id or key.leased_intent or "unknown"
        key.refresh(now)
        key.consecutive_failures, key.last_status, key.last_error = 0, 200, ""
        if key.health in (KeyHealth.COOLING, KeyHealth.DEGRADED):
            key.health = KeyHealth.EXHAUSTED if key.quota_exhausted() else KeyHealth.HEALTHY
        if tokens:
            if key.tokens_used == 0:
                key.token_window_start = now
            key.tokens_used += int(tokens)
            self._shared_quota.record_tokens(key.key_id, tokens=int(tokens),
                                            now=now, token_period=key.token_period)
            bucket = self._usage.setdefault(intent, {})
            bucket[key.provider] = bucket.get(key.provider, 0) + int(tokens)
            self._key_usage[key.label] = self._key_usage.get(key.label, 0) + int(tokens)
            if key.quota_exhausted():
                key.health = KeyHealth.EXHAUSTED
        return key

    def report_failure(self, key: ProviderKey, status: int, error: str = "") -> FailureDecision:
        """失败回报：401/403 换 provider；429/5xx 冷却退避；配额打穿 rotate。"""
        now, code = self.now(), int(status)
        entry = self._providers.get(key.provider)
        key.refresh(now)
        key.consecutive_failures += 1
        key.last_status, key.last_error = code, (error or "")[:200]
        if code in (401, 403):
            key.health = KeyHealth.INVALID
            if entry is not None:
                entry.auth_failure = True
                entry.quarantined_until = max(entry.quarantined_until,
                                               now + self._auth_quarantine)
            nxt = self._next_provider_name(key.provider, now)
            return FailureDecision(
                action=FailoverAction.SWITCH_PROVIDER, status=code, next_provider=nxt,
                reason="认证失败：整个 provider 隔离，立即 failover 到下一个 provider",
                cooldown_seconds=self._auth_quarantine,
                eta_seconds=self._auth_quarantine, retryable=nxt is not None)
        if code == 429 or code >= 500:
            backoff = self._backoff(key.consecutive_failures)
            key.cooldown_until = now + backoff
            key.health = KeyHealth.COOLING
            nxt = self._next_key_label(key, now)
            who = key.provider if nxt else self._next_provider_name(key.provider, now)
            return FailureDecision(
                action=FailoverAction.ROTATE_KEY, status=code, next_provider=who,
                next_key=nxt, cooldown_seconds=backoff, eta_seconds=backoff, retryable=True,
                reason=f"{code}：冷却 {backoff:.0f}s（指数退避+连续失败降权），rotate 下一个 key")
        if code == 402:
            if key.token_quota is not None:
                key.tokens_used = max(key.tokens_used, key.token_quota)
            key.health = KeyHealth.EXHAUSTED
            nxt = self._next_key_label(key, now)
            who = key.provider if nxt else self._next_provider_name(key.provider, now)
            return FailureDecision(
                action=FailoverAction.ROTATE_KEY, status=code, next_provider=who,
                next_key=nxt, eta_seconds=self.queue_eta(now), retryable=True,
                reason="配额打穿：rotate 下一个 key（全用尽则排队）")
        key.health = KeyHealth.DEGRADED
        return FailureDecision(action=FailoverAction.NO_RETRY, status=code,
                               reason=f"{code}：客户端错误，重试只烧配额", retryable=False)

    def _backoff(self, failures: int) -> float:
        return min(self._backoff_base * (2 ** (max(int(failures), 1) - 1)), self._backoff_cap)

    def _next_key_label(self, key: ProviderKey, now: float) -> str | None:
        entry = self._providers.get(key.provider)
        if entry is None or entry.is_quarantined(now):
            return None
        for other in entry.keys.values():
            if other.key_id != key.key_id and other.is_available(now):
                return other.key_id
        return None

    def _next_provider_name(self, exclude: str, now: float) -> str | None:
        for entry in self._providers.values():
            if entry.name == exclude or not entry.keys or entry.is_quarantined(now):
                continue
            if entry.available_keys(now):
                return entry.name
        return None

    def usage_by_intent(self, intent_id: str) -> dict[str, int]:
        """该 intent 在各 provider 上花掉的 token：``{provider: tokens}``。"""
        return dict(self._usage.get(intent_id, {}))

    def total_usage(self) -> int:
        return sum(sum(bucket.values()) for bucket in self._usage.values())

    def key_usage(self) -> dict[str, int]:
        """key 维度明细：``{"provider/key_id": tokens}``。"""
        return dict(self._key_usage)

    def to_dict(self) -> dict[str, Any]:
        """全量快照（JSON 友好）：冷却截止、权重、配额窗口、用量、隔离期。"""
        names = [f.name for f in fields(ProviderKey) if f.name != "swrr"]
        return {
            "version": 1,
            "picks": self._picks,
            "usage": {i: dict(b) for i, b in self._usage.items()},
            "key_usage": dict(self._key_usage),
            "providers": [{
                "name": entry.name, "weight": entry.weight,
                "quarantined_until": entry.quarantined_until,
                "auth_failure": entry.auth_failure,
                "keys": [{**{n: getattr(k, n) for n in names}, "health": k.health.value}
                         for k in entry.keys.values()],
            } for entry in self._providers.values()],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any], *, clock: Callable[[], float] | None = None,
                  **kwargs: Any) -> "ProviderPool":
        """从快照恢复；快照里没有的字段走默认值（向前兼容）。"""
        pool = cls(clock=clock, **kwargs)
        known = {f.name for f in fields(ProviderKey) if f.name != "swrr"}
        for raw in data.get("providers", []) or []:
            entry = ProviderEntry(name=raw["name"], weight=float(raw.get("weight", 1.0)),
                                  quarantined_until=float(raw.get("quarantined_until", 0.0)),
                                  auth_failure=bool(raw.get("auth_failure", False)))
            for item in raw.get("keys", []) or []:
                payload = {k: v for k, v in item.items() if k in known}
                payload["health"] = KeyHealth(payload.get("health", KeyHealth.HEALTHY.value))
                key = ProviderKey(**payload)
                entry.keys[key.key_id] = key
            pool._providers[entry.name] = entry
        pool._usage = {i: dict(b) for i, b in (data.get("usage") or {}).items()}
        pool._key_usage = dict(data.get("key_usage") or {})
        pool._picks = int(data.get("picks", 0))
        return pool

    def __len__(self) -> int:
        return len(self.keys())
