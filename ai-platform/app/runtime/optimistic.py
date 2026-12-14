"""S2.5-04：并发写一致性——tree 用版本号 CAS，evidence 用指纹去重。

两件事，两种错法，别混：

1. **tree 写入**（`VersionedTree`）：N 个 intent 并行改同一棵树，后写的不能悄悄
   盖掉先写的。所以写是「读版本 -> 在副本上算 -> 比对版本再提交」的 CAS：版本没变
   才落地并 +1，变了就重算。重试上限 `RETRY_LIMIT=3`（首次不算重试，最多 4 次尝试），
   到顶返回 `requeue=True`——调用方据此把 intent 放回 queued，而不是无限自旋或
   默默丢写。mutate 自己抛错不算冲突（`requeue=False`，错误原样带出），别让 bug
   伪装成竞争。
2. **evidence 写入**（`EvidenceDeduper`）：同一个漏洞被两个 intent 各证一遍是常态，
   落库要幂等。唯一键是 `finding_fingerprint(task_id, vuln_type, url, param)`：
   url 去 fragment、query 排序、host/scheme 小写、去尾斜杠、抹掉默认端口；vuln_type
   与 param 归一化大小写与分隔符。第二次 put 返回同一个 evidence_id 且
   `created=False`，库里只有一条。

并发靠 `threading.Lock` 兜底：树是「锁内取版本、锁外算、锁内比对提交」，允许真
竞态；去重是锁内查-建，配合可注入 store 的原子 `set_if_absent`。存储全进程内，
不碰 redis / 网络。只用标准库。
"""
from __future__ import annotations

import copy
import hashlib
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple
from urllib.parse import parse_qsl, urlsplit

__all__ = [
    "RETRY_LIMIT", "ApplyOutcome", "VersionedTree", "finding_fingerprint",
    "InMemoryEvidenceStore", "PutOutcome", "EvidenceDeduper",
]

RETRY_LIMIT = 3          # 冲突后最多重试 3 次（首次不算），到顶即 requeue


# ---------------------------------------------------------------- tree 的 CAS
@dataclass
class ApplyOutcome:
    """一次 CAS 写的结果；同时支持属性访问与 `(ok, new_version, attempts)` 解包。"""

    ok: bool
    new_version: int
    attempts: int
    requeue: bool = False          # True = 冲突到上限，调用方应把 intent 放回 queued
    error: Optional[str] = None
    intent_id: str = ""

    def __iter__(self) -> Iterator[Any]:
        yield self.ok
        yield self.new_version
        yield self.attempts

    def __bool__(self) -> bool:
        return self.ok

    def to_dict(self) -> Dict[str, Any]:
        return {"ok": self.ok, "new_version": self.new_version,
                "attempts": self.attempts, "requeue": self.requeue,
                "error": self.error, "intent_id": self.intent_id}


