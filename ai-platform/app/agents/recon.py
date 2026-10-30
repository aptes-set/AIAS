"""ReconAgent：信息收集，产出 fact 节点（6.0 阶段 0 · 0.4）"""
from __future__ import annotations

import json
import logging
import uuid

from app.agents.base import BaseAgent

logger = logging.getLogger(__name__)

RECON_PROMPT = """你是渗透测试的侦察 Agent。目标 URL：{url}

实际 HTTP 基线响应（由平台真实请求获得）：
{baseline}

请输出严格 JSON：
{{
  "tech_stack": {{"framework": "...", "server": "...", "language": "..."}},
  "endpoints": ["/path1", "/path2"],
  "notes": "简述"
}}
只输出 JSON，不要解释。"""


class ReconAgent(BaseAgent):
    hint = ""
    baseline = ""

    async def run(self, url: str) -> list[dict]:
        prompt = RECON_PROMPT.format(url=url, baseline=self.baseline or "（未取得基线，按 URL 推断）")
        if self.hint:
            prompt += f"\n\n用户测试要求（优先围绕它侦察，但不要编造事实）：{self.hint}"
        raw = await self.ask_json(prompt)
        tech = raw.get("tech_stack") or {}
        endpoints = raw.get("endpoints") or []
        notes = raw.get("notes") or ""
        self._emit({
            "type": "thinking",
            "agent": "recon",
            "phase": "observe",
            "content": (
                f"侦察 {url}：技术栈 {json.dumps(tech, ensure_ascii=False)[:300]}；"
                f"发现 {len(endpoints)} 个端点/路径；备注：{notes[:300]}"
            ),
        })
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