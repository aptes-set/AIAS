"""任务状态机 + 落库 CAS：``task_state`` / ``task_transition`` / ``finding_status_history``。

三张表的分工在 ``schema_b1.sql`` 的段落注释里；这里是判据与写入：

::

    task_state    投影：一行 = 状态 + version（乐观锁）
    task_transition 事实：append-only，一次迁移一行
    finding_status_history 事实：finding 状态变更一行

**为什么要有这个模块**：状态机在 AIAS 里已经被写过两遍——``app/retest/retest_service.py``
（内存复测状态机，``TRANSITIONS`` + ``assert_transition``）与
``app/findings/retest_store.py``（落库版，映射回同一套判据）。此处第三次出现，所以
**照抄判据的写法、不照抄判据本身**：迁移表仍然是「显式数据 + 逐条可遍历」，非法迁移
仍然抛带「允许集」的错误，区别是这次每一条迁移都要落库、还要能被重放对账。

四条硬约束（都来自并发，不是洁癖）：

1. **状态与 version 一起走 CAS**：只写状态不写版本，等于给了两个写者「都读到 WAITING、
   都改成 RUNNING 却都以为自己赢了」的机会；``bump_version`` 让第二次写必输。
2. **非法迁移先炸，且不写任何行**：``assert_task_transition`` 在 UPDATE 之前跑，
   因为把它放到 CAS 之后会让「非法」被误报成「版本过期」，调用方的重试循环会一直
   重试一条永远不会成功的迁移（见 ``tests/test_db_state_machine.py`` 里
   「非法迁移不重试」那条）。
3. **状态与审计行同一事务**：``transition_task`` 里 UPDATE 与 INSERT 都在
   ``transaction(conn)`` 内；任何一个失败都不留只有半边的一句话。
4. **重放必须能发现篡改**：``replay`` 从初始态沿 ``task_transition`` 走一遍，逐条校验
   「from == 当前态」「这条边合法」，最后比对投影；任何一步不符抛
   ``TransitionReplayMismatch``。append-only 挡得住 UPDATE/DELETE，挡不住有人直接
   INSERT 一条伪造的迁移——所以需要重放，而不是一句「表是只追加的，肯定没被改过」。

状态取值域对齐 backend ``common/TaskStatus.java`` 的 ``code()``：
``WAITING / RUNNING / FINISHED / FAILED / STOPPED``。ARTEX 侧的历史词汇
（``created`` / ``paused`` / ``done`` / ``timeout`` …）由
:func:`normalize_task_state` 折成规范值——**归一化在入口做一次**，库里永远只有一种写法。
"""

from __future__ import annotations

import time
from typing import Any, Callable

from app.db.cas import CASConflict, bump_version, cas_update
from app.db.conn import transaction

__all__ = [
    "INITIAL_TASK_STATE",
    "TASK_STATES",
    "TASK_TRANSITIONS",
    "TERMINAL_TASK_STATES",
    "IllegalFindingStatus",
    "IllegalTaskTransition",
    "StaleFindingStatus",
    "StaleTaskVersion",
    "TaskNotFound",
    "TaskStateError",
    "TransitionReplayMismatch",
    "UnknownTaskState",
    "assert_task_transition",
    "current_state",
    "ensure_task_state",
    "normalize_task_state",
    "replay",
    "set_clock",
    "transition_finding",
    "transition_task",
]


# ---------------------------------------------------------------------- 取值域

#: 任务状态，逐字照 backend ``common/TaskStatus.java`` 的 ``code()``。
#: 顺序即文档顺序（``WAITING`` 出生、``RUNNING`` 执行、三档终态）。
TASK_STATES: tuple[str, ...] = ("WAITING", "RUNNING", "FINISHED", "FAILED", "STOPPED")

#: 初始态：``ensure_task_state`` 建行时写它，``replay`` 也把它当重放起点。
INITIAL_TASK_STATE = "WAITING"

#: 终态：结论已定，不可再迁到另一个终态（对齐 ARTEX ``SetTerminalStatusGuarded``：
#: 第一个终态赢）。唯一出边是回 ``WAITING``（重跑），对齐 ARTEX ``SetStatus`` 允许
#: 非终态回退并把 ``completed_at`` 清掉的语义。
TERMINAL_TASK_STATES: frozenset[str] = frozenset({"FINISHED", "FAILED", "STOPPED"})

