"""多轮验证编排（CP-2 · 1.11）：intent → 分支化验证 → 胞体整合 → Finding。

链路：
    intent.content
      → 反向假设生成（LLM，失败降级确定性兜底）
      → 逐分支执行（execute_tool_fn）
      → local_verdict 判定（expect 匹配，缺期望=uncertain）
      → BranchIntegrator（规则层/信号层分离）
      → PATCH attack-state（verificationPlan.branches + status）
      → confirmed 时创建 Finding（带 evidence_ids 与分支链）

判定原则：**宁可 needs_human，不可假 confirmed**。
"""
from __future__ import annotations

import logging
import time
from typing import Any, Callable, Optional

from app.agents.branch_integrator import BranchIntegrator, IntegratorConfig
from app.agents.branches import Branch, attach_branches, summarize
from app.agents.mechanism_library import (
    rule_context_for,
    vuln_type_for_pattern,
)
from app.agents.prompts import (
    REVERSE_HYPOTHESIS_SYSTEM,
    fallback_branches,
    parse_branches,
    render_reverse_hypotheses,
)
from app.clients import backend as backend_client

logger = logging.getLogger(__name__)

VERDICT_TO_STATUS = {
    "confirmed": "confirmed",
    "rejected": "rejected",
    "needs_human": "needs_human",
}


def judge_expectation(result: Any, expect: dict[str, Any]) -> tuple[str, float, str]:
    """按分支声明的 expect 判定 local_verdict。返回 (verdict, confidence, note)。"""
    if not isinstance(result, dict):
        return "uncertain", 0.2, "工具未返回 dict"
    if result.get("error"):
        return "uncertain", 0.2, f"执行失败: {str(result.get('error'))[:120]}"
    if "__pause__" in result:
        return "uncertain", 0.2, "命中验证码暂停，未完成验证"

    status = result.get("status")
    body = str(result.get("body") or result.get("body_preview") or "")
    checks: list[bool] = []

    if expect.get("status") is not None:
        checks.append(status == int(expect["status"]))
    if expect.get("status_in"):
        try:
            checks.append(status in [int(x) for x in expect["status_in"]])
        except Exception:  # noqa: BLE001
            checks.append(False)
    for s in expect.get("contains") or []:
        checks.append(str(s).lower() in body.lower())
    for s in expect.get("not_contains") or []:
        checks.append(str(s).lower() not in body.lower())

    if not checks:
        return "uncertain", 0.3, "分支缺少可判定期望（expect）"

    passed = sum(1 for c in checks if c)
    if passed == len(checks):
        return "success", 0.85, f"expect 全部命中 ({passed}/{len(checks)})"
    return "fail", 0.6, f"expect 命中 {passed}/{len(checks)}"


