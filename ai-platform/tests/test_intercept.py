"""S5.6-01 intercept 人工在环：真实行为测试。

覆盖（与任务书 10 条一一对应）：

1. safe 放行不产生请求；
2. DELETE 挂起且详情完整（工具名/参数/目标/预期影响/已用证据/截止时间）；
3. approve 后 resume 继续，参数不变；
4. modify+approve 真的替换参数，审计记 diff；
5. reject 阻止执行；
6. 超时 sweep 变 rejected，审计写 timeout（时钟注入，不真等）；
7. remember 后同类不再询问，forget 后重新询问（撤销也审计）；
8. 审计 append-only：内存改历史抛异常、sqlite 触发器拒绝 UPDATE/DELETE；
9. 两个并发挂起请求互不影响；
10. 分级器：危险规则覆盖 + 可配置覆盖。

时间全部走注入（``clock`` / ``now=``），没有任何真实等待超过 50ms。
"""
from __future__ import annotations

import dataclasses
import sqlite3
import threading
import time

import pytest

from app.intercept import (
    AuditImmutableError,
    DangerClassifier,
    InMemoryAudit,
    InterceptGate,
    InvalidDecision,
    RequestClosed,
    RequestNotFound,
    SqliteAudit,
    diff_args,
)

BASE = 1_700_000_000.0  # 固定"现在"，让 created_at/deadline/duration 全部可断言


def make_gate(**kwargs):
    """默认闸门：内存审计 + 注入时钟（时间永远停 BASE，除非显式 now=）。"""
    kwargs.setdefault("clock", lambda: BASE)
    kwargs.setdefault("task_id", "task-1")
    return InterceptGate(**kwargs)


def delete_call(url="http://lab.local/api/users/7"):
    return ("http_request", {"method": "DELETE", "url": url})


# --------------------------------------------------------------------- 1. safe
def test_safe_call_passes_and_creates_no_request():
    gate = make_gate()
    tool, args = "http_request", {"method": "GET", "url": "http://lab.local/health"}
    out = gate.before_call(tool, args, target="lab.local", evidence_ids=["ev-1"])

    assert out.allowed is True
    assert out.suspended is False
    assert out.decision == "allowed"
    assert out.request is None
    assert out.args == args                    # 放行的参数原样交回
    assert out.verdict.danger == "safe"
    # 没有请求 = 没有挂起 = 没有 suspend 审计行
    assert gate.pending_requests() == []
    assert gate.audit.query(action="suspend") == []


def test_low_risk_is_allowed_but_reported():
    gate = make_gate()
    out = gate.before_call("http_request", {"method": "POST", "url": "http://lab.local/api/notes"})
    assert out.allowed is True
    assert out.decision == "allowed_low"
    assert "POST" in out.note or "post" in out.note.lower()
    assert gate.pending_requests() == []


def test_low_risk_can_be_forced_to_suspend():
    gate = make_gate(suspend_low=True)
    out = gate.before_call("http_request", {"method": "POST", "url": "http://lab.local/api/notes"})
    assert out.suspended is True
    assert gate.get(out.request_id).danger == "low"


# --------------------------------------------------- 2. DELETE 挂起 + 详情完整
def test_delete_suspends_with_complete_detail():
    gate = make_gate()
    tool, args = delete_call()
    out = gate.before_call(
        tool, args, target="lab.local/api/users/7", evidence_ids=["ev-11", "ev-12"]
    )

    assert out.allowed is False
    assert out.suspended is True
    assert out.decision == "suspended"
    request = out.request
    assert request is not None
    detail = request.detail()

    # 工具名 / 参数 / 目标
    assert detail["tool"] == "http_request"
    assert detail["args"] == args
    assert detail["target"] == "lab.local/api/users/7"
    # 预期影响：写清危险级别与命中的规则
    assert "HIGH" in detail["impact"]
    assert "http.destructive_method" in detail["impact"]
    assert "DELETE" in detail["impact"]
    # 已用证据
    assert detail["evidence"] == ["ev-11", "ev-12"]
    # 时间与截止：默认 30 分钟
    assert detail["created_at"] == BASE
    assert detail["deadline"] == BASE + 1800
    assert request.remaining(BASE) == 1800
    # 状态与三选一
    assert detail["state"] == "pending"
    assert detail["options"] == ["approve", "modify", "reject"]
    # 挂起即入审计（谁挂起/何时/参数）
    rows = gate.audit.query(request_id=request.id)
    assert [row.action for row in rows] == ["suspend"]
    assert rows[0].actor == "gate"
    assert rows[0].result == "pending"
    assert rows[0].args_before == args
    assert rows[0].at == BASE


