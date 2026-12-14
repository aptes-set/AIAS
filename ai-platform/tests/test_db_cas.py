"""``app.db.cas`` 的测试：抢没抢到、版本 +1 几次、冲突重试几次，都要数得出来。

这层的价值全在「并发下说得清」：所以断言冲着**数字**去——赢家恰好 1 个、
``version`` 恰好 +1、冲突时 ``fn`` 恰好跑 4 次、退避序列恰好是 ``0.01/0.02/0.04``，
而语义错误时时钟**一次都没被调用**。凡是「大概不会出问题」的断言都不写。

两个连接用 ``open_db`` 对同一个临时库各开一次（跟生产一样两套 PRAGMA、
两套 sqlite 句柄），这样 CAS 赢家判定才是真的在数据库层做的，而不是靠 Python 里
一把锁把并发抹平。
"""

from __future__ import annotations

import threading

import pytest

from app.db import open_db
from app.db.cas import (
    CASConflict,
    CASError,
    CASRetryExhausted,
    bump_version,
    cas_retry,
    cas_update,
)
from app.db.state_machine import ensure_task_state


@pytest.fixture()
def db():
    conn = open_db(":memory:")
    yield conn
    conn.close()


@pytest.fixture()
def db_pair(tmp_path):
    """同一个库文件开两个连接：并发用例必须走真句柄，不能共用一个 conn。"""
    path = tmp_path / "cas.db"
    first = open_db(str(path))
    second = open_db(str(path))
    yield first, second
    first.close()
    second.close()


def _run_two(targets):
    """两个线程各跑一个 callable，等它们都结束；异常原样收集。"""
    results: list[object] = []
    errors: list[BaseException] = []
    lock = threading.Lock()

    def wrap(fn):
        def inner():
            try:
                value = fn()
            except BaseException as exc:  # noqa: BLE001 - 失败也要带回去断言
                with lock:
                    errors.append(exc)
                return
            with lock:
                results.append(value)

        return inner

    threads = [threading.Thread(target=wrap(fn)) for fn in targets]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return results, errors


# ------------------------------------------------------------ cas_update 基本面


def test_cas_update_hits_when_expect_matches(db):
    ensure_task_state(db, "t1")
    assert cas_update(db, "task_state", "t1", id_field="task_id",
                      expect={"state": "WAITING"}, set_values={"state": "RUNNING"}) is True
    assert db.execute("SELECT state FROM task_state WHERE task_id='t1'").fetchone()[0] == "RUNNING"


def test_cas_update_misses_when_expect_stale(db):
    ensure_task_state(db, "t1")
    cas_update(db, "task_state", "t1", id_field="task_id",
               expect={"state": "WAITING"}, set_values={"state": "RUNNING"})
    # 第二条同样「以为它还是 WAITING」的写必须落空，并且不再改行
    assert cas_update(db, "task_state", "t1", id_field="task_id",
                      expect={"state": "WAITING"}, set_values={"state": "STOPPED"}) is False
    assert db.execute("SELECT state FROM task_state WHERE task_id='t1'").fetchone()[0] == "RUNNING"


def test_cas_update_accepts_expect_and_set_on_same_column(db):
    """``WHERE`` 取更新前的值：同列既做期望又做新值是一条语句的合法用法。"""
    ensure_task_state(db, "t1")
    assert cas_update(db, "task_state", "t1", id_field="task_id",
                      expect={"state": "WAITING", "version": 0},
                      set_values={"state": "RUNNING", "version": 1}) is True


def test_cas_update_matches_null_expect(db):
    """``col = NULL`` 永远不成立，所以期望「这列是 NULL」只能靠 ``IS``。"""
    db.execute("INSERT INTO findings(task_id, name, created_at) VALUES ('t1', 'f', 1)")
    finding_id = db.execute("SELECT id FROM findings WHERE task_id='t1'").fetchone()[0]
    stored = db.execute("SELECT node_id FROM findings WHERE id=?", (finding_id,)).fetchone()
    assert stored[0] is None
    assert cas_update(db, "findings", finding_id,
                      expect={"node_id": None}, set_values={"node_id": 7}) is True
    assert cas_update(db, "findings", finding_id,
                      expect={"node_id": None}, set_values={"node_id": 8}) is False
    assert db.execute("SELECT node_id FROM findings WHERE id=?", (finding_id,)).fetchone()[0] == 7


