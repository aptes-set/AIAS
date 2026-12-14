"""``app.db.state_machine`` 的测试：迁移能不能走、走完库里长什么样、重放对不对得上。

断言全部冲着可数的东西去：``version`` +1 几次、``task_transition`` 几行、非法迁移后
库里**零变化**、append-only 拒掉的 UPDATE/DELETE 之后行还在、篡改投影后 ``replay``
必须抛。写测试时就按「谁写错了这一步会被哪条挡住」来选断言，而不是把实现重抄一遍。

``TASK_STATES`` 与 backend ``common/TaskStatus`` 的一致性由第一条用例直接读 Java 源
比对：状态名抄错一个字母，是这套东西里最贵也最难在运行期发现的错。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from app.db import open_db, schema_path
from app.db import state_machine as sm
from app.db.cas import CASRetryExhausted, cas_retry
from app.db.state_machine import (
    INITIAL_TASK_STATE,
    TASK_STATES,
    TASK_TRANSITIONS,
    IllegalFindingStatus,
    IllegalTaskTransition,
    StaleFindingStatus,
    StaleTaskVersion,
    TaskNotFound,
    TaskStateError,
    TransitionReplayMismatch,
    UnknownTaskState,
    assert_task_transition,
    current_state,
    ensure_task_state,
    normalize_task_state,
    replay,
    set_clock,
    transition_finding,
    transition_task,
)

#: 从 ``WAITING`` 走到各状态的最短合法路径（给「每条边都试一遍」用）。
_PATHS: dict[str, tuple[str, ...]] = {
    "WAITING": (),
    "RUNNING": ("RUNNING",),
    "FINISHED": ("RUNNING", "FINISHED"),
    "FAILED": ("RUNNING", "FAILED"),
    "STOPPED": ("STOPPED",),
}


@pytest.fixture()
def db():
    conn = open_db(":memory:")
    yield conn
    conn.close()


@pytest.fixture(autouse=True)
def _restore_clock():
    """用完把模块时钟还回去，别让一条用例污染后面所有时间戳。"""
    yield
    set_clock(None)


def _walk_to(conn, task_id: str, source: str) -> int:
    """把任务从 ``WAITING`` 走到 ``source``，返回走完后的 version。"""
    ensure_task_state(conn, task_id)
    version = 0
    for step in _PATHS[source]:
        version = transition_task(conn, task_id, step, actor="setup")["version"]
    assert current_state(conn, task_id)["state"] == source
    return version


def _add_finding(conn, task_id: str = "t1") -> int:
    conn.execute("INSERT INTO findings(task_id, name, created_at) VALUES (?, 'f', 1)", (task_id,))
    return int(conn.execute("SELECT id FROM findings ORDER BY id DESC LIMIT 1").fetchone()[0])


def _count(conn, table: str) -> int:
    return int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])


# ------------------------------------------------------------------ 取值域对齐


def test_task_states_match_backend_task_status():
    """``TASK_STATES`` 必须与 backend ``common/TaskStatus`` 的 ``code()`` 逐个相同。

    Java 源是 GBK 编码（注释里有中文），所以按字节读、用 ``errors="replace"`` 解码：
    只校验 ASCII 的状态码，别的字节坏了不影响这条断言。
    """
    java = (Path(__file__).resolve().parents[2] / "backend" / "src" / "main" / "java"
            / "com" / "sentinel" / "sentinel_x" / "common" / "TaskStatus.java")
    if not java.exists():  # pragma: no cover - 只装了 ai-platform 的环境
        pytest.skip("backend 源码不在本次检出中，跳过 Java 侧对账")
    text = java.read_bytes().decode("utf-8", errors="replace")
    codes = [name for name in TASK_STATES if f'{name}("{name}"' in text]
    assert codes == list(TASK_STATES)


def test_normalize_collapses_artex_vocabulary():
    """ARTEX 的历史词汇折成规范值，认不出的炸而不是猜。"""
    assert normalize_task_state("done") == "FINISHED"
    assert normalize_task_state("created") == "WAITING"
    assert normalize_task_state("timeout") == "FAILED"
    assert normalize_task_state("paused") == "WAITING"      # 挂起 = 等在那儿
    assert normalize_task_state("running") == "RUNNING"
    assert normalize_task_state("  FAILED  ") == "FAILED"
    assert normalize_task_state("WAITING") == "WAITING"
    with pytest.raises(UnknownTaskState):
        normalize_task_state("sideways")


def test_schema_declares_state_machine_objects():
    body = schema_path().read_text(encoding="utf-8")
    for table in ("task_state", "task_transition", "finding_status_history"):
        assert f"CREATE TABLE IF NOT EXISTS {table}" in body, table
    assert "CREATE INDEX IF NOT EXISTS idx_task_transition_task" in body
    assert "CREATE INDEX IF NOT EXISTS idx_finding_status_history_finding" in body
    # append-only 走触发器而不是 CHECK（见 schema 注释：CHECK 拦不住 DELETE）
    assert "trg_task_transition_no_update" in body
    assert "trg_task_transition_no_delete" in body


def test_illegal_source_state_is_reported_as_illegal_transition():
    """来源状态不认识 = 它哪儿也去不了，属于非法迁移（允许集为空）。"""
    with pytest.raises(IllegalTaskTransition) as excinfo:
        assert_task_transition("WAT", "RUNNING")
    assert excinfo.value.allowed == frozenset()
    assert "允许" in excinfo.value.message


# ---------------------------------------------------------------------- 建行


def test_ensure_task_state_is_idempotent(db):
    first = ensure_task_state(db, "t1")
    second = ensure_task_state(db, "t1")
    assert first["state"] == INITIAL_TASK_STATE == "WAITING"
    assert first["version"] == 0
    assert second["version"] == 0                       # 重复建行不 bump 版本
    assert _count(db, "task_state") == 1
    assert _count(db, "task_transition") == 0            # 建行不是迁移，不写审计行


def test_current_state_rejects_unknown_task(db):
    with pytest.raises(TaskNotFound):
        current_state(db, "nope")
    with pytest.raises(TaskStateError) as excinfo:
        ensure_task_state(db, "   ")
    assert excinfo.value.code == TaskStateError.TASK_REQUIRED


# ---------------------------------------------------------------------- 迁移


def test_legal_chain_walks_and_bumps_version(db):
    """``WAITING → RUNNING → FINISHED → WAITING → RUNNING``：版本 1..4，审计行 4 条。"""
    ensure_task_state(db, "t1")
    chain = ["RUNNING", "FINISHED", "WAITING", "RUNNING"]
    versions = [transition_task(db, "t1", state, actor="tester", reason=f"step{i}")["version"]
                for i, state in enumerate(chain, start=1)]
    assert versions == [1, 2, 3, 4]
    assert current_state(db, "t1")["state"] == "RUNNING"
    assert _count(db, "task_transition") == 4
    history = replay(db, "t1")
    assert [row["to_state"] for row in history] == ["RUNNING", "FINISHED", "WAITING", "RUNNING"]
    assert [row["from_state"] for row in history] == ["WAITING", "RUNNING", "FINISHED", "WAITING"]


def test_every_legal_edge_commits(db):
    """迁移表里每一条边都真的能走通一次（写错一条边就有一条用例红）。"""
    edges = [(source, target) for source, targets in TASK_TRANSITIONS.items()
             for target in sorted(targets)]
    assert len(edges) == 8                               # 边数写死：改表必须改这条
    for index, (source, target) in enumerate(edges):
        task_id = f"edge-{index}"
        version = _walk_to(db, task_id, source)
        result = transition_task(db, task_id, target, actor="tester")
        assert result["from_state"] == source
        assert result["state"] == target
        assert result["version"] == version + 1
        assert current_state(db, task_id)["state"] == target
        assert replay(db, task_id)                          # 重放也认这条边


def test_illegal_transition_raises_and_leaves_no_trace(db):
    ensure_task_state(db, "t1")
    with pytest.raises(IllegalTaskTransition) as excinfo:
        transition_task(db, "t1", "FINISHED", actor="tester")
    assert "允许" in excinfo.value.message
    assert "RUNNING" in excinfo.value.message and "STOPPED" in excinfo.value.message
    # 库内零变化：状态、版本、审计行都没动
    state = current_state(db, "t1")
    assert (state["state"], state["version"]) == ("WAITING", 0)
    assert _count(db, "task_transition") == 0


def test_terminal_states_do_not_convert_between_each_other(db):
    """对齐 ARTEX ``SetTerminalStatusGuarded``：第一个终态赢，终态之间互不覆盖。"""
    pairs = [("FINISHED", "FAILED"), ("FAILED", "STOPPED"), ("STOPPED", "FINISHED")]
    for source, target in pairs:
        task_id = f"term-{source}-{target}"
        version = _walk_to(db, task_id, source)
        with pytest.raises(IllegalTaskTransition):
            transition_task(db, task_id, target, actor="tester")
        state = current_state(db, task_id)
        assert (state["state"], state["version"]) == (source, version)


def test_terminal_state_reopen_is_allowed(db):
    """重跑走 ``FINISHED → WAITING``（对齐 ARTEX ``SetStatus`` 允许回退非终态）。"""
    version = _walk_to(db, "t1", "FINISHED")
    result = transition_task(db, "t1", "WAITING", actor="tester", reason="rerun")
    assert result["version"] == version + 1
    assert current_state(db, "t1")["state"] == "WAITING"


def test_unknown_target_state_raises_before_writing(db):
    ensure_task_state(db, "t1")
    with pytest.raises(UnknownTaskState):
        transition_task(db, "t1", "SIDEWAYS", actor="tester")
    assert current_state(db, "t1")["version"] == 0
    assert _count(db, "task_transition") == 0


def test_actor_is_required(db):
    """审计行没有操作者等于事后查不出是谁改的，入口就拒。"""
    ensure_task_state(db, "t1")
    with pytest.raises(TaskStateError) as excinfo:
        transition_task(db, "t1", "RUNNING", actor="  ")
    assert excinfo.value.code == TaskStateError.ACTOR_REQUIRED
    assert current_state(db, "t1")["version"] == 0


def test_transition_and_audit_row_share_one_timestamp(db):
    """同一次迁移的时间戳只有一个：状态更新与审计行不能各写各的时钟。"""
    set_clock(lambda: 1234.5)
    ensure_task_state(db, "t1")
    result = transition_task(db, "t1", "RUNNING", actor="tester", reason="go")
    assert result["updated_at"] == 1234.5
    row = db.execute(
        "SELECT created_at, actor, reason, from_state, to_state FROM task_transition "
        "WHERE task_id='t1'"
    ).fetchone()
    assert tuple(row) == (1234.5, "tester", "go", "WAITING", "RUNNING")
    assert current_state(db, "t1")["updated_at"] == 1234.5


# -------------------------------------------------------------- 乐观锁 / 幂等


def test_stale_expect_version_is_rejected(db):
    ensure_task_state(db, "t1")
    with pytest.raises(StaleTaskVersion) as excinfo:
        transition_task(db, "t1", "RUNNING", actor="tester", expect_version=99)
    assert excinfo.value.current_version == 0
    assert excinfo.value.code == TaskStateError.STALE_VERSION
    assert current_state(db, "t1")["version"] == 0


def test_duplicate_submission_is_rejected_not_silent(db):
    """同一迁移重复提交：第二次因为期望版本过期被拒，而不是静默成功/静默跳过。"""
    ensure_task_state(db, "t1")
    first = transition_task(db, "t1", "RUNNING", actor="tester", expect_version=0)
    assert first["version"] == 1
    with pytest.raises(StaleTaskVersion) as excinfo:
        transition_task(db, "t1", "RUNNING", actor="tester", expect_version=0)
    assert excinfo.value.current_version == 1
    assert current_state(db, "t1")["version"] == 1
    assert _count(db, "task_transition") == 1          # 没有第二条审计行


def test_stale_version_is_a_cas_conflict_but_illegal_is_not(db):
    """重试语义的分界：版本过期可重试，非法迁移不可重试。"""
    from app.db.cas import CASConflict

    assert issubclass(StaleTaskVersion, CASConflict)
    assert not issubclass(IllegalTaskTransition, CASConflict)
    assert issubclass(StaleFindingStatus, CASConflict)


# ------------------------------------------------------------------ append-only


def test_task_transition_rejects_update(db):
    ensure_task_state(db, "t1")
    transition_task(db, "t1", "RUNNING", actor="tester", reason="原始原因")
    with pytest.raises(sqlite3.IntegrityError) as excinfo:
        db.execute("UPDATE task_transition SET reason = '被改过' WHERE task_id='t1'")
    assert "append-only" in str(excinfo.value)
    row = db.execute("SELECT reason FROM task_transition WHERE task_id='t1'").fetchone()
    assert row[0] == "原始原因"


def test_task_transition_rejects_delete(db):
    ensure_task_state(db, "t1")
    transition_task(db, "t1", "RUNNING", actor="tester")
    with pytest.raises(sqlite3.IntegrityError) as excinfo:
        db.execute("DELETE FROM task_transition WHERE task_id='t1'")
    assert "append-only" in str(excinfo.value)
    assert _count(db, "task_transition") == 1


# ---------------------------------------------------------------------- 重放


def test_replay_of_fresh_task_is_empty(db):
    ensure_task_state(db, "t1")
    assert replay(db, "t1") == []


def test_replay_rejects_unknown_task(db):
    with pytest.raises(TaskNotFound):
        replay(db, "nope")


def test_replay_detects_tampered_projection(db):
    """手改 ``task_state.state`` 之后重放必须炸（append-only 挡不住有人改投影表）。"""
    _walk_to(db, "t1", "FINISHED")
    db.execute("UPDATE task_state SET state = 'FAILED' WHERE task_id='t1'")
    with pytest.raises(TransitionReplayMismatch) as excinfo:
        replay(db, "t1")
    assert excinfo.value.code == TaskStateError.REPLAY_MISMATCH
    assert "FAILED" in excinfo.value.message


def test_replay_detects_forged_transition_row(db):
    """直接 INSERT 一条伪造迁移：链条断/边非法都要被抓出来。"""
    _walk_to(db, "t1", "RUNNING")
    # 伪造一条「从 FINISHED 到 FAILED」：既与重放当前态不符，边本身也非法
    db.execute(
        "INSERT INTO task_transition(task_id, from_state, to_state, actor, reason, created_at) "
        "VALUES ('t1', 'FINISHED', 'FAILED', 'evil', '', 1)"
    )
    with pytest.raises(TransitionReplayMismatch):
        replay(db, "t1")


def test_replay_detects_illegal_edge_with_matching_chain(db):
    """链条对得上但边非法（WAITING → WAITING）也必须炸。"""
    ensure_task_state(db, "t1")
    db.execute(
        "INSERT INTO task_transition(task_id, from_state, to_state, actor, reason, created_at) "
        "VALUES ('t1', 'WAITING', 'WAITING', 'evil', '', 1)"
    )
    with pytest.raises(TransitionReplayMismatch) as excinfo:
        replay(db, "t1")
    assert "非法" in excinfo.value.message


# ------------------------------------------------------------- finding 状态迁移


def test_transition_finding_updates_status_and_writes_history(db):
    finding_id = _add_finding(db)
    result = transition_finding(db, finding_id, "triaged", actor="tester")
    assert result["changed"] is True
    assert (result["from_status"], result["status"]) == ("open", "triaged")
    row = db.execute("SELECT status FROM findings WHERE id=?", (finding_id,)).fetchone()
    assert row[0] == "triaged"
    history = db.execute(
        "SELECT finding_id, from_status, to_status, actor FROM finding_status_history"
    ).fetchall()
    assert [tuple(item) for item in history] == [(finding_id, "open", "triaged", "tester")]


def test_transition_finding_rejects_status_outside_whitelist(db):
    finding_id = _add_finding(db)
    with pytest.raises(IllegalFindingStatus) as excinfo:
        transition_finding(db, finding_id, "totally_fixed", actor="tester")
    assert "open" in excinfo.value.allowed and "fixed" in excinfo.value.allowed
    assert _count(db, "finding_status_history") == 0
    row = db.execute("SELECT status FROM findings WHERE id=?", (finding_id,)).fetchone()
    assert row[0] == "open"


def test_transition_finding_same_status_is_noop_without_history(db):
    """``open → open`` 不是状态变更：不写噪音历史行。"""
    finding_id = _add_finding(db)
    result = transition_finding(db, finding_id, "open", actor="tester")
    assert result["changed"] is False
    assert _count(db, "finding_status_history") == 0


def test_transition_finding_unknown_id_raises(db):
    with pytest.raises(TaskStateError) as excinfo:
        transition_finding(db, 424242, "triaged", actor="tester")
    assert excinfo.value.code == TaskStateError.FINDING_NOT_FOUND


def test_transition_finding_cas_miss_raises_stale(db, monkeypatch):
    """CAS 落空 = 有人在读了之后改了状态：必须抛（带 current_status），不许静默覆盖。"""
    finding_id = _add_finding(db)
    monkeypatch.setattr(sm, "cas_update", lambda *args, **kwargs: False)
    with pytest.raises(StaleFindingStatus) as excinfo:
        transition_finding(db, finding_id, "triaged", actor="tester")
    assert excinfo.value.expect_status == "open"
    assert _count(db, "finding_status_history") == 0


def test_transition_finding_requires_actor(db):
    finding_id = _add_finding(db)
    with pytest.raises(TaskStateError) as excinfo:
        transition_finding(db, finding_id, "triaged", actor="")
    assert excinfo.value.code == TaskStateError.ACTOR_REQUIRED


# ------------------------------------------------------- 重试只对冲突（状态机侧）


def test_cas_retry_does_not_retry_illegal_transition(db):
    """非法迁移**不重试**：时钟一次都没被调用，库里也没有半条写。"""
    ensure_task_state(db, "t1")
    delays: list[float] = []

    def attempt():
        return transition_task(db, "t1", "FINISHED", actor="tester")

    with pytest.raises(IllegalTaskTransition):
        cas_retry(attempt, retries=3, clock=delays.append)
    assert delays == []                                  # 没睡过 = 没重试
    assert current_state(db, "t1")["version"] == 0
    assert _count(db, "task_transition") == 0


def test_cas_retry_retries_stale_version_until_exhausted(db):
    """版本过期是可重试冲突：重试 3 次后放弃，库里只留下**已成功**的那一次迁移。"""
    ensure_task_state(db, "t1")
    transition_task(db, "t1", "RUNNING", actor="setup")   # version → 1
    delays: list[float] = []
    calls: list[int] = []

    def attempt():
        calls.append(1)
        # 永远拿 version=0 去写：每次都是「期望过期」，永远抢不到
        return transition_task(db, "t1", "FINISHED", actor="tester", expect_version=0)

    with pytest.raises(CASRetryExhausted):
        cas_retry(attempt, retries=3, clock=delays.append)
    assert len(calls) == 4
    assert delays == [0.01, 0.02, 0.04]
    assert current_state(db, "t1")["version"] == 1       # 失败的尝试一次都没落库
    assert _count(db, "task_transition") == 1