# ------------------------------------------------------------ 3. approve 继续
def test_approve_resumes_with_original_args():
    gate = make_gate()
    tool, args = delete_call()
    out = gate.before_call(tool, args)
    assert out.suspended

    decided = gate.decide(out.request_id, "approve", actor="alice", reason="已确认是测试库")
    assert decided.state == "approved"
    assert decided.decision == "approve"

    resumed = gate.resume(out.request_id)
    assert resumed.allowed is True
    assert resumed.args == args             # 批准未改参数 → 参数不变
    assert resumed.decision == "allowed"

    rows = gate.audit.query(request_id=out.request_id)
    assert [row.action for row in rows] == ["suspend", "approve"]
    approve_row = rows[1]
    assert approve_row.actor == "alice"
    assert approve_row.result == "approved"
    assert approve_row.diff == {}           # 没改参数 → 没有 diff 噪声
    assert approve_row.duration_ms == 0.0   # 同一时刻决策


def test_decide_twice_is_refused():
    gate = make_gate()
    out = gate.before_call(*delete_call())
    gate.decide(out.request_id, "approve", actor="alice")
    with pytest.raises(RequestClosed):
        gate.decide(out.request_id, "reject", actor="bob")


def test_decide_needs_actor_and_known_request():
    gate = make_gate()
    out = gate.before_call(*delete_call())
    with pytest.raises(InvalidDecision):
        gate.decide(out.request_id, "approve", actor="   ")
    with pytest.raises(RequestNotFound):
        gate.decide("itc-does-not-exist", "approve", actor="alice")


# ------------------------------------------------- 4. modify+approve 替换参数
def test_modify_approve_really_replaces_args_and_audits_diff():
    gate = make_gate()
    tool, args = delete_call("http://lab.local/api/users/7")
    out = gate.before_call(tool, args)

    modified = {"method": "DELETE", "url": "http://lab.local/api/users/7?dry_run=1"}
    gate.decide(out.request_id, "modify", actor="alice", modified_args=modified,
                reason="先 dry-run 再真删")

    request = gate.get(out.request_id)
    assert request.state == "approved"
    assert request.modified_args == modified
    assert request.effective_args() == modified

    resumed = gate.resume(out.request_id)
    assert resumed.allowed is True
    assert resumed.args == modified          # 真的替换了参数，不是只记一笔
    assert resumed.args != args

    row = gate.audit.query(request_id=out.request_id, action="modify")[-1]
    assert row.actor == "alice"
    assert row.result == "approved"
    assert row.diff["changed"]["url"] == {
        "before": "http://lab.local/api/users/7",
        "after": "http://lab.local/api/users/7?dry_run=1",
    }
    assert row.args_before == args
    assert row.args_after == modified
    assert row.reason == "先 dry-run 再真删"


def test_modify_without_args_is_invalid():
    gate = make_gate()
    out = gate.before_call(*delete_call())
    with pytest.raises(InvalidDecision):
        gate.decide(out.request_id, "modify", actor="alice")
    # 失败不改变状态：还挂着
    assert gate.get(out.request_id).state == "pending"