class VerificationOrchestrator:
    """一次 intent 的分支化多轮验证。"""

    def __init__(
        self,
        *,
        dag,
        finding,
        llm,
        execute_tool_fn: Callable[..., Any],
        task_id: int,
        user_id: int,
        max_branches: int = 3,
        integrator: Optional[BranchIntegrator] = None,
    ) -> None:
        self.dag = dag
        self.finding = finding
        self.llm = llm
        if execute_tool_fn is None:
            # 与 BaseAgent 一致：未注入时用生产 executor，避免调用方漏传导致全分支 TypeError
            from app.agent.executor import execute_tool
            execute_tool_fn = execute_tool
        self.execute_tool_fn = execute_tool_fn
        self.task_id = task_id
        self.user_id = user_id
        self.max_branches = max(1, int(max_branches))
        self.integrator = integrator or BranchIntegrator()

    # ---- 规划 ----

    async def plan_branches(self, intent: dict[str, Any]) -> list[Branch]:
        content = intent.get("content") or ""
        branches: list[Branch] = []
        try:
            raw = await self.llm.chat_json(
                REVERSE_HYPOTHESIS_SYSTEM,
                render_reverse_hypotheses(content, self.max_branches),
            )
            branches = parse_branches(raw)
        except Exception:  # noqa: BLE001
            logger.exception("反向假设生成失败，降级确定性兜底")

        if not branches:
            branches = fallback_branches(content, limit=self.max_branches)
        return branches[: self.max_branches]

    # ---- 执行 ----

    async def run_branch(self, branch: Branch) -> Branch:
        started = time.monotonic()
        try:
            result = await self.execute_tool_fn(
                branch.tool or "http_request",
                branch.args or {},
                user_id=self.user_id,
                task_id=str(self.task_id),
            )
        except Exception as e:  # noqa: BLE001
            result = {"error": f"{type(e).__name__}: {e}"}

        verdict, confidence, note = judge_expectation(
            result, (branch.args or {}).get("expect") or {}
        )
        evidence_ref = None
        if isinstance(result, dict):
            evidence_ref = (
                result.get("exchange_id")
                or result.get("exchangeId")
                or result.get("evidence_id")
            )
        branch.mark(
            verdict,
            evidence_ref=evidence_ref,
            confidence=confidence,
            notes=note,
            duration_ms=int((time.monotonic() - started) * 1000),
        )
        return branch

    # ---- 主流程 ----

    async def verify(
        self,
        intent: dict[str, Any],
        *,
        rule_context: Optional[dict[str, Any]] = None,
        signal_context: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        node_id = intent.get("nodeId") or intent.get("node_id") or ""
        version = int(intent.get("version") or 0)

        # 1.6 机制库：未显式传入规则上下文时，用 intent 内容自动匹配
        if rule_context is None:
            rule_context = rule_context_for(intent.get("content") or "")
        vuln_type = vuln_type_for_pattern((rule_context or {}).get("pattern_id"))
        pattern_id = (rule_context or {}).get("pattern_id")

        # 3.7 攻击经验库：先召回，再在整合后回写
        experience: list = []
        if pattern_id:
            experience = await backend_client.recall_attack_experience(
                pattern_id, user_id=self.user_id, limit=5
            )

        branches = await self.plan_branches(intent)
        for b in branches:
            await self.run_branch(b)

        plan = attach_branches(intent.get("verificationPlan"), branches)
        integrated = self.integrator.integrate(
            branches, rule_context=rule_context, signal_context=signal_context
        )
        if experience and any(e.get("result") == "success" for e in experience):
            integrated["confidence"] = round(min(0.99, integrated["confidence"] + 0.05), 4)
            integrated["rationale"].append(
                f"历史经验命中 {len(experience)} 条（含成功），置信度 +0.05"
            )
        status = VERDICT_TO_STATUS[integrated["verdict"]]

        finding_id = None
        if integrated["verdict"] == "confirmed":
            finding_id = await self._create_finding(
                intent, branches, integrated, vuln_type
            )

        fields: dict[str, Any] = {
            "status": status,
            "verification_plan": plan,
            "confidence": integrated["confidence"],
            "attempts": len(branches),
        }
        if finding_id:
            fields["finding_ids"] = [str(finding_id)]

        try:
            await self.dag.patch(node_id, expected_version=version, **fields)
        except Exception:  # noqa: BLE001
            logger.exception("PATCH attack-state 失败 node=%s", node_id)

        # 3.7 回写经验（成功/失败都写，失败的 failure_reason 更有价值）
        if pattern_id:
            try:
                await backend_client.record_attack_experience(
                    {
                        "attackPatternId": pattern_id,
                        "result": {
                            "confirmed": "success",
                            "rejected": "failed",
                            "needs_human": "partial",
                        }[integrated["verdict"]],
                        "attemptPlan": {
                            "branches": [
                                {"branch_type": b.branch_type, "hypothesis": b.hypothesis}
                                for b in branches
                            ]
                        },
                        "effectivePayloads": [
                            b.args for b in branches if b.local_verdict == "success"
                        ],
                        "failureReason": "；".join(integrated["rationale"])[:500],
                        "elapsedMs": sum(int(b.duration_ms or 0) for b in branches),
                    },
                    self.user_id,
                )
            except Exception:  # noqa: BLE001
                logger.exception("回写 attack_experience 失败（不阻塞验证）")

        return {
            "node_id": node_id,
            "verdict": integrated["verdict"],
            "status": status,
            "confidence": integrated["confidence"],
            "finding_id": finding_id,
            "vuln_type": vuln_type,
            "experience_hits": len(experience),
            "branches": [b.to_dict() for b in branches],
            "branch_summary": summarize(branches),
            "rationale": integrated["rationale"],
        }

    async def _create_finding(
        self,
        intent: dict[str, Any],
        branches: list[Branch],
        integrated: dict[str, Any],
        vuln_type: str = "unknown",
    ) -> Optional[str]:
        first_url = ""
        for b in branches:
            url = (b.args or {}).get("url")
            if url:
                first_url = url
                break

        payload = {
            "intent_id": intent.get("nodeId") or intent.get("node_id"),
            "vuln_type": vuln_type or "unknown",
            "severity": "medium",
            "confidence": integrated["confidence"],
            "location_url": first_url,
            "location_method": "GET",
            "title": (intent.get("content") or "分支化验证命中")[:120],
            "description": "分支化验证：" + "；".join(integrated["rationale"]),
            "attack_chain": [
                {"branch_id": b.branch_id, "verdict": b.local_verdict,
                 "hypothesis": b.hypothesis}
                for b in branches
            ],
            "evidence_ids": [b.evidence_ref for b in branches if b.evidence_ref],
        }
        try:
            created = await self.finding.create(payload)
            return created.get("id")
        except Exception:  # noqa: BLE001
            logger.exception("创建 finding 失败")
            return None
