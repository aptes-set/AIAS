"""S2.5-02 / S6-02：intent 级会话隔离——每个 intent 一份独立 TaskContext。

并行跑 N 个 intent 时真正会互相踩的只有三样，这里就盯这三样：

1. **session**：`{task_id}-worker-{n}`，n 在任务内单调递增；同一个 intent 第二次
   `open()` 幂等返回同一个会话（幂等键是 intent_id，不是调用方的自觉），不同
   intent 必拿到不同 session_id。
2. **identity**：凭据引用（credential_ref）+ role。跨 intent 不共享——同一份凭据
   被第二个 intent 认领直接抛 `IsolationError`，避免 A 的登录态串到 B。匿名凭据
   `ANONYMOUS_CREDENTIAL` 是显式登记的可共享项，例外写在代码里而不是口头约定。
3. **workdir**：`work/<task>/<intent>`，拼装全走 `safe_join`；`..`、绝对路径、盘符、
   UNC、控制字符一律拒绝，防止 intent_id 里塞个 `../../etc` 跳出去。

隔离要能断言：`assert_isolated(a, b)` 同比 session_id / 凭据 / workdir，且把「嵌套」
也算重叠（`i3` 与 `i34` 不能互为父子目录，否则 B 的产物会落进 A 的树）。
生命周期 `open -> active -> closed`；`close()` 回收并让出凭据认领，`leaks()` 列出
未关闭会话，`assert_no_leaks()` 在收尾时一声响。只用标准库。
"""
from __future__ import annotations

import os
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

__all__ = [
    "ANONYMOUS_CREDENTIAL", "SESSION_OPEN", "SESSION_ACTIVE", "SESSION_CLOSED",
    "SESSION_STATES", "IntentSessionError", "IsolationError", "PathEscapeError",
    "SessionClosedError", "safe_join", "IntentIdentity", "IntentSession",
    "IntentSessionRegistry",
]

SESSION_OPEN, SESSION_ACTIVE, SESSION_CLOSED = "open", "active", "closed"
SESSION_STATES = frozenset({SESSION_OPEN, SESSION_ACTIVE, SESSION_CLOSED})
ANONYMOUS_CREDENTIAL = "cred:anonymous"   # 未登录探测用，不代表任何主体
_DRIVE_RE = re.compile(r"^[A-Za-z]:")
_CTRL_RE = re.compile(r"[\x00-\x1f]")


class IntentSessionError(RuntimeError):
    """会话层错误基类。"""


class IsolationError(IntentSessionError):
    """session / identity / workdir 发生了重叠。"""


class PathEscapeError(IsolationError):
    """路径片段试图逃出 root（`..`、绝对路径、盘符、UNC、控制字符）。"""


class SessionClosedError(IntentSessionError):
    """会话已回收，不能再用。"""


def safe_join(root: str | os.PathLike[str], *parts: str) -> str:
    """把 parts 安全拼到 root 下并返回绝对路径，越界抛 `PathEscapeError`。

    片段不能为空、不能是绝对路径/盘符/UNC、不能含控制字符；分段后不许出现 `..`；
    拼完再做一次真前缀校验（双保险，抹平平台差异）。
    """
    if not parts:
        raise PathEscapeError("safe_join: 至少需要一个路径片段")
    base = os.path.abspath(str(root))
    out = base
    for raw in parts:
        if raw is None:
            raise PathEscapeError("safe_join: 片段为 None")
        text = str(raw).strip()
        if not text:
            raise PathEscapeError("safe_join: 片段为空")
        if _CTRL_RE.search(text):
            raise PathEscapeError(f"safe_join: 片段含控制字符 {text!r}")
        flat = text.replace("\\", "/")
        if flat.startswith("/") or flat.startswith("//") or _DRIVE_RE.match(flat):
            raise PathEscapeError(f"safe_join: 不接受绝对路径 {text!r}")
        segments = [s for s in flat.split("/") if s not in ("", ".")]
        if any(s == ".." for s in segments):
            raise PathEscapeError(f"safe_join: 片段含 '..' {text!r}")
        if not segments:
            raise PathEscapeError(f"safe_join: 片段归一化后为空 {text!r}")
        out = os.path.join(out, *segments)
    final = os.path.abspath(out)
    if final != base and not final.startswith(base + os.sep):
        raise PathEscapeError(f"safe_join: {final!r} 逃出 {base!r}")
    return final