class VersionedTree:
    """带版本号的树：写入一律走 `apply` 的 CAS，普通写 `commit` 是给别人对比用的。"""

    def __init__(self, state: Optional[Dict[str, Any]] = None, *,
                 retry_limit: int = RETRY_LIMIT,
                 clock: Callable[[], float] = time.time) -> None:
        self._lock = threading.Lock()
        self._state: Dict[str, Any] = copy.deepcopy(state or {})
        self._version = 0
        self._retry_limit = max(0, int(retry_limit))
        self._clock = clock
        self._conflicts = 0
        self._history: List[Dict[str, Any]] = []

    # --- 读
    @property
    def version(self) -> int:
        with self._lock:
            return self._version

    @property
    def state(self) -> Dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._state)

    def snapshot(self) -> Tuple[Dict[str, Any], int]:
        """(状态副本, 版本号) —— 一次锁内取齐，避免读到半新半旧。"""
        with self._lock:
            return copy.deepcopy(self._state), self._version

    @property
    def conflicts(self) -> int:
        with self._lock:
            return self._conflicts

    @property
    def history(self) -> List[Dict[str, Any]]:
        with self._lock:
            return list(self._history)

    # --- 无条件写（plain writer：只 bump 版本，不做 CAS）
    def commit(self, state: Dict[str, Any], intent_id: str = "") -> int:
        """直接落地一个新状态并 +1；CAS 写者会把它看成冲突来源。"""
        with self._lock:
            self._state = copy.deepcopy(state)
            self._version += 1
            self._record(intent_id, self._version, "commit")
            return self._version

    # --- CAS 写
    def apply(self, intent_id: str, mutate: Callable[[Dict[str, Any]], Any],
              base_version: Optional[int] = None,
              max_retries: Optional[int] = None) -> ApplyOutcome:
        """CAS 写入：`mutate(状态副本)` 返回新状态（返回 None 表示就地改副本）。

        - `base_version` 省略表示「以当前版本为基准」；给了过期版本算一次冲突；
        - 提交前再比对一次版本，变了就丢弃本次计算重来（真并发下这才叫乐观锁）；
        - 重试到上限仍冲突 -> `requeue=True`，版本号返回当前真实版本。
        """
        limit = self._retry_limit if max_retries is None else max(0, int(max_retries))
        attempts = 0
        pending = base_version
        while True:
            attempts += 1
            with self._lock:
                current = self._version
            base = current if pending is None else int(pending)
            if base != current:                     # 调用方拿的基准已经过期
                self._bump_conflict()
                if attempts - 1 >= limit:
                    return ApplyOutcome(False, current, attempts, requeue=True,
                                        error=f"base_version={base} 已过期（当前 {current}）",
                                        intent_id=intent_id)
                pending = None
                continue
            with self._lock:                        # 锁外算，锁内只比对提交
                working = copy.deepcopy(self._state)
            try:
                produced = mutate(working)
            except Exception as exc:                # mutate 的 bug 不是冲突，别回 queued
                return ApplyOutcome(False, base, attempts, requeue=False,
                                    error=f"mutate 抛错: {exc!r}", intent_id=intent_id)
            new_state = working if produced is None else produced
            if not isinstance(new_state, dict):
                return ApplyOutcome(False, base, attempts, requeue=False,
                                    error=f"mutate 必须返回 dict 或 None，拿到 {type(new_state).__name__}",
                                    intent_id=intent_id)
            with self._lock:
                if self._version != base:           # 提交点版本变了 -> 冲突
                    self._conflicts += 1
                    if attempts - 1 >= limit:
                        return ApplyOutcome(False, self._version, attempts, requeue=True,
                                            error="版本冲突重试到上限", intent_id=intent_id)
                    pending = None
                    continue
                self._state = copy.deepcopy(new_state)
                self._version = base + 1
                self._record(intent_id, self._version, "cas")
                return ApplyOutcome(True, self._version, attempts, requeue=False,
                                    intent_id=intent_id)

    def _bump_conflict(self) -> None:
        with self._lock:
            self._conflicts += 1

    def _record(self, intent_id: str, version: int, kind: str) -> None:
        self._history.append({"intent_id": intent_id, "version": version,
                              "kind": kind, "at": self._clock()})
        if len(self._history) > 512:                # 审计留最近 512 条足够定位
            del self._history[: len(self._history) - 512]


# ------------------------------------------------------------ evidence 去重
def _norm_token(value: Any) -> str:
    """归一化大小写与分隔符：'SQL Injection' / 'sql_injection' -> 'sql_injection'。"""
    text = str(value or "").strip().lower()
    return re.sub(r"[^0-9a-z]+", "_", text).strip("_")


