"""``finding_retests`` 的持久化：活跃唯一、状态机闸门、重启恢复。

对齐 ARTEX ``db/finding_retests.go``（``listActiveFindingRetests`` /
``listFindingRetests`` / ``startFindingRetest`` / ``finishRetest``）。

这一层与 :mod:`app.retest.retest_service` 的关系是**判据复用、状态落库**：

- 状态机**不重写**：每次迁移都过 ``retest_service.assert_transition``。DDL 的
  ``finding_retests.status`` 是五档（pending/running/completed/failed/stopped），
  而状态机说的是 queued/running/done/error——两套枚举各说各话迟早出事，所以
  映射只写在这一处（``_DB_TO_STATE`` / ``_STATE_TO_DB``），映射后立刻交给
  ``assert_transition`` 判定，非法迁移抛带 ``illegal_transition`` 码的
  :class:`retest_service.RetestError`。
- 结论取值**不重写**：``verdict`` 先过 ``retest_service.coerce_verdict``
  （认不出就炸，不猜成 inconclusive），再按 DDL 的三档落库。
- 「同一 finding 同时只有一条活跃复测」由部分唯一索引
  ``idx_finding_retests_active`` 保证；本层只负责把 ``sqlite3.IntegrityError``
  翻译成「已存在的那条 + False」，不自己做「先查再插」——那中间有窗口。

一个必须写明的例外：``pending → failed`` **不**走状态机。会话还没起来就被判失败
属于「取消」，不是「跑完了」，状态机里没有这条边（queued 只能进 running），
硬塞进去会让「queued 必须真的跑过」这个语义消失。因此
:func:`fail_pending_for_conversation` 对 ``running`` 行过闸门、对 ``pending``
行直接置失败，并在 ``error`` 里留下原因。
"""

from __future__ import annotations

import sqlite3
import time
import uuid
from typing import Any

from app.db.conn import transaction
from app.findings.models import ActiveRetest, Retest
from app.retest.retest_service import (
    TRANSITIONS,
    RetestError,
    RetestErrorCode,
    RetestState,
    RetestVerdict,
    assert_transition,
    coerce_verdict,
)

__all__ = [
    "ACTIVE_RETEST_STATUSES",
    "RETEST_STATUSES",
    "RETEST_TIMEOUT_S",
    "TERMINAL_RETEST_STATUSES",
    "create_retest",
    "fail_pending_for_conversation",
    "finish_retest",
    "list_active_retests",
    "list_retests",
    "recover_retests",
    "record_result",
    "retest_for_conversation",
    "start_retest",
]

#: ``finding_retests.status`` 白名单，逐字照 DDL 的 ``CHECK``。
RETEST_STATUSES: tuple[str, ...] = ("pending", "running", "completed", "failed", "stopped")
#: 活跃态：占着「该 finding 唯一复测名额」的两档（与部分唯一索引的 WHERE 同集合）。
ACTIVE_RETEST_STATUSES: tuple[str, ...] = ("pending", "running")
#: 终态：结论已定，只能再开下一次 attempt。
TERMINAL_RETEST_STATUSES: tuple[str, ...] = ("completed", "failed", "stopped")

#: 复测超时（秒）。重启恢复用它判定「running 但早就该结束了」的那批。
#: 30 分钟对齐 ARTEX 侧一次复测会话的天然上限：再长基本是进程被杀而不是复测在跑。
RETEST_TIMEOUT_S = 1800.0

#: DDL 状态 → 状态机状态。``stopped`` 在状态机里没有对应物，原样透传——
#: ``assert_transition`` 对未知状态给出空迁移集，等于「终态不可迁」，正是想要的。
_DB_TO_STATE: dict[str, str] = {
    "pending": RetestState.QUEUED.value,
    "running": RetestState.RUNNING.value,
    "completed": RetestState.DONE.value,
    "failed": RetestState.ERROR.value,
    "stopped": "stopped",
}
#: 状态机状态 → DDL 状态。
_STATE_TO_DB: dict[str, str] = {
    RetestState.QUEUED.value: "pending",
    RetestState.RUNNING.value: "running",
    RetestState.DONE.value: "completed",
    RetestState.ERROR.value: "failed",
}

