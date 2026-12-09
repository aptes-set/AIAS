# P10 归档（2026-12-09）：本文件断言的是已删除的旧栈 app.agents.attack_tree / branches / branch_integrator / prompts。
# 对应能力现由 app/mechanisms/catalog.py + app/agent/tree.py；本目录被 tests/conftest.py 的 collect_ignore 排除收集，保留断言原文以备追溯。
"""CP-2 树突核心测试：branches / BranchIntegrator / attack_tree / 反向假设 prompt。"""
import json

import pytest

from app.agents.attack_tree import (
    apply_findings,
    build_attack_tree,
    map_vuln_to_tactic,
    next_unexplored,
    tree_from_dict,
)
from app.agents.branch_integrator import BranchIntegrator, IntegratorConfig
from app.agents.branches import (
    attach_branches,
    get_branches,
    new_branch,
    summarize,
)
from app.agents.prompts import fallback_branches, parse_branches, render_reverse_hypotheses


# ---------------- branches ----------------

def test_new_branch_defaults():
    b = new_branch("injection")
    assert b.branch_id.startswith("br-")
    assert b.local_verdict == "uncertain"
    assert b.has_evidence() is False


def test_branch_invalid_verdict_rejected():
    with pytest.raises(ValueError):
        new_branch("injection", local_verdict="probably")


def test_branch_unknown_type_falls_back_to_other():
    assert new_branch("does-not-exist").branch_type == "other"


def test_branch_mark_and_roundtrip():
    b = new_branch("authz", "越权读订单").mark("success", evidence_ref="ev-1", confidence=0.88)
    assert b.has_evidence() and b.executed_at
    restored = type(b).from_dict(b.to_dict())
    assert restored.evidence_ref == "ev-1"
    assert restored.confidence == pytest.approx(0.88)


def test_attach_and_get_branches_preserve_other_plan_fields():
    plan = {"playbook": ["step1"], "note": "keep me"}
    branches = [new_branch("protocol").mark("fail", confidence=0.9)]
    merged = attach_branches(plan, branches)
    assert merged["playbook"] == ["step1"]
    assert merged["note"] == "keep me"
    assert len(get_branches(merged)) == 1
    assert get_branches(json.dumps(merged))[0].local_verdict == "fail"


def test_get_branches_tolerates_garbage():
    assert get_branches(None) == []
    assert get_branches("{not json") == []
    assert get_branches({"branches": [1, "x", {"branch_type": "injection"}]})[0].branch_type == "injection"


def test_summarize_counts():
    branches = [
        new_branch("injection").mark("success", evidence_ref="e", confidence=0.9),
        new_branch("authz").mark("fail", confidence=0.8),
        new_branch("protocol"),
    ]
    s = summarize(branches)
    assert s == {"total": 3, "success": 1, "fail": 1, "uncertain": 1,
                 "with_evidence": 1, "types": ["authz", "injection", "protocol"]}


# ---------------- integrator ----------------

def test_integrator_confirms_on_evidenced_success():
    b = new_branch("injection").mark("success", evidence_ref="ev-9", confidence=0.9)
    r = BranchIntegrator().integrate([b])
    assert r["verdict"] == "confirmed"
    assert r["confidence"] >= 0.7
    assert r["contributing_branch_ids"] == [b.branch_id]


def test_integrator_fail_closed_without_evidence():
    b = new_branch("injection").mark("success", confidence=0.99)  # 无证据
    r = BranchIntegrator().integrate([b])
    assert r["verdict"] == "needs_human"
    assert any("证据" in x for x in r["rationale"])


def test_integrator_rejects_when_all_fail():
    branches = [
        new_branch("injection").mark("fail", evidence_ref="e1", confidence=0.9),
        new_branch("authz").mark("fail", evidence_ref="e2", confidence=0.8),
    ]
    r = BranchIntegrator().integrate(branches)
    assert r["verdict"] == "rejected"


def test_integrator_needs_human_on_uncertain():
    r = BranchIntegrator().integrate([new_branch("injection")])
    assert r["verdict"] == "needs_human"


def test_integrator_empty_is_needs_human():
    r = BranchIntegrator().integrate([])
    assert r["verdict"] == "needs_human"
    assert r["branch_summary"]["total"] == 0


