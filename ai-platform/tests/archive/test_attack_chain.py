# P10 归档（2026-12-09）：本文件断言的是已删除的旧栈 app.agents.attack_chain / dag_view。
# 对应能力现由 app/mechanisms/chain.py，覆盖见 tests/test_p12d_mechanisms_platform.py；本目录被 tests/conftest.py 的 collect_ignore 排除收集，保留断言原文以备追溯。
"""CP-5 · 5.4 AttackChainAgent 与 Orchestrator 挂载测试。"""
import json

import pytest

from app.agents.attack_chain import AttackChainAgent, build_chain
from app.agents.dag_view import build_graph


def _f(vt, fid, conf, loc="/x"):
    return {"vuln_type": vt, "finding_id": fid, "confidence": conf,
            "title": f"{vt} title", "location": loc}


def test_build_chain_order_edges_coverage():
    chain = build_chain([
        _f("business_logic", 1, 0.8, "/pay"),
        _f("sqli", 2, 0.9, "/login"),
        _f("file_upload", 3, 0.7, "/up"),
    ], target="http://t")
    assert [s.vuln_type for s in chain.steps] == ["sqli", "file_upload", "business_logic"]
    assert chain.entry_tactic == "initial-access"
    assert chain.terminal_tactic == "impact"
    assert chain.edges == [{"from": "s1", "to": "s2"}, {"from": "s2", "to": "s3"}]
    assert chain.coverage == {"initial-access": 1, "execution": 1, "impact": 1}
    assert chain.confidence == 0.7  # 最弱一环
    assert "initial-access(sqli)" in chain.summary
    assert len(chain.missing) == 9


def test_dedup_keeps_highest_confidence():
    chain = build_chain([
        _f("sqli", 1, 0.4, "/a?id=1"),
        _f("sqli", 2, 0.9, "/a?id=1"),
    ])
    assert len(chain.steps) == 1
    assert chain.steps[0].finding_id == "2"
    assert chain.steps[0].confidence == 0.9


def test_empty_and_missing():
    empty = build_chain([])
    assert empty.steps == [] and empty.confidence == 0.0
    assert len(empty.missing) == 12
    assert empty.summary == "无 confirmed finding，未形成攻击链"

    one = build_chain([_f("xss", 1, 0.5)])
    assert "execution" in one.missing
    assert "collection" in one.coverage


def test_unknown_vuln_maps_initial_access():
    chain = build_chain([_f("totally_new_type", 1, 0.5)])
    assert chain.steps[0].tactic == "initial-access"
    assert chain.steps[0].tactic_name == "初始访问"


def test_camel_case_input_normalized():
    chain = build_chain([{"vulnType": "JWT", "findingId": 9, "confidence": 0.8,
                          "locationUrl": "http://t/me"}])
    assert chain.steps[0].vuln_type == "jwt"
    assert chain.steps[0].finding_id == "9"
    assert chain.steps[0].location == "http://t/me"
    assert chain.steps[0].tactic == "credential-access"


@pytest.mark.asyncio
async def test_agent_emits_event():
    events = []

    class Bus:
        def emit(self, ev):
            events.append(ev)

    out = await AttackChainAgent(Bus()).run([_f("sqli", 1, 0.9)], target="http://t")
    assert out["steps"][0]["vuln_type"] == "sqli"
    assert events and events[0]["type"] == "attack_chain_built"
    assert events[0]["steps"] == 1


# ---------------- Orchestrator 挂载 ----------------

@pytest.mark.asyncio
async def test_orchestrator_builds_and_persists_chain(monkeypatch):
    import app.agents.orchestrator as orch_mod

    created = []

    class FakeDag:
        def __init__(self):
            self._claimed = False

        async def next_claimable(self):
            if self._claimed:
                return None
            self._claimed = True
            return {"nodeId": "intent-1", "version": 0, "content": "上传点验证"}

        async def create_node(self, node):
            created.append(node)
            return {"ok": True}

    class FakeFinding:
        pass

    class _Agent:
        def __init__(self, **kwargs):
            self._llm_calls = 0

        async def run(self, *args, **kwargs):
            return []

    class _Review(_Agent):
        async def run(self, finding_id):
            return {"reviewed": True}

    class FakeVerifier:
        def __init__(self, **kwargs):
            pass

        async def verify(self, intent):
            return {
                "branches": [{"branch_id": "br-1"}], "finding_id": "f-1",
                "verdict": "confirmed", "vuln_type": "file_upload",
                "confidence": 0.9, "location": "http://t/upload.php",
            }

    async def fake_status(task_id, user_id=0):
        return {"status": "RUNNING"}

    async def fake_stop(task_id, reason):
        return {}

    async def fake_tokens(task_id, delta):
        return {}

    monkeypatch.setattr("app.clients.backend.get_task_status", fake_status)
    monkeypatch.setattr("app.clients.backend.report_stop", fake_stop)
    monkeypatch.setattr("app.clients.backend.report_token_usage", fake_tokens)
    monkeypatch.setattr(orch_mod, "ReconAgent", _Agent)
    monkeypatch.setattr(orch_mod, "PlannerAgent", _Agent)
    monkeypatch.setattr(orch_mod, "ReviewAgent", _Review)
    monkeypatch.setattr(orch_mod, "VerificationOrchestrator", FakeVerifier)

    orch = orch_mod.Orchestrator(
        task_id=1, user_id=1, dag=FakeDag(), finding=FakeFinding(),
        branch_verification=True,
    )
    stats = await orch.run("http://t", max_exploits=1)

    assert stats["findings"] == 1
    chain = stats["attack_chain"]
    assert chain is not None
    assert chain["steps"][0]["vuln_type"] == "file_upload"
    assert chain["steps"][0]["tactic"] == "execution"
    assert created, "攻击链应落成 fact 节点"
    payload = json.loads(created[0].content)
    assert payload["attack_chain"]["steps"][0]["finding_id"] == "f-1"


def test_dag_view_extracts_attack_chain():
    rows = [{
        "nodeId": "chain-1", "nodeType": "fact", "parentIds": [], "status": "pending",
        "content": json.dumps({"attack_chain": {"steps": [{"step": 1}], "summary": "x"}}),
    }]
    graph = build_graph(rows, task_id=3)
    assert graph["attack_chain"]["summary"] == "x"