#: 迁移表写成显式数据而不是 if 串：合法迁移能被测试逐条遍历，评审一眼看完。
#: 刻意**没有**的边：``WAITING → FINISHED``（没跑过怎么会跑完）、
#: 终态 → 终态（第一个终态赢）、``RUNNING → RUNNING``（重复提交不是迁移）。
TASK_TRANSITIONS: dict[str, frozenset[str]] = {
    "WAITING": frozenset({"RUNNING", "STOPPED"}),
    "RUNNING": frozenset({"FINISHED", "FAILED", "STOPPED"}),
    "FINISHED": frozenset({"WAITING"}),
    "FAILED": frozenset({"WAITING"}),
    "STOPPED": frozenset({"WAITING"}),
}

#: 历史词汇 → 规范值。ARTEX 的 ``paused`` 也在这里：AIAS backend 没有 PAUSED 档
#: （挂起由布尔位表达，ARTEX ``tasks.paused`` 同样是独立列），所以「暂停」在状态机
#: 视角只是「等在那儿」，折成 ``WAITING``。
_TASK_STATE_ALIASES: dict[str, str] = {
    "waiting": "WAITING", "created": "WAITING", "pending": "WAITING",
    "queued": "WAITING", "paused": "WAITING", "idle": "WAITING",
    "running": "RUNNING", "verifying": "RUNNING", "active": "RUNNING",
    "in_progress": "RUNNING", "in-progress": "RUNNING",
    "finished": "FINISHED", "done": "FINISHED", "completed": "FINISHED",
    "succeeded": "FINISHED", "success": "FINISHED",
    "failed": "FAILED", "error": "FAILED", "timeout": "FAILED", "timed_out": "FAILED",
    "stopped": "STOPPED", "cancelled": "STOPPED", "canceled": "STOPPED",
    "aborted": "STOPPED", "killed": "STOPPED",
}


# ---------------------------------------------------------------------- 错误


class TaskStateError(ValueError):
    """状态机的**业务**错误：带 ``code``，上层按码分支而不是匹配中文文案。"""

    ILLEGAL_TRANSITION = "illegal_task_transition"
    UNKNOWN_STATE = "unknown_task_state"
    TASK_REQUIRED = "task_id_required"
    TASK_NOT_FOUND = "task_not_found"
    STALE_VERSION = "stale_task_version"
    REPLAY_MISMATCH = "transition_replay_mismatch"
    INVALID_FINDING_STATUS = "invalid_finding_status"
    FINDING_NOT_FOUND = "finding_not_found"
    STALE_FINDING_STATUS = "stale_finding_status"
    ACTOR_REQUIRED = "actor_required"

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"[{code}] {message}")
        self.code = str(code)
        self.message = str(message)


class IllegalTaskTransition(TaskStateError):
    """非法迁移：**语义**错误，重试没有意义（所以不是 ``CASConflict``）。

    消息里必须带「允许去哪儿」：只说「不能从 FINISHED 到 FAILED」，看日志的人还得
    回去翻迁移表；带上允许集，一眼就知道该往哪写。
    """

    def __init__(self, from_state: Any, to_state: Any, allowed: Any = (), *,
                 note: str = "") -> None:
        self.from_state = "" if from_state is None else str(from_state)
        self.to_state = "" if to_state is None else str(to_state)
        self.allowed = frozenset(str(item) for item in (allowed or ()))
        tail = f"（{note}）" if note else ""
        super().__init__(
            TaskStateError.ILLEGAL_TRANSITION,
            f"任务状态不能从 {self.from_state or '空'} 迁移到 {self.to_state}；"
            f"允许：{sorted(self.allowed) or '无（终态不可迁）'}{tail}",
        )


class UnknownTaskState(TaskStateError):
    """认不出的状态名：不猜成任何一档（猜成 WAITING 会让一条错拼变成一次合法重跑）。"""

    def __init__(self, value: Any) -> None:
        self.value = value
        super().__init__(
            TaskStateError.UNKNOWN_STATE,
            f"state={value!r} 不是已知任务状态；允许 {list(TASK_STATES)}"
            "（历史词汇如 created/done/timeout 会自动归一化）",
        )