# ------------------------------------------------------------ 5. reject 阻止
def test_reject_blocks_execution():
    gate = make_gate()
    out = gate.before_call(*delete_call())
    gate.decide(out.request_id, "reject", actor="bob", reason="生产库禁止删除")

    request = gate.get(out.request_id)
    assert request.state == "rejected"
    resumed = gate.resume(out.request_id)
    assert resumed.allowed is False
    assert resumed.decision == "reject"
    assert resumed.note == "生产库禁止删除"

    row = gate.audit.query(request_id=out.request_id, action="reject")[-1]
    assert row.actor == "bob"
    assert row.result == "rejected"


# ------------------------------------------------------- 6. 超时按拒绝处理
def test_timeout_sweep_rejects_and_audits_timeout():
    clock = {"t": BASE}
    gate = InterceptGate(task_id="task-1", clock=lambda: clock["t"])
    out = gate.before_call(*delete_call())
    assert out.suspended

    # 差 1 秒没到点：不该被扫走
    assert gate.timeout_sweep(now=BASE + 1799) == []
    assert gate.get(out.request_id).state == "pending"

    expired = gate.timeout_sweep(now=BASE + 1801)
    assert [req.id for req in expired] == [out.request_id]
    request = gate.get(out.request_id)
    assert request.state == "rejected"
    assert request.decision == "timeout"

    row = gate.audit.query(request_id=out.request_id, action="timeout")[-1]
    assert row.actor == "system:timeout"
    assert row.result == "rejected"
    assert "超时" in row.reason
    assert row.duration_ms == pytest.approx(1_801_000.0, rel=1e-6)

    # 已经决策过的不再二次处理
    assert gate.timeout_sweep(now=BASE + 9999) == []
    assert gate.resume(out.request_id).allowed is False


def test_wait_expires_when_deadline_passed():
    gate = make_gate()
    out = gate.before_call(*delete_call())
    # 不真等：把"现在"直接推到 deadline 之后，wait 立刻返回且已按拒绝处理
    request = gate.wait(out.request_id, timeout=0.01, now=BASE + 1800)
    assert request.state == "rejected"
    assert request.decision == "timeout"


def test_wait_returns_fast_once_decided():
    gate = make_gate()
    out = gate.before_call(*delete_call())
    gate.decide(out.request_id, "approve", actor="alice")
    started = time.perf_counter()
    request = gate.wait(out.request_id, timeout=0.05)
    assert time.perf_counter() - started < 0.05   # 已决策 → 不等待
    assert request.state == "approved"


def test_wait_wakes_up_on_concurrent_decision():
    gate = make_gate()
    out = gate.before_call(*delete_call())

    def approve_later():
        time.sleep(0.01)
        gate.decide(out.request_id, "approve", actor="alice")

    worker = threading.Thread(target=approve_later)
    worker.start()
    request = gate.wait(out.request_id, timeout=0.05)
    worker.join()
    assert request.state == "approved"


# ----------------------------------------------------------- 7. 记忆 + 撤销
def test_remember_stops_asking_and_forget_asks_again():
    gate = make_gate()
    first = gate.before_call(*delete_call("http://lab.local/api/users/7"))
    gate.decide(first.request_id, "approve", actor="alice")
    pattern = gate.remember(first.request_id, "alice")
    assert pattern == "http_request:DELETE"
    assert gate.is_remembered("http_request", {"method": "DELETE", "url": "http://x/1"})
    assert gate.remembered_patterns() == ["http_request:DELETE"]

    # 同类（同工具同方法、不同 URL）不再询问
    second = gate.before_call(*delete_call("http://lab.local/api/users/8"))
    assert second.allowed is True
    assert second.decision == "remembered"
    assert second.args["url"].endswith("/8")     # 参数仍是自己的
    assert len(gate.pending_requests()) == 0

    # 撤销后重新询问
    assert gate.forget(pattern, "alice", reason="批量删除风险太高") is True
    assert gate.is_remembered("http_request", {"method": "DELETE", "url": "http://x/1"}) is False
    third = gate.before_call(*delete_call("http://lab.local/api/users/8"))
    assert third.suspended is True

    actions = [row.action for row in gate.audit.query()]
    assert actions.count("remember") == 1
    assert actions.count("forget") == 1
    forget_row = gate.audit.query(action="forget")[-1]
    assert forget_row.actor == "alice"           # 撤销也审计：谁撤的
    assert forget_row.result == "revoked"