#: 结论 → DDL 允许的三档（``''``/``reproduced``/``fixed``/``inconclusive``）。
#: ``partial`` 只能落 ``inconclusive`` 并在 summary 里留原文：DDL 没有「部分修复」
#: 这一档，把它记成 reproduced 或 fixed 都是在撒谎，降级 + 留痕是唯一诚实的选择。
_VERDICT_TO_DB: dict[str, str] = {
    RetestVerdict.CONFIRMED.value: "reproduced",
    RetestVerdict.FIXED.value: "fixed",
    RetestVerdict.PARTIAL.value: "inconclusive",
    RetestVerdict.INCONCLUSIVE.value: "inconclusive",
    RetestVerdict.ERROR.value: "",
}


def _now() -> float:
    """当前时间。抽成函数是为了方便未来注入时钟（本层没有构造器可以挂 clock）。"""
    return time.time()


def _state_of(status: str) -> str:
    """DDL 状态 → 状态机状态（认不出就原样返回，由状态机自己拒）。"""
    return _DB_TO_STATE.get(str(status or ""), str(status or ""))


def _assert_db_transition(current: str, target: str) -> None:
    """过状态机闸门：把两边都映射到状态机语言再判。

    直接 ``assert_transition("pending", "running")`` 会被判非法（状态机里没有
    pending），所以映射必须在这里做，而不是把状态机改成认识两套词。

    状态机抛错时**重新用 DDL 词汇拼一条消息**：调用方拿到的状态是
    ``completed``，报错里说「不能从 done 迁移」只会让人去库里找一个不存在的值。
    错误码与判定保留原样，这里只换措辞。
    """
    try:
        assert_transition(_state_of(current), _state_of(target))
    except RetestError as exc:
        allowed = [
            _STATE_TO_DB.get(state, state)
            for state in TRANSITIONS.get(_state_of(current), frozenset())
        ]
        raise RetestError(
            exc.code,
            f"复测状态不能从 {current} 迁移到 {target}；允许：{sorted(allowed) or '无（终态不可迁）'}",
        ) from exc


def _row_to_retest(row: Any) -> Retest:
    return Retest.from_row(row)


def _select_by_id(conn: Any, retest_id: int) -> Retest | None:
    row = conn.execute("SELECT * FROM finding_retests WHERE id = ?", (int(retest_id),)).fetchone()
    return None if row is None else _row_to_retest(row)


def _select_active_for_finding(conn: Any, finding_id: int) -> Retest | None:
    row = conn.execute(
        "SELECT * FROM finding_retests WHERE finding_id = ? "
        "AND status IN ('pending', 'running') ORDER BY id ASC LIMIT 1",
        (int(finding_id),),
    ).fetchone()
    return None if row is None else _row_to_retest(row)


# ---------------------------------------------------------------------- 读取


def list_active_retests(conn: Any) -> list[ActiveRetest]:
    """全部活跃复测（pending/running），按「先来的在前」。

    不做按 finding 去重：部分唯一索引已经保证一个 finding 最多一条活跃，
    再在这里去重就是把「索引坏了」这件事藏起来。
    """
    rows = conn.execute(
        "SELECT * FROM finding_retests WHERE status IN ('pending', 'running') "
        "ORDER BY COALESCE(started_at, created_at) ASC, id ASC"
    ).fetchall()
    return [ActiveRetest.from_retest(_row_to_retest(row)) for row in rows]


def list_retests(conn: Any, finding_id: int) -> list[Retest]:
    """某 finding 的全部复测历史（id 升序 = attempt 顺序）。"""
    rows = conn.execute(
        "SELECT * FROM finding_retests WHERE finding_id = ? ORDER BY id ASC",
        (int(finding_id),),
    ).fetchall()
    return [_row_to_retest(row) for row in rows]


def retest_for_conversation(conn: Any, conversation_id: str) -> Retest | None:
    """按会话 id 取复测（``conversation_id`` 上有 UNIQUE，最多一条）。"""
    row = conn.execute(
        "SELECT * FROM finding_retests WHERE conversation_id = ?",
        (str(conversation_id or "").strip(),),
    ).fetchone()
    return None if row is None else _row_to_retest(row)


# ---------------------------------------------------------------------- 写入


