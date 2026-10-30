"""自动执行链（P3 第三波）：搜索给出的下一步 → 真实执行 → 三元组证据 → 新事实。

这是 ADR-001 模型 C 的"牙齿"：**有实现器就自己打，没有才问 LLM**。
三条硬约束：
1. **每步都必须过内核**（scope / approval / budget），不允许绕过治理；
2. **每边都要三元组**（control / probe / signal），没有 signal 不算成立；
3. **断点**：高风险或每步可暂停，暂停后可从断点继续（不重跑已完成的步）。
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

from app.planner.loop import LoopAdvisor
from app.planner.realize import realize

logger = logging.getLogger(__name__)

#: 断点模式
BREAK_NONE = "none"
BREAK_HIGH = "high_risk"
BREAK_EVERY = "every_step"


@dataclass
class StepEvidence:
    primitive: str
    tool: str
    ok: bool = False
    rule: str = ""
    probe: dict = field(default_factory=dict)     # {status, body_sha, matched}
    control: dict = field(default_factory=dict)   # {status, body_sha, matched}
    signal: dict = field(default_factory=dict)
    error: str = ""

    def as_dict(self) -> dict:
        return {
            "primitive": self.primitive,
            "tool": self.tool,
            "ok": self.ok,
            "rule": self.rule,
            "probe": self.probe,
            "control": self.control,
            "signal": self.signal,
            "error": self.error,
        }


@dataclass
class ChainRun:
    steps: list[StepEvidence] = field(default_factory=list)
    facts: list[dict] = field(default_factory=list)
    finished: bool = False
    stopped_for: str = ""          # breakpoint / no_plan / no_realizer / limit / error
    next_action: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "steps": [s.as_dict() for s in self.steps],
            "facts": self.facts,
            "finished": self.finished,
            "stopped_for": self.stopped_for,
            "next_action": self.next_action,
        }


def _body_of(result) -> str:
    if not isinstance(result, dict):
        return str(result)
    return str(result.get("body") or result.get("body_preview") or result.get("output")
               or result.get("stdout") or result.get("result") or "")


def _status_of(result) -> int:
    try:
        return int(result.get("status") or 0) if isinstance(result, dict) else 0
    except Exception:  # noqa: BLE001
        return 0


def _matched(signal: dict, result) -> bool:
    """信号判定：只认机器可判的（body_regex / status_eq）。"""
    if not signal:
        return False
    kind = signal.get("kind")
    body = _body_of(result)
    if kind == "body_regex":
        pattern = signal.get("pattern") or ""
        return bool(pattern) and re.search(pattern, body, re.S) is not None
    if kind == "status_eq":
        return _status_of(result) == int(signal.get("status") or 0)
    return False


async def run_chain(
    advisor: LoopAdvisor,
    *,
    base_url: str,
    tool_fn,
    max_steps: int = 4,
    breakpoint_mode: str = BREAK_NONE,
    approved: set[str] | None = None,
    on_step=None,
) -> ChainRun:
    """执行到目标或断点为止。``tool_fn(tool, args)`` 必须走内核。"""
    run = ChainRun()
    # 把本次链的目标登记为"任务目标"：egress 只放行它，其它内网仍被拦
    egress_token = None
    try:
        from app.security.egress import set_task_targets

        egress_token = set_task_targets([base_url])
    except Exception:  # noqa: BLE001
        logger.exception("登记任务目标失败（继续执行）")
    try:
        return await _run_chain_inner(
            advisor, run, base_url=base_url, tool_fn=tool_fn, max_steps=max_steps,
            breakpoint_mode=breakpoint_mode, approved=approved, on_step=on_step,
        )
    finally:
        if egress_token is not None:
            try:
                from app.security.egress import clear_task_targets

                clear_task_targets(egress_token)
            except Exception:  # noqa: BLE001
                pass


async def _run_chain_inner(
    advisor: LoopAdvisor,
    run: ChainRun,
    *,
    base_url: str,
    tool_fn,
    max_steps: int,
    breakpoint_mode: str,
    approved: set[str] | None,
    on_step,
) -> ChainRun:
    for index in range(max(0, int(max_steps))):
        advice = advisor.advise()
        run.next_action = advice.as_dict()
        if not advice.found:
            run.stopped_for = "no_plan"
            return run

        # 已达成目标（空路径）→ 结束
        if not advice.primitive:
            run.finished = True
            return run

        plan = realize(advice.primitive, advisor.store.positive(), base_url)
        if plan is None:
            run.stopped_for = "no_realizer"
            return run

        # 断点：高风险 / 每步
        need_break = (
            breakpoint_mode == BREAK_EVERY
            or (breakpoint_mode == BREAK_HIGH and advice.risk in ("high", "critical"))
        )
        if need_break and approved is not None and advice.primitive not in approved:
            run.stopped_for = "breakpoint"
            if on_step is not None:
                await on_step(index, advice.as_dict(), plan.as_dict())
            return run

        evidence = await _execute_step(plan, tool_fn)
        run.steps.append(evidence)
        if on_step is not None:
            await on_step(index, advice.as_dict(), plan.as_dict())

        if not evidence.ok:
            # 失败：记负经验并剪枝，继续尝试其它路径（不无脑重试）
            advisor.mark_failed(advice.primitive, reason=evidence.error or evidence.rule)
            run.facts = advisor.store.as_list()
            continue

        # 成功：把实现器声明的事实落到事实库
        for pred, target in _bind_facts(plan).items():
            args = target
            advisor.add_fact(pred, args, rule=f"realized:{advice.primitive}",
                             evidence=str(evidence.signal)[:200])
        run.facts = advisor.store.as_list()

    run.stopped_for = "limit"
    return run


def _bind_facts(plan) -> dict[str, dict]:
    """把 Realization.bind 翻译成"谓词 → 参数"。"""
    out: dict[str, dict] = {}
    bind = plan.bind or {}
    if plan.primitive == "http.read_file":
        out["can_read_file"] = {"path": bind.get("path", "*")}
    elif plan.primitive == "cloud.metadata":
        out["can_cloud_metadata"] = {"provider": bind.get("provider", "aws")}
        out["has_credential"] = {"principal": bind.get("principal", "*"),
                                 "kind": bind.get("kind", "cloud")}
    elif plan.primitive == "cmd.exec":
        out["can_exec_cmd"] = {"user": bind.get("user", "*")}
    return out


async def _execute_step(plan, tool_fn) -> StepEvidence:
    """一趟 probe + 一趟 control，按信号判定是否成立（ADR-005）。"""
    evidence = StepEvidence(primitive=plan.primitive, tool=plan.tool)
    try:
        probe = await tool_fn(plan.tool, dict(plan.args))
    except Exception as exc:  # noqa: BLE001
        evidence.error = f"{type(exc).__name__}: {exc}"
        return evidence

    probe_hit = _matched(plan.signal, probe)
    evidence.probe = {
        "status": _status_of(probe),
        "matched": probe_hit,
        "body_len": len(_body_of(probe)),
    }

    # 对照请求：没有对照就只能算候选
    if plan.control_args:
        try:
            control = await tool_fn(plan.tool, dict(plan.control_args))
            control_hit = _matched(plan.signal, control)
        except Exception as exc:  # noqa: BLE001
            control, control_hit = {"error": f"{type(exc).__name__}: {exc}"}, False
        evidence.control = {
            "status": _status_of(control),
            "matched": control_hit,
            "body_len": len(_body_of(control)),
        }
    else:
        evidence.control = {"matched": None, "note": "无对照：该步只能算候选"}

    evidence.signal = dict(plan.signal)
    if evidence.control.get("matched") is None:
        evidence.ok = False
        evidence.rule = "no_control"
        return evidence
    if probe_hit and not evidence.control.get("matched"):
        evidence.ok = True
        evidence.rule = "signal_without_control"
    else:
        evidence.ok = False
        evidence.rule = "no_signal" if not probe_hit else "control_also_matched"
    return evidence
