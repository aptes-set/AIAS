"""ReconAgent：信息收集，产出 fact 节点（6.0 阶段 0 · 0.4）"""
from __future__ import annotations

import json
import logging
import uuid

from app.agents.base import BaseAgent

logger = logging.getLogger(__name__)

RECON_PROMPT = """你是渗透测试的侦察 Agent。目标 URL：{url}

请输出严格 JSON：
{{
  "tech_stack": {{"framework": "...", "server": "...", "language": "..."}},
  "endpoints": ["/path1", "/path2"],
  "notes": "简述"
}}
只输出 JSON，不要解释。"""


class ReconAgent(BaseAgent):

    async def run(self, url: str) -> list[dict]:
        raw = await self.ask_json(RECON_PROMPT.format(url=url))
        node_id = f"recon-{uuid.uuid4().hex[:8]}"
        content = json.dumps({
            "url": url,
            "tech_stack": raw.get("tech_stack") or {},
            "endpoints": raw.get("endpoints") or [],
            "notes": raw.get("notes") or "",
        }, ensure_ascii=False)
        node = await self._create_node(
            node_id,
            "fact",
            content=content,
            parent_ids=[],
            fact_type="observation",
            source="recon",
        )
        logger.info("ReconAgent 产出 fact %s", node.get("nodeId"))
        return [node]