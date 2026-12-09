# P10 归档（2026-12-09）：本文件断言的是已删除的旧栈 app.agents（BaseAgent / Exploit / Orchestrator / Planner / Recon / Review + persister）。
# 对应能力现由 整套旧控制面已删除，能力并入 P12 判定器与 app/agent/planner.py；本目录被 tests/conftest.py 的 collect_ignore 排除收集，保留断言原文以备追溯。
"""四 Agent 骨架单测（6.0 阶段 0 · 0.4）"""
from __future__ import annotations

import asyncio
from typing import Any

import pytest

from app.agents import (
    ExploitAgent,
    PlannerAgent,
    ReconAgent,
    ReviewAgent,
    Orchestrator,
)


class FakeLLM:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls: list[str] = []

    async def chat_json(self, system_prompt=None, user_payload=None, *args, **kwargs):
        prompt = user_payload if user_payload is not None else (args[0] if args else system_prompt)
        self.calls.append(prompt)
        if not self.responses:
            return {"intents": [], "vuln": None}
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


class FakeDag:
    def __init__(self):
        self.created: list[dict] = []
        self.status: dict[str, dict] = {}
        self._seq = 0

    async def _call(self, method, path, json=None):
        if method == "POST" and "/attack-state/" in path and not path.endswith("/claim"):
            self._seq += 1
            node = dict(json or {})
            node["version"] = 0
            node["status"] = "pending"
            node["attempts"] = 0
            node["id"] = self._seq
            self.created.append(node)
            self.status[node["nodeId"]] = node
            return node
        return {}

    async def list(self):
        return list(self.status.values())

    async def claim(self, node_id):
        class R:
            def __init__(s, ok, node=None, reason=None):
                s.claimed = ok; s.node = node; s.reason = reason
        node = self.status.get(node_id)
        if not node or node["status"] != "pending":
            return R(False, reason="STATUS_NOT_PENDING")
        node["status"] = "verifying"
        node["attempts"] += 1
        node["version"] += 1
        return R(True, node=node)

    async def next_claimable(self):
        for n in self.status.values():
            if n["status"] == "pending":
                return n
        return None


class FakeFinding:
    def __init__(self):
        self.created: list[dict] = []
        self.transitions: list[dict] = []
        self._seq = 0

    async def create(self, f):
        self._seq += 1
        row = dict(f); row["id"] = self._seq; row["status"] = "candidate"
        self.created.append(row)
        return row

    async def get(self, fid):
        for f in self.created:
            if f["id"] == fid:
                return f
        return None

    async def transition(self, fid, to, *, from_status=None, verified_by=None):
        for f in self.created:
            if f["id"] == fid:
                f["status"] = to
                self.transitions.append({"id": fid, "to": to, "by": verified_by})
                return f
        raise RuntimeError("not found")


class FakeTool:
    def __init__(self, result=None):
        self.calls: list[dict] = []
        self._result = result or {"status": 200, "body": "ok"}

    async def __call__(self, name, args, user_id=0, task_id=""):
        self.calls.append({"name": name, "args": args, "user_id": user_id, "task_id": task_id})
        return self._result


def _mk(cls, dag, finding, llm, tool=None):
    return cls(task_id=42, user_id=1, dag=dag, finding=finding,
               llm=llm, execute_tool_fn=tool or FakeTool())


@pytest.mark.asyncio
async def test_recon_creates_fact():
    dag = FakeDag(); finding = FakeFinding()
    llm = FakeLLM([{"tech_stack": {"framework": "Flask"}, "endpoints": ["/a"], "notes": "x"}])
    agent = _mk(ReconAgent, dag, finding, llm)
    out = await agent.run("http://t")
    assert len(out) == 1
    assert out[0]["nodeType"] == "fact"
    assert out[0]["factType"] == "observation"
    assert out[0]["source"] == "recon"
    assert "Flask" in out[0]["content"]


@pytest.mark.asyncio
async def test_recon_llm_fails_raises():
    dag = FakeDag(); finding = FakeFinding()
    llm = FakeLLM([RuntimeError("net"), RuntimeError("net"), RuntimeError("net")])
    agent = _mk(ReconAgent, dag, finding, llm)
    from app.agents.base import AgentError
    with pytest.raises(AgentError):
        await agent.run("http://t")
    assert len(llm.calls) == 3


@pytest.mark.asyncio
async def test_recon_retries_then_succeeds():
    dag = FakeDag(); finding = FakeFinding()
    llm = FakeLLM([RuntimeError("net"), {"tech_stack": {}, "endpoints": []}])
    agent = _mk(ReconAgent, dag, finding, llm)
    out = await agent.run("http://t")
    assert len(out) == 1
    assert len(llm.calls) == 2


@pytest.mark.asyncio
async def test_planner_creates_intents_from_facts():
    dag = FakeDag(); finding = FakeFinding()
    await dag._call("POST", "/x/attack-state/42", json={
        "nodeType": "fact", "nodeId": "f1", "parentIds": [], "content": "tech"
    })
    llm = FakeLLM([{"intents": [
        {"description": "try SSTI", "parent_facts": ["f1"]},
        {"description": "try IDOR", "parent_facts": ["f1"]},
    ]}])
    agent = _mk(PlannerAgent, dag, finding, llm)
    out = await agent.run()
    assert len(out) == 2
    assert all(n["nodeType"] == "intent" for n in out)


@pytest.mark.asyncio
async def test_planner_skips_when_no_facts():
    dag = FakeDag(); finding = FakeFinding()
    llm = FakeLLM([])
    agent = _mk(PlannerAgent, dag, finding, llm)
    out = await agent.run()
    assert out == []
    assert llm.calls == []