def _paths_overlap(a: str, b: str) -> bool:
    """两个目录是否相等或互为祖先（normcase 抹平 Windows 大小写与分隔符）。"""
    na, nb = os.path.normcase(os.path.abspath(a)), os.path.normcase(os.path.abspath(b))
    return na == nb or na.startswith(nb + os.sep) or nb.startswith(na + os.sep)


@dataclass
class IntentIdentity:
    """一个 intent 的运行身份：凭据引用 + role（只存引用，不存明文凭据）。"""

    intent_id: str
    credential_ref: str = ANONYMOUS_CREDENTIAL
    role: str = "worker"
    shareable: bool = False

    def __post_init__(self) -> None:
        self.credential_ref = (self.credential_ref or "").strip() or ANONYMOUS_CREDENTIAL
        self.role = (self.role or "worker").strip() or "worker"
        self.shareable = bool(self.shareable) or self.credential_ref == ANONYMOUS_CREDENTIAL

    def to_dict(self) -> Dict[str, Any]:
        """只导出引用与角色；任何 secret 都不该进这个结构。"""
        return {"intent_id": self.intent_id, "credential_ref": self.credential_ref,
                "role": self.role, "shareable": self.shareable}


@dataclass
class IntentSession:
    """一个 intent 的独立 TaskContext：session_id / identity / workdir 三件套。"""

    intent_id: str
    task_id: str
    session_id: str
    identity: IntentIdentity
    workdir: str
    state: str = SESSION_OPEN
    index: int = 0
    created_at: float = field(default_factory=time.time)
    activated_at: Optional[float] = None
    closed_at: Optional[float] = None

    def activate(self) -> "IntentSession":
        """open -> active；已 active 再调幂等，已关闭则报错。"""
        if self.state == SESSION_CLOSED:
            raise SessionClosedError(f"会话 {self.session_id} 已回收，不能激活")
        if self.state == SESSION_OPEN:
            self.state, self.activated_at = SESSION_ACTIVE, time.time()
        return self

    def close(self) -> "IntentSession":
        """回收；重复 close 幂等（不刷新 closed_at）。"""
        if self.state != SESSION_CLOSED:
            self.state, self.closed_at = SESSION_CLOSED, time.time()
        return self

    @property
    def is_open(self) -> bool:
        return self.state in (SESSION_OPEN, SESSION_ACTIVE)

    @property
    def is_closed(self) -> bool:
        return self.state == SESSION_CLOSED

    def require_open(self) -> "IntentSession":
        """写盘/调工具前的前置检查：关掉的会话一律不许再动。"""
        if not self.is_open:
            raise SessionClosedError(f"会话 {self.session_id} 已回收")
        return self

    def path(self, *parts: str) -> str:
        """在本会话 workdir 下安全拼路径（产物一律走这里）。"""
        self.require_open()
        return safe_join(self.workdir, *parts)

    def to_dict(self) -> Dict[str, Any]:
        return {"intent_id": self.intent_id, "task_id": self.task_id,
                "session_id": self.session_id, "identity": self.identity.to_dict(),
                "workdir": self.workdir, "state": self.state, "index": self.index,
                "created_at": self.created_at, "activated_at": self.activated_at,
                "closed_at": self.closed_at}