class TaskNotFound(TaskStateError):
    """``task_state`` 里没有这一行。先 ``ensure_task_state`` 建行，再迁移。"""

    def __init__(self, task_id: Any) -> None:
        self.task_id = "" if task_id is None else str(task_id)
        super().__init__(
            TaskStateError.TASK_NOT_FOUND,
            f"task {self.task_id!r} 没有状态行；先调 ensure_task_state 建初始行",
        )


class StaleTaskVersion(TaskStateError, CASConflict):
    """``expect_version`` 过期（或 CAS 被别人抢先）：**唯一可重试**的状态机错误。

    两个基类是有意的：既是业务错误（带 ``code`` 与 ``current_version`` 供上层组装
    409），又是 :class:`app.db.cas.CASConflict`（于是 ``cas_retry`` 会重试它，而
    :class:`IllegalTaskTransition` 会立刻穿透）。
    """

    def __init__(self, task_id: Any, current_version: int, *,
                 expect_version: int | None = None) -> None:
        self.task_id = "" if task_id is None else str(task_id)
        self.current_version = int(current_version)
        self.expect_version = None if expect_version is None else int(expect_version)
        self.attempts = 0                     # CASConflict 的形状，cas_retry 不读，但别缺
        detail = f"task {self.task_id!r} 当前 version={self.current_version}"
        if self.expect_version is not None:
            detail = f"expect_version={self.expect_version} 已过期，{detail}"
        TaskStateError.__init__(self, TaskStateError.STALE_VERSION, detail)


class TransitionReplayMismatch(TaskStateError):
    """重放对不上：``task_transition`` 与 ``task_state`` 说的不是同一件事。"""

    def __init__(self, task_id: Any, detail: str) -> None:
        self.task_id = "" if task_id is None else str(task_id)
        self.detail = str(detail)
        super().__init__(
            TaskStateError.REPLAY_MISMATCH,
            f"task {self.task_id!r} 重放不一致：{self.detail}",
        )


class IllegalFindingStatus(TaskStateError):
    """finding 状态不在九档白名单内（白名单单一来源：``valid_finding_status()``）。"""

    def __init__(self, status: Any, allowed: Any) -> None:
        self.status = status
        self.allowed = tuple(allowed or ())
        super().__init__(
            TaskStateError.INVALID_FINDING_STATUS,
            f"status={status!r} 非法；允许 {list(self.allowed)}",
        )


class StaleFindingStatus(TaskStateError, CASConflict):
    """finding 在我们读完之后被别人改了：``findings`` 没有版本列，用状态本身当期望值。

    既是业务错误，也是冲突（可重试）：重试路径会重新读状态再 CAS，与任务版本过期
    完全同构。
    """

    def __init__(self, finding_id: Any, current_status: str, *,
                 expect_status: str | None = None) -> None:
        self.finding_id = finding_id
        self.current_status = str(current_status or "")
        self.expect_status = None if expect_status is None else str(expect_status)
        self.attempts = 0
        detail = f"finding {finding_id!r} 当前 status={self.current_status!r}"
        if self.expect_status is not None:
            detail = f"期望 status={self.expect_status!r} 已不成立，{detail}"
        TaskStateError.__init__(self, TaskStateError.STALE_FINDING_STATUS, detail)


# ------------------------------------------------------------------ 时钟注入

#: 模块时钟。抽成可替换的模块级变量：本层没有构造器可以注入，而测试要断言
#: 「同一次调用里写入的所有时间戳相同」。
_CLOCK: Callable[[], float] = time.time


def set_clock(clock: Callable[[], float] | None = None) -> None:
    """换掉模块时钟（测试/回放用）；``None`` = 恢复 ``time.time``。"""
    global _CLOCK
    _CLOCK = time.time if clock is None else clock


def _now() -> float:
    return float(_CLOCK())


# ---------------------------------------------------------------------- 归一化