def test_remember_requires_approved_request():
    gate = make_gate()
    out = gate.before_call(*delete_call())
    with pytest.raises(InvalidDecision):
        gate.remember(out.request_id, "alice")   # 还挂着，不能记"已批准"


def test_memory_is_scoped_to_task():
    gate = make_gate()
    out = gate.before_call(*delete_call("http://lab.local/a"))
    gate.decide(out.request_id, "approve", actor="alice")
    gate.remember(out.request_id, "alice")

    same_task = gate.before_call("http_request", {"method": "DELETE", "url": "u"},
                                 task_id="task-1")
    other_task = gate.before_call("http_request", {"method": "DELETE", "url": "u"},
                                  task_id="task-2")
    assert same_task.decision == "remembered"
    assert other_task.suspended is True          # 别的任务不受影响


# ----------------------------------------------------- 8. 审计 append-only
def test_memory_audit_is_append_only():
    audit = InMemoryAudit()
    audit.append(action="suspend", actor="gate", request_id="r1", at=BASE)
    row = audit.append(action="approve", actor="alice", request_id="r1", at=BASE + 5,
                       result="approved")
    assert [item.seq for item in audit.records()] == [1, 2]

    with pytest.raises(AuditImmutableError):
        audit.update(1, actor="mallory")
    with pytest.raises(AuditImmutableError):
        audit.delete(request_id="r1")
    with pytest.raises(AuditImmutableError):
        audit.truncate()
    with pytest.raises(dataclasses.FrozenInstanceError):
        row.actor = "mallory"                    # 记录本体也不可变
    assert audit.count() == 2
    assert audit.query(actor="alice") == [row]


def test_query_filters_by_task_actor_and_window():
    audit = InMemoryAudit()
    audit.append(action="approve", actor="alice", task_id="t1", at=BASE)
    audit.append(action="reject", actor="bob", task_id="t1", at=BASE + 10)
    audit.append(action="approve", actor="alice", task_id="t2", at=BASE + 20)

    assert len(audit.query(task_id="t1")) == 2
    assert len(audit.query(actor="alice")) == 2
    assert [row.actor for row in audit.query(since=BASE + 5)] == ["bob", "alice"]
    assert [row.actor for row in audit.query(until=BASE + 5)] == ["alice"]
    assert audit.last().at == BASE + 20
    assert audit.query(limit=1, newest_first=True)[0].task_id == "t2"


def test_sqlite_audit_rejects_history_edits(tmp_path):
    path = str(tmp_path / "intercept_audit.db")
    audit = SqliteAudit(path)
    audit.append(action="suspend", actor="gate", request_id="r1", at=BASE)
    audit.append(action="approve", actor="alice", request_id="r1", at=BASE + 1,
                 result="approved", diff={"changed": {"url": {"before": "a", "after": "b"}}})

    # 数据库层面就拒绝改历史（触发器 RAISE(ABORT)）
    with pytest.raises(sqlite3.IntegrityError):
        audit.raw_execute("UPDATE intercept_audit SET actor='mallory'")
    with pytest.raises(sqlite3.IntegrityError):
        audit.raw_execute("DELETE FROM intercept_audit")
    # 接口层也不给改
    with pytest.raises(AuditImmutableError):
        audit.update(seq=1)
    with pytest.raises(AuditImmutableError):
        audit.delete(request_id="r1")
    assert len(audit) == 2
    row = audit.query(action="approve")[-1]
    assert row.diff["changed"]["url"]["after"] == "b"


def test_sqlite_audit_persists_across_reopen(tmp_path):
    path = str(tmp_path / "persist.db")
    audit = SqliteAudit(path)
    audit.append(action="suspend", actor="gate", request_id="r9", at=BASE)
    audit.close()

    reopened = SqliteAudit(path)
    assert [row.action for row in reopened.query(request_id="r9")] == ["suspend"]
    reopen_again = SqliteAudit(path)                   # 触发器不重复建、不报错
    assert reopen_again.count() == 1
    reopened.close()
    reopen_again.close()


