"""四 Agent 生产运行器（CP-1 折扣补齐 · 1.11 的前置）。

把 `Orchestrator` 从"只有 pytest 调用"变成"真实任务链路"：

    backend 创建 scan_task → Orchestrator 四 Agent 闭环 → attack_state / finding 落库

设计要点：
- 任务 id 来自 backend `/api/internal/scan-task`，与前端 ScanTask 同源；
- BYOK：credential 由调用方传入，在后台 task 内用 contextvar 重新绑定，
  避免请求上下文在 `create_task` 之后丢失；
- 事件：通过 `CallbackEventBus` 落到 `PentestRun.events`，供 SSE/轮询读取；
- 停止：`stop_event` 触发 Orchestrator 的软着陆（user_stop），并同步调 backend stop。
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from dataclasses import dataclass, field
from typing import Any, Optional

from app.agents.event_bus import CallbackEventBus
from app.agents.orchestrator import Orchestrator
from app.clients import backend as backend_client
from app.providers.context import UserCredentials, use as use_user_creds

logger = logging.getLogger(__name__)

MAX_KEPT_RUNS = 100


@dataclass
class PentestRun:
    task_id: int
    user_id: int
    url: str
    hint: str = ""
    state: str = "running"  # running | completed | stopped | failed
    stats: dict = field(default_factory=dict)
    events: list[dict] = field(default_factory=list)
    report: str = ""
    error: Optional[str] = None
    started_at: float = field(default_factory=time.time)
    finished_at: Optional[float] = None
    stop_event: asyncio.Event = field(default_factory=asyncio.Event)
    asyncio_task: Any = None

    def emit(self, event: dict) -> None:
        item = dict(event)
        item.setdefault("task_id", self.task_id)
        item.setdefault("ts", round(time.time(), 3))
        self.events.append(item)

    def snapshot(self, since: int = 0) -> dict:
        return {
            "task_id": self.task_id,
            "url": self.url,
            "hint": self.hint,
            "state": self.state,
            "stats": self.stats,
            "report": self.report,
            "error": self.error,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "events": self.events[since:],
            "next_since": since + len(self.events[since:]),
            "total_events": len(self.events),
        }


_runs: dict[int, PentestRun] = {}


def _prune() -> None:
    if len(_runs) <= MAX_KEPT_RUNS:
        return
    finished = sorted(
        (r for r in _runs.values() if r.state != "running"),
        key=lambda r: r.finished_at or r.started_at,
    )
    for r in finished[: len(_runs) - MAX_KEPT_RUNS]:
        _runs.pop(r.task_id, None)


def get_run(task_id: int) -> Optional[PentestRun]:
    return _runs.get(int(task_id))


def list_runs(user_id: int) -> list[PentestRun]:
    return [r for r in _runs.values() if r.user_id == user_id]


async def start_pentest(
    *,
    url: str,
    user_id: int,
    creds: UserCredentials,
    max_exploits: int = 3,
    task_name: Optional[str] = None,
    asset_type: str = "sandbox",
    authorization_ref: Optional[str] = None,
    hint: str = "",
    branch_verification: bool = True,
    max_branches: int = 3,
    reflection: bool = False,
) -> PentestRun:
    """创建 backend 任务并启动四 Agent 闭环（立即返回，不阻塞 HTTP）。"""
    if not reflection:
        reflection = os.getenv("REFLECTION_ENABLED", "").strip().lower() in (
            "1", "true", "yes", "on")

    payload: dict[str, Any] = {
        "target": url,
        "scanType": "ai_pentest",
        "assetType": asset_type,
        "options": {"source": "ai_agent"},
    }
    if task_name:
        payload["taskName"] = task_name
    if authorization_ref:
        payload["authorizationRef"] = authorization_ref

    created = await backend_client.create_scan_task(payload, user_id)
    task_id = created.get("taskId")
    if not task_id:
        raise RuntimeError(created.get("error") or "backend 未返回 taskId")

    run = PentestRun(task_id=int(task_id), user_id=user_id, url=url, hint=hint)
    _runs[run.task_id] = run
    _prune()
    run.asyncio_task = asyncio.create_task(
        _execute(run, creds, max_exploits, branch_verification, max_branches, reflection)
    )
    logger.info("pentest 任务已启动 task_id=%s user_id=%s url=%s", run.task_id, user_id, url)
    return run


def _render_chain_graph(autoplan: dict) -> list[str]:
    """把链画成一段可读的文本图（入口 → 原语 → 事实 → 目标）。

    为什么不用 mermaid：报告是纯 Markdown/HTML，很多渲染器不认 mermaid；
    文本图在哪都能看，也能直接贴进工单。
    """
    steps = autoplan.get("steps") or []
    facts = [f for f in (autoplan.get("facts") or []) if not f.get("negated")]
    if not steps:
        return []

    def label(fact: dict) -> str:
        args = ", ".join(f"{k}={v}" for k, v in (fact.get("args") or {}).items())
        return f"{fact.get('predicate')}({args})" if args else str(fact.get("predicate"))

    produced = {p.get("predicate") for step in steps for p in (step.get("produces") or [])}
    entries = [f for f in facts if f.get("predicate") not in produced]
    lines = ["[入口]"]
    for fact in entries[:4]:
        lines.append(f"  · {label(fact)}")

    shown: set[str] = set()
    for idx, step in enumerate(steps):
        prefix = "  " * (idx + 1)
        names = [p.get("predicate") for p in (step.get("produces") or []) if p.get("predicate")]
        goal_pred = ((autoplan.get("next_action") or {}).get("goal") or {}).get("predicate")
        matched = [f for f in facts
                   if f.get("predicate") in names and f.get("predicate") not in shown]
        # 同一原语可能产出多个事实：优先展示与目标相关的那条
        matched.sort(key=lambda f: 0 if f.get("predicate") == goal_pred else 1)
        verdict = "" if step.get("ok") else f"  ❌ {step.get('rule') or ''}"
        if matched:
            shown.add(matched[0].get("predicate"))
            lines.append(f"{prefix}└─[{step.get('primitive')}]─▶ {label(matched[0])}{verdict}")
        else:
            lines.append(f"{prefix}└─[{step.get('primitive')}]─▶ (无新事实){verdict}")

    goal = (autoplan.get("next_action") or {}).get("goal") or {}
    if goal.get("predicate"):
        hit = any(f.get("predicate") == goal.get("predicate") and not f.get("negated")
                  for f in facts)
        lines.append(f"  └─ 目标：{goal.get('predicate')} {'✅ 达成' if hit else '⏳ 未达成'}")
    return lines


def _build_report(run: "PentestRun") -> str:
    """确定性 Markdown 报告（不依赖 LLM，保证一定有报告可看）。"""
    stats = run.stats or {}
    confirmed = stats.get("confirmed") or []
    objective = stats.get("objective") or {}
    lines = [
        "# Sentinel-X AI 渗透报告",
        "",
        f"- 目标：`{run.url}`",
        f"- 状态：{run.state}",
        f"- 停止原因：{stats.get('stop_reason') or '-'}",
        f"- 用户测试要求：{run.hint or '（未填写）'}",
        "",
    ]
    unavailable = stats.get("target_unavailable") or {}
    if unavailable:
        lines += ["## 目标不可达", "",
                  f"- 基线状态：{unavailable.get('status')}",
                  f"- 响应：`{unavailable.get('body')}`",
                  "- 已停止后续 LLM/验证请求，避免在死目标上空转。",
                  ""]
    autoplan = stats.get("autoplan") or {}
    # 断点情况下可能一步未执行，但"在断点处暂停"同样要写进报告
    if autoplan.get("steps") or autoplan.get("stopped_for"):
        lines += ["## 攻击链（自动规划，带对照证据）", ""]
        goal = (autoplan.get("next_action") or {}).get("goal") or {}
        if goal.get("predicate"):
            lines.append(f"- 目标：`{goal.get('predicate')}`")
        graph_lines = _render_chain_graph(autoplan)
        if graph_lines:
            lines += ["", "### 链图", "", "```text"] + graph_lines + ["```"]
        lines += ["", "| # | 原语 | 结论 | probe | control | 信号 |", "|---|---|---|---|---|---|"]
        for idx, step in enumerate(autoplan.get("steps") or [], start=1):
            probe = step.get("probe") or {}
            control = step.get("control") or {}
            signal = (step.get("signal") or {}).get("kind") or "-"
            verdict = "成立" if step.get("ok") else f"未成立（{step.get('rule') or '-'}）"
            lines.append(
                f"| {idx} | `{step.get('primitive')}` | {verdict} | "
                f"{probe.get('status')}/{'命中' if probe.get('matched') else '未命中'} | "
                f"{control.get('status')}/{'命中' if control.get('matched') else '未命中'} | "
                f"{signal} |"
            )
        facts = autoplan.get("facts") or []
        if facts:
            lines += ["", "### 已确认事实", ""]
            for fact in facts[:20]:
                if fact.get("negated"):
                    continue
                args = ", ".join(f"{k}={v}" for k, v in (fact.get("args") or {}).items())
                lines.append(f"- `{fact.get('predicate')}({args})`")
        stopped = autoplan.get("stopped_for")
        if stopped == "breakpoint":
            lines += ["", f"- 已在断点处暂停，等待审批：`{(autoplan.get('next_action') or {}).get('primitive')}`"]
        elif stopped:
            lines += ["", f"- 停止原因：`{stopped}`"]
        lines.append("")
    if objective:
        lines += ["## 目标成果", ""]
        if objective.get("found"):
            lines += [
                f"- **已找到 flag：`{objective.get('flag')}`**",
                f"- 命中位置：{objective.get('artifacts') or '-'}",
            ]
        elif objective.get("skipped"):
            lines.append(f"- 未启用 flag 扫描：{objective.get('skipped')}")
        else:
            lines.append(
                f"- 未找到 flag：已探测 {objective.get('checked', 0)} 个常见位置"
                "（/flag、robots.txt、源码、备份等）。"
            )
            probes = objective.get("probes") or []
            if probes:
                lines += ["", "| 探测路径 | 状态 | 长度 | 错误 |", "|---|---|---|---|"]
                for p in probes[:12]:
                    lines.append(
                        f"| `{p.get('path')}` | {p.get('status')} | {p.get('body_len')} | "
                        f"{(p.get('error') or '-')[:80]} |"
                    )
        clues = objective.get("clues") or []
        if clues:
            lines += ["", "## 线索链" + ("（已利用）" if objective.get("found") else ""), ""]
            for c in clues[:12]:
                lines.append(f"- [{c.get('kind')}] {c.get('value')}（来源 `{c.get('source')}`）")
            if objective.get("found"):
                lines.append("- 上述线索已用于定位并取得 flag。")
            else:
                lines += ["", "## 下一步（按线索）", ""]
                if any(c.get("kind") == "robots" for c in clues):
                    lines.append("- robots.txt 暴露了隐藏路径，应逐个访问并检查响应。")
                if any(c.get("kind") == "secret-file" for c in clues):
                    lines.append("- 已拿到密钥/提示文件，下一步用它解码 JS/接口返回或构造签名。")
                if any(c.get("kind") == "js-obfuscated" for c in clues):
                    lines.append("- 页面 JS 存在 atob/混淆，需提取字符串数组并用密钥解码，查找 flag。")
                lines.append("- 上述线索尚未直接匹配 flag；报告不会把“没找到 flag”写成“没漏洞”。")
        lines.append("")
    mission = stats.get("mission") or {}
    auth = stats.get("auth") or {}
    if auth:
        lines += ["## 认证会话", "",
                  f"- 账号：{auth.get('username') or '-'}",
                  f"- 会话：{auth.get('session_id') or '-'}",
                  f"- 结果：{'登录成功' if auth.get('ok') else '失败'}",
                  f"- 说明：{auth.get('reason') or '后续请求自动携带会话'}",
                  ""]
    if mission:
        caps = mission.get("capabilities") or {}
        used = [k for k, v in caps.items() if v]
        skipped = [k for k, v in caps.items() if not v]
        lines += [
            "## Mission Control",
            "",
            f"- 模式：{mission.get('mode')}（{mission.get('task_type')} / {mission.get('target_type')}）",
            f"- 目标：{'、'.join(mission.get('goals') or []) or '-'}",
            f"- 策略 family：{', '.join(f.get('name') for f in mission.get('families') or []) or '-'}",
            f"- 机制：{', '.join(m.get('name') for m in mission.get('mechanisms') or []) or '-'}",
            f"- 攻击面：{(mission.get('surface') or {}).get('endpoints', 0)} 个端点",
            f"- 预算：exploits={mission.get('budget', {}).get('max_exploits')} / "
            f"branches={mission.get('budget', {}).get('max_branches')}",
            f"- 已启用：{', '.join(used) or '-'}",
            f"- 未启用：{', '.join(skipped) or '-'}",
            "",
        ]
    lines += [
        "## 执行统计",
        "",
        "| 指标 | 数值 |",
        "|---|---|",
        f"| Fact 节点 | {stats.get('facts', 0)} |",
        f"| Intent 节点 | {stats.get('intents', 0)} |",
        f"| 执行利用 | {stats.get('exploits', 0)} |",
        f"| 确认发现 | {stats.get('findings', 0)} |",
        f"| 复核通过 | {stats.get('reviewed', 0)} |",
        f"| flag 探针 | {objective.get('checked', 0) if objective else 0} |",
        "",
    ]
    if stats.get("capability_limit"):
        limit = stats["capability_limit"] or {}
        lines += [
            "## 能力边界（不是“无漏洞”结论）",
            "",
            "确定性编排和全工具 Agent 都已运行，仍未取得 flag。",
            f"- Agent 停止原因：{limit.get('agent_error') or 'unknown'}",
            f"- Agent 决策步数：{limit.get('steps') or '-'}",
            "- 这不代表目标没有漏洞；代表当前工具/模型/权限在本次运行内没有完成验证。",
            "",
        ]
    exhaustive_agent = stats.get("exhaustive_agent") or {}
    agent_analysis = exhaustive_agent.get("analysis") or {}
    if agent_analysis.get("business_model") or agent_analysis.get("hypotheses"):
        lines += ["## 业务逻辑研判", ""]
        model = agent_analysis.get("business_model") or {}
        for key, label in (("app_type", "应用类型"), ("actors", "角色"),
                           ("objects", "业务对象"), ("workflows", "业务流"),
                           ("trust_boundaries", "信任边界"), ("state_machine", "状态机")):
            value = model.get(key)
            if value:
                lines.append(f"- {label}：{json.dumps(value, ensure_ascii=False)}")
        hypotheses = agent_analysis.get("hypotheses") or []
        if hypotheses:
            lines += ["", "### 假设台账", "",
                      "| ID | 假设 | 证据 | 验证 | 预期 |", "|---|---|---|---|---|"]
            for h in hypotheses[:30]:
                if not isinstance(h, dict):
                    continue
                lines.append(
                    f"| {h.get('id') or '-'} | {str(h.get('claim') or '')[:120]} | "
                    f"{str(h.get('evidence') or '')[:100]} | {str(h.get('test') or '')[:100]} | "
                    f"{str(h.get('expected') or '')[:80]} |"
                )
        lines.append("")
    lines += [
        "## 确认发现",
        "",
    ]
    if confirmed:
        lines += ["| # | 类型 | 严重性 | 标题 | 置信度 | Finding ID |", "|---|---|---|---|---|---|"]
        for i, f in enumerate(confirmed, 1):
            lines.append(
                f"| {i} | {f.get('vuln_type') or '-'} | {f.get('severity') or '-'} | "
                f"{(f.get('title') or '').replace('|', '/')} | {f.get('confidence') or '-'} | "
                f"{f.get('finding_id') or '-'} |"
            )
    else:
        if objective.get("found"):
            lines.append("已通过 flag 扫描达成目标，本轮未继续漏洞确认。")
        else:
            lines.append(
                "本轮未确认漏洞，但这不等于“什么都没做”："
                f"已完成 {stats.get('exploits', 0)} 次利用尝试、"
                f"{stats.get('facts', 0)} 个 fact、{stats.get('intents', 0)} 个 intent；"
                "具体观察见「事件流/思考」与「目标成果」。"
            )
    lines += ["", "## 攻击链", ""]
    chain = stats.get("attack_chain")
    if chain:
        if isinstance(chain, dict):
            chain_text = json.dumps(chain, ensure_ascii=False, indent=2, default=str)
        else:
            chain_text = str(chain)
        lines += ["```json", chain_text[:8000], "```"]
    else:
        lines.append("（未形成攻击链）")
    nxt = stats.get("next_targets") or []
    if nxt:
        lines += ["", "## 下一步建议", ""]
        for item in nxt[:5]:
            lines.append(f"- {item}")

    thoughts = [e for e in (run.events or []) if e.get("type") == "thinking"]
    if thoughts:
        lines += ["", "## 思考摘要", ""]
        for e in thoughts[-12:]:
            lines.append(f"- [{e.get('agent') or 'agent'}] {str(e.get('content') or '')[:220]}")
    audit = stats.get("code_audit") or {}
    research = stats.get("research") or {}
    if research:
        taint = research.get("taint") or {}
        lines += ["", "## 研究模式（surface / taint）", "",
                  f"- 端点：{(research.get('surface') or {}).get('endpoints', 0)}",
                  f"- 数据流：{taint.get('flow_count', 0)}（高危未消毒 {taint.get('high_count', 0)}）"]
        for f in (taint.get("flows") or [])[:8]:
            lines.append(f"- {f.get('source') or 'source'} → {f.get('sink')} "
                         f"(L{f.get('line')}, {f.get('severity')}, sanitized={f.get('sanitized')})")
    engine = stats.get("engine") or {}
    if engine.get("calls"):
        lines += ["", "## 工具与引擎", ""]
        for c in engine["calls"]:
            lines.append(f"- {c.get('engine')}：findings={c.get('count')} "
                         f"error={c.get('error') or '-'} elapsed={c.get('elapsed_ms') or '-'}ms")
    if audit:
        lines += ["", "## 代码审计（静态）", "", f"- 语言：{audit.get('language')}",
                  f"- 结论：{audit.get('verdict')}", ""]
        for s in (audit.get("sinks") or [])[:10]:
            lines.append(f"- [{s.get('severity')}] **{s.get('name')}**（L{s.get('line')}）：{s.get('why')}")
        try:
            from app.agents.code_audit import build_lenses
            lenses = build_lenses(audit, objective, run.hint)
            ea = stats.get("exhaustive_agent") or {}
            aa = ea.get("analysis") or {}
            model = aa.get("business_model") or {}
            if model:
                lenses["behavior"] = {
                    "title": "业务与心理",
                    "items": [f"{k}: {json.dumps(v, ensure_ascii=False)}"
                              for k, v in model.items() if v],
                }
            hyps = aa.get("hypotheses") or []
            if hyps:
                lenses["code_audit"] = {
                    "title": "代码审计（Agent 假设）",
                    "items": [f"{h.get('id')}: {h.get('claim')} / test={h.get('test')}"
                              for h in hyps if isinstance(h, dict)],
                }
            browser = stats.get("browser") or {}
            if browser:
                lenses["attack_surface"] = {
                    "title": "攻击面",
                    "items": [
                        f"浏览器 JS 文件：{browser.get('jsFileCount', 0)}",
                        f"XHR/WS：{browser.get('xhrCount', 0)}/{browser.get('websocketCount', 0)}",
                    ],
                }
            lines += ["", "## 五位一体分析", ""]
            for key in ("attack_surface", "dataflow", "code_audit", "behavior", "evidence"):
                item = lenses.get(key) or {}
                lines.append(f"### {item.get('title') or key}")
                lines.append("")
                for row in item.get("items") or ["（本轮无数据）"]:
                    lines.append(f"- {row}")
                lines.append("")
        except Exception:  # noqa: BLE001
            pass
    lines += [
        "",
        "## 证据与过程",
        "",
        "- 完整工具调用、时间线与思考过程见「事件流 / 分支图」。",
        "- Finding 的请求/响应证据、五维分析、PoC 在「Finding 详情」或 Finding 管理页。",
        "- 本报告由确定性规则生成，不替代人工复核。",
    ]
    return "\n".join(lines)


async def _execute(
    run: PentestRun,
    creds: UserCredentials,
    max_exploits: int,
    branch_verification: bool = True,
    max_branches: int = 3,
    reflection: bool = True,
) -> None:
    run.emit({"type": "start", "target": run.url})
    from app.security.egress import set_task_targets
    set_task_targets([run.url])
    try:
        with use_user_creds(creds):
            orch = Orchestrator(
                task_id=run.task_id,
                user_id=run.user_id,
                stop_event=run.stop_event,
                event_bus=CallbackEventBus(run.emit),
                branch_verification=branch_verification,
                max_branches=max_branches,
                reflection=reflection,
                hint=run.hint or "",
            )
            stats = await orch.run(run.url, max_exploits=max_exploits)
            # 穷尽 flag 模式只属于显式 CTF；授权渗透/审计任务不能继续找 flag。
            mission_mode = str((stats.get("mission") or {}).get("mode") or "")
            if mission_mode == "ctf" and not run.stop_event.is_set() and not (
                    (stats.get("objective") or {}).get("found")):
                from app.ctf.solver import AgentSolver, ALL_TOOL_NAMES

                run.emit({"type": "thinking", "agent": "exhaustive",
                          "content": "确定性阶段未拿 flag，切换到全工具 Agent 穷尽模式"})
                solver = AgentSolver(
                    user_id=run.user_id, task_id=str(run.task_id),
                    max_steps=None, allowed_tools=ALL_TOOL_NAMES,
                    stop_event=run.stop_event, tool_timeout_s=120,
                    event_bus=CallbackEventBus(run.emit),
                )
                exhaustive = await solver.solve({
                    "target_url": run.url,
                    "hint": run.hint or "",
                    "user_request": run.hint or "",
                    "observations": {
                        "baseline": stats.get("baseline"),
                        "recon": stats.get("recon"),
                        "browser": stats.get("browser"),
                        "endpoints": stats.get("browser_endpoints") or stats.get("endpoints"),
                        "mission": stats.get("mission"),
                    },
                    "instruction": (
                        "这是用户授权的靶场。先做业务/逻辑建模，再提出有证据的假设，"
                        "所有工具调用必须绑定 hypothesis_id；禁止无假设枚举路径。"
                        "只有拿到 flag 或用户停止才结束。"
                    ),
                }, [])
                stats["exhaustive_agent"] = exhaustive
                if exhaustive.get("flag"):
                    objective = stats.setdefault("objective", {})
                    objective["found"] = True
                    objective["flag"] = exhaustive["flag"]
                    stats["stop_reason"] = "flag_found"
                    run.emit({"type": "objective_hit", "kind": "flag",
                              "value": exhaustive["flag"]})
                elif exhaustive.get("error") == "user_stop":
                    stats["stop_reason"] = "user_stop"
                else:
                    # 不是“没有漏洞”，而是全工具 Agent 在当前能力/模型下停在这里
                    stats["stop_reason"] = "capability_limit"
                    stats["capability_limit"] = {
                        "agent_error": exhaustive.get("error"),
                        "steps": exhaustive.get("steps"),
                    }
        run.stats = stats or {}
        if run.stop_event.is_set():
            run.state = "stopped"
        elif run.stats.get("stop_reason") in ("error",):
            run.state = "failed"
            run.error = str(run.stats.get("stop_reason"))
        else:
            run.state = "completed"
        # 状态确定后再生成报告，避免报告里写“running”
        run.report = _build_report(run)
        run.emit({"type": "report", "content": run.report})
    except asyncio.CancelledError:
        run.state = "stopped"
        run.emit({"type": "done", "state": run.state})
        raise
    except Exception as e:  # noqa: BLE001
        run.state = "failed"
        run.error = f"{type(e).__name__}: {e}"
        logger.exception("pentest 任务失败 task_id=%s", run.task_id)
        run.emit({"type": "error", "content": run.error})
    finally:
        run.finished_at = time.time()
        if run.state != "running":
            run.emit({"type": "done", "state": run.state, "stats": run.stats})


async def stop_pentest(task_id: int) -> bool:
    run = get_run(task_id)
    if run is None or run.state != "running":
        return False
    run.stop_event.set()
    try:
        await backend_client.report_stop(task_id, "user_stop")
    except Exception:  # noqa: BLE001
        logger.exception("停止任务时调用 backend stop 失败 task_id=%s", task_id)
    return True