def normalize_task_state(value: Any) -> str:
    """任意写法 → 规范状态；认不出抛 :class:`UnknownTaskState`。

    规范值原样返回（省一次查表），大小写不敏感的别名表见 ``_TASK_STATE_ALIASES``。
    ``Enum`` 成员按 ``value`` 取——调用方手里的 ``TaskStatus`` 是哪个框架的枚举都行，
    只要是 ``str`` 枚举。
    """
    if isinstance(value, str):
        raw = value.strip()
        if raw in TASK_STATES:
            return raw
        mapped = _TASK_STATE_ALIASES.get(raw.lower())
        if mapped is not None:
            return mapped
    enum_value = getattr(value, "value", None)
    if isinstance(enum_value, str) and enum_value is not value:
        return normalize_task_state(enum_value)
    raise UnknownTaskState(value)


def assert_task_transition(from_state: Any, to_state: Any) -> None:
    """状态机闸门：非法迁移抛 :class:`IllegalTaskTransition`（消息带允许集）。

    来源状态认不出时**不**抛 ``UnknownTaskState`` 而是抛非法迁移（允许集为空）：
    库里出现一个谁都不认识的状态，语义就是「它哪儿也去不了」，这与
    ``retest_service.assert_transition`` 对未知状态的处理一致。目标状态认不出才抛
    ``UnknownTaskState``——那是调用方拼错了，属于编程错误。
    """
    target = normalize_task_state(to_state)
    try:
        source = normalize_task_state(from_state)
    except UnknownTaskState:
        raise IllegalTaskTransition(from_state, target, frozenset(),
                                    note="来源状态不在取值域内") from None
    allowed = TASK_TRANSITIONS.get(source, frozenset())
    if target not in allowed:
        raise IllegalTaskTransition(source, target, allowed)


def _require_task_id(task_id: Any) -> str:
    key = "" if task_id is None else str(task_id).strip()
    if not key:
        raise TaskStateError(TaskStateError.TASK_REQUIRED, "task_id 不能为空")
    return key


def _require_actor(actor: Any) -> str:
    """``actor`` 必填：审计行里没有操作者，等于事后查不出「谁把它改回 RUNNING 的」。"""
    value = "" if actor is None else str(actor).strip()
    if not value:
        raise TaskStateError(
            TaskStateError.ACTOR_REQUIRED,
            "actor 不能为空：task_transition/finding_status_history 是审计事实，必须记操作者",
        )
    return value


def _task_row(conn: Any, task_id: Any) -> tuple[str, str, int, float] | None:
    """读投影行；列序固定为 ``(task_id, state, version, updated_at)``，按下标取。

    按下标而不是按名字：测试可能给一个没有 ``row_factory`` 的连接，``row["state"]``
    会 ``TypeError``，而这种错误和被断言的行为无关。
    """
    row = conn.execute(
        "SELECT task_id, state, version, updated_at FROM task_state WHERE task_id = ?",
        (_require_task_id(task_id),),
    ).fetchone()
    if row is None:
        return None
    return (str(row[0]), str(row[1]), int(row[2]), float(row[3]))


# ---------------------------------------------------------------------- 建行


def ensure_task_state(conn: Any, task_id: Any, *, now: float | None = None) -> dict[str, Any]:
    """幂等建初始行（``WAITING`` / ``version=0``），返回当前投影。

    只允许出生在 ``WAITING``：想直接落一个 ``RUNNING``/``FINISHED`` 的老任务，就走
    真实迁移（``WAITING → RUNNING → …``）留下审计行；否则 ``replay`` 会因为「第一行
    之前的状态无从得知」而永远对不上账。``ON CONFLICT DO NOTHING`` 让重复调用安全，
    也让并发建行只有一个赢家却都不报错。
    """
    key = _require_task_id(task_id)
    stamp = _now() if now is None else float(now)
    with transaction(conn) as cur:
        cur.execute(
            "INSERT INTO task_state(task_id, state, version, updated_at) "
            "VALUES (?, ?, 0, ?) ON CONFLICT(task_id) DO NOTHING",
            (key, INITIAL_TASK_STATE, stamp),
        )
    current = _task_row(conn, key)
    if current is None:  # pragma: no cover - 插入成功却读不到，说明库被换了
        raise TaskNotFound(key)
    return {"task_id": current[0], "state": current[1], "version": current[2],
            "updated_at": current[3]}


def current_state(conn: Any, task_id: Any) -> dict[str, Any]:
    """读投影：``{task_id, state, version, updated_at}``；没有这一行抛 ``TaskNotFound``。"""
    row = _task_row(conn, task_id)
    if row is None:
        raise TaskNotFound(task_id)
    return {"task_id": row[0], "state": row[1], "version": row[2], "updated_at": row[3]}