def test_integrator_rule_context_raises_confidence():
    b = new_branch("injection").mark("success", evidence_ref="ev", confidence=0.65)
    base = BranchIntegrator().integrate([b])
    boosted = BranchIntegrator().integrate(
        [b], rule_context={"matched": True, "confidence": 0.95, "pattern_id": "sqli-error"}
    )
    assert boosted["confidence"] > base["confidence"]
    assert any("规则层" in x for x in boosted["rationale"])


def test_integrator_signal_context_recorded():
    b = new_branch("injection").mark("success", evidence_ref="ev", confidence=0.9)
    r = BranchIntegrator().integrate(
        [b], signal_context={"confidence": 0.8, "vuln_type_hint": "ssti"}
    )
    assert r["signal_context"]["vuln_type_hint"] == "ssti"


def test_integrator_multi_success_bonus():
    a = new_branch("injection").mark("success", evidence_ref="e1", confidence=0.75)
    b = new_branch("injection").mark("success", evidence_ref="e2", confidence=0.75)
    r = BranchIntegrator().integrate([a, b])
    assert r["verdict"] == "confirmed"
    assert r["confidence"] > 0.75


def test_integrator_config_threshold_is_honored():
    b = new_branch("injection").mark("success", evidence_ref="ev", confidence=0.65)
    strict = BranchIntegrator(IntegratorConfig(confirm_threshold=0.95))
    assert strict.integrate([b])["verdict"] == "needs_human"


# ---------------- attack tree ----------------

def test_build_attack_tree_chain():
    tree = build_attack_tree("http://t")
    assert len(tree.nodes) == 12
    assert tree.nodes[0].tactic == "reconnaissance"
    assert tree.nodes[0].parent_id is None
    assert tree.nodes[1].parent_id == tree.nodes[0].node_id
    assert tree.to_dict()["summary"]["unexplored"] == 12


def test_map_vuln_to_tactic():
    assert map_vuln_to_tactic("sqli") == "initial-access"
    assert map_vuln_to_tactic("IDOR") == "collection"
    assert map_vuln_to_tactic("weak_password") == "credential-access"
    assert map_vuln_to_tactic("unknown-vuln") == "initial-access"


def test_apply_findings_marks_achieved():
    tree = build_attack_tree("http://t")
    apply_findings(tree, [{"id": 11, "vuln_type": "idor", "intent_id": "i-1"}])
    node = tree.by_tactic("collection")
    assert node.status == "achieved"
    assert node.finding_ids == ["11"]
    assert node.intent_ids == ["i-1"]


def test_next_unexplored_walks_chain():
    tree = build_attack_tree()
    assert next_unexplored(tree).tactic == "reconnaissance"
    tree.by_tactic("reconnaissance").status = "achieved"
    assert next_unexplored(tree).tactic == "initial-access"


def test_attack_tree_roundtrip():
    tree = build_attack_tree("http://t")
    apply_findings(tree, [{"id": 1, "vuln_type": "sqli"}])
    restored = tree_from_dict(tree.to_dict())
    assert restored.target == "http://t"
    assert restored.by_tactic("initial-access").status == "achieved"
    assert len(restored.nodes) == 12


# ---------------- reverse hypothesis prompt ----------------

def test_render_prompt_contains_signal_and_schema():
    text = render_reverse_hypotheses("GET /a?id=1 returns SQL syntax error", max_branches=2)
    assert "SQL syntax error" in text
    assert '"branches"' in text
    assert "最多 2 条" in text


def test_parse_branches_from_dict_and_fence():
    payload = {
        "branches": [
            {"branch_type": "injection", "hypothesis": "布尔盲注",
             "tool": "http_request", "args": {"method": "GET", "url": "http://t?a=1"}},
            {"branch_type": "not-valid", "hypothesis": "x"},
        ]
    }
    branches = parse_branches(payload)
    assert len(branches) == 2
    assert branches[0].branch_type == "injection"
    assert branches[1].branch_type == "other"

    fenced = "```json\n" + json.dumps(payload) + "\n```"
    assert len(parse_branches(fenced)) == 2


def test_parse_branches_bad_payload_is_empty():
    assert parse_branches("no json here") == []
    assert parse_branches({"branches": "nope"}) == []


def test_fallback_branches_injection():
    branches = fallback_branches("GET /p?id=1' -> SQL syntax error at line 1")
    assert len(branches) == 2
    assert all(b.branch_type == "injection" for b in branches)
    assert branches[0].args["url"].startswith("http")


def test_fallback_branches_protocol():
    branches = fallback_branches("redis 6379 未授权 PING 返回 PONG")
    assert branches[0].branch_type == "protocol"
