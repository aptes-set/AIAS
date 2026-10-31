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
    produces: list[dict] = field(default_factory=list)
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
            "produces": self.produces,
            "error": self.error,
        }


@dataclass
class ChainRun:
    steps: list[StepEvidence] = field(default_factory=list)
    facts: list[dict] = field(default_factory=list)
    finished: bool = False
    stopped_for: str = ""          # breakpoint / no_plan / no_realizer / limit / error
    next_action: dict = field(default_factory=dict)
    snapshot: dict = field(default_factory=dict)   # 断点续跑状态

    def as_dict(self) -> dict:
        return {
            "steps": [s.as_dict() for s in self.steps],
            "facts": self.facts,
            "finished": self.finished,
            "stopped_for": self.stopped_for,
            "next_action": self.next_action,
            "snapshot": self.snapshot,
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
            run.snapshot = advisor.snapshot()
            return run

        # 已达成目标（空路径）→ 结束
        if not advice.primitive:
            run.finished = True
            run.snapshot = advisor.snapshot()
            return run

        if not advisor.consume_step():
            run.stopped_for = "budget"
            run.snapshot = advisor.snapshot()
            return run

        plan = realize(advice.primitive, advisor.store.positive(), base_url)
        if plan is None:
            run.stopped_for = "no_realizer"
            run.snapshot = advisor.snapshot()
            return run

        # 断点：高风险 / 每步
        need_break = (
            breakpoint_mode == BREAK_EVERY
            or (breakpoint_mode == BREAK_HIGH and advice.risk in ("high", "critical"))
        )
        if need_break and approved is not None and advice.primitive not in approved:
            run.stopped_for = "breakpoint"
            run.snapshot = advisor.snapshot()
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
    run.snapshot = advisor.snapshot()
    return run


def _extract(result, source: str) -> str:
    """从工具结果里取值（支持 set_cookies 这种列表字段）。"""
    if not isinstance(result, dict):
        return ""
    if source == "set_cookies":
        cookies = result.get("set_cookies") or []
        if cookies:
            first = str(cookies[0])
            if "=" in first:
                return first.split("=", 1)[1].split(";")[0].strip()
            return first.strip()
        return ""
    value = result.get(source)
    if isinstance(value, (list, tuple)):
        return str(value[0]) if value else ""
    return str(value) if value is not None else ""


def _substitute(obj, ctx: dict[str, str]):
    """把 ``{{var}}`` 占位符替换成 prelude 注入的值（递归 dict/list）。"""
    if isinstance(obj, dict):
        return {k: _substitute(v, ctx) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_substitute(v, ctx) for v in obj]
    if isinstance(obj, str):
        out = obj
        for name, value in ctx.items():
            out = out.replace("{{" + name + "}}", value)
        return out
    return obj


def _bind_facts(plan) -> dict[str, dict]:
    """把"原语成功"翻译成"效果事实"。

    规则：原语/Gadget 在目录里声明的 effects 就是它成功后应得的事实；
    ``$var`` 用实现器的 bind 填，填不上就记 ``*``（存在但参数未确定）。
    比按原语 id 写死分支通用——新增原语不用改执行器。
    """
    out: dict[str, dict] = {}
    bind = plan.bind or {}
    try:
        from app.planner.graph import default_graph

        node = next((p for p in default_graph().primitives if p.id == plan.primitive), None)
    except Exception:  # noqa: BLE001
        node = None
    if node is None:
        return out
    for effect in node.effects:
        args = {}
        for name, value in (effect.get("args") or {}).items():
            if isinstance(value, str) and value.startswith("$"):
                args[name] = bind.get(value[1:], "*")
            else:
                args[name] = value
        out[effect["predicate"]] = args
    return out


async def _execute_step(plan, tool_fn) -> StepEvidence:
    """一趟 probe + 一趟 control，按信号判定是否成立（ADR-005）。

    支持 **prelude**（如"先登录拿会话"）：先跑前置调用，把结果注入到
    probe/control 参数里的 ``{{var}}`` 占位符，再发真正的 probe/control。
    """
    evidence = StepEvidence(primitive=plan.primitive, tool=plan.tool)
    evidence.produces = [{"predicate": k, "args": v} for k, v in _bind_facts(plan).items()]
    inject_ctx: dict[str, str] = {}
    for call in getattr(plan, "prelude", ()) or ():
        try:
            res = await tool_fn(call.get("tool") or plan.tool, dict(call.get("args") or {}))
        except Exception as exc:  # noqa: BLE001
            evidence.error = f"prelude_failed: {type(exc).__name__}"
            return evidence
        for name, source in (getattr(plan, "inject", {}) or {}).items():
            value = _extract(res, source)
            if value:
                inject_ctx[name] = value
    if getattr(plan, "inject", None) and not inject_ctx:
        evidence.error = "prelude_empty（拿不到会话，无法继续）"
        return evidence

    probe_args = _substitute(dict(plan.args), inject_ctx)
    control_args = _substitute(dict(plan.control_args or {}), inject_ctx)

    try:
        probe = await tool_fn(plan.tool, probe_args)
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
    if control_args:
        try:
            control = await tool_fn(plan.tool, control_args)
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