# ------------------------------------------------------------------ 任务迁移


def transition_task(
    conn: Any,
    task_id: Any,
    to_state: Any,
    *,
    actor: str,
    reason: str = "",
    expect_version: int | None = None,
) -> dict[str, Any]:
    """把任务迁到 ``to_state``：CAS 落库（状态 + version）+ 写一条 ``task_transition``。

    顺序是刻意的，**每步都在同一个 ``BEGIN IMMEDIATE`` 事务里**：

    1. 读投影（拿当前状态与版本，事务内读到的就是写锁保护下的值）；
    2. ``expect_version`` 对不上 → :class:`StaleTaskVersion`（带 ``current_version``）。
       放在合法性检查**之前**：重复提交同一条迁移的调用方拿到的应该是「你的版本过期
       了」，而不是「RUNNING 不能迁到 RUNNING」——后者会让人去查状态机，而真正的问题
       是他手里握着一份旧视图；
    3. :func:`assert_task_transition` 判合法性 → 非法抛 :class:`IllegalTaskTransition`，
       此时代码路径上**还没有任何写**，库内零变化；
    4. :func:`app.db.cas.bump_version` 做 CAS：``WHERE task_id IS ? AND version IS ?``，
       没抢到（别人在这几微秒里改了）→ 重读版本 → :class:`StaleTaskVersion`；
    5. 写审计行；提交。

    返回值里既有 ``version``（新版本）也有 ``transition_id``（审计行号），调用方
    不必回头再查一遍（两次查之间可能已经又迁了一次）。
    """
    key = _require_task_id(task_id)
    target = normalize_task_state(to_state)
    who = _require_actor(actor)
    note = "" if reason is None else str(reason)
    stamp = _now()
    with transaction(conn) as cur:
        row = cur.execute(
            "SELECT task_id, state, version, updated_at FROM task_state WHERE task_id = ?",
            (key,),
        ).fetchone()
        if row is None:
            raise TaskNotFound(key)
        source, version = str(row[1]), int(row[2])
        if expect_version is not None and int(expect_version) != version:
            raise StaleTaskVersion(key, version, expect_version=int(expect_version))
        assert_task_transition(source, target)
        bumped = bump_version(
            conn, "task_state", key,
            expect_version=version,
            set_values={"state": target, "updated_at": stamp},
            id_field="task_id",
        )
        if bumped is None:
            fresh = cur.execute(
                "SELECT version FROM task_state WHERE task_id = ?", (key,)
            ).fetchone()
            current_version = version if fresh is None else int(fresh[0])
            raise StaleTaskVersion(key, current_version,
                                   expect_version=int(expect_version)
                                   if expect_version is not None else version)
        cur.execute(
            "INSERT INTO task_transition(task_id, from_state, to_state, actor, reason, "
            "created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (key, source, target, who, note, stamp),
        )
        transition_id = int(cur.lastrowid or 0)
    return {
        "task_id": key,
        "from_state": source,
        "state": target,
        "version": bumped,
        "updated_at": stamp,
        "transition_id": transition_id,
        "actor": who,
        "reason": note,
    }


# ------------------------------------------------------------------ finding 迁移


