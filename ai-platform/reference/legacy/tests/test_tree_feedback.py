"""TREE-01..TREE-03 单测：结论回注任务树。

四条语义（不是实现细节）：

1. ``confirmed`` → 生成 ``status=confirmed`` 的边，带 ``evidence_ids``；
2. ``refuted`` → 假设标 ``exhausted`` + 一条 ``pivot`` 边（带原因），下一步不该再开同一条；
3. **没有证据就没有边**（负向用例）：``rejected=true`` / ``reason=edge_without_evidence``，
   并且树一个字节都没变；
4. 新发现的 endpoint / actor → 写进 ``target_model`` 并产生 ``target_model_updated`` 事件；
   下一步的 decision context（``projection``）里能看到这些边。
"""
from __future__ import annotations

import copy

from reference.legacy import tree_feedback as tf
from app.runtime.projection import project


def _tree() -> dict:
    return {
        "hypotheses": [
            {"id": "h1", "claim": "alice 能读 bob 的订单（水平越权）", "status": "open"},
            {"id": "h2", "claim": "普通用户能进 /api/admin/users（垂直越权）", "status": "open"},
        ],
        "target_model": {"endpoints": ["/api/me"], "actors": ["alice"]},
    }


VERDICT_CONFIRMED = {
    "verdict": "confirmed",
    "evidence": {"evidence_ids": ["sha256:aaa", "sha256:bbb"], "url": "/api/users/bob/orders"},
}


# --------------------------------------------------------------------------- #
# TREE-01 confirmed
# --------------------------------------------------------------------------- #
def test_confirmed_creates_edge_with_evidence():
    result = tf.apply_verdict(
        _tree(), VERDICT_CONFIRMED,
        hypothesis_id="h1", target="/api/users/bob/orders", endpoint="/api/users/bob/orders",
        actor="bob", step=4,
    )
    assert result["rejected"] is False
    edge = result["edge"]
    assert edge["status"] == tf.STATUS_CONFIRMED
    assert edge["relation"] == tf.RELATION_CONFIRMS
    assert edge["evidence_ids"] == ["sha256:aaa", "sha256:bbb"]
    assert edge["from"] == "h1"
    hypothesis = result["tree"]["hypotheses"][0]
    assert hypothesis["status"] == "verified"
    assert hypothesis["evidence_ids"] == ["sha256:aaa", "sha256:bbb"]


def test_confirmed_is_idempotent():
    once = tf.apply_verdict(_tree(), {"verdict": "confirmed"}, hypothesis_id="h1",
                            target="/x", evidence_ids=["e1"])
    twice = tf.apply_verdict(once["tree"], {"verdict": "confirmed"}, hypothesis_id="h1",
                             target="/x", evidence_ids=["e2"])
    assert len(twice["tree"]["edges"]) == 1, "同一结论重复回注不许长出新边"
    assert twice["tree"]["edges"][0]["evidence_ids"] == ["e1", "e2"]


# --------------------------------------------------------------------------- #
# TREE-02 refuted → exhausted + pivot
# --------------------------------------------------------------------------- #
def test_refuted_marks_exhausted_and_writes_pivot_edge():
    verdict = {"verdict": "refuted", "evidence": {"evidence_ids": ["ev-ref-1"]}}
    result = tf.apply_verdict(
        _tree(), verdict, hypothesis_id="h2", target="/api/admin/users",
        reason="403 object_level_denied", step=5,
    )
    edge = result["edge"]
    assert edge["status"] == tf.STATUS_EXHAUSTED
    assert edge["relation"] == tf.RELATION_PIVOT
    assert "denied" in edge["reason"]
    assert result["tree"]["hypotheses"][1]["status"] == "exhausted"
    assert any(event["type"] == "tree_edge_exhausted" for event in result["events"])


