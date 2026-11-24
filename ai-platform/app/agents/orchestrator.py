"""Orchestrator：四 Agent 闭环 + 终止软着陆（6.0 阶段 0 · 0.4 + 0.6）"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
import uuid

from app.agents.base import BaseAgent  # noqa: F401（保留类型引用）
from app.agents.attack_chain import AttackChainAgent, build_chain, next_targets
from app.agents.attack_tree import build_attack_tree, map_vuln_to_tactic, mark_achieved
from app.agents.exploit import ExploitAgent
from app.agents.event_bus import EventBus
from app.agents.mission import build_mission, mission_event
from app.agents.finding_persister import FindingPersister
from app.agents.persister import DagPersister
from app.agents.planner_agent import PlannerAgent
from app.agents.browser_agent import BrowserAgent
from app.agents.recon import ReconAgent
from app.agents.reflection import ReflectionAgent
from app.agents.review import ReviewAgent
from app.agents.verification import VerificationOrchestrator
from app.clients import backend as backend_client
from app.config import settings
from app.intent.llm_planner import classify_intent
from app.intent.taxonomy import explicit_ctf_signals
from app.kernel.context import (
    reset_approved_actions,
    reset_ctf,
    reset_engagement,
    reset_once_approvals,
    reset_plan_hash,
    reset_read_only,
    set_approved_actions,
    set_ctf,
    set_engagement,
    set_once_approvals,
    set_plan_hash,
    set_read_only,
)

logger = logging.getLogger(__name__)

# 单次 LLM 调用估算 token（未来接入真实 usage 后替换）
ESTIMATED_TOKENS_PER_CALL = 500

# 本地硬兜底（远端不可用时不至于无限跑）
LOCAL_HARD_DURATION_SECONDS = 3600
LOCAL_HARD_TOKENS = 200_000

STOPPED_STATUSES = {"STOPPED", "STOPPING", "FAILED", "CANCELLED"}


class Orchestrator:
    def __init__(
        self,
        *,
        task_id: int,
        user_id: int,
        llm=None,
        execute_tool_fn=None,
        stop_event: asyncio.Event | None = None,
        duration_clock=None,
        dag=None,
        finding=None,
        event_bus: EventBus | None = None,
        branch_verification: bool = False,
        max_branches: int = 3,
        reflection: bool = False,
        hint: str = "",
    ) -> None:
        self.task_id = task_id
        self.user_id = user_id
        self._llm = llm
        self._tool = execute_tool_fn
        self._stop_event = stop_event or asyncio.Event()
        self._clock = duration_clock or time.monotonic
        self._injected_dag = dag
        self._injected_finding = finding
        self._event_bus = event_bus
        self._exhaustive = any(
            k in (hint or "").lower()
            for k in ("flag", "ctf", "不惜一切", "穷尽", "exhaust")
        )
        self._analysis_first = bool(getattr(settings, "ai_analysis_first", True)) and self._exhaustive
        self._branch_verification = branch_verification
        self._max_branches = max_branches
        self._reflection = reflection
        self._hint = (hint or "").strip()

    def _emit_thinking(self, agent: str, content: str) -> None:
        if self._event_bus is not None:
            self._event_bus.emit({
                "type": "thinking",
                "agent": agent,
                "content": content,
            })

    def request_stop(self) -> None:
        self._stop_event.set()

    async def run(self, url: str, max_exploits: int = 3) -> dict:
        # P1：开了范围强制才去查交战（默认关闭 → 行为与之前完全一致，测试不受影响）
        engagement_token, read_only_token = await self._enter_engagement()
        ctf_token = None
        approved_token = None
        once_token = None
        try:
            # P1 Step 5：仅在用户显式要求 CTF 时启用无题解护栏。
            is_ctf = bool(explicit_ctf_signals(self._hint or ""))
            ctf_token = set_ctf(is_ctf)
            # P1 Step 3b：把"本任务已批准的动作"装进上下文（审批通过后恢复执行用）
            approved_token, once_token = await self._enter_approved_actions()
            if self._injected_dag is not None and self._injected_finding is not None:
                return await self._run_with(
                    self._injected_dag, self._injected_finding, url, max_exploits
                )
            async with DagPersister(task_id=self.task_id, user_id=self.user_id) as dag, \
                       FindingPersister(task_id=self.task_id, user_id=self.user_id,
                                        event_bus=self._event_bus) as finding:
                return await self._run_with(dag, finding, url, max_exploits)
        finally:
            if engagement_token is not None:
                reset_engagement(engagement_token)
            if ctf_token is not None:
                reset_ctf(ctf_token)
            if approved_token is not None:
                reset_approved_actions(approved_token)
            if read_only_token is not None:
                reset_read_only(read_only_token)
            if once_token is not None:
                reset_once_approvals(once_token)

    async def _run_autoplan(self, advisor, url: str, stats: dict) -> None:
        """P3 第三波：让规划器直接打几步（带断点与三元组），结果写进 stats。

        默认关闭（``KERNEL_AUTOPLAN=0``）；开启后仍在内核里跑，scope/审批照旧生效。
        """
        try:
            from app.planner.autoplan import BREAK_HIGH, BREAK_NONE, BREAK_EVERY, run_chain

            mode = os.getenv("AUTOPLAN_BREAKPOINTS", BREAK_NONE).strip() or BREAK_NONE
            if mode not in (BREAK_NONE, BREAK_HIGH, BREAK_EVERY):
                mode = BREAK_NONE
            max_steps = int(os.getenv("AUTOPLAN_MAX_STEPS", "3") or 3)

            async def _tool(name, args):
                # P4-6：实现器的 HTTP 调用改在任务沙箱里跑（服务端仍走唯一出口代理）。
                # 关掉：SANDBOX_HTTP_IN_TASK=0（回退到 ai 侧 http_request）。
                if (name == "http_request"
                        and os.getenv("SANDBOX_BACKEND", "").strip().lower() == "runner"
                        and os.getenv("SANDBOX_HTTP_IN_TASK", "1").strip() != "0"):
                    name = "sandbox_http"
                return await self._tool_call(name, args)

            async def _on_step(index, advice, plan):
                self._emit_thinking(
                    "exploit",
                    f"[autoplan {index + 1}] {advice.get('primitive')} "
                    f"（{advice.get('risk')}）-> {plan.get('tool')}",
                )

            run = await run_chain(
                advisor, base_url=url, tool_fn=_tool, max_steps=max_steps,
                breakpoint_mode=mode, approved=set(), on_step=_on_step,
            )
            stats["autoplan"] = run.as_dict()
            done = sum(1 for s in run.steps if s.ok)
            if run.stopped_for == "breakpoint":
                self._emit_thinking(
                    "exploit",
                    f"[autoplan] 在断点处暂停，等待审批：{(run.next_action or {}).get('primitive')}",
                )
            elif done:
                self._emit_thinking("exploit", f"[autoplan] 完成 {done} 步，均已带对照证据")
        except Exception:  # noqa: BLE001  自动链失败不影响常规流程
            logger.exception("autoplan 执行失败")

    async def _tool_call(self, name: str, args: dict) -> dict:
        """统一工具调用入口（自动链用；仍走内核）。"""
        if self._tool is None:
            from app.agent.executor import execute_tool

            return await execute_tool(name, args, user_id=self.user_id,
                                      task_id=str(self.task_id))
        return await self._tool(name, args, user_id=self.user_id, task_id=str(self.task_id))

    async def _enter_approved_actions(self):
        from app.kernel.policy import ApprovalPolicy

        if not ApprovalPolicy().enabled:
            return None, None
        try:
            from app.engagement import list_approvals

            rows = await list_approvals(self.user_id, int(self.task_id), status="approved")
        except Exception:  # noqa: BLE001
            logger.exception("load approved actions failed")
            return None, None
        actions: set[str] = set()
        once: dict[str, str] = {}
        for row in rows or []:
            action = str(row.get("action") or "")
            if not action:
                continue
            scope = str(row.get("scope") or "once")
            consumed = row.get("consumedAt") or row.get("consumed_at")
            if scope == "task":
                actions.add(action)
            elif not consumed:
                actions.add(action)
                if row.get("id") is not None:
                    once[action] = str(row["id"])
        if not actions:
            return None, None
        approved_token = set_approved_actions(actions)
        once_token = set_once_approvals(once) if once else None
        self._emit_thinking(
            "mission",
            f"已批准动作 {len(actions)} 个（其中一次性 {len(once)} 个）：{', '.join(sorted(actions))}",
        )
        return approved_token, once_token

    async def _enter_engagement(self):
        """把任务的交战 id + ROE read_only 放进内核上下文。"""
        from app.kernel.policy import ScopePolicy

        if not ScopePolicy().enabled:
            return None, None
        try:
            from app.engagement import task_engagement_id

            engagement_id = await task_engagement_id(self.user_id, int(self.task_id))
        except Exception:  # noqa: BLE001  查不到就不挂，ScopePolicy 会按无交战处理
            logger.exception("resolve engagement failed")
            return None, None
        if not engagement_id:
            return None, None
        engagement_token = set_engagement(engagement_id)
        read_only_token = None
        try:
            details = await backend_client.get_engagement(self.user_id, int(engagement_id))
            roe = details.get("roe") if isinstance(details, dict) else None
            read_only = bool(isinstance(roe, dict) and roe.get("read_only"))
            if read_only:
                read_only_token = set_read_only(True)
                self._emit_thinking("mission", "ROE=read_only：写/执行类工具将在内核被拒绝")
        except Exception:  # noqa: BLE001  详情失败不阻断，ScopePolicy 仍生效
            logger.exception("load engagement roe failed")
        self._emit_thinking("mission", f"任务归属交战 #{engagement_id}，范围检查已启用")
        return engagement_token, read_only_token

    async def _run_with(self, dag, finding, url: str, max_exploits: int) -> dict:
        recon = ReconAgent(task_id=self.task_id, user_id=self.user_id,
                           dag=dag, finding=finding,
                           llm=self._llm, execute_tool_fn=self._tool,
                           event_bus=self._event_bus)
        planner = PlannerAgent(task_id=self.task_id, user_id=self.user_id,
                               dag=dag, finding=finding,
                               llm=self._llm, execute_tool_fn=self._tool,
                               event_bus=self._event_bus)
        exploit = ExploitAgent(task_id=self.task_id, user_id=self.user_id,
                               dag=dag, finding=finding,
                               llm=self._llm, execute_tool_fn=self._tool,
                               event_bus=self._event_bus)
        review = ReviewAgent(task_id=self.task_id, user_id=self.user_id,
                             dag=dag, finding=finding,
                             llm=self._llm, execute_tool_fn=self._tool,
                             event_bus=self._event_bus)
        agents = [recon, planner, exploit, review]
        # 用户自然语言要求注入到侦察/规划提示词（不改变确定性状态机）
        if self._hint:
            for agent in (recon, planner):
                try:
                    agent.hint = self._hint
                except Exception:  # noqa: BLE001
                    pass
        try:
            exploit.target_url = url
            exploit.hint = self._hint
        except Exception:  # noqa: BLE001
            pass
        self._emit_thinking("orchestrator", f"开始任务：{url}" + (f"；要求：{self._hint}" if self._hint else ""))

        verifier = None
        if self._branch_verification:
            if self._llm is None:
                from app.llm import llm as _default_llm
                verifier_llm = _default_llm
            else:
                verifier_llm = self._llm
            verifier = VerificationOrchestrator(
                dag=dag,
                finding=finding,
                llm=verifier_llm,
                execute_tool_fn=self._tool,
                task_id=self.task_id,
                user_id=self.user_id,
                max_branches=self._max_branches,
                target_url=url,
                reflector=ReflectionAgent(verifier_llm, enabled=self._reflection),
                enable_reflection=self._reflection,
            )

        def total_calls() -> int:
            return sum(int(getattr(a, "_llm_calls", 0) or 0) for a in agents)

        stats = {"facts": 0, "intents": 0, "exploits": 0, "findings": 0,
                 "reviewed": 0, "stop_reason": None, "attack_chain": None}
        confirmed: list[dict] = []
        gaps_fed = False
        start_ts = self._clock()
        last_calls = 0
        stop_reason: str | None = None
        tree = None
        tree_node = None
        baseline_data: dict = {}
        mission: dict = {}
        plan_token = None

        try:
            reason = await self._check_stop(start_ts, total_calls())
            tool_fn = self._tool
            if tool_fn is None:
                from app.agent.executor import execute_tool as tool_fn
            from urllib.parse import urlparse
            host = (urlparse(url).hostname or "").lower()
            network_target = bool(host) and (
                "." in host or host == "localhost" or host.startswith("127.")
            ) and not os.getenv("PYTEST_CURRENT_TEST")
            if not reason and network_target:
                # 真实基线请求：让 Recon 看到状态码/头/源码，而不是只看到 URL
                try:
                    base_resp = await tool_fn(
                        "http_request",
                        {"method": "GET", "url": url, "followRedirects": True,
                         "timeout": 10},
                        user_id=self.user_id, task_id=str(self.task_id),
                    )
                    if isinstance(base_resp, dict):
                        baseline = {
                            "status": base_resp.get("status"),
                            "headers": base_resp.get("headers"),
                            "body": str(base_resp.get("body") or "")[:6000],
                            "error": base_resp.get("error"),
                        }
                        baseline_data = baseline
                        recon.baseline = json.dumps(baseline, ensure_ascii=False)
                        self._emit_thinking(
                            "recon",
                            f"基线请求 {url} -> status={baseline['status']} "
                            f"body_len={len(baseline['body'])}",
                        )
                        try:
                            from app.agents.code_audit import audit_source
                            audit = audit_source(str(baseline.get("body") or ""))
                            stats["code_audit"] = audit
                            self._emit_thinking(
                                "code_audit",
                                f"静态审计：{audit.get('verdict')}；"
                                + "；".join(f"{s['name']}(L{s['line']})" for s in audit.get("sinks") or []),
                            )
                        except Exception:  # noqa: BLE001
                            logger.debug("source audit failed", exc_info=True)
                except Exception as exc:  # noqa: BLE001
                    recon.baseline = f"基线请求失败：{type(exc).__name__}: {exc}"
            # 目标已下线/网关 502：快速失败，别让验证分支在死目标上耗几分钟
            if baseline_data:
                _status = baseline_data.get("status")
                _body = str(baseline_data.get("body") or "")
                if (str(_body).strip().lower() == "target not found"
                        or (_status in (502, 503) and not _body.strip())):
                    reason = "target_unavailable"
                    stats["target_unavailable"] = {
                        "status": _status, "body": _body[:200],
                    }
                    self._emit_thinking(
                        "recon",
                        f"目标不可用（status={_status}, body={_body[:80]!r}），快速结束，避免空转",
                    )
            # 统一能力编排：意图/CTF/策略/机制/攻击面/预算/工具权限
            # LLM 先判断任务性质；本地规则只在 LLM 不可用时兜底。
            intent_profile = await classify_intent(
                self._hint or "授权渗透测试", target=url, mode="auto"
            )
            mission = build_mission(self._hint, url, baseline_data,
                                    intent_profile=intent_profile)
            plan_token = set_plan_hash(mission.get("plan_hash", ""))
            stats["mission"] = mission
            if self._event_bus is not None:
                try:
                    self._event_bus.emit(mission_event(mission))
                except Exception:  # noqa: BLE001
                    pass
            self._emit_thinking(
                "mission",
                f"模式={mission['mode']}；family="
                + ",".join(f["name"] for f in mission.get("families") or [])
                + "；机制=" + ",".join(m["name"] for m in mission.get("mechanisms") or [])
                + f"；攻击面={mission.get('surface', {}).get('endpoints', 0)} 端点"
                + f"；预算 exploits={mission['budget']['max_exploits']}"
                + f"/branches={mission['budget']['max_branches']}",
            )
            planner.mission_text = mission.get("prompt") or ""
            planner.target_url = url
            exploit.mission_text = mission.get("prompt") or ""
            # P3：把"原语级规划"接进执行循环（ADR-001 模型 C）
            try:
                from app.planner.loop import LoopAdvisor

                focus = list((mission.get("intent") or {}).get("focus") or [])
                advisor = LoopAdvisor()
                goal = advisor.default_goal(ctf=(mission.get("mode") == "ctf"), focus=focus)
                advisor.goal = goal
                exploit.advisor = advisor
                stats["plan_goal"] = goal or {}
                if goal:
                    self._emit_thinking(
                        "planner",
                        f"规划目标：{goal.get('predicate')}（{focus[:4] or '默认'}）",
                    )
            except Exception:  # noqa: BLE001  规划器不可用不影响执行
                logger.exception("初始化 LoopAdvisor 失败")

            # P3 第三波：自动链（默认关；开了就先用规划器打几步，再交给 LLM）
            if os.getenv("KERNEL_AUTOPLAN", "0") == "1" and exploit.advisor is not None:
                await self._run_autoplan(exploit.advisor, url, stats)
            if verifier is not None:
                verifier.max_branches = int(mission["budget"]["max_branches"])
                if mission["capabilities"].get("reflection") and not verifier.enable_reflection:
                    try:
                        from app.llm import llm as _default_llm
                        verifier.reflector = ReflectionAgent(
                            self._llm or _default_llm, enabled=True)
                        verifier.enable_reflection = True
                    except Exception:  # noqa: BLE001
                        pass
            if max_exploits == 3:
                max_exploits = int(mission["budget"]["max_exploits"])
            # 研究/JS：surface + inline JS taint（不额外打目标，普通 Web 也可用）
            if (mission["capabilities"].get("research")
                    or mission["capabilities"].get("js_analysis")) and not reason:
                try:
                    from app.agents.research_bridge import analyze_research
                    research = analyze_research(url, baseline_data)
                    stats["research"] = research
                    self._emit_thinking(
                        "research",
                        f"研究模式：surface={research.get('surface', {}).get('endpoints')}，"
                        f"taint flows={research.get('taint', {}).get('flow_count', 0)}",
                    )
                except Exception:  # noqa: BLE001
                    logger.exception("research bridge 失败（不阻断）")
            if not reason:
                # P4：浏览器 Agent 进主循环 —— JS 渲染页面的端点/表单/SPA 证据
                if network_target and os.getenv("BROWSER_AGENT_ENABLED", "1") == "1":
                    try:
                        browser_data = await BrowserAgent(
                            tool_fn, emit=self._emit_thinking,
                        ).explore(url, user_id=self.user_id, task_id=str(self.task_id))
                        stats["browser"] = browser_data
                        if browser_data.get("endpoints"):
                            stats["browser_endpoints"] = browser_data["endpoints"]
                    except Exception:  # noqa: BLE001 浏览器失败不阻断基线侦察
                        logger.exception("browser agent failed url=%s", url)

                facts = await recon.run(url)
                stats["facts"] += len(facts)
                last_calls = await self._flush_tokens(last_calls, total_calls())
                tree, tree_node = await self._bootstrap_attack_tree(recon, dag, url)

            # 有注册/登录面：先拿一次性账号 + 会话，否则 /upload /download 只会看到登录页
            if not reason and mission["capabilities"].get("auth") and network_target:
                try:
                    from app.agents.auth_bootstrap import bootstrap_auth
                    auth = await bootstrap_auth(
                        url, tool_fn, user_id=self.user_id,
                        task_id=str(self.task_id), event_bus=self._event_bus,
                    )
                    stats["auth"] = auth
                    self._emit_thinking(
                        "auth",
                        f"认证面：注册/登录 {'成功' if auth.get('ok') else '失败'}；"
                        f"session={auth.get('session_id')}；{auth.get('reason') or ''}",
                    )
                except Exception:  # noqa: BLE001
                    logger.exception("认证 bootstrap 失败（不阻断）")

            # 引擎基线：普通 Web 才跑；CTF 优先确定性 playbook（性能优先）
            if not reason and network_target and mission["capabilities"].get("engine", True):
                try:
                    from app.agents.engine_baseline import run_engine_baseline
                    engine = await run_engine_baseline(
                        url, tool_fn, user_id=self.user_id,
                        task_id=str(self.task_id), event_bus=self._event_bus,
                        timeout=int(mission["budget"].get("engine_timeout", 25)),
                    )
                    stats["engine"] = engine
                    if engine.get("calls"):
                        self._emit_thinking(
                            "engine",
                            "引擎基线：" + "；".join(
                                f"{c['engine']} findings={c['count']}"
                                + (f" err={c['error']}" if c.get("error") else "")
                                for c in engine["calls"]),
                        )
                except Exception:  # noqa: BLE001
                    logger.exception("引擎基线失败（不阻断）")

            # 用户要求找 flag 时，先做确定性 artifact 扫描；命中即结束主循环
            objective = None
            if not reason and not self._analysis_first:
                from app.agents.flag_hunter import hunt_flag
                objective = await hunt_flag(
                    url, tool_fn,
                    user_id=self.user_id,
                    task_id=str(self.task_id),
                    hint=self._hint,
                    event_bus=self._event_bus,
                    max_requests=int(mission["budget"].get("flag_probes", 24)),
                    seed=baseline_data,
                )
                stats["objective"] = objective
                if objective.get("unreachable"):
                    reason = "target_unreachable"
                    self._emit_thinking(
                        "flag_hunter",
                        "目标返回 502/503/504，疑似靶机过期或网关不可达；"
                        "停止盲目探测，请重启靶机后重试。",
                    )
                elif objective.get("found"):
                    reason = "flag_found"
                    self._emit_thinking(
                        "flag_hunter",
                        f"已找到 flag：{objective.get('flag')}（{objective.get('checked')} 个探针）",
                    )
                else:
                    # 只有用户明确要求 flag 时才跑 CTF playbook，避免普通任务被拖慢
                    if objective.get("skipped"):
                        # 非 flag 任务：跳过 phar/命令注入 playbook
                        pass
                    else:
                        # PHP phar 反序列化 playbook：源码匹配 __destruct/file_exists 时自动尝试
                        from app.agents.phar_hunter import hunt_phar
                        phar = await hunt_phar(
                            url, tool_fn,
                            user_id=self.user_id,
                            task_id=str(self.task_id),
                            event_bus=self._event_bus,
                            seed=baseline_data,
                        )
                        stats["objective"]["phar"] = phar
                        if phar.get("found"):
                            objective["found"] = True
                            objective["flag"] = phar["flag"]
                            objective["artifacts"] = [f"phar: {phar['flag']}"]
                            reason = "flag_found"
                            self._emit_thinking(
                                "phar_hunter",
                                f"phar 反序列化成功拿到 flag：{phar['flag']}",
                            )
                        else:
                            from app.agents.command_hunter import hunt_command_injection
                            cmd = await hunt_command_injection(
                                url, tool_fn,
                                user_id=self.user_id, task_id=str(self.task_id),
                                event_bus=self._event_bus,
                                seed=baseline_data,
                            )
                            stats["objective"]["command"] = cmd
                            if cmd.get("found"):
                                objective["found"] = True
                                objective["flag"] = cmd["flag"]
                                objective["artifacts"] = [f"command: {cmd['flag']}"]
                                reason = "flag_found"
                                self._emit_thinking(
                                    "command_hunter",
                                    f"命令注入成功拿到 flag：{cmd['flag']}",
                                )

            reason = reason or await self._check_stop(start_ts, total_calls())
            if not reason and not self._analysis_first:
                planner.attack_tree = tree
                intents = await planner.run()
                stats["intents"] += len(intents)
                last_calls = await self._flush_tokens(last_calls, total_calls())

            replans = 0
            for iteration in range(max_exploits):
                if reason:
                    stop_reason = reason
                    break
                reason = await self._check_stop(start_ts, total_calls())
                if reason:
                    stop_reason = reason
                    break

                nxt = await dag.next_claimable()
                if not nxt and not self._analysis_first and replans < 2:
                    replans += 1
                    self._emit_thinking(
                        "planner",
                        f"当前 DAG 无可执行 intent，进行第 {replans} 次扩展规划"
                        "（预算未耗尽前不轻易结束）",
                    )
                    intents = await planner.run()
                    stats["intents"] += len(intents)
                    last_calls = await self._flush_tokens(last_calls, total_calls())
                    nxt = await dag.next_claimable()
                if not nxt:
                    stop_reason = "intent_exhausted"
                    break

                self._emit_thinking(
                    "planner",
                    f"选择 intent {nxt.get('nodeId')}: {(nxt.get('content') or '')[:160]}",
                )

                if verifier is not None:
                    nxt["fingerprints"] = mission.get("fingerprints") or []
                    r = await verifier.verify(nxt)
                    executed = bool(r.get("branches"))
                    finding_id = r.get("finding_id")
                    if finding_id and tree is not None:
                        mark_achieved(
                            tree,
                            map_vuln_to_tactic(r.get("vuln_type") or "unknown"),
                            finding_id=finding_id,
                            intent_id=nxt.get("nodeId"),
                        )
                else:
                    r = await exploit.run(nxt["nodeId"])
                    executed = bool(r.get("executed"))
                    finding_id = r.get("finding_id")
                    # 审计 A0-4：被内核挂起的分支记为"待人工"，不计入 exploits，
                    # 也不让 LLM 把 pending_approval 当成观测继续乱试。
                    if r.get("needs_human"):
                        stats["pending_approvals"] = stats.get("pending_approvals", 0) + 1
                        self._emit_thinking(
                            "exploit",
                            f"intent {nxt.get('nodeId')} 需要人工审批，已暂停该分支"
                            f"（approval_id={r.get('approval_id')}）",
                        )

                if executed:
                    stats["exploits"] += 1
                    if finding_id:
                        stats["findings"] += 1
                        self._emit_thinking(
                            "review",
                            f"确认问题 {r.get('vuln_type') or 'unknown'}，finding_id={finding_id}",
                        )
                        confirmed.append({
                            "finding_id": finding_id,
                            "vuln_type": r.get("vuln_type") or "unknown",
                            "title": (nxt.get("content") or "")[:120],
                            "location": (r.get("location") or ""),
                            "confidence": r.get("confidence"),
                            "severity": "medium",
                            "intent_id": nxt.get("nodeId"),
                        })
                        try:
                            rv = await review.run(finding_id)
                            if rv.get("reviewed"):
                                stats["reviewed"] += 1
                        except Exception:
                            logger.exception("ReviewAgent 失败")

                        # CP-6 补强：把攻击链缺口喂回 Planner，驱动下一轮 intent
                        if not gaps_fed and iteration < max_exploits - 1:
                            try:
                                gap_chain = build_chain(confirmed, target=url)
                                gaps = next_targets(gap_chain, limit=3)
                                if gaps:
                                    gaps_fed = True
                                    await planner.run(gaps=gaps)
                                    if self._event_bus is not None:
                                        self._event_bus.emit({
                                            "type": "attack_gaps",
                                            "gaps": gaps,
                                        })
                            except Exception:
                                logger.exception("攻击链缺口回喂 Planner 失败")
                last_calls = await self._flush_tokens(last_calls, total_calls())

            stats["attack_chain"] = await self._run_attack_chain(dag, confirmed, url)
            stats["next_targets"] = next_targets(
                stats["attack_chain"] or {"missing": [], "target": url}, limit=3
            )

            if stop_reason is None:
                stop_reason = await self._check_stop(start_ts, total_calls())

        except Exception:
            logger.exception("Orchestrator 异常")
            stop_reason = "error"
            raise
        finally:
            if plan_token is not None:
                reset_plan_hash(plan_token)
            await self._flush_tokens(last_calls, total_calls())
            if stop_reason:
                stats["stop_reason"] = stop_reason
                # flag_found 是正常完成，不要把 backend 任务标成 STOPPED
                if stop_reason not in ("flag_found",):
                    try:
                        await backend_client.report_stop(self.task_id, stop_reason)
                    except Exception:
                        logger.exception("report_stop 失败")
            # 攻击树回写（achieved 状态 + finding 关联），失败不影响主流程
            if tree is not None and tree_node:
                await self._persist_attack_tree(dag, tree, tree_node)

        logger.info("Orchestrator 结束: %s", stats)
        stats["confirmed"] = confirmed
        stats["target"] = url
        if self._hint:
            stats["hint"] = self._hint
        return stats

    async def _bootstrap_attack_tree(self, recon, dag, url: str):
        creator = getattr(recon, "_create_node", None)
        if not callable(creator):
            return None, None
        try:
            tree = build_attack_tree(url)
            node = await creator(
                f"attack-tree-{uuid.uuid4().hex[:8]}",
                "fact",
                content=json.dumps({"attack_tree": tree.to_dict()}, ensure_ascii=False),
                parent_ids=[],
                fact_type="observation",
                source="recon",
            )
            return tree, node
        except Exception:
            logger.exception("攻击树初始化失败（不阻塞主流程）")
            return None, None

    async def _run_attack_chain(self, dag, confirmed: list[dict], url: str) -> dict | None:
        """CP-5 · 5.4：把本轮 confirmed finding 串成攻击链并落成 fact 节点。"""
        if not confirmed:
            return None
        try:
            chain = await AttackChainAgent(self._event_bus).run(confirmed, target=url)
            await self._persist_attack_chain(dag, chain)
            return chain
        except Exception:
            logger.exception("AttackChainAgent 失败（不阻塞主流程）")
            return None

    async def _persist_attack_chain(self, dag, chain: dict) -> None:
        creator = getattr(dag, "create_node", None)
        if not callable(creator):
            return
        try:
            from app.agents.dag import Node

            node = Node(
                node_id=f"attack-chain-{uuid.uuid4().hex[:8]}",
                node_type="fact",
                content=json.dumps({"attack_chain": chain}, ensure_ascii=False),
            )
            await creator(node)
        except Exception:
            logger.exception("攻击链落库失败（不阻塞主流程）")

    async def _persist_attack_tree(self, dag, tree, tree_node) -> None:
        patch = getattr(dag, "patch", None)
        if not callable(patch):
            return
        try:
            node_id = tree_node.get("nodeId")
            if not node_id:
                return
            await patch(
                node_id,
                expected_version=int(tree_node.get("version") or 0),
                content=json.dumps({"attack_tree": tree.to_dict()}, ensure_ascii=False),
            )
        except Exception:
            logger.exception("攻击树回写失败（不阻塞主流程）")

    async def _check_stop(self, start_ts: float, llm_calls: int) -> str | None:
        if self._stop_event.is_set():
            return "user_stop"

        try:
            st = await backend_client.get_task_status(self.task_id, user_id=self.user_id)
        except Exception:
            st = {"error": "get_task_status exception"}

        if isinstance(st, dict) and not st.get("error"):
            status = str(st.get("status") or "").upper()
            if status in STOPPED_STATUSES:
                return "user_stop"
            if self._exhaustive:
                return None
            budget = st.get("tokenBudget")
            used = st.get("tokenUsed") or 0
            max_dur = st.get("maxDurationSeconds")
            if budget and int(used) >= int(budget):
                return "token_budget"
            if max_dur and (self._clock() - start_ts) >= int(max_dur):
                return "duration_budget"

        if self._exhaustive:
            return None
        if (self._clock() - start_ts) >= LOCAL_HARD_DURATION_SECONDS:
            return "duration_budget"
        if llm_calls * ESTIMATED_TOKENS_PER_CALL >= LOCAL_HARD_TOKENS:
            return "token_budget"

        return None

    async def _flush_tokens(self, last_calls: int, now_calls: int) -> int:
        delta = now_calls - last_calls
        if delta <= 0:
            return last_calls
        try:
            await backend_client.report_token_usage(
                self.task_id, delta * ESTIMATED_TOKENS_PER_CALL
            )
        except Exception:
            logger.exception("report_token_usage 失败")
        return now_calls