def test_cas_update_rejects_unknown_identifier(db):
    """表名不能参数化 → 必须在入口按标识符白名单挡掉，而不是拼进 SQL。"""
    with pytest.raises(CASError) as excinfo:
        cas_update(db, "task_state; DROP TABLE task_state", "t1", id_field="task_id",
                   expect={"state": "WAITING"}, set_values={"state": "RUNNING"})
    assert excinfo.value.code == CASError.IDENT_INVALID
    # 表还在：注入没有生效
    assert db.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='task_state'"
    ).fetchone() is not None


def test_cas_update_requires_expect(db):
    with pytest.raises(CASError) as excinfo:
        cas_update(db, "task_state", "t1", id_field="task_id",
                   expect={}, set_values={"state": "RUNNING"})
    assert excinfo.value.code == CASError.EXPECT_REQUIRED


def test_cas_update_requires_set_values(db):
    with pytest.raises(CASError) as excinfo:
        cas_update(db, "task_state", "t1", id_field="task_id",
                   expect={"state": "WAITING"}, set_values={})
    assert excinfo.value.code == CASError.SET_REQUIRED


# ------------------------------------------------------------ bump_version


def test_bump_version_returns_new_version_then_misses(db):
    ensure_task_state(db, "t1")
    assert bump_version(db, "task_state", "t1", id_field="task_id",
                        expect_version=0, set_values={"state": "RUNNING"}) == 1
    # 再用同一个期望版本 = 拿旧视图去写，必须 None（而不是又 +1 到 2）
    assert bump_version(db, "task_state", "t1", id_field="task_id",
                        expect_version=0, set_values={"state": "STOPPED"}) is None
    row = db.execute("SELECT state, version FROM task_state WHERE task_id='t1'").fetchone()
    assert (row[0], row[1]) == ("RUNNING", 1)


def test_bump_version_allows_empty_set_values(db):
    """只 +1 不改列也是合法调用（心跳/保活场景）。"""
    ensure_task_state(db, "t1")
    assert bump_version(db, "task_state", "t1", id_field="task_id", expect_version=0) == 1


def test_bump_version_rejects_explicit_version_column(db):
    ensure_task_state(db, "t1")
    with pytest.raises(CASError) as excinfo:
        bump_version(db, "task_state", "t1", id_field="task_id",
                     expect_version=0, set_values={"version": 99})
    assert excinfo.value.code == CASError.VERSION_OWNED


def test_bump_version_rejects_non_int_expect_version(db):
    ensure_task_state(db, "t1")
    with pytest.raises(CASError) as excinfo:
        bump_version(db, "task_state", "t1", id_field="task_id",
                     expect_version=True, set_values={})
    assert excinfo.value.code == CASError.VERSION_INVALID


# ---------------------------------------------------------------- 真并发（两连接）


def test_two_connections_bump_version_single_winner(db_pair):
    """两个连接同时拿 ``expect_version=0`` 抢同一行：恰好一个赢，版本只 +1。"""
    first, second = db_pair
    ensure_task_state(first, "t1")
    barrier = threading.Barrier(2)

    def racer(conn):
        def run():
            barrier.wait(timeout=10)
            return bump_version(conn, "task_state", "t1", id_field="task_id",
                                expect_version=0, set_values={"state": "RUNNING"})

        return run

    results, errors = _run_two([racer(first), racer(second)])
    assert errors == []
    winners = [value for value in results if value is not None]
    assert winners == [1]                                  # 恰好一个赢家，且新版本是 1
    assert sorted(value for value in results if value is None) == [None]  # 另一个明确失败
    row = first.execute("SELECT state, version FROM task_state WHERE task_id='t1'").fetchone()
    assert (row[0], row[1]) == ("RUNNING", 1)


def test_two_connections_cas_update_single_winner(db_pair):
    first, second = db_pair
    ensure_task_state(first, "t1")
    barrier = threading.Barrier(2)

    def racer(conn, target_state):
        def run():
            barrier.wait(timeout=10)
            ok = cas_update(conn, "task_state", "t1", id_field="task_id",
                            expect={"state": "WAITING"},
                            set_values={"state": target_state})
            return (target_state, ok)

        return run

    results, errors = _run_two([racer(first, "RUNNING"), racer(second, "STOPPED")])
    assert errors == []
    winners = [target for target, ok in results if ok]
    assert len(winners) == 1                       # 恰好一个赢家
    assert results.count(("RUNNING", False)) + results.count(("STOPPED", False)) == 1
    # 库里落的是赢家写的那个值，两个连接读到的都一样（第二个没能覆盖）
    settled = first.execute(
        "SELECT state FROM task_state WHERE task_id='t1'").fetchone()[0]
    assert settled == winners[0]
    assert second.execute(
        "SELECT state FROM task_state WHERE task_id='t1'").fetchone()[0] == settled