def _norm_url(url: Any) -> str:
    """url 归一化：去 fragment、host/scheme 小写、去默认端口、query 排序、去尾斜杠。"""
    text = str(url or "").strip()
    if not text:
        raise ValueError("finding_fingerprint: url 不能为空")
    text = text.split("#", 1)[0]
    if "://" not in text:
        text = "http://" + text.lstrip("/")
    parts = urlsplit(text)
    scheme = (parts.scheme or "http").lower()
    host = (parts.hostname or "").lower()
    default_port = {"http": 80, "https": 443}.get(scheme)
    port = parts.port
    netloc = host if (not port or port == default_port) else f"{host}:{port}"
    path = (parts.path or "/").rstrip("/") or "/"
    query = "&".join(f"{k}={v}" for k, v in sorted(parse_qsl(parts.query, keep_blank_values=True)))
    return f"{scheme}://{netloc}{'' if path == '/' else path}{'?' + query if query else ''}"


def finding_fingerprint(task_id: Any, vuln_type: Any, url: Any, param: Any = "") -> str:
    """evidence 唯一键：同一 (task, 漏洞类型, 归一化 url, 参数) 必得同一指纹。"""
    canonical = "|".join((_norm_token(task_id), _norm_token(vuln_type),
                          _norm_url(url), _norm_token(param)))
    return "fp_" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:32]


class InMemoryEvidenceStore:
    """可注入的最小存储接口：get / set_if_absent / __len__ / items。

    生产上换成 redis 实现即可（`set_if_absent` = `SET key val NX`）；去重语义不依赖
    具体后端，只依赖「同一 key 只有一次插入成功」。
    """

    def __init__(self) -> None:
        self._data: Dict[str, Dict[str, Any]] = {}
        self._lock = threading.Lock()

    def get(self, key: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            return copy.deepcopy(self._data.get(key))

    def set_if_absent(self, key: str, value: Dict[str, Any]) -> bool:
        with self._lock:
            if key in self._data:
                return False
            self._data[key] = copy.deepcopy(value)
            return True

    def items(self) -> List[Tuple[str, Dict[str, Any]]]:
        with self._lock:
            return [(k, copy.deepcopy(v)) for k, v in self._data.items()]

    def __len__(self) -> int:
        with self._lock:
            return len(self._data)


@dataclass
class PutOutcome:
    """一次 evidence 写入结果；解包即 `(evidence_id, created)`。"""

    evidence_id: str
    created: bool
    fingerprint: str
    record: Dict[str, Any] = field(default_factory=dict)

    def __iter__(self) -> Iterator[Any]:
        yield self.evidence_id
        yield self.created


class EvidenceDeduper:
    """按指纹幂等的 evidence 写入器：重复写返回既有 id，且 `created=False`。"""

    def __init__(self, store: Optional[InMemoryEvidenceStore] = None) -> None:
        self._store = store if store is not None else InMemoryEvidenceStore()
        self._lock = threading.Lock()
        self._created = 0
        self._duplicates = 0

    @property
    def store(self) -> InMemoryEvidenceStore:
        return self._store

    @property
    def created_count(self) -> int:
        return self._created

    @property
    def duplicate_count(self) -> int:
        return self._duplicates

    def put(self, payload: Optional[Dict[str, Any]] = None, **fields: Any) -> PutOutcome:
        """写入/复用一条 evidence：payload 与关键字合并，后者的非 None 值优先。"""
        data: Dict[str, Any] = dict(payload or {})
        data.update({k: v for k, v in fields.items() if v is not None})
        fp = finding_fingerprint(data.get("task_id"), data.get("vuln_type"),
                                 data.get("url"), data.get("param", ""))
        with self._lock:
            existing = self._store.get(fp)
            if existing is not None:
                self._duplicates += 1
                return PutOutcome(existing["evidence_id"], False, fp, existing)
            record = dict(data)
            record.update({"evidence_id": "ev_" + uuid.uuid4().hex, "fingerprint": fp})
            if self._store.set_if_absent(fp, record):
                self._created += 1
                return PutOutcome(record["evidence_id"], True, fp, record)
            existing = self._store.get(fp) or record   # 极端竞态兜底：绝不产生第二条
            self._duplicates += 1
            return PutOutcome(existing["evidence_id"], False, fp, existing)

    def get(self, fingerprint: str) -> Optional[Dict[str, Any]]:
        return self._store.get(fingerprint)

    def __len__(self) -> int:
        return len(self._store)