def transition_finding(
    conn: Any, finding_id: Any, to_status: Any, *, actor: str
) -> dict[str, Any]:
    """改 finding 状态并留一条 ``finding_status_history``，同样走 CAS。

    与 :func:`transition_task` 的两点差别，都是因为 ``findings`` 没有版本列：

    - **期望值就是状态本身**：``cas_update(..., expect={"status": current})``。所以
      「读完之后被别人改成别的状态」会以「0 行受影响」暴露成
      :class:`StaleFindingStatus`（带 ``current_status``），而不是静默盖掉别人的结论；
    - **同状态重复提交不写历史**：``open → open`` 不是一次状态变更，写进去只会让历史表
      被重试噪声灌满（``changed=False``）。真正的变更没有迁移表可判——ARTEX
      ``SetFindingStatus`` 也是任意档到任意档，判据只有九档白名单。

    白名单**不复制**：直接取 ``app.findings.store.valid_finding_status()``。复制一份
    的必然结局是「DDL 加了第十档，这里还拒」。导入放在函数内是刻意的：``app.db`` 包
    被初始化时不该把 ``app.findings`` 整包拖进来（那包里又 import ``app.db.conn``，
    包初始化顺序会变得很脆）。
    """
    from app.findings.store import valid_finding_status

    allowed = tuple(valid_finding_status())
    target = "" if to_status is None else str(to_status).strip()
    if target not in allowed:
        raise IllegalFindingStatus(to_status, allowed)
    who = _require_actor(actor)
    fid = int(finding_id)
    stamp = _now()
    with transaction(conn) as cur:
        row = cur.execute("SELECT id, status FROM findings WHERE id = ?", (fid,)).fetchone()
        if row is None:
            raise TaskStateError(
                TaskStateError.FINDING_NOT_FOUND, f"finding {fid} 不存在，无法改状态"
            )
        current = str(row[1])
        if current == target:
            return {"finding_id": fid, "from_status": current, "status": current,
                    "changed": False, "history_id": 0, "actor": who,
                    "updated_at": stamp}
        won = cas_update(
            conn, "findings", fid,
            expect={"status": current},
            set_values={"status": target},
        )
        if not won:
            fresh = cur.execute("SELECT status FROM findings WHERE id = ?", (fid,)).fetchone()
            raise StaleFindingStatus(fid, "" if fresh is None else str(fresh[0]),
                                     expect_status=current)
        cur.execute(
            "INSERT INTO finding_status_history(finding_id, from_status, to_status, actor, "
            "created_at) VALUES (?, ?, ?, ?, ?)",
            (fid, current, target, who, stamp),
        )
        history_id = int(cur.lastrowid or 0)
    return {"finding_id": fid, "from_status": current, "status": target, "changed": True,
            "history_id": history_id, "actor": who, "updated_at": stamp}


# ---------------------------------------------------------------------- 重放


def replay(conn: Any, task_id: Any) -> list[dict[str, Any]]:
    """按 ``task_transition`` 重放，断言终点 == ``task_state.state``；返回重放出的历史。

    重放不是「再跑一遍副作用」，只是**对账**：从 :data:`INITIAL_TASK_STATE` 起，逐条
    要求

    1. ``from_state`` 等于重放中的当前态（链条不断）；
    2. 这条边在 :data:`TASK_TRANSITIONS` 里合法（没有凭空跳档）；
    3. 最后落点等于投影里的 ``state``（投影没被手改）。

    任一条不成立抛 :class:`TransitionReplayMismatch`。为什么把「边不合法」也归到重放
    不一致而不是 ``IllegalTaskTransition``：历史里出现一条非法边时，问题不是「现在
    想迁但迁不动」，而是「这条历史不该存在」——这是数据完整性问题，消息里带上行号与
    原因，运维该去查那条行是谁插的。

    新任务（只有 ``ensure_task_state``、没有迁移）返回空列表，并要求投影仍是初始态：
    否则「一建行就是 RUNNING」这种伪造投影也会被当成正常。
    """
    key = _require_task_id(task_id)
    stored = current_state(conn, key)
    rows = conn.execute(
        "SELECT id, from_state, to_state, actor, reason, created_at FROM task_transition "
        "WHERE task_id = ? ORDER BY id ASC",
        (key,),
    ).fetchall()
    state = INITIAL_TASK_STATE
    history: list[dict[str, Any]] = []
    for row in rows:
        row_id, source, target = int(row[0]), str(row[1]), str(row[2])
        if source != state:
            raise TransitionReplayMismatch(
                key, f"第 {row_id} 条 from_state={source} 与重放当前态 {state} 不符"
            )
        try:
            assert_task_transition(source, target)
        except IllegalTaskTransition as exc:
            raise TransitionReplayMismatch(
                key, f"第 {row_id} 条迁移非法（{source} → {target}）：{exc.message}"
            ) from exc
        state = target
        history.append({
            "id": row_id, "task_id": key, "from_state": source, "to_state": target,
            "actor": str(row[3]), "reason": str(row[4]), "created_at": float(row[5]),
        })
    if state != stored["state"]:
        raise TransitionReplayMismatch(
            key, f"重放到 {state}，但 task_state.state={stored['state']}（投影被改过？）"
        )
    return history