def test_partial_or_inconclusive_makes_no_edge():
    tree = _tree()
    for verdict in ("partial", "inconclusive"):
        result = tf.apply_verdict(
            tree, {"verdict": verdict, "evidence": {"evidence_ids": ["e1"]}},
            hypothesis_id="h1", target="/x",
        )
        assert result["edge"] is None
        assert result["reason"] == f"no_edge_for_{verdict}"
        assert not result["tree"]["edges"]


# --------------------------------------------------------------------------- #
# TREE-02 负向：无证据不许建边
# --------------------------------------------------------------------------- #
def test_verdict_without_evidence_is_rejected_and_tree_untouched():
    tree = _tree()
    snapshot = copy.deepcopy(tree)
    result = tf.apply_verdict(tree, {"verdict": "confirmed"}, hypothesis_id="h1",
                              target="/api/users/bob/orders")
    assert result["rejected"] is True
    assert result["reason"] == tf.REASON_NO_EVIDENCE
    assert result["edge"] is None
    assert tree == snapshot, "被拒的结论不许改树"
    assert not result["tree"].get("edges")


def test_unknown_verdict_is_rejected():
    result = tf.apply_verdict(_tree(), {"foo": "bar"}, hypothesis_id="h1",
                              evidence_ids=["e1"])
    assert result["rejected"] is True
    assert result["reason"] == tf.REASON_NOT_A_VERDICT


def test_missing_hypothesis_is_rejected_without_edge():
    result = tf.apply_verdict(_tree(), VERDICT_CONFIRMED, hypothesis_id="nope",
                              target="/x")
    assert result["rejected"] is True
    assert result["reason"] == tf.REASON_NO_HYPOTHESIS
    assert not result["tree"].get("edges")


# --------------------------------------------------------------------------- #
# TREE-03 目标模型回填 + 事件
# --------------------------------------------------------------------------- #
def test_new_endpoint_and_actor_update_target_model_with_event():
    result = tf.apply_verdict(
        _tree(), VERDICT_CONFIRMED, hypothesis_id="h1",
        target="/api/users/bob/orders", endpoint="/api/users/bob/orders", actor="bob",
    )
    model = result["tree"]["target_model"]
    assert "/api/users/bob/orders" in model["endpoints"]
    assert "bob" in model["actors"]
    model_events = [e for e in result["events"] if e["type"] == "target_model_updated"]
    assert model_events, "新发现必须写 target_model_updated 事件"
    assert model_events[0]["added"]["actors"] == ["bob"]


def test_known_endpoint_does_not_emit_event():
    tree = _tree()
    tree["target_model"]["endpoints"] = ["/api/users/bob/orders"]
    tree["target_model"]["actors"] = ["bob"]
    result = tf.apply_verdict(
        tree, VERDICT_CONFIRMED, hypothesis_id="h1",
        target="/api/users/bob/orders", endpoint="/api/users/bob/orders", actor="bob",
    )
    assert not [e for e in result["events"] if e["type"] == "target_model_updated"]


def test_summarize_only_keeps_edges_with_evidence():
    tree = _tree()
    tree["edges"] = [
        {"id": "e1", "status": "confirmed", "evidence_ids": ["x"]},
        {"id": "e2", "status": "confirmed", "evidence_ids": []},
    ]
    summary = tf.summarize(tree)
    assert [edge["id"] for edge in summary["edges"]] == ["e1"]


# --------------------------------------------------------------------------- #
# 下一步的 decision context 里必须看得到这条边
# --------------------------------------------------------------------------- #
def test_projection_shows_confirmed_edge_in_next_context():
    result = tf.apply_verdict(
        _tree(), VERDICT_CONFIRMED, hypothesis_id="h1",
        target="/api/users/bob/orders", endpoint="/api/users/bob/orders",
    )
    context = {"tree": result["tree"], "budget": {"steps": 4}}
    projection = project(context, max_chars=10 ** 6)
    edges = projection["tree"].get("edges") or []
    assert edges, "下一步的 projection 必须包含结论边"
    assert edges[0]["id"] == result["edge"]["id"]
    assert edges[0]["status"] == tf.STATUS_CONFIRMED
    assert edges[0]["evidence"] == 2