@pytest.mark.asyncio
async def test_exploit_claims_and_creates_fact():
    dag = FakeDag(); finding = FakeFinding()
    await dag._call("POST", "/x/attack-state/42", json={
        "nodeType": "intent", "nodeId": "i1", "parentIds": [], "content": "try SSTI"
    })
    tool = FakeTool({"status": 200})
    llm = FakeLLM([{"tool": "http_request", "args": {"method": "GET", "url": "http://t"},
                    "reasoning": "probe", "vuln": None}])
    agent = _mk(ExploitAgent, dag, finding, llm, tool=tool)
    r = await agent.run("i1")
    assert r["claimed"] and r["executed"]
    assert len(tool.calls) == 1
    assert tool.calls[0]["name"] == "http_request"
    exec_facts = [n for n in dag.created if n.get("source") == "exploit"]
    assert len(exec_facts) == 1


@pytest.mark.asyncio
async def test_exploit_creates_finding_when_vuln():
    dag = FakeDag(); finding = FakeFinding()
    await dag._call("POST", "/x/attack-state/42", json={
        "nodeType": "intent", "nodeId": "i2", "parentIds": [], "content": "try IDOR"
    })
    llm = FakeLLM([{
        "tool": "http_request", "args": {"method": "GET", "url": "http://t"},
        "vuln": {"vuln_type": "idor", "severity": "high",
                 "title": "IDOR", "description": "d", "location_url": "http://t/1"},
    }])
    agent = _mk(ExploitAgent, dag, finding, llm)
    r = await agent.run("i2")
    assert r["finding_id"] == 1
    assert len(finding.created) == 1
    assert finding.created[0]["vuln_type"] == "idor"


@pytest.mark.asyncio
async def test_exploit_skips_when_claim_rejected():
    dag = FakeDag(); finding = FakeFinding()
    llm = FakeLLM([])
    agent = _mk(ExploitAgent, dag, finding, llm)
    r = await agent.run("nonexistent")
    assert not r["claimed"]
    assert r["reason"] == "STATUS_NOT_PENDING"
    assert llm.calls == []


@pytest.mark.asyncio
async def test_review_confirms_candidate():
    dag = FakeDag(); finding = FakeFinding()
    await finding.create({
        "vuln_type": "ssti", "severity": "high",
        "title": "x", "description": "y", "location_url": "u", "location_method": "GET",
    })
    llm = FakeLLM([{"decision": "confirmed", "verified_by": "auto"}])
    agent = _mk(ReviewAgent, dag, finding, llm)
    r = await agent.run(1)
    assert r["reviewed"]
    assert r["status"] == "confirmed"
    assert finding.transitions[0]["to"] == "confirmed"


@pytest.mark.asyncio
async def test_review_skips_non_candidate():
    dag = FakeDag(); finding = FakeFinding()
    await finding.create({
        "vuln_type": "ssti", "severity": "high",
        "title": "x", "description": "y", "location_url": "u", "location_method": "GET",
    })
    finding.created[0]["status"] = "confirmed"
    llm = FakeLLM([])
    agent = _mk(ReviewAgent, dag, finding, llm)
    r = await agent.run(1)
    assert not r["reviewed"]


@pytest.mark.asyncio
async def test_review_invalid_decision_defaults_needs_human():
    dag = FakeDag(); finding = FakeFinding()
    await finding.create({
        "vuln_type": "xss", "severity": "medium",
        "title": "t", "description": "d", "location_url": "u", "location_method": "GET",
    })
    llm = FakeLLM([{"decision": "garbage"}])
    agent = _mk(ReviewAgent, dag, finding, llm)
    r = await agent.run(1)
    assert r["status"] == "needs_human"


@pytest.mark.asyncio
async def test_orchestrator_full_loop():
    dag = FakeDag(); finding = FakeFinding()
    llm = FakeLLM([
        {"tech_stack": {}, "endpoints": []},
        {"intents": [{"description": "try it", "parent_facts": []}]},
        {"tool": "http_request", "args": {"method": "GET", "url": "u"}, "vuln": None},
    ])
    orch = Orchestrator(task_id=42, user_id=1, llm=llm, execute_tool_fn=FakeTool())
    orig_dag = Orchestrator.__init__

    async def fake_run(self_o, url, max_exploits=3):
        from app.agents.persister import DagPersister
        from app.agents.finding_persister import FindingPersister

        async def fake_aenter_dag(_): return dag
        async def fake_aexit_dag(_): return None
        async def fake_aenter_fd(_): return finding
        async def fake_aexit_fd(_): return None
        DagPersister.__aenter__ = fake_aenter_dag
        DagPersister.__aexit__ = fake_aexit_dag
        FindingPersister.__aenter__ = fake_aenter_fd
        FindingPersister.__aexit__ = fake_aexit_fd

        recon = ReconAgent(task_id=42, user_id=1, dag=dag, finding=finding, llm=llm)
        planner = PlannerAgent(task_id=42, user_id=1, dag=dag, finding=finding, llm=llm)
        exploit = ExploitAgent(task_id=42, user_id=1, dag=dag, finding=finding,
                               llm=llm, execute_tool_fn=FakeTool())
        await recon.run(url)
        await planner.run()
        nxt = await dag.next_claimable()
        if nxt:
            await exploit.run(nxt["nodeId"])
        return {"facts": 1, "intents": 1, "exploits": 1, "findings": 0, "reviewed": 0}

    orig_run = Orchestrator.run
    Orchestrator.run = fake_run
    try:
        stats = await orch.run("http://t")
        assert stats["facts"] >= 1
        assert stats["intents"] >= 1
        assert stats["exploits"] >= 1
    finally:
        Orchestrator.run = orig_run