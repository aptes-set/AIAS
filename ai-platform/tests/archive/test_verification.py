# P10 归档（2026-12-09）：本文件断言的是已删除的旧栈 app.agents.verification / branch_integrator / branches / orchestrator。
# 对应能力现由 判定器见 app/agent/{construct,logic,authz}_tools.py；本目录被 tests/conftest.py 的 collect_ignore 排除收集，保留断言原文以备追溯。
"""CP-2 1.11 分支化多轮验证测试：
- judge_expectation 三态判定
- VerificationOrchestrator：confirmed/rejected/evidence-missing 三条路径
- Orchestrator 在 branch_verification=True 时确实走验证器
"""
import pytest

from app.agents.branch_integrator import BranchIntegrator
from app.agents.branches import Branch
from app.agents.orchestrator import Orchestrator
from app.agents.verification import VerificationOrchestrator, judge_expectation


# ---------------- judge ----------------

def test_judge_success():
    v, c, _ = judge_expectation(
        {"status": 200, "body": "You have an error in your SQL syntax"},
        {"status": 200, "contains": ["SQL syntax"]},
    )
    assert v == "success" and c >= 0.8


def test_judge_fail():
    v, _, _ = judge_expectation(
        {"status": 200, "body": "normal page"}, {"contains": ["SQL syntax"]}
    )
    assert v == "fail"


def test_judge_uncertain_without_expect():
    v, _, note = judge_expectation({"status": 200, "body": "x"}, {})
    assert v == "uncertain" and "expect" in note


def test_judge_uncertain_on_error():
    v, _, _ = judge_expectation({"error": "timeout"}, {"status": 200})
    assert v == "uncertain"


def test_judge_uncertain_on_pause():
    v, _, _ = judge_expectation({"__pause__": {"type": "captcha"}}, {"status": 200})
    assert v == "uncertain"


# ---------------- verification ----------------

class FakeDag:
    def __init__(self):
        self.patches = []

    async def patch(self, node_id, *, expected_version, **fields):
        self.patches.append({"node_id": node_id, "expected_version": expected_version, **fields})
        return {"ok": True}


class FakeFinding:
    def __init__(self):
        self.created = []

    async def create(self, payload):
        self.created.append(payload)
        return {"id": "f-1"}


class ScriptedLLM:
    def __init__(self, payload):
        self.payload = payload
        self.calls = 0

    async def chat_json(self, system, user):
        self.calls += 1
        return self.payload


def _branch_args(url="http://t/p?id=1"):
    return {
        "method": "GET",
        "url": url,
        "expect": {"status": 200, "contains": ["SQL syntax"]},
    }


@pytest.mark.asyncio
async def test_verify_confirmed_creates_finding():
    dag, finding = FakeDag(), FakeFinding()
    llm = ScriptedLLM({"branches": [{
        "branch_type": "injection", "hypothesis": "SQL 报错回显",
        "tool": "http_request", "args": _branch_args(),
    }]})

    async def tool(name, args, user_id, task_id):
        return {"status": 200, "body": "SQL syntax error near ...", "exchange_id": "ex-9"}

    v = VerificationOrchestrator(
        dag=dag, finding=finding, llm=llm, execute_tool_fn=tool, task_id=1, user_id=1,
    )
    r = await v.verify({"nodeId": "intent-1", "version": 3, "content": "尝试 SQL 注入"})

    assert r["verdict"] == "confirmed"
    assert r["finding_id"] == "f-1"
    assert r["branch_summary"]["success"] == 1
    assert dag.patches[0]["status"] == "confirmed"
    assert dag.patches[0]["expected_version"] == 3
    assert dag.patches[0]["verification_plan"]["branches"][0]["evidence_ref"] == "ex-9"
    assert finding.created[0]["evidence_ids"] == ["ex-9"]
    assert finding.created[0]["attack_chain"][0]["branch_id"]


@pytest.mark.asyncio
async def test_verify_rejected_creates_no_finding():
    dag, finding = FakeDag(), FakeFinding()
    llm = ScriptedLLM({"branches": [{
        "branch_type": "injection", "hypothesis": "SQL 报错回显",
        "tool": "http_request", "args": _branch_args(),
    }]})

    async def tool(name, args, user_id, task_id):
        return {"status": 200, "body": "everything is fine", "exchange_id": "ex-1"}

    v = VerificationOrchestrator(
        dag=dag, finding=finding, llm=llm, execute_tool_fn=tool, task_id=1, user_id=1,
    )
    r = await v.verify({"nodeId": "intent-2", "version": 0, "content": "尝试 SQL 注入"})

    assert r["verdict"] == "rejected"
    assert r["finding_id"] is None
    assert finding.created == []
    assert dag.patches[0]["status"] == "rejected"


@pytest.mark.asyncio
async def test_verify_evidence_missing_goes_needs_human():
    dag, finding = FakeDag(), FakeFinding()
    llm = ScriptedLLM({"branches": [{
        "branch_type": "injection", "hypothesis": "SQL 报错回显",
        "tool": "http_request", "args": _branch_args(),
    }]})

    async def tool(name, args, user_id, task_id):
        # 命中期望但没有 exchange_id（无法举证）
        return {"status": 200, "body": "SQL syntax error"}

    v = VerificationOrchestrator(
        dag=dag, finding=finding, llm=llm, execute_tool_fn=tool, task_id=1, user_id=1,
    )
    r = await v.verify({"nodeId": "intent-3", "version": 0, "content": "尝试 SQL 注入"})

    assert r["verdict"] == "needs_human"
    assert r["finding_id"] is None
    assert dag.patches[0]["status"] == "needs_human"


