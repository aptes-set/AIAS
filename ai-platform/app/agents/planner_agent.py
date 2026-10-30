"""PlannerAgent：从 fact 推导 intent（6.0 阶段 0 · 0.4）"""
from __future__ import annotations

import json
import logging
import re
import uuid

from app.agents.base import BaseAgent

logger = logging.getLogger(__name__)

PLANNER_PROMPT = """你是渗透测试的规划 Agent。当前已知 fact：

{facts}

Mission Control（意图/CTF/策略/机制/攻击面/预算，必须遵循）：
{mission}

目标基址：{target}

请输出严格 JSON，产出最多 3 个 intent：
{{
  "intents": [
    {{"description": "尝试 SSTI 注入 /api/x", "parent_facts": ["recon-abc123"],
      "family": "ssti", "tool_hint": "http_request"}}
  ]
}}
规划要求：
- 不要重复“请求首页/看响应头”这类已完成的基线动作；
- 优先覆盖 Mission 中的 family/机制/CTF 技巧，并写清目标参数/路径；
- 不要编造不存在的参数；缺少证据时先写“枚举/确认”型 intent；
- 每条 intent 必须能落到一个具体工具与 URL。
只输出 JSON。"""


class PlannerAgent(BaseAgent):

    # CP-2 1.10：攻击树引导（由 Orchestrator 注入）
    attack_tree = None
    hint = ""
    mission_text = ""
    target_url = ""

    async def run(self, *, gaps: list[dict] | None = None) -> list[dict]:
        facts = await self.dag.list()
        fact_rows = [f for f in facts if f.get("nodeType") == "fact"]
        if not fact_rows:
            logger.info("PlannerAgent: 无 fact，跳过")
            return []

        facts_text = "\n".join(
            f"- [{f['nodeId']}] {f.get('content') or ''}" for f in fact_rows
        )

        if self.hint:
            facts_text += f"\n\n用户测试要求（优先围绕它规划 intent）：{self.hint}"

        if self.attack_tree is not None:
            from app.agents.attack_tree import next_unexplored

            nxt = next_unexplored(self.attack_tree)
            if nxt is not None:
                facts_text += (
                    f"\n\n当前攻击链建议战术：{nxt.name}（{nxt.tactic} / {nxt.tactic_id}）。"
                    f"请优先围绕该战术产出 intent。"
                )

        if gaps:
            lines = []
            for gap in gaps[:3]:
                lines.append(
                    f"- 战术 {gap.get('tactic_name') or gap.get('tactic')}："
                    f"建议漏洞类型 {', '.join(gap.get('vuln_types') or [])}"
                )
            facts_text += "\n\n攻击链缺口（请优先围绕这些缺口产出 intent）：\n" + "\n".join(lines)

        raw = await self.ask_json(PLANNER_PROMPT.format(
            facts=facts_text[:12000], mission=self.mission_text or "（无）",
            target=self.target_url or "（未知）"))
        intents = raw.get("intents") or []
        created: list[dict] = []
        seen_tokens: list[set[str]] = []

        def _tokens(text: str) -> set[str]:
            return {t for t in re.split(r"[^a-z0-9\u4e00-\u9fff]+", text.lower()) if len(t) > 1}

        for it in intents[:6]:
            desc = (it.get("description") or "").strip()
            if not desc:
                continue
            toks = _tokens(desc)
            # 与已生成 intent 高度相似则跳过，避免同一方向重复三遍
            if any(toks and len(toks & old) / max(1, len(toks | old)) > 0.78 for old in seen_tokens):
                continue
            seen_tokens.append(toks)
            node_id = f"intent-{uuid.uuid4().hex[:8]}"
            parents = it.get("parent_facts") or []
            self._emit({
                "type": "thinking",
                "agent": "planner",
                "phase": "plan",
                "content": (
                    f"生成 intent：{desc[:240]}；依据 fact：{', '.join(parents[:5]) or 'recon'}"
                ),
                "node_id": node_id,
            })
            node = await self._create_node(
                node_id,
                "intent",
                content=it.get("description") or "",
                parent_ids=it.get("parent_facts") or [],
                max_attempts=3,
            )
            created.append(node)
        logger.info("PlannerAgent 产出 %d intent", len(created))
        return created