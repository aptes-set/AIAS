# P10 归档（2026-12-09）：本文件断言的是已删除的旧栈 app.agents.attack_chain.next_targets。
# 对应能力现由 app/mechanisms/chain.py 的 build_chain；本目录被 tests/conftest.py 的 collect_ignore 排除收集，保留断言原文以备追溯。
"""CP-6 补强：攻击链缺口回喂 Planner。"""
import pytest

from app.agents.attack_chain import build_chain, next_targets


def test_next_targets_from_missing_tactics():
    chain = build_chain([
        {"vuln_type": "sqli", "finding_id": 1, "confidence": 0.9},
    ])
    gaps = next_targets(chain, limit=3)
    assert gaps
    assert all(g["tactic"] in chain.missing for g in gaps)
    assert any("file_upload" in g["vuln_types"] or "jwt" in g["vuln_types"] for g in gaps)
    assert all(g["rationale"] for g in gaps)


def test_next_targets_accepts_dict():
    gaps = next_targets({"missing": ["execution", "impact"], "target": "http://t"}, limit=2)
    assert [g["tactic"] for g in gaps] == ["execution", "impact"]
    assert gaps[0]["vuln_types"]


@pytest.mark.asyncio
async def test_orchestrator_feeds_gaps_to_planner(monkeypatch):
    import app.agents.orchestrator as orch_mod

    planner_calls = []

    class FakeDag:
        def __init__(self):
            self.claims = 0

        async def next_claimable(self):
            if self.claims >= 2:
                return None
            self.claims += 1
            return {"nodeId": f"intent-{self.claims}", "version": 0, "content": "sqli"}

        async def create_node(self, node):
            return {}

    class FakeFinding:
        pass

    class _Agent:
        def __init__(self, **kwargs):
            self._llm_calls = 0

        async def run(self, *args, **kwargs):
            return []

    class _Planner(_Agent):
        async def run(self, **kwargs):
            planner_calls.append(kwargs)
            return []

    class _Review(_Agent):
        async def run(self, finding_id):
            return {"reviewed": True}

    class FakeVerifier:
        def __init__(self, **kwargs):
            pass

        async def verify(self, intent):
            return {"branches": [{"branch_id": "b"}], "finding_id": "f-1",
                    "verdict": "confirmed", "vuln_type": "sqli",
                    "confidence": 0.9, "location": "http://t/a?id=1"}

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
    monkeypatch.setattr(orch_mod, "PlannerAgent", _Planner)
    monkeypatch.setattr(orch_mod, "ReviewAgent", _Review)
    monkeypatch.setattr(orch_mod, "VerificationOrchestrator", FakeVerifier)

    orch = orch_mod.Orchestrator(
        task_id=1, user_id=1, dag=FakeDag(), finding=FakeFinding(),
        branch_verification=True,
    )
    stats = await orch.run("http://t", max_exploits=3)

    assert planner_calls and planner_calls[0] == {}
    assert any("gaps" in call and call["gaps"] for call in planner_calls)
    assert stats["next_targets"]