def test_gate_can_write_sqlite_audit_end_to_end(tmp_path):
    path = str(tmp_path / "gate.db")
    gate = InterceptGate(task_id="t1", clock=lambda: BASE, audit=SqliteAudit(path))
    out = gate.before_call(*delete_call(), evidence_ids=["ev-7"])
    gate.decide(out.request_id, "reject", actor="bob", reason="不允许")
    rows = gate.audit.query(request_id=out.request_id)
    assert [row.action for row in rows] == ["suspend", "reject"]
    assert rows[0].evidence == ("ev-7",)
    assert rows[1].actor == "bob"
    gate.close()


def test_diff_args_shapes():
    assert diff_args({"a": 1}, {"a": 1}) == {}
    diff = diff_args({"a": 1, "b": 2}, {"a": 9, "c": 3})
    assert diff["added"] == {"c": 3}
    assert diff["removed"] == {"b": 2}
    assert diff["changed"] == {"a": {"before": 1, "after": 9}}


# ------------------------------------------------------- 9. 并发请求互不影响
def test_two_pending_requests_are_independent():
    gate = make_gate()
    first = gate.before_call("http_request", {"method": "DELETE", "url": "http://lab.local/1"},
                             evidence_ids=["ev-1"])
    second = gate.before_call("shell", {"command": "rm -rf /var/lib/app"},
                              evidence_ids=["ev-2"])
    assert {first.request_id, second.request_id} and first.request_id != second.request_id
    assert len(gate.pending_requests(task_id="task-1")) == 2

    gate.decide(first.request_id, "approve", actor="alice")
    gate.decide(second.request_id, "reject", actor="bob", reason="别删数据")

    assert gate.get(first.request_id).state == "approved"
    assert gate.get(second.request_id).state == "rejected"
    # 各自的审计互不串行
    assert [row.action for row in gate.audit.query(request_id=first.request_id)] == [
        "suspend", "approve"]
    assert [row.action for row in gate.audit.query(request_id=second.request_id)] == [
        "suspend", "reject"]
    # 各自的证据不串
    assert gate.get(first.request_id).evidence == ("ev-1",)
    assert gate.get(second.request_id).evidence == ("ev-2",)


