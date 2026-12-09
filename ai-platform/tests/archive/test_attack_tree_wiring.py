# P10 归档（2026-12-09）：本文件断言的是已删除的旧栈 app.agents.attack_tree / planner_agent。
# 对应能力现由 app/agent/tree.py 的任务树 + app/mechanisms/catalog.py；本目录被 tests/conftest.py 的 collect_ignore 排除收集，保留断言原文以备追溯。
"""CP-2 1.10 收尾：攻击树接入 Planner 引导 + 结果回写。"""
import json

import pytest

from app.agents.attack_tree import build_attack_tree, mark_achieved
from app.agents.orchestrator import Orchestrator
from app.agents.planner_agent import PlannerAgent


class _Dag:
    def __init__(self):
        self.prompts = []

    async def list(self):
        return [{"nodeType": "fact", "nodeId": "f-1", "content": "target is nginx"}]

    async def _call(self, method, path, json=None):
        return {"nodeId": "intent-xyz", "version": 0}

    async def patch(self, node_id, *, expected_version, **fields):
        self.patches = getattr(self, "patches", [])
        self.patches.append({"node_id": node_id, "expected_version": expected_version, **fields})
        return {"ok": True}


class _LLM:
    def __init__(self):
        self.last_prompt = ""

    async def chat_json(self, system, user):
        self.last_prompt = user if isinstance(user, str) else json.dumps(user, ensure_ascii=False)
        return {"intents": [{"description": "探 SQL 注入", "parent_facts": ["f-1"]}]}


@pytest.mark.asyncio
async def test_planner_injects_attack_tree_hint():
    dag, llm = _Dag(), _LLM()
    planner = PlannerAgent(task_id=1, user_id=1, dag=dag, finding=None, llm=llm)
    tree = build_attack_tree("http://t")

    planner.attack_tree = tree
    intents = await planner.run()

    assert intents
    assert "攻击链建议战术" in llm.last_prompt
    assert "侦察" in llm.last_prompt  # 新树第一个未探索战术


@pytest.mark.asyncio
async def test_planner_hint_advances_with_tree():
    dag, llm = _Dag(), _LLM()
    planner = PlannerAgent(task_id=1, user_id=1, dag=dag, finding=None, llm=llm)
    tree = build_attack_tree("http://t")
    mark_achieved(tree, "reconnaissance")
    planner.attack_tree = tree
    await planner.run()
    assert "初始访问" in llm.last_prompt


@pytest.mark.asyncio
async def test_bootstrap_attack_tree_creates_fact_node():
    class ReconLike:
        def __init__(self):
            self.calls = []

        async def _create_node(self, node_id, node_type, **kwargs):
            self.calls.append({"node_id": node_id, "node_type": node_type, **kwargs})
            return {"nodeId": node_id, "version": 0}

    recon = ReconLike()
    orch = Orchestrator(task_id=1, user_id=1)
    tree, node = await orch._bootstrap_attack_tree(recon, _Dag(), "http://t")

    assert tree is not None and node["nodeId"].startswith("attack-tree-")
    call = recon.calls[0]
    assert call["node_type"] == "fact"
    assert call["fact_type"] == "observation"
    payload = json.loads(call["content"])
    assert len(payload["attack_tree"]["nodes"]) == 12


@pytest.mark.asyncio
async def test_persist_attack_tree_patches_content():
    dag = _Dag()
    orch = Orchestrator(task_id=1, user_id=1)
    tree = build_attack_tree("http://t")
    mark_achieved(tree, "initial-access", finding_id="f-1")

    await orch._persist_attack_tree(dag, tree, {"nodeId": "attack-tree-1", "version": 4})

    assert dag.patches[0]["node_id"] == "attack-tree-1"
    assert dag.patches[0]["expected_version"] == 4
    saved = json.loads(dag.patches[0]["content"])["attack_tree"]
    achieved = [n for n in saved["nodes"] if n["status"] == "achieved"]
    assert achieved and achieved[0]["finding_ids"] == ["f-1"]