class IntentSessionRegistry:
    """intent -> 会话的注册表：纯进程内，可注入 work_root / 时钟 / id 工厂。"""

    def __init__(self, work_root: str | os.PathLike[str] = "work", *,
                 clock: Callable[[], float] = time.time,
                 session_id_factory: Optional[Callable[[str, int], str]] = None) -> None:
        self.work_root = os.path.abspath(str(work_root))
        self._clock = clock
        self._id_factory = session_id_factory or (lambda task, n: f"{task}-worker-{n}")
        self._lock = threading.Lock()
        self._sessions: Dict[str, IntentSession] = {}   # intent_id -> 会话（含已关）
        self._active: Dict[str, IntentSession] = {}     # intent_id -> 未关闭会话
        self._seq: Dict[str, int] = {}                  # task_id -> 已分配序号
        self._claims: Dict[str, str] = {}               # credential_ref -> intent_id

    def open(self, task_id: str, intent_id: str, *, role: str = "worker",
             credential_ref: str = ANONYMOUS_CREDENTIAL,
             activate: bool = True) -> IntentSession:
        """打开（或幂等复用）一个 intent 会话。

        - 同一 intent 二次 open：返回同一对象，不新建 session、不重复占号；
        - 不同 intent：必得不同 session_id 与 workdir；
        - 已关闭的 intent 再 open：开新的（序号递增），旧会话留在台账里。
        """
        task, intent = str(task_id or "").strip(), str(intent_id or "").strip()
        if not task or not intent:
            raise IntentSessionError("open 需要非空 task_id 与 intent_id")
        with self._lock:
            existing = self._active.get(intent)
            if existing is not None:
                if existing.task_id != task:
                    raise IsolationError(
                        f"intent {intent} 已属任务 {existing.task_id}，不能挂到 {task}")
                if role:
                    existing.identity.role = role.strip() or existing.identity.role
                return existing
            index = self._seq.get(task, 0) + 1
            ref = (credential_ref or ANONYMOUS_CREDENTIAL).strip() or ANONYMOUS_CREDENTIAL
            owner = self._claims.get(ref)
            if owner is not None and owner != intent and ref != ANONYMOUS_CREDENTIAL:
                raise IsolationError(
                    f"凭据 {ref} 已被 intent {owner} 认领，{intent} 不能共用（串身份）")
            session = IntentSession(
                intent_id=intent, task_id=task,
                session_id=self._id_factory(task, index),
                identity=IntentIdentity(intent_id=intent, credential_ref=ref, role=role),
                workdir=safe_join(self.work_root, task, intent),
                index=index, created_at=self._clock())
            if activate:
                session.activate()
            self._seq[task] = index
            self._claims.setdefault(ref, intent)
            self._sessions[intent] = session
            self._active[intent] = session
            return session

    def get(self, intent_id: str) -> Optional[IntentSession]:
        with self._lock:
            return self._sessions.get(str(intent_id))

    def sessions_of_task(self, task_id: str) -> List[IntentSession]:
        task = str(task_id)
        with self._lock:
            return [s for s in self._sessions.values() if s.task_id == task]

    def close(self, intent_id: str) -> bool:
        """回收一个 intent 的会话并让出凭据认领；返回是否真的关掉了活会话。"""
        key = str(intent_id)
        with self._lock:
            session = self._active.pop(key, None)
            if session is None:
                return False
            session.state, session.closed_at = SESSION_CLOSED, self._clock()
            ref = session.identity.credential_ref
            if self._claims.get(ref) == key:
                self._claims.pop(ref, None)
            return True

    def _require(self, obj: "IntentSession | str") -> IntentSession:
        """接受会话对象或 intent_id，取不到就报错（不猜）。"""
        session = obj if isinstance(obj, IntentSession) else self.get(str(obj))
        if session is None:
            raise IsolationError(f"intent {obj!r} 没有会话，无法比较隔离")
        return session

    def assert_isolated(self, a: "IntentSession | str", b: "IntentSession | str") -> None:
        """断言两 intent 的 session / identity / workdir 三者互不重叠，否则抛错。"""
        left, right = self._require(a), self._require(b)
        if left.intent_id == right.intent_id:
            raise IsolationError(f"同一个 intent ({left.intent_id}) 不能和自己比隔离")
        if left.session_id == right.session_id:
            raise IsolationError(f"session 复用：{left.session_id}")
        ref = left.identity.credential_ref
        if ref == right.identity.credential_ref and ref != ANONYMOUS_CREDENTIAL:
            raise IsolationError(f"凭据 {ref} 被两个 intent 共用（身份串了）")
        if _paths_overlap(left.workdir, right.workdir):
            raise IsolationError(f"workdir 重叠：{left.workdir} vs {right.workdir}")

    def overlaps(self, a: "IntentSession | str", b: "IntentSession | str") -> Optional[str]:
        """不抛错的版本：隔离返回 None，否则返回重叠原因（报表/自检用）。"""
        try:
            self.assert_isolated(a, b)
        except IsolationError as exc:
            return str(exc)
        return None

    def leaks(self) -> List[IntentSession]:
        """还没关闭的会话（按创建时间排序，方便定位是谁忘了收）。"""
        with self._lock:
            return sorted(self._active.values(), key=lambda s: (s.created_at, s.intent_id))

    def assert_no_leaks(self) -> None:
        """收尾一声响：还有未回收的会话就抛错并列出 intent_id。"""
        leaks = [s.intent_id for s in self.leaks()]
        if leaks:
            raise IsolationError(f"存在未回收的 intent 会话: {leaks}")