def test_concurrent_decisions_do_not_cross():
    gate = make_gate()
    requests = [gate.before_call("http_request",
                                 {"method": "DELETE", "url": f"http://lab.local/{i}"})
                for i in range(6)]
    errors = []

    def decide(index, request):
        try:
            gate.decide(request.request_id, "approve" if index % 2 == 0 else "reject",
                        actor=f"actor-{index}")
        except Exception as exc:                      # pragma: no cover - 失败即测试失败
            errors.append(exc)

    threads = [threading.Thread(target=decide, args=(i, req))
               for i, req in enumerate(requests)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []
    for index, request in enumerate(requests):
        expected = "approved" if index % 2 == 0 else "rejected"
        assert gate.get(request.request_id).state == expected
        assert [row.action for row in gate.audit.query(request_id=request.request_id)] == [
            "suspend", "approve" if index % 2 == 0 else "reject"]


# ------------------------------------------------------- 10. 分级器规则覆盖
@pytest.mark.parametrize("tool,args,target,danger,code", [
    ("http_request", {"method": "GET", "url": "http://t/health"}, "", "safe", None),
    ("http_request", {"method": "DELETE", "url": "http://t/api/u/1"}, "", "high",
     "http.destructive_method"),
    ("http_request", {"method": "PUT", "url": "http://t/api/u/1"}, "", "high",
     "http.destructive_method"),
    ("http_request", {"method": "PATCH", "url": "http://t/api/u/1"}, "", "high",
     "http.destructive_method"),
    ("shell", {"command": "rm -rf /"}, "", "critical", "shell.destructive"),
    ("shell", {"command": "mkfs.ext4 /dev/sda1"}, "", "critical", "shell.destructive"),
    ("shell", {"command": "dd if=/dev/zero of=/dev/sda"}, "", "critical",
     "shell.destructive"),
    ("shell", {"command": "shutdown -h now"}, "", "critical", "shell.destructive"),
    ("shell", {"command": "sudo -i"}, "", "critical", "shell.privesc"),
    ("shell", {"command": "runas /user:admin cmd"}, "", "critical", "shell.privesc"),
    ("shell", {"command": "ssh root@10.0.0.5"}, "", "critical", "lateral.move"),
    ("shell", {"command": "psexec \\\\10.0.0.5 cmd"}, "", "critical", "lateral.move"),
    ("shell", {"command": "wmiexec.py a:b@10.0.0.5"}, "", "critical", "lateral.move"),
    ("read_file", {"path": "/etc/shadow"}, "", "high", "cred.read"),
    ("shell", {"command": "cat ~/.ssh/id_rsa"}, "", "high", "cred.read"),
    ("file_write", {"path": "C:\\Windows\\System32\\drivers\\etc\\hosts"}, "",
     "critical", "file.system_path"),
    ("file_write", {"path": "artifacts/out.txt"}, "", "high", "file.write"),
    ("shell", {"command": "cp a b"}, "", "low", "shell.mutation"),
])
def test_classify_matrix(tool, args, target, danger, code):
    verdict = DangerClassifier().classify(tool, args, target)
    assert verdict.danger == danger
    if code is not None:
        assert code in verdict.codes
        assert any(reason.detail for reason in verdict.reasons)


def test_verdict_exposes_reasons_and_impact():
    verdict = DangerClassifier().classify(
        "file_write", {"path": "C:\\Windows\\System32\\x.dll"}, "")
    assert verdict.danger == "critical"
    assert set(verdict.codes) >= {"file.write", "file.system_path"}
    assert verdict.primary.danger == "critical"
    from app.intercept import impact_summary
    assert "CRITICAL" in impact_summary(verdict)


def test_classifier_is_configurable():
    classifier = DangerClassifier()
    # 禁掉写文件规则 → 只剩系统路径（仍是 critical），工作区写入变安全
    classifier.remove_rule("file.write")
    assert classifier.classify("file_write", {"path": "artifacts/x.txt"}, "").danger == "safe"
    # 规则码改级别：把 shell 弱副作用提到 high
    classifier.set_override("shell.mutation", "high")
    assert classifier.classify("shell", {"command": "cp a b"}, "").danger == "high"
    # 工具下限：只能抬高，不能压低
    classifier.set_tool_floor("http_request", "high")
    assert classifier.classify("http_request", {"method": "GET", "url": "http://t/h"},
                               "").danger == "high"
    assert "config.tool_floor" in classifier.classify(
        "http_request", {"method": "GET", "url": "http://t/h"}, "").codes
    # disabled 集合也生效
    disabled = DangerClassifier(disabled=["http.post"])
    assert disabled.classify("http_request", {"method": "POST", "url": "http://t/p"},
                             "").danger == "safe"


def test_custom_rule_can_be_added():
    from app.intercept import DangerRule, CRITICAL

    classifier = DangerClassifier()
    classifier.add_rule(DangerRule(
        "custom.drop_db", CRITICAL,
        lambda tool, args, target: ("DROP DATABASE" if "DROP DATABASE" in str(args).upper()
                                    else None),
        "自定义：DROP DATABASE",
    ))
    verdict = classifier.classify("shell", {"command": "psql -c 'drop database prod'"}, "")
    assert verdict.danger == "critical"
    assert "custom.drop_db" in verdict.codes


def test_rule_catalog_is_described():
    rows = DangerClassifier().describe()
    codes = {row["code"] for row in rows}
    assert {"shell.destructive", "shell.privesc", "lateral.move", "http.destructive_method",
            "file.write", "cred.read"} <= codes
    assert all(row["description"] for row in rows)
