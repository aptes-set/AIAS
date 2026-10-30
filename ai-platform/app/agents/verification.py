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

import asyncio
import logging
import re
import time
import uuid
from typing import Any, Callable, Optional
from urllib.parse import urljoin, urlparse

from app.agents import planning as branch_planner
from app.agents.steps import resolve_args
from app.agents.verdicts import judge_steps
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


def _first_evidence(results: list[Any]) -> Optional[str]:
    for result in results:
        if isinstance(result, dict) and not result.get("error"):
            ref = (result.get("exchange_id") or result.get("exchangeId")
                   or result.get("evidence_id"))
            if ref:
                return str(ref)
    return None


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
        target_url: str = "",
        integrator: Optional[BranchIntegrator] = None,
        reflector=None,
        enable_reflection: bool = False,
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
        self.target_url = target_url or ""
        self.integrator = integrator or BranchIntegrator()
        self.reflector = reflector
        self.enable_reflection = enable_reflection

    # ---- 规划 ----

    async def plan_branches(self, intent: dict[str, Any]) -> list[Branch]:
        content = intent.get("content") or ""

        # CP-4/CP-5：认证授权与 Web 漏洞优先走确定性规划，
        # 避免 LLM 编造不存在的参数；未命中再落回 LLM / 关键词兜底。
        planned = self._plan_deterministic(intent, content)
        if planned:
            return planned[: self.max_branches]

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

    def _plan_deterministic(self, intent: dict[str, Any], content: str) -> list[Branch]:
        fam = branch_planner.family_for(content)
        if not content or fam is None:
            return []
        plan_meta = intent.get("verificationPlan") or {}
        sessions = intent.get("sessions") or (
            plan_meta.get("sessions") if isinstance(plan_meta, dict) else None
        )
        endpoint = intent.get("endpoint") or self._infer_endpoint(content)
        param = intent.get("param") or self._infer_param(content)
        target = intent.get("targetUrl") or self.target_url
        if endpoint and target:
            target = urljoin(self._origin(target), endpoint)
        if param and target and "?" not in target and fam in ("lfi", "deser"):
            target = f"{target}?{param}=1"
        try:
            planned = branch_planner.plan(
                content,
                max_branches=self.max_branches,
                url=target,
                sessions=sessions if isinstance(sessions, dict) else None,
                victim_marker=intent.get("victimMarker"),
                param=param,
                os_name=intent.get("os") or "auto",
                upload_url=intent.get("uploadUrl") or (target if fam == "upload" else None),
                field_name=intent.get("fieldName") or ("file" if fam == "upload" else None),
                marker=intent.get("marker"),
                landing_template=intent.get("landingTemplate"),
                mode=intent.get("uploadMode") or "stored",
                deser_format=intent.get("deserFormat"),
                method=intent.get("method") or "GET",
                inject=intent.get("inject"),
                entity=intent.get("entity") or intent.get("businessEntity"),
                business_model=intent.get("businessModel"),
                public_key=intent.get("publicKey") or intent.get("jwtPublicKey"),
                jku_url=intent.get("jkuUrl") or intent.get("jwtJkuUrl"),
                oauth_login=intent.get("oauthLogin"),
                oauth_consent=intent.get("oauthConsent"),
                fingerprints=intent.get("fingerprints"),
            )
        except Exception:  # noqa: BLE001
            logger.exception("确定性分支规划失败，回落到 LLM")
            return []
        branches = planned.get("branches") if isinstance(planned, dict) else None
        return [b for b in (branches or []) if isinstance(b, Branch)]

    # ---- 执行 ----

    @staticmethod
    def _origin(url: str) -> str:
        p = urlparse(url)
        return f"{p.scheme}://{p.netloc}/" if p.scheme and p.netloc else url

    @staticmethod
    def _infer_endpoint(content: str) -> str:
        for token in ("/upload", "/download", "/login", "/register", "/admin"):
            if token in content:
                return token
        m = re.search(r"(?<![\w:])/(?:[A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+", content)
        return m.group(0) if m else ""

    @staticmethod
    def _infer_param(content: str) -> str:
        m = re.search(r"\b(filename|file|path|page|url|query|id|name)\b", content, re.I)
        return m.group(1) if m else ""

    async def run_branch(self, branch: Branch) -> Branch:
        started = time.monotonic()

        # GraphQL schema-driven 枚举：内省 + 真实字段查询是一个原子验证，需要运行时解析
        if str((branch.judge or {}).get("kind")) == "graphql_enum":
            from app.agents.authz.graphql_enum import judge_enum, run_enum

            results, schema = await run_enum(
                self.execute_tool_fn, branch.args or {},
                user_id=self.user_id, task_id=str(self.task_id),
            )
            verdict, confidence, note = judge_enum(results, schema)
            branch.mark(
                verdict,
                evidence_ref=_first_evidence(results),
                confidence=confidence,
                notes=note,
                duration_ms=int((time.monotonic() - started) * 1000),
            )
            return branch

        results: list[Any] = []
        if branch.steps:
            i = 0
            while i < len(branch.steps):
                step = branch.steps[i]
                if not isinstance(step, dict):
                    results.append({"error": "step 不是 dict"})
                    i += 1
                    continue
                group = step.get("group")
                if group:
                    # CP-6：同一 group 的步骤并发执行（竞态/幂等验证）
                    batch = []
                    j = i
                    while j < len(branch.steps) and branch.steps[j].get("group") == group:
                        batch.append(branch.steps[j])
                        j += 1
                    coros = []
                    for bstep in batch:
                        args = bstep.get("args") or {}
                        if results:
                            args = resolve_args(args, results)
                        coros.append(self.execute_tool_fn(
                            bstep.get("tool") or "http_request", args,
                            user_id=self.user_id, task_id=str(self.task_id),
                        ))
                    raw = await asyncio.gather(*coros, return_exceptions=True)
                    for item in raw:
                        if isinstance(item, dict):
                            results.append(item)
                        elif isinstance(item, BaseException):
                            results.append({"error": f"{type(item).__name__}: {item}"})
                        else:
                            results.append({"result": item})
                    i = j
                    continue
                try:
                    args = step.get("args") or {}
                    # CP-6：多步业务遍历需要引用上一步返回的 id（{{s1.json.id}}）
                    if results:
                        args = resolve_args(args, results)
                    results.append(await self.execute_tool_fn(
                        step.get("tool") or "http_request",
                        args,
                        user_id=self.user_id,
                        task_id=str(self.task_id),
                    ))
                except Exception as e:  # noqa: BLE001
                    results.append({"error": f"{type(e).__name__}: {e}"})
                i += 1
        else:
            try:
                results.append(await self.execute_tool_fn(
                    branch.tool or "http_request",
                    branch.args or {},
                    user_id=self.user_id,
                    task_id=str(self.task_id),
                ))
            except Exception as e:  # noqa: BLE001
                results.append({"error": f"{type(e).__name__}: {e}"})

        if branch.judge:
            verdict, confidence, note = judge_steps(branch.judge, results)
        else:
            verdict, confidence, note = judge_expectation(
                results[0], (branch.args or {}).get("expect") or {}
            )

        evidence_ref = _first_evidence(results)
        branch.mark(
            verdict,
            evidence_ref=evidence_ref,
            confidence=confidence,
            notes=note,
            duration_ms=int((time.monotonic() - started) * 1000),
        )
        return branch

    # ---- 会话 ----

    async def _ensure_sessions(self, intent: dict[str, Any]) -> dict[str, Any]:
        """按 intent.accounts 创建会话（role → sessionId），供 IDOR 双账号对照使用。"""
        sessions = dict(intent.get("sessions") or {})
        accounts = intent.get("accounts") or []
        if not isinstance(accounts, list):
            return intent
        for idx, acc in enumerate(accounts):
            if not isinstance(acc, dict):
                continue
            role = str(acc.get("role") or acc.get("roleTag") or f"account{idx + 1}")
            if sessions.get(role):
                continue
            sid = str(acc.get("sessionId") or f"sess-{role}-{uuid.uuid4().hex[:6]}")
            args = {
                "sessionId": sid,
                "label": str(acc.get("label") or role),
                "roleTag": role,
                "username": acc.get("username"),
                "password": acc.get("password"),
                "loginUrl": acc.get("loginUrl") or acc.get("login_url"),
                "loginPayload": acc.get("loginPayload") or acc.get("login_payload"),
                "autoLogin": bool(acc.get("autoLogin")
                                  or acc.get("loginUrl") or acc.get("login_url")),
            }
            try:
                result = await self.execute_tool_fn(
                    "session_create", args,
                    user_id=self.user_id, task_id=str(self.task_id),
                )
            except Exception:  # noqa: BLE001
                logger.exception("自动创建会话失败 role=%s", role)
                continue
            if isinstance(result, dict) and result.get("sessionId"):
                sessions[role] = str(result["sessionId"])
            if acc.get("victimMarker") and not intent.get("victimMarker"):
                intent["victimMarker"] = str(acc["victimMarker"])
        if sessions:
            intent["sessions"] = sessions
        return intent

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

        # CP-4 补强：有 accounts 时自动创建攻击者/受害者会话，IDOR 不再依赖调用方手工传 sessions
        intent = await self._ensure_sessions(dict(intent))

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

        # CP-4 · 4.5 复盘：非 confirmed 时给出下一轮建议（确定性规则为主，LLM 可选）
        reflection = None
        if (self.enable_reflection and self.reflector is not None
                and integrated["verdict"] != "confirmed"):
            try:
                reflection = await self.reflector.reflect(
                    intent,
                    [b.to_dict() for b in branches],
                    verdict=integrated["verdict"],
                    rationale=integrated["rationale"],
                    vuln_type=vuln_type,
                )
                plan["reflection"] = reflection
            except Exception:  # noqa: BLE001
                logger.exception("ReflectionAgent 失败（不阻塞验证）")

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
                        "failureReason": "；".join(
                            integrated["rationale"]
                            + ([*((reflection or {}).get("lessons") or [])] if reflection else [])
                        )[:500],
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
            "location": next((str((b.args or {}).get("url") or "") for b in branches
                              if (b.args or {}).get("url")), ""),
            "experience_hits": len(experience),
            "branches": [b.to_dict() for b in branches],
            "branch_summary": summarize(branches),
            "rationale": integrated["rationale"],
            "reflection": reflection,
        }

    async def _create_finding(
        self,
        intent: dict[str, Any],
        branches: list[Branch],
        integrated: dict[str, Any],
        vuln_type: str = "unknown",
    ) -> Optional[str]:
        first_url = ""
        first_method = "GET"
        for b in branches:
            url = (b.args or {}).get("url")
            if url:
                first_url = url
                first_method = str((b.args or {}).get("method") or "GET").upper()
                break

        payload = {
            "intent_id": intent.get("nodeId") or intent.get("node_id"),
            "vuln_type": vuln_type or "unknown",
            "severity": "medium",
            "confidence": integrated["confidence"],
            "location_url": first_url,
            "location_method": first_method,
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