@pytest.mark.asyncio
async def test_plan_falls_back_when_llm_fails():
    class BoomLLM:
        async def chat_json(self, system, user):
            raise RuntimeError("llm down")

    async def tool(name, args, user_id, task_id):
        return {"status": 200, "body": "x", "exchange_id": "e"}

    v = VerificationOrchestrator(
        dag=FakeDag(), finding=FakeFinding(), llm=BoomLLM(),
        execute_tool_fn=tool, task_id=1, user_id=1, max_branches=2,
    )
    branches = await v.plan_branches({"content": "GET http://t/a?id=1 -> SQL syntax error"})
    assert len(branches) == 2
    assert all(b.tool == "http_request" for b in branches)


@pytest.mark.asyncio
async def test_verify_records_experience_and_boosts(monkeypatch):
    dag, finding = FakeDag(), FakeFinding()
    llm = ScriptedLLM({"branches": [{
        "branch_type": "injection", "hypothesis": "id 参数存在 SQL 报错注入",
        "tool": "http_request", "args": _branch_args(),
    }]})
    recorded = {}

    async def fake_recall(pattern_id, **kwargs):
        return [{"result": "success", "attackPatternId": pattern_id}]

    async def fake_record(payload, user_id):
        recorded.update(payload)
        return {"id": 1}

    monkeypatch.setattr("app.agents.verification.backend_client.recall_attack_experience", fake_recall)
    monkeypatch.setattr("app.agents.verification.backend_client.record_attack_experience", fake_record)

    async def tool(name, args, user_id, task_id):
        return {"status": 200, "body": "SQL syntax error", "exchange_id": "ex-1"}

    v = VerificationOrchestrator(
        dag=dag, finding=finding, llm=llm, execute_tool_fn=tool, task_id=1, user_id=1,
    )
    # content 命中机制库 sqli-error
    r = await v.verify({"nodeId": "intent-9", "version": 0,
                        "content": "product 接口返回 You have an error in your SQL syntax"})

    assert r["experience_hits"] == 1
    assert r["confidence"] > 0.8  # 历史成功经验 +0.05（base 被规则层加权后约 0.79）
    assert any("历史经验" in x for x in r["rationale"])
    assert recorded["attackPatternId"] == "sqli-error"
    assert recorded["result"] == "success"
    assert recorded["effectivePayloads"]


@pytest.mark.asyncio
async def test_verify_records_failed_experience(monkeypatch):
    dag, finding = FakeDag(), FakeFinding()
    llm = ScriptedLLM({"branches": [{
        "branch_type": "injection", "hypothesis": "id 参数存在 SQL 报错注入",
        "tool": "http_request", "args": _branch_args(),
    }]})
    recorded = {}

    async def fake_record(payload, user_id):
        recorded.update(payload)
        return {"id": 2}

    async def fake_recall(pattern_id, **kwargs):
        return []

    monkeypatch.setattr("app.agents.verification.backend_client.recall_attack_experience", fake_recall)
    monkeypatch.setattr("app.agents.verification.backend_client.record_attack_experience", fake_record)

    async def tool(name, args, user_id, task_id):
        return {"status": 200, "body": "all good", "exchange_id": "ex-2"}

    v = VerificationOrchestrator(
        dag=dag, finding=finding, llm=llm, execute_tool_fn=tool, task_id=1, user_id=1,
    )
    r = await v.verify({"nodeId": "intent-10", "version": 0,
                        "content": "sql syntax error 复测"})

    assert r["verdict"] == "rejected"
    assert recorded["result"] == "failed"
    assert recorded["failureReason"]


# ---------------- orchestrator wiring ----------------

class _FakeAgent:
    instances = []

    def __init__(self, **kwargs):
        self._llm_calls = 0
        _FakeAgent.instances.append(self)

    async def run(self, *args, **kwargs):
        return []


class _FakeReview(_FakeAgent):
    async def run(self, finding_id):
        return {"reviewed": True}


class _FakeDag:
    def __init__(self):
        self._claimed = False

    async def next_claimable(self):
        if self._claimed:
            return None
        self._claimed = True
        return {"nodeId": "intent-1", "version": 0, "content": "SQLi"}


class _FakeFinding:
    pass


@pytest.mark.asyncio
async def test_orchestrator_uses_branch_verifier(monkeypatch):
    import app.agents.orchestrator as orch_mod

    calls = []

    class FakeVerifier:
        def __init__(self, **kwargs):
            pass

        async def verify(self, intent):
            calls.append(intent)
            return {"branches": [{"branch_id": "br-1"}], "finding_id": "f-9",
                    "verdict": "confirmed"}

    async def fake_status(task_id, user_id=0):
        return {"status": "RUNNING"}

    async def fake_stop(task_id, reason):
        return {}

    async def fake_tokens(task_id, delta):
        return {}

    monkeypatch.setattr("app.clients.backend.get_task_status", fake_status)
    monkeypatch.setattr("app.clients.backend.report_stop", fake_stop)
    monkeypatch.setattr("app.clients.backend.report_token_usage", fake_tokens)
    monkeypatch.setattr(orch_mod, "ReconAgent", _FakeAgent)
    monkeypatch.setattr(orch_mod, "PlannerAgent", _FakeAgent)
    monkeypatch.setattr(orch_mod, "ReviewAgent", _FakeReview)
    monkeypatch.setattr(orch_mod, "VerificationOrchestrator", FakeVerifier)

    orch = Orchestrator(
        task_id=1, user_id=1, dag=_FakeDag(), finding=_FakeFinding(),
        branch_verification=True,
    )
    stats = await orch.run("http://t", max_exploits=1)

    assert calls and calls[0]["nodeId"] == "intent-1"
    assert stats["exploits"] == 1
    assert stats["findings"] == 1
    assert stats["reviewed"] == 1
