# P10 归档（2026-12-09）：本文件断言的是已删除的旧栈 app.agents.dag / app.agents.persister。
# 对应能力现由 任务树改由 app/agent/tree.py + backend 存储承载，无对应 e2e 脚本；本目录被 tests/conftest.py 的 collect_ignore 排除收集，保留断言原文以备追溯。
"""0.2c 端到端：真实 backend，不走 mock"""
import asyncio

from app.agents.dag import Dag, Node
from app.agents.persister import DagPersister

TASK_ID = 666
USER_ID = 1


async def main():
    async with DagPersister(task_id=TASK_ID, user_id=USER_ID) as p:
        n1 = Node(node_id="e2e-n1", node_type="fact", content="tech stack detected",
                  parent_ids=[], max_attempts=5)
        n2 = Node(node_id="e2e-n2", node_type="intent", content="try SSTI",
                  parent_ids=["e2e-n1"], max_attempts=3)

        r1 = await p.create_node(n1)
        print(f"[1] create n1: id={r1['id']} status={r1['status']} version={r1['version']}")
        r2 = await p.create_node(n2)
        print(f"[2] create n2: id={r2['id']} parents={r2['parentIds']}")

        dag = Dag(task_id=str(TASK_ID))
        dag.add(n1)
        dag.add(n2)
        created = await p.sync_dag(dag)
        print(f"[3] sync_dag idempotent: created={created} (should be [])")
        assert created == [], f"expected [], got {created}"

        cr = await p.claim("e2e-n1")
        print(f"[4] claim n1: claimed={cr.claimed} status={cr.node['status']} "
              f"attempts={cr.node['attempts']} version={cr.node['version']}")
        assert cr.claimed and cr.node["status"] == "verifying"

        cr2 = await p.claim("e2e-n1")
        print(f"[5] claim again: claimed={cr2.claimed} reason={cr2.reason}")
        assert cr2.claimed is False and cr2.reason.startswith("STATUS_NOT_PENDING")

        patched = await p.patch(
            "e2e-n1",
            expected_version=cr.node["version"],
            status="confirmed",
            confidence=0.95,
            evidence_ids=["ev-1", "ev-2"],
            finding_ids=["fd-1"],
            verification_plan={"method": "send_payload", "payload": "' OR 1=1"},
        )
        print(f"[6] patch n1: version={patched['version']} status={patched['status']} "
              f"evidence={patched['evidenceIds']} vp={patched['verificationPlan']}")
        assert patched["version"] == cr.node["version"] + 1
        assert patched["evidenceIds"] == ["ev-1", "ev-2"]

        nc = await p.next_claimable()
        print(f"[7] next_claimable: {nc['nodeId'] if nc else None} (should be e2e-n2)")
        assert nc and nc["nodeId"] == "e2e-n2"

        dag2 = Dag(task_id=str(TASK_ID))
        n = await p.load_into(dag2)
        print(f"[8] load_into: {n} nodes into fresh Dag")
        assert n == 2
        node2 = dag2.get("e2e-n2")
        print(f"[9] e2e-n2 parents after load: {node2.parent_ids} (should be ['e2e-n1'])")
        assert node2.parent_ids == ["e2e-n1"]

        all_nodes = await p.list()
        print(f"[10] list: {len(all_nodes)} nodes")
        assert len(all_nodes) == 2

    print("\n[PASS] 0.2c E2E PASSED")


if __name__ == "__main__":
    asyncio.run(main())