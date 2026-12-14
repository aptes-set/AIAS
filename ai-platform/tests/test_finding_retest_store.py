"""``app/findings/retest_store.py`` 验收：状态机闸门 + 部分唯一索引 + 重启恢复。

复测是唯一会**改 finding 状态**的路径，所以这里的断言都冲着「不许悄悄改错」去：

- 同一 finding 只能有一条活跃复测 → 两个线程同时开，只有一个 ``created=True``，
  库里只有一行（真插两条 + 靠索引挡，不是先查再插）；
- 非法迁移必须抛 ``RetestError(illegal_transition)``：``completed`` 不能再 ``start``，
  ``finish`` 只接受终态；
- ``record_result`` 的结论映射逐条钉住（``confirmed → reproduced``、
  ``partial → inconclusive`` 且 summary 留原文），拼错的结论抛 ``verdict_invalid``；
- 重启恢复只清理「超时的 running」，正在跑的不能被动；
- ``write_back_verdict`` 走的是 ``retest_service.write_back`` 的判据：
  ``fixed`` 改状态、``confirmed`` 只计数、``inconclusive`` 一律不改状态。
"""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

import pytest

_AI_PLATFORM = Path(__file__).resolve().parents[1]
if str(_AI_PLATFORM) not in sys.path:
    sys.path.insert(0, str(_AI_PLATFORM))

from app.db import open_db, transaction  # noqa: E402
from app.findings import retest_store, store  # noqa: E402
from app.findings.service import write_back_verdict  # noqa: E402
from app.retest.retest_service import RetestError, RetestErrorCode  # noqa: E402


@pytest.fixture()
def db():
    conn = open_db(":memory:")
    yield conn
    conn.close()


def _finding(db, *, task="t1", node=1, name="越权") -> int:
    return store.add_finding(db, task, node_id=node, name=name, severity="high", evidence="e")


def _started(db, finding_id: int):
    retest, _ = retest_store.create_retest(db, finding_id)
    assert retest_store.start_retest(db, retest.id) is True
    return retest


# ---------------------------------------------------------------- 创建/唯一性


def test_create_retest_is_unique_per_finding(db):
    fid = _finding(db)
    first, created = retest_store.create_retest(db, fid, notes="第一次")
    assert created is True
    assert first.status == "pending"
    assert first.verdict == ""
    assert first.conversation_id.startswith("cv_")
    assert first.notes == "第一次"
    assert first.started_at is None and first.finished_at is None

    again, created_again = retest_store.create_retest(db, fid, notes="第二次")
    assert created_again is False, "已有活跃复测 → 不许双开"
    assert again.id == first.id
    assert again.conversation_id == first.conversation_id
    assert db.execute("SELECT COUNT(*) AS n FROM finding_retests").fetchone()["n"] == 1


def test_create_retest_requires_existing_finding(db):
    with pytest.raises(RetestError) as exc:
        retest_store.create_retest(db, 999)
    assert exc.value.code == RetestErrorCode.FINDING_NOT_FOUND


def test_partial_unique_index_blocks_second_active_row(db):
    """索引本身也要验：应用层绕过去了，库必须还挡得住。"""
    fid = _finding(db)
    with transaction(db) as cur:
        cur.execute("INSERT INTO finding_retests(finding_id, conversation_id, status, "
                    "created_at) VALUES (?, 'cv_a', 'pending', 1)", (fid,))
    import sqlite3

    with pytest.raises(sqlite3.IntegrityError):
        with transaction(db) as cur:
            cur.execute("INSERT INTO finding_retests(finding_id, conversation_id, status, "
                        "created_at) VALUES (?, 'cv_b', 'running', 2)", (fid,))
    # 完成之后允许再开一次（WHERE 子句只覆盖 pending/running）。
    with transaction(db) as cur:
        cur.execute("UPDATE finding_retests SET status = 'completed' WHERE finding_id = ?", (fid,))
        cur.execute("INSERT INTO finding_retests(finding_id, conversation_id, status, "
                    "created_at) VALUES (?, 'cv_c', 'pending', 3)", (fid,))


def test_concurrent_create_only_one_wins(tmp_path):
    """两个连接同时开复测：恰好一个 created=True，库里恰好一行。"""
    path = tmp_path / "retest.db"
    setup = open_db(str(path))
    fid = _finding(setup)
    setup.close()

    barrier = threading.Barrier(2)
    results: list[tuple[int, bool]] = []
    errors: list[BaseException] = []

    def worker() -> None:
        conn = open_db(str(path))
        try:
            barrier.wait(timeout=10)
            retest, created = retest_store.create_retest(conn, fid)
            results.append((retest.id, created))
        except BaseException as exc:  # pragma: no cover - 失败才进来
            errors.append(exc)
        finally:
            conn.close()

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert not errors, errors
    assert len(results) == 2
    assert sorted(created for _, created in results) == [False, True]
    assert results[0][0] == results[1][0], "两个请求看到的是同一条记录"

    check = open_db(str(path))
    try:
        assert check.execute(
            "SELECT COUNT(*) AS n FROM finding_retests").fetchone()["n"] == 1
    finally:
        check.close()