# ------------------------------------------------------------------ cas_retry


def test_cas_retry_returns_first_result_without_sleeping():
    delays: list[float] = []
    calls: list[int] = []

    def fn():
        calls.append(1)
        return "done"

    assert cas_retry(fn, retries=3, clock=delays.append) == "done"
    assert len(calls) == 1
    assert delays == []


def test_cas_retry_retries_conflicts_then_succeeds():
    delays: list[float] = []
    calls: list[int] = []

    def fn():
        calls.append(1)
        if len(calls) < 3:
            raise CASConflict(f"conflict #{len(calls)}")
        return "ok"

    assert cas_retry(fn, retries=3, clock=delays.append) == "ok"
    assert len(calls) == 3
    assert delays == [0.01, 0.02]          # 第一次重试睡 0.01、第二次睡 0.02


def test_cas_retry_gives_up_after_three_retries():
    delays: list[float] = []
    calls: list[int] = []

    def fn():
        calls.append(1)
        raise CASConflict("always losing")

    with pytest.raises(CASRetryExhausted) as excinfo:
        cas_retry(fn, retries=3, clock=delays.append)
    assert len(calls) == 4                  # 首次 + 3 次重试
    assert delays == [0.01, 0.02, 0.04]
    assert excinfo.value.attempts == 4
    assert isinstance(excinfo.value, CASConflict)   # 调用方 catch 父类也能拦住


def test_cas_retry_treats_false_and_none_as_conflict():
    """``cas_update``/``bump_version`` 的「没抢到」形状也要重试，否则会静默失败。"""
    delays: list[float] = []
    calls: list[int] = []

    def returns_false():
        calls.append(1)
        return False

    with pytest.raises(CASRetryExhausted):
        cas_retry(returns_false, retries=3, clock=delays.append)
    assert len(calls) == 4

    none_calls: list[int] = []

    def returns_none():
        none_calls.append(1)
        return None

    with pytest.raises(CASRetryExhausted):
        cas_retry(returns_none, retries=1, clock=delays.append)
    assert len(none_calls) == 2


def test_cas_retry_does_not_retry_semantic_error():
    """语义错误（值非法、状态迁移非法）重试没意义：立刻抛，且时钟一次都没被调用。"""
    delays: list[float] = []
    calls: list[int] = []

    def fn():
        calls.append(1)
        raise ValueError("not a conflict")

    with pytest.raises(ValueError) as excinfo:
        cas_retry(fn, retries=3, clock=delays.append)
    assert not isinstance(excinfo.value, CASConflict)
    assert len(calls) == 1
    assert delays == []


def test_cas_retry_zero_retries_means_single_attempt():
    delays: list[float] = []
    calls: list[int] = []

    def fn():
        calls.append(1)
        raise CASConflict("boom")

    with pytest.raises(CASRetryExhausted) as excinfo:
        cas_retry(fn, retries=0, clock=delays.append)
    assert len(calls) == 1
    assert delays == []
    assert excinfo.value.attempts == 1


def test_cas_retry_rejects_negative_retries():
    with pytest.raises(CASError) as excinfo:
        cas_retry(lambda: 1, retries=-1, clock=lambda _d: None)
    assert excinfo.value.code == CASError.RETRIES_INVALID


def test_cas_retry_backoff_extends_last_delay():
    """退避表比重试次数短时沿用最后一档（不是 IndexError）。"""
    delays: list[float] = []
    # 前两次冲突、第三次成功 → 正好睡两次，两次都该是 0.5（表只有一档）
    cas_retry(_always_conflict_until(2), retries=3, backoff=(0.5,), clock=delays.append)
    assert delays == [0.5, 0.5]
    assert delays != [0.5]


def _always_conflict_until(success_after: int):
    state = {"n": 0}

    def fn():
        state["n"] += 1
        if state["n"] <= success_after:
            raise CASConflict("still losing")
        return "ok"

    return fn
