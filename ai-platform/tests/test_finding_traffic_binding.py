"""``app/findings/evidence.py`` 验收：快照去重 / 有序绑定 / 幂等 / 孤儿回收。

证据层的断言都跟「审计能不能复现」有关：

- 快照 id 是内容哈希（``sha1(req_hash|resp_hash|url)[:16]``），同样内容两次写入
  **同一个 id、一行**；换 url 就换 id（「同响应不同请求」不能被合并）；
- 绑定按传入顺序拿 ``position`` 0,1,2…，第二批接在后面；重复绑定不新增行、
  不改 position（改角色是 ``edit_binding`` 的事）；
- 解绑只删绑定不删快照；``sweep_unreferenced`` 才是回收点，且分「打标」与
  「删除」两步，宽限期内的快照还留得住；
- 级联删除：删 finding 会带走绑定，但快照留着（可能还被别的 finding 引用）。
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import pytest

_AI_PLATFORM = Path(__file__).resolve().parents[1]
if str(_AI_PLATFORM) not in sys.path:
    sys.path.insert(0, str(_AI_PLATFORM))

from app.db import open_db  # noqa: E402
from app.findings import evidence, store  # noqa: E402


@pytest.fixture()
def db():
    conn = open_db(":memory:")
    yield conn
    conn.close()


def _finding(db, *, node=1, name="越权") -> int:
    return store.add_finding(db, "t1", node_id=node, name=name, severity="high", evidence="e")


def _snapshot(**over) -> dict:
    base = {
        "req_hash": "req-hash-1",
        "resp_hash": "resp-hash-1",
        "url": "https://target.example/api/orders/9001",
        "method": "GET",
        "status": 200,
        "content_type": "application/json",
        "req_head": "GET /api/orders/9001 HTTP/1.1",
        "resp_head": "HTTP/1.1 200 OK",
        "req_len": 42,
        "resp_len": 512,
        "source_traffic_id": "tr_1",
    }
    base.update(over)
    return base


# ------------------------------------------------------------------ 快照去重


def test_put_snapshot_id_is_content_hash_and_dedupes(db):
    expected = hashlib.sha1(
        "|".join(("req-hash-1", "resp-hash-1", "https://target.example/api/orders/9001"))
        .encode("utf-8")
    ).hexdigest()[:16]
    first = evidence.put_snapshot(db, _snapshot())
    assert first == expected
    assert len(first) == 16

    second = evidence.put_snapshot(db, _snapshot())
    assert second == first, "同内容必须复用同一个 id"
    assert db.execute(
        "SELECT COUNT(*) AS n FROM traffic_evidence_snapshots").fetchone()["n"] == 1

    row = db.execute("SELECT * FROM traffic_evidence_snapshots WHERE id = ?", (first,)).fetchone()
    assert row["url"] == "https://target.example/api/orders/9001"
    assert row["url"] == "https://target.example/api/orders/9001"
    assert row["http_status" if "http_status" in row.keys() else "status"] == 200, (
        "HTTP 状态码来自快照的 status 列"
    )
    assert row["req_len"] == 42
    assert row["captured_at"] > 0


def test_put_snapshot_url_participates_in_identity(db):
    a = evidence.put_snapshot(db, _snapshot())
    b = evidence.put_snapshot(db, _snapshot(url="https://target.example/api/orders/9002"))
    assert a != b
    assert db.execute(
        "SELECT COUNT(*) AS n FROM traffic_evidence_snapshots").fetchone()["n"] == 2


def test_put_snapshot_requires_content_hash(db):
    with pytest.raises(evidence.EvidenceError) as exc:
        evidence.put_snapshot(db, {"url": "https://target.example/x"})
    assert exc.value.code == evidence.EvidenceError.SNAPSHOT_IDENTITY_MISSING

    with pytest.raises(evidence.EvidenceError):
        evidence.put_snapshot(db, "not-a-mapping")  # type: ignore[arg-type]


# -------------------------------------------------------------------- 绑定


def test_bind_assigns_positions_in_call_order(db):
    fid = _finding(db)
    ids = [
        evidence.put_snapshot(db, _snapshot(req_hash="r1", resp_hash="p1")),
        evidence.put_snapshot(db, _snapshot(req_hash="r2", resp_hash="p2")),
        evidence.put_snapshot(db, _snapshot(req_hash="r3", resp_hash="p3")),
    ]
    bindings = evidence.bind_traffic(db, fid, ids, role="baseline", note="基线")
    assert [item["position"] for item in bindings] == [0, 1, 2]
    assert [item["snapshot_id"] for item in bindings] == ids
    assert all(item["role"] == "baseline" and item["note"] == "基线" for item in bindings)

    extra = evidence.put_snapshot(db, _snapshot(req_hash="r4", resp_hash="p4"))
    after = evidence.bind_traffic(db, fid, [extra], role="payload", note="载荷")
    assert [item["position"] for item in after] == [0, 1, 2, 3], "第二批接在已有 position 之后"
    assert after[3]["snapshot_id"] == extra
    assert after[3]["role"] == "payload"


def test_rebind_is_idempotent_and_keeps_positions(db):
    fid = _finding(db)
    ids = [
        evidence.put_snapshot(db, _snapshot(req_hash="r1", resp_hash="p1")),
        evidence.put_snapshot(db, _snapshot(req_hash="r2", resp_hash="p2")),
    ]
    evidence.bind_traffic(db, fid, ids, role="supporting")
    again = evidence.bind_traffic(db, fid, list(reversed(ids)), role="poc", note="再绑一次")
    assert len(again) == 2, "重复绑定不新增行"
    assert [item["position"] for item in again] == [0, 1], "位置保持首次绑定的顺序"
    assert {item["role"] for item in again} == {"supporting"}, "bind 不覆盖已调好的角色"
    assert db.execute(
        "SELECT COUNT(*) AS n FROM finding_traffic_bindings").fetchone()["n"] == 2


def test_bind_validates_finding_snapshot_and_role(db):
    fid = _finding(db)
    sid = evidence.put_snapshot(db, _snapshot())

    with pytest.raises(evidence.EvidenceError) as exc:
        evidence.bind_traffic(db, 999, [sid])
    assert exc.value.code == evidence.EvidenceError.FINDING_NOT_FOUND

    with pytest.raises(evidence.EvidenceError) as exc:
        evidence.bind_traffic(db, fid, [sid, "deadbeefdeadbeef"])
    assert exc.value.code == evidence.EvidenceError.SNAPSHOT_NOT_FOUND
    assert "deadbeefdeadbeef" in str(exc.value)

    with pytest.raises(evidence.EvidenceError) as exc:
        evidence.bind_traffic(db, fid, [sid], role="proof")
    assert exc.value.code == evidence.EvidenceError.INVALID_ROLE
    assert "supporting" in str(exc.value)


def test_list_traffic_carries_snapshot_summary(db):
    fid = _finding(db)
    sid = evidence.put_snapshot(db, _snapshot())
    evidence.bind_traffic(db, fid, [sid], role="poc", note="可直接重跑")
    rows = evidence.list_traffic(db, fid)
    assert len(rows) == 1
    row = rows[0]
    assert row["snapshot_id"] == sid
    assert row["url"] == "https://target.example/api/orders/9001"
    assert row["method"] == "GET"
    assert row["http_status"] == 200
    assert row["resp_len"] == 512
    assert row["role"] == "poc"
    assert row["note"] == "可直接重跑"
    assert evidence.list_traffic(db, 999) == []


def test_edit_binding_role_and_note(db):
    fid = _finding(db)
    sid = evidence.put_snapshot(db, _snapshot())
    bindings = evidence.bind_traffic(db, fid, [sid])
    binding_id = bindings[0]["binding_id"]

    edited = evidence.edit_binding(db, fid, binding_id, role="payload", note="改成载荷侧")
    assert edited is not None
    assert edited["role"] == "payload" and edited["note"] == "改成载荷侧"

    only_note = evidence.edit_binding(db, fid, binding_id, note="只改备注")
    assert only_note is not None and only_note["role"] == "payload"

    with pytest.raises(evidence.EvidenceError) as exc:
        evidence.edit_binding(db, fid, binding_id, role="whatever")
    assert exc.value.code == evidence.EvidenceError.INVALID_ROLE

    with pytest.raises(evidence.EvidenceError) as exc:
        evidence.edit_binding(db, fid, 9999, note="x")
    assert exc.value.code == evidence.EvidenceError.BINDING_NOT_FOUND

    with pytest.raises(evidence.EvidenceError):
        evidence.edit_binding(db, fid + 100, binding_id, note="x")


def test_unbind_removes_only_the_binding(db):
    fid = _finding(db)
    sid = evidence.put_snapshot(db, _snapshot())
    bindings = evidence.bind_traffic(db, fid, [sid])
    binding_id = bindings[0]["binding_id"]

    assert evidence.unbind(db, fid, binding_id) == 1
    assert evidence.list_traffic(db, fid) == []
    assert evidence.unbind(db, fid, binding_id) == 0
    assert db.execute(
        "SELECT COUNT(*) AS n FROM traffic_evidence_snapshots").fetchone()["n"] == 1, (
        "解绑不删快照：证据本身没被判定为假"
    )


# ------------------------------------------------------------------ 孤儿回收


def test_sweep_marks_then_deletes_with_grace_period(db):
    fid = _finding(db)
    bound = evidence.put_snapshot(db, _snapshot(req_hash="r1", resp_hash="p1"))
    orphan = evidence.put_snapshot(db, _snapshot(req_hash="r2", resp_hash="p2"))
    evidence.bind_traffic(db, fid, [bound])

    assert evidence.sweep_unreferenced(db, older_than_s=3600) == 0, (
        "宽限期内只打标不删"
    )
    marked = db.execute(
        "SELECT unreferenced_at FROM traffic_evidence_snapshots WHERE id = ?", (orphan,)
    ).fetchone()["unreferenced_at"]
    assert marked is not None
    still_bound = db.execute(
        "SELECT unreferenced_at FROM traffic_evidence_snapshots WHERE id = ?", (bound,)
    ).fetchone()["unreferenced_at"]
    assert still_bound is None, "有引用的快照不许打标"
    assert db.execute(
        "SELECT COUNT(*) AS n FROM traffic_evidence_snapshots").fetchone()["n"] == 2

    assert evidence.sweep_unreferenced(db, older_than_s=0) == 1
    remaining = [row["id"] for row in db.execute(
        "SELECT id FROM traffic_evidence_snapshots").fetchall()]
    assert remaining == [bound]


def test_put_snapshot_revives_a_marked_snapshot(db):
    fid = _finding(db)
    sid = evidence.put_snapshot(db, _snapshot())
    evidence.sweep_unreferenced(db, older_than_s=3600)  # 打上 unreferenced_at
    assert db.execute(
        "SELECT unreferenced_at FROM traffic_evidence_snapshots WHERE id = ?",
        (sid,)).fetchone()["unreferenced_at"] is not None

    assert evidence.put_snapshot(db, _snapshot()) == sid
    assert db.execute(
        "SELECT unreferenced_at FROM traffic_evidence_snapshots WHERE id = ?",
        (sid,)).fetchone()["unreferenced_at"] is None, "重新写入 = 又有引用了"
    assert evidence.bind_traffic(db, fid, [sid])[0]["position"] == 0


def test_bind_clears_unreferenced_marker(db):
    fid = _finding(db)
    sid = evidence.put_snapshot(db, _snapshot())
    evidence.sweep_unreferenced(db, older_than_s=3600)
    evidence.bind_traffic(db, fid, [sid])
    assert db.execute(
        "SELECT unreferenced_at FROM traffic_evidence_snapshots WHERE id = ?",
        (sid,)).fetchone()["unreferenced_at"] is None
    assert evidence.sweep_unreferenced(db, older_than_s=0) == 0


def test_delete_finding_cascades_bindings_then_sweep_collects(db):
    fid = _finding(db)
    sid = evidence.put_snapshot(db, _snapshot())
    evidence.bind_traffic(db, fid, [sid])

    assert store.delete_finding(db, fid) == 1
    assert db.execute(
        "SELECT COUNT(*) AS n FROM finding_traffic_bindings").fetchone()["n"] == 0
    assert evidence.sweep_unreferenced(db, older_than_s=0) == 1
    assert db.execute(
        "SELECT COUNT(*) AS n FROM traffic_evidence_snapshots").fetchone()["n"] == 0


def test_shared_snapshot_survives_one_owner_deleted(db):
    first = _finding(db, node=1, name="a")
    second = _finding(db, node=2, name="b")
    sid = evidence.put_snapshot(db, _snapshot())
    evidence.bind_traffic(db, first, [sid])
    evidence.bind_traffic(db, second, [sid])

    store.delete_finding(db, first)
    assert evidence.sweep_unreferenced(db, older_than_s=0) == 0, "还被 second 引用"
    assert evidence.list_traffic(db, second)[0]["snapshot_id"] == sid