def create_retest(conn: Any, finding_id: int, notes: str = "") -> tuple[Retest, bool]:
    """起一条 ``pending`` 复测，返回 ``(记录, 是否本次新建)``。

    **并发双开靠索引挡**：``idx_finding_retests_active`` 是
    ``WHERE status IN ('pending','running')`` 的部分唯一索引，两个请求同时插
    只会有一个成功；失败方拿到 ``sqlite3.IntegrityError`` 后回头读出已存在的那条
    并返回 ``False``——这样调用方看到的是「已有 X 在跑」，而不是一个假的 500。

    finding 不存在时先抛 ``finding_not_found``：不做这道预检的话，外键失败
    抛出的也是 ``IntegrityError``，会被误认成「重复活跃」。
    """
    target = int(finding_id)
    if conn.execute("SELECT 1 FROM findings WHERE id = ?", (target,)).fetchone() is None:
        raise RetestError(
            RetestErrorCode.FINDING_NOT_FOUND, f"finding {target} 不存在，无法发起复测"
        )
    conversation_id = f"cv_{uuid.uuid4().hex[:12]}"
    try:
        with transaction(conn) as cur:
            cur.execute(
                "INSERT INTO finding_retests(finding_id, conversation_id, status, notes, "
                "created_at) VALUES (?, ?, 'pending', ?, ?)",
                (target, conversation_id, str(notes or ""), _now()),
            )
            new_id = int(cur.lastrowid)
    except sqlite3.IntegrityError:
        existing = _select_active_for_finding(conn, target)
        if existing is None:  # pragma: no cover - 理论上只剩「外键/CHECK 坏了」
            raise
        return existing, False
    created = _select_by_id(conn, new_id)
    assert created is not None  # 刚插入的行必须读得到
    return created, True


def start_retest(conn: Any, retest_id: int) -> bool:
    """``pending → running``，返回是否真的迁移了。

    已经 ``running`` 时返回 ``False`` 而不是抛错：worker 重放「开始」是常态，
    幂等比自己炸掉有用。其它迁移（已完成 / 已失败 / stopped → running）
    一律交给 ``assert_transition`` 抛 ``illegal_transition``——那些是**真的**冲突。
    """
    with transaction(conn) as cur:
        row = cur.execute(
            "SELECT * FROM finding_retests WHERE id = ?", (int(retest_id),)
        ).fetchone()
        if row is None:
            raise RetestError(RetestErrorCode.RETEST_NOT_FOUND, f"复测 {retest_id} 不存在")
        current = str(row["status"])
        if current == "running":
            return False
        _assert_db_transition(current, "running")
        started = row["started_at"]
        cur.execute(
            "UPDATE finding_retests SET status = 'running', started_at = ? WHERE id = ?",
            (float(started) if started is not None else _now(), int(retest_id)),
        )
        return True


def record_result(
    conn: Any,
    conversation_id: str,
    verdict: Any,
    summary: str = "",
    evidence: str = "",
) -> int:
    """把一次复测的工具结论写进记录，返回受影响行数。

    ``verdict`` 先过 ``coerce_verdict``：拼错的结论必须炸在写入前，不能悄悄
    变成一条合法的「判不了」。落库映射见 ``_VERDICT_TO_DB``，``partial`` 的
    原文会补进 ``summary``，避免降级成 inconclusive 后信息全丢。
    """
    judge = coerce_verdict(verdict)
    db_verdict = _VERDICT_TO_DB.get(judge.value, "inconclusive")
    note = str(summary or "")
    if judge is RetestVerdict.PARTIAL:
        note = f"{note}；verdict=partial（DDL 无此档，按 inconclusive 落库）".strip("；")
    error = ""
    if judge is RetestVerdict.ERROR:
        error = note or "复测执行失败"
        note = note or error
    with transaction(conn) as cur:
        cur.execute(
            "UPDATE finding_retests SET verdict = ?, summary = ?, evidence = ?, error = ? "
            "WHERE conversation_id = ?",
            (db_verdict, note, str(evidence or ""), error, str(conversation_id or "").strip()),
        )
        return int(cur.rowcount or 0)


