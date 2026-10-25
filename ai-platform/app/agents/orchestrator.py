"""Orchestrator：串四 Agent 的最小闭环（6.0 阶段 0 · 0.4）"""
from __future__ import annotations

import logging

from app.agents.base import BaseAgent
from app.agents.exploit import ExploitAgent
from app.agents.finding_persister import FindingPersister
from app.agents.persister import DagPersister
from app.agents.planner_agent import PlannerAgent
from app.agents.recon import ReconAgent
from app.agents.review import ReviewAgent

logger = logging.getLogger(__name__)


class Orchestrator:
    def __init__(
        self,
        *,
        task_id: int,
        user_id: int,
        llm=None,
        execute_tool_fn=None,
    ) -> None:
        self.task_id = task_id
        self.user_id = user_id
        self._llm = llm
        self._tool = execute_tool_fn

    async def run(self, url: str, max_exploits: int = 3) -> dict:
        async with DagPersister(task_id=self.task_id, user_id=self.user_id) as dag, \
                   FindingPersister(task_id=self.task_id, user_id=self.user_id) as finding:
            recon = ReconAgent(task_id=self.task_id, user_id=self.user_id,
                               dag=dag, finding=finding,
                               llm=self._llm, execute_tool_fn=self._tool)
            planner = PlannerAgent(task_id=self.task_id, user_id=self.user_id,
                                   dag=dag, finding=finding,
                                   llm=self._llm, execute_tool_fn=self._tool)
            exploit = ExploitAgent(task_id=self.task_id, user_id=self.user_id,
                                   dag=dag, finding=finding,
                                   llm=self._llm, execute_tool_fn=self._tool)
            review = ReviewAgent(task_id=self.task_id, user_id=self.user_id,
                                 dag=dag, finding=finding,
                                 llm=self._llm, execute_tool_fn=self._tool)

            stats = {"facts": 0, "intents": 0, "exploits": 0, "findings": 0, "reviewed": 0}

            facts = await recon.run(url)
            stats["facts"] += len(facts)

            intents = await planner.run()
            stats["intents"] += len(intents)

            for _ in range(max_exploits):
                nxt = await dag.next_claimable()
                if not nxt:
                    break
                r = await exploit.run(nxt["nodeId"])
                if r.get("executed"):
                    stats["exploits"] += 1
                    if r.get("finding_id"):
                        stats["findings"] += 1
                        try:
                            rv = await review.run(r["finding_id"])
                            if rv.get("reviewed"):
                                stats["reviewed"] += 1
                        except Exception:
                            logger.exception("ReviewAgent 失败")

            logger.info("Orchestrator 结束: %s", stats)
            return stats