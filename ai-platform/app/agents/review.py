"""ReviewAgent：评审 finding，推进状态机（6.0 阶段 0 · 0.4）"""
from __future__ import annotations

import json
import logging

from app.agents.base import BaseAgent

logger = logging.getLogger(__name__)

REVIEW_PROMPT = """你是渗透测试的复核 Agent。待复核 finding：
{payload}

请输出严格 JSON：
{{
  "decision": "confirmed" | "needs_human" | "false_positive",
  "verified_by": "auto",
  "reasoning": "..."
}}
只输出 JSON。"""


class ReviewAgent(BaseAgent):

    async def run(self, finding_id: int) -> dict:
        cur = await self.finding.get(finding_id)
        if cur is None:
            return {"reviewed": False, "reason": "NOT_FOUND"}
        if cur.get("status") != "candidate":
            return {"reviewed": False, "reason": f"STATUS_{cur.get('status')}"}

        payload = json.dumps({
            "vuln_type": cur.get("vulnType"),
            "severity": cur.get("severity"),
            "title": cur.get("title"),
            "description": cur.get("description"),
            "evidence_ids": cur.get("evidenceIds"),
        }, ensure_ascii=False)

        raw = await self.ask_json(REVIEW_PROMPT.format(payload=payload))
        decision = raw.get("decision")
        if decision not in ("confirmed", "needs_human", "false_positive"):
            decision = "needs_human"

        out = await self.finding.transition(
            finding_id,
            decision,
            from_status="candidate",
            verified_by="auto",
        )
        self._emit({
            "type": "thinking",
            "agent": "review",
            "phase": "verdict",
            "content": (
                f"复核 finding {finding_id} -> {decision}；理由：{str(raw.get('reasoning') or '')[:300]}"
            ),
        })
        logger.info("ReviewAgent finding %s -> %s", finding_id, decision)
        return {"reviewed": True, "status": out.get("status")}