def finish_retest(conn: Any, retest_id: int, status: str, reason: str = "") -> None:
    """把复测落到终态（completed / failed / stopped），非法迁移抛错。

    只允许终态作为目标：``finish`` 的语义是「结束」，让它能写回 pending/running
    就等于给了调用方一个绕过状态机的后门。``stopped`` 在状态机里没有对应状态，
    ``assert_transition`` 会把它当成未知状态 → 迁移集为空，所以
    ``running → stopped`` 走的是**先判 running 能否进 error、再落 stopped** 的
    等价路径：两者都是「没结论地结束」，判据一致。

    ``reason`` 非空时写进 ``error``：失败/中止的原因必须能从记录里读出来，
    否则下一次复测还要把同一个坑再踩一遍。
    """
    target = str(status or "").strip()
    if target not in TERMINAL_RETEST_STATUSES:
        raise RetestError(
            RetestErrorCode.ILLEGAL_TRANSITION,
            f"finish 只能落到终态 {list(TERMINAL_RETEST_STATUSES)}，收到 {status!r}",
        )
    gate = "failed" if target == "stopped" else target
    with transaction(conn) as cur:
        row = cur.execute(
            "SELECT * FROM finding_retests WHERE id = ?", (int(retest_id),)
        ).fetchone()
        if row is None:
            raise RetestError(RetestErrorCode.RETEST_NOT_FOUND, f"复测 {retest_id} 不存在")
        _assert_db_transition(str(row["status"]), gate)
        cur.execute(
            "UPDATE finding_retests SET status = ?, finished_at = ?, error = ? WHERE id = ?",
            (target, _now(), str(reason or ""), int(retest_id)),
        )


def fail_pending_for_conversation(conn: Any, conversation_id: str, reason: str) -> int:
    """会话异常结束时，把它的活跃复测全部置 ``failed``，返回置失败的条数。

    两类行走两条路（原因见模块头注释）：``running`` 过状态机（running→error），
    ``pending`` 直接置失败——那是「取消」，状态机里没有这条边。已经在终态的行
    不碰：复测已经给了结论，会话后续的异常不该把它改写成失败。
    """
    cid = str(conversation_id or "").strip()
    note = str(reason or "conversation ended before retest finished")
    rows = conn.execute(
        "SELECT id, status, started_at FROM finding_retests "
        "WHERE conversation_id = ? AND status IN ('pending', 'running')",
        (cid,),
    ).fetchall()
    changed = 0
    now = _now()
    for row in rows:
        current = str(row["status"])
        if current == "running":
            _assert_db_transition(current, "failed")
        with transaction(conn) as cur:
            cur.execute(
                "UPDATE finding_retests SET status = 'failed', error = ?, finished_at = ? "
                "WHERE id = ? AND status = ?",
                (note, now, int(row["id"]), current),
            )
            changed += int(cur.rowcount or 0)
    return changed


def recover_retests(conn: Any, *, timeout_s: float | None = None) -> int:
    """重启恢复：把「running 但已超时」的复测标 ``failed``，返回处理条数。

    为什么必须有一个显式恢复步骤：进程被杀之后，库里那批 ``running`` 行既不会
    自己结束，也挡着新的复测（部分唯一索引把名额占住了）——不清理就是永久卡死。
    超时判据用 ``started_at + timeout_s``；``started_at`` 为空的 running 行
    （老数据/手工改库）按 ``created_at`` 兜底，绝不因为缺一个时间戳就跳过。
    """
    limit = RETEST_TIMEOUT_S if timeout_s is None else float(timeout_s)
    now = _now()
    rows = conn.execute(
        "SELECT id, started_at, created_at FROM finding_retests WHERE status = 'running'"
    ).fetchall()
    recovered = 0
    for row in rows:
        stamp = row["started_at"] if row["started_at"] is not None else row["created_at"]
        if stamp is None or float(stamp) + limit > now:
            continue
        _assert_db_transition("running", "failed")
        note = f"复测超时：started_at={float(stamp):.3f}，超时阈值 {limit:.0f}s，已由重启恢复置 failed"
        with transaction(conn) as cur:
            cur.execute(
                "UPDATE finding_retests SET status = 'failed', error = ?, finished_at = ? "
                "WHERE id = ? AND status = 'running'",
                (note, now, int(row["id"])),
            )
            recovered += int(cur.rowcount or 0)
    return recovered