# ------------------------------------------------------------------ 状态机


def test_start_retest_is_idempotent_and_guarded(db):
    fid = _finding(db)
    retest, _ = retest_store.create_retest(db, fid)

    assert retest_store.start_retest(db, retest.id) is True
    running = retest_store.retest_for_conversation(db, retest.conversation_id)
    assert running.status == "running"
    assert running.started_at is not None
    assert running.active is True

    assert retest_store.start_retest(db, retest.id) is False, "重复开始是幂等，不是报错"

    retest_store.finish_retest(db, retest.id, "completed")
    with pytest.raises(RetestError) as exc:
        retest_store.start_retest(db, retest.id)
    assert exc.value.code == RetestErrorCode.ILLEGAL_TRANSITION
    assert "completed" in str(exc.value)


def test_start_retest_missing_row(db):
    with pytest.raises(RetestError) as exc:
        retest_store.start_retest(db, 12345)
    assert exc.value.code == RetestErrorCode.RETEST_NOT_FOUND


def test_finish_retest_accepts_only_terminal_states(db):
    fid = _finding(db)
    retest = _started(db, fid)

    with pytest.raises(RetestError) as exc:
        retest_store.finish_retest(db, retest.id, "pending")
    assert exc.value.code == RetestErrorCode.ILLEGAL_TRANSITION
    assert "终态" in str(exc.value)

    retest_store.finish_retest(db, retest.id, "completed", "跑完了")
    done = retest_store.retest_for_conversation(db, retest.conversation_id)
    assert done.status == "completed"
    assert done.finished_at is not None

    with pytest.raises(RetestError) as exc:
        retest_store.finish_retest(db, retest.id, "failed")
    assert exc.value.code == RetestErrorCode.ILLEGAL_TRANSITION, "终态不可再迁"


def test_finish_retest_stopped_keeps_reason(db):
    fid = _finding(db)
    retest = _started(db, fid)
    retest_store.finish_retest(db, retest.id, "stopped", "任务被取消")
    row = retest_store.retest_for_conversation(db, retest.conversation_id)
    assert row.status == "stopped"
    assert row.error == "任务被取消"
    assert row.active is False


def test_finish_retest_rejects_pending_shortcut(db):
    """pending 直接 finish 必须炸：没跑过的复测不许给结论。"""
    fid = _finding(db)
    retest, _ = retest_store.create_retest(db, fid)
    with pytest.raises(RetestError) as exc:
        retest_store.finish_retest(db, retest.id, "completed")
    assert exc.value.code == RetestErrorCode.ILLEGAL_TRANSITION


# ------------------------------------------------------------------ 结论映射


def test_record_result_verdict_mapping(db):
    fid = _finding(db)
    retest = _started(db, fid)

    assert retest_store.record_result(
        db, retest.conversation_id, "confirmed", summary="仍在") == 1
    row = retest_store.retest_for_conversation(db, retest.conversation_id)
    assert row.verdict == "reproduced", "confirmed 落库是 reproduced（DDL 口径）"
    assert row.summary == "仍在"

    assert retest_store.record_result(db, retest.conversation_id, "fixed") == 1
    assert retest_store.retest_for_conversation(
        db, retest.conversation_id).verdict == "fixed"

    assert retest_store.record_result(
        db, retest.conversation_id, "partial", summary="只修了一半") == 1
    partial = retest_store.retest_for_conversation(db, retest.conversation_id)
    assert partial.verdict == "inconclusive", "DDL 没有 partial 这一档"
    assert "partial" in partial.summary and "只修了一半" in partial.summary

    assert retest_store.record_result(db, "cv_nope", "fixed") == 0


def test_record_result_rejects_unknown_verdict(db):
    fid = _finding(db)
    retest = _started(db, fid)
    with pytest.raises(RetestError) as exc:
        retest_store.record_result(db, retest.conversation_id, "probably_fine")
    assert exc.value.code == RetestErrorCode.VERDICT_INVALID
    row = retest_store.retest_for_conversation(db, retest.conversation_id)
    assert row.verdict == "", "认不出的结论不许落成任何一档"


# -------------------------------------------------------------------- 列表


def test_list_active_and_history(db):
    fid_a = _finding(db, node=1, name="a")
    fid_b = _finding(db, node=2, name="b")
    first_a, _ = retest_store.create_retest(db, fid_a)
    first_b, _ = retest_store.create_retest(db, fid_b)

    active = retest_store.list_active_retests(db)
    assert {item.finding_id for item in active} == {fid_a, fid_b}
    assert all(item.status == "pending" for item in active)

    retest_store.start_retest(db, first_b.id)
    active2 = retest_store.list_active_retests(db)
    assert len(active2) == 2
    assert {item.id: item.status for item in active2}[first_b.id] == "running"

    retest_store.start_retest(db, first_a.id)
    retest_store.finish_retest(db, first_a.id, "completed")
    active3 = retest_store.list_active_retests(db)
    assert [item.id for item in active3] == [first_b.id]

    history_a = retest_store.list_retests(db, fid_a)
    assert [item.id for item in history_a] == [first_a.id]
    assert history_a[0].status == "completed"
    assert retest_store.list_retests(db, 999) == []


