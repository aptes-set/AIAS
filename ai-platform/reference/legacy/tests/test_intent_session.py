"""S2.5-02 / S6-02 断言：每个 intent 一套独立 session / identity / workdir。

这里断的不是「函数被调用过」，而是隔离本身：
- 同一 intent 二次 open 拿回同一个会话（幂等），不同 intent 三件套全不同；
- 凭据跨 intent 复用必须报错（否则 A 的登录态串到 B）；
- workdir 相等或互为祖先都算重叠（`i3` 与 `i34` 不能父子嵌套）；
- `..` / 绝对路径 / 盘符 / UNC 一律拒绝；
- 关掉的会话真的不可用，泄漏清单如实列出来。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from reference.legacy.intent_session import (  # noqa: E402
    ANONYMOUS_CREDENTIAL,
    IsolationError,
    IntentIdentity,
    IntentSession,
    IntentSessionRegistry,
    PathEscapeError,
    SessionClosedError,
    safe_join,
)


@pytest.fixture()
def registry(tmp_path):
    return IntentSessionRegistry(work_root=tmp_path / "work")


def test_same_intent_open_is_idempotent(registry):
    first = registry.open("exp12", "i34")
    again = registry.open("exp12", "i34")

    assert again is first                      # 同一个对象，不是新壳子
    assert first.session_id == "exp12-worker-1"
    assert len(registry.sessions_of_task("exp12")) == 1
    # 幂等复用不该再吃一个序号：下一个新 intent 从 2 开始
    assert registry.open("exp12", "i35").session_id == "exp12-worker-2"


def test_different_intents_get_disjoint_triplet(registry):
    a = registry.open("exp12", "i34")
    b = registry.open("exp12", "i35")

    registry.assert_isolated(a, b)              # 不抛错即三者不重叠
    assert a.session_id != b.session_id
    assert a.identity is not b.identity
    assert a.workdir != b.workdir
    assert Path(a.workdir).name == "i34" and Path(b.workdir).name == "i35"
    assert Path(a.workdir).parent == Path(b.workdir).parent == Path(registry.work_root) / "exp12"


def test_same_intent_cannot_be_compared(registry):
    registry.open("exp12", "i34")
    with pytest.raises(IsolationError):
        registry.assert_isolated("i34", "i34")
    with pytest.raises(IsolationError):
        registry.assert_isolated("i34", "never-opened")


def test_credential_cannot_be_claimed_by_two_intents(registry):
    registry.open("exp12", "i34", credential_ref="cred:alice:session")
    with pytest.raises(IsolationError):
        registry.open("exp12", "i35", credential_ref="cred:alice:session")

    # 匿名凭据是显式登记的可共享项，仍然放行
    registry.open("exp12", "i36", credential_ref=ANONYMOUS_CREDENTIAL)
    registry.open("exp12", "i37", credential_ref=ANONYMOUS_CREDENTIAL)


def test_close_releases_credential_claim(registry):
    registry.open("exp12", "i34", credential_ref="cred:bob:session")
    assert registry.close("i34") is True
    # 回收后凭据认领让出，别的 intent 才能接手（不串身份）
    fresh = registry.open("exp12", "i38", credential_ref="cred:bob:session")
    assert fresh.identity.credential_ref == "cred:bob:session"


def test_closed_session_is_unusable_and_reopen_takes_new_number(registry):
    first = registry.open("exp12", "i34")
    workdir = first.workdir
    registry.close("i34")

    assert first.state == "closed" and first.is_closed
    with pytest.raises(SessionClosedError):
        first.require_open()
    with pytest.raises(SessionClosedError):
        first.path("out", "a.txt")

    second = registry.open("exp12", "i34")
    assert second is not first
    assert second.session_id == "exp12-worker-2"      # 序号递增，不复用旧会话号
    assert second.workdir == workdir                  # 目录归属不变，但换了会话
    assert registry.close("i34") is True
    assert registry.close("i34") is False             # 重复回收是幂等 no-op


def test_workdir_nesting_counts_as_overlap(registry):
    """`i3` 与 `i34` 在文件系统上是兄弟，但手工给的嵌套 workdir 必须被拦住。"""
    base = Path(registry.work_root)
    outer = IntentSession("i3", "exp12", "exp12-worker-1",
                          IntentIdentity("i3", ANONYMOUS_CREDENTIAL), str(base / "exp12" / "i3"))
    inner = IntentSession("i34", "exp12", "exp12-worker-2",
                          IntentIdentity("i34", ANONYMOUS_CREDENTIAL),
                          str(base / "exp12" / "i3" / "i34"))
    with pytest.raises(IsolationError):
        registry.assert_isolated(outer, inner)
    assert registry.overlaps(outer, inner) is not None


def test_shared_credential_is_caught_even_for_sessions(registry):
    a = IntentSession("i1", "t", "t-worker-1", IntentIdentity("i1", "cred:x"),
                      str(Path(registry.work_root) / "t" / "i1"))
    b = IntentSession("i2", "t", "t-worker-2", IntentIdentity("i2", "cred:x"),
                      str(Path(registry.work_root) / "t" / "i2"))
    with pytest.raises(IsolationError):
        registry.assert_isolated(a, b)


@pytest.mark.parametrize("bad", ["..", "../etc", "../../Windows/System32", "/etc/passwd",
                                 "C:\\Windows\\Temp", "\\\\server\\share", "a\x00b", "", "  "])
def test_safe_join_rejects_escape(tmp_path, bad):
    with pytest.raises(PathEscapeError):
        safe_join(tmp_path, bad)


def test_safe_join_keeps_work_inside_root(tmp_path):
    inside = safe_join(tmp_path, "exp12", "i34", "out.txt")
    assert Path(inside).is_relative_to(Path(tmp_path).resolve())
    assert safe_join(tmp_path, "./exp12/./i34") == safe_join(tmp_path, "exp12", "i34")


def test_session_path_stays_under_its_workdir(registry):
    session = registry.open("exp12", "i34")
    target = session.path("out", "evidence.json")
    assert Path(target).is_relative_to(Path(session.workdir))
    with pytest.raises(PathEscapeError):
        session.path("..", "i35", "steal.json")


def test_leak_detection_lists_only_open_sessions(registry):
    registry.open("exp12", "i34")
    registry.open("exp12", "i35")
    registry.open("exp12", "i36")
    registry.close("i35")

    assert [s.intent_id for s in registry.leaks()] == ["i34", "i36"]
    with pytest.raises(IsolationError):
        registry.assert_no_leaks()

    registry.close("i34")
    registry.close("i36")
    registry.assert_no_leaks()
    assert registry.leaks() == []


def test_activate_and_close_are_idempotent(registry):
    session = registry.open("exp12", "i34", activate=False)
    assert session.state == "open"
    session.activate()
    activated_at = session.activated_at
    session.activate()                          # 二次激活不改时间戳
    assert session.state == "active" and session.activated_at == activated_at

    session.close()
    closed_at = session.closed_at
    session.close()
    assert session.closed_at == closed_at


def test_session_dict_carries_reference_not_secret(registry):
    session = registry.open("exp12", "i34", role="admin", credential_ref="cred:sess-7f")
    data = session.to_dict()

    assert data["identity"]["credential_ref"] == "cred:sess-7f"
    assert data["identity"]["role"] == "admin"
    assert "password" not in str(data).lower() and "token" not in data["identity"]
    assert data["session_id"] == "exp12-worker-1" and data["state"] == "active"


def test_intent_bound_to_task_cannot_be_moved(registry):
    registry.open("exp12", "i34")
    with pytest.raises(IsolationError):
        registry.open("exp13", "i34")