def test_retest_for_conversation(db):
    fid = _finding(db)
    retest, _ = retest_store.create_retest(db, fid)
    found = retest_store.retest_for_conversation(db, retest.conversation_id)
    assert found is not None and found.id == retest.id
    assert retest_store.retest_for_conversation(db, "cv_missing") is None


# --------------------------------------------------------------- 失败与恢复


def test_fail_pending_for_conversation_handles_both_active_states(db):
    pending_fid = _finding(db, node=1, name="pending")
    running_fid = _finding(db, node=2, name="running")
    pending, _ = retest_store.create_retest(db, pending_fid)
    running = _started(db, running_fid)

    assert retest_store.fail_pending_for_conversation(
        db, pending.conversation_id, "会话启动即失败") == 1
    pending_row = retest_store.retest_for_conversation(db, pending.conversation_id)
    assert pending_row.status == "failed"
    assert pending_row.error == "会话启动即失败"

    assert retest_store.fail_pending_for_conversation(
        db, running.conversation_id, "会话中途崩溃") == 1
    running_row = retest_store.retest_for_conversation(db, running.conversation_id)
    assert running_row.status == "failed"
    assert running_row.finished_at is not None

    # 终态不碰：已经给了结论的复测不该被会话异常改写。
    assert retest_store.fail_pending_for_conversation(
        db, running.conversation_id, "又来一次") == 0


def test_recover_retests_only_times_out_stale_running(db):
    stale_fid = _finding(db, node=1, name="stale")
    fresh_fid = _finding(db, node=2, name="fresh")
    stale = _started(db, stale_fid)
    fresh = _started(db, fresh_fid)

    long_ago = time.time() - 99999
    with transaction(db) as cur:
        cur.execute("UPDATE finding_retests SET started_at = ? WHERE id = ?",
                    (long_ago, stale.id))

    assert retest_store.recover_retests(db, timeout_s=1800) == 1
    stale_row = retest_store.retest_for_conversation(db, stale.conversation_id)
    fresh_row = retest_store.retest_for_conversation(db, fresh.conversation_id)
    assert stale_row.status == "failed"
    assert "超时" in stale_row.error
    assert fresh_row.status == "running", "还在跑的不能被动"

    assert retest_store.recover_retests(db, timeout_s=1800) == 0, "重复恢复是空操作"


def test_recover_retests_falls_back_to_created_at(db):
    """started_at 为 NULL 的老 running 行也要能恢复，不能因为缺时间戳跳过。"""
    fid = _finding(db)
    retest, _ = retest_store.create_retest(db, fid)
    with transaction(db) as cur:
        cur.execute("UPDATE finding_retests SET status = 'running' WHERE id = ?", (retest.id,))
        cur.execute("UPDATE finding_retests SET created_at = ? WHERE id = ?",
                    (time.time() - 99999, retest.id))
    assert retest_store.recover_retests(db, timeout_s=60) == 1
    assert retest_store.list_retests(db, fid)[0].status == "failed"


# ------------------------------------------------------------- 写回 finding


def _judged(db, finding_id: int, verdict: str, summary: str = ""):
    retest = _started(db, finding_id)
    retest_store.record_result(db, retest.conversation_id, verdict, summary=summary)
    row = retest_store.retest_for_conversation(db, retest.conversation_id)
    assert row is not None
    return row


def test_write_back_fixed_flips_status(db):
    fid = _finding(db)
    row = _judged(db, fid, "fixed")
    result = write_back_verdict(db, row)
    assert result is not None
    assert result["verdict"] == "fixed"
    assert result["before_status"] == "open"
    assert result["after_status"] == "fixed"
    assert result["changed"] is True
    assert store.get_finding(db, fid).status == "fixed"


def test_write_back_confirmed_only_counts(db):
    fid = _finding(db)
    row = _judged(db, fid, "confirmed")
    result = write_back_verdict(db, row)
    assert result is not None
    assert result["verdict"] == "confirmed"
    assert result["changed"] is False, "漏洞还在 → 状态不动，只计数"
    assert result["confirmed_count"] == 1
    assert result["last_retest_verdict"] == "confirmed"
    assert store.get_finding(db, fid).status == "open"


def test_write_back_inconclusive_never_touches_status(db):
    fid = _finding(db)
    store.set_finding_status(db, fid, "triaged")
    row = _judged(db, fid, "inconclusive", summary="环境挂了")
    result = write_back_verdict(db, row)
    assert result is not None
    assert result["changed"] is False
    assert store.get_finding(db, fid).status == "triaged", "判不了 ≠ 修好了"


def test_write_back_without_verdict_or_finding_returns_none(db):
    fid = _finding(db)
    retest, _ = retest_store.create_retest(db, fid)
    row = retest_store.retest_for_conversation(db, retest.conversation_id)
    assert row is not None
    assert write_back_verdict(db, row) is None, "还没有结论 → 不写回"

    judged = _judged(db, fid, "fixed")
    store.delete_finding(db, fid)
    assert write_back_verdict(db, judged) is None, "finding 没了 → 结论无处可写"
