"""2A/T2 取证（在 aias-ai 容器内执行）：真实 LLM 的 DecisionFrame 里到底有没有 args_hint。

为什么需要：任务书说"args_hint 从不出现（from_decision_frame=0）"，1B 追问报告说
自主模式下 from_hint 13~28 条/次。两个说法冲突，删/留不能靠记忆，只能现场数。

本脚本做的事（**只读产品行为**，不改任何代码）：
  1) 用真实 LLMClient + 真 ReasoningRuntime 跑 N 步；
  2) 每步记录：frame.args_hint（原样）、next_action、工具、编译后的 args、sources；
  3) 对 source=from_hint 的键做两次对照：
       · hint_only  —— 该键在 next_action 里**抽不出来**（hint 提供了 next_action 没有的信息）
       · hint_diff  —— 该键在 next_action 里能抽出来，但值不同（hint 胜出且值不同）
  4) 输出逐行 JSON，最后一行是汇总（宿主机解析）。

用法：
    docker exec -w /app -e PYTHONPATH=/app -e ALLOW_INTERNAL_TARGETS=1 \
        aias-ai python scripts/e2e/_batch2a_frames.py --task-id <uuid> --steps 8
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from typing import Any

from app.llm import LLMClient
from app.runtime import compile_args as compile_module
from app.runtime.client import TaskRuntimeClient
from app.runtime.models import DecisionFrame
from app.runtime.reasoner import Reasoner
from app.runtime.service import ReasoningRuntime
from app.runtime.tool_router import ToolRouter


class RecordingReasoner(Reasoner):
    """真 Reasoner + 记录每一步交出去/拿回来的 frame。"""

    def __init__(self, llm: LLMClient) -> None:
        super().__init__(llm)
        self.frames: list[dict[str, Any]] = []

    async def decide(self, context):  # type: ignore[override]
        frame = await super().decide(context)
        self.frames.append({
            "task_id": context.task_id,
            "capability": frame.required_capability,
            "next_action": frame.next_action,
            "args_hint": dict(frame.args_hint or {}),
            # 原样留一份完整 frame：后面要拿它复算 next_action 抽参（缺字段就没法对照）
            "frame": frame.model_dump(mode="json"),
            "fallback": bool(self.last_call.get("fallback")),
            "retried": bool(self.last_call.get("retried")),
            "llm_available": bool(getattr(self.llm, "available", False)),
            "payload_bytes": self.last_call.get("payload_bytes"),
        })
        return frame


def _hint_analysis(frame, schema: dict[str, Any], hint: dict[str, Any],
                   args: dict[str, Any], sources: dict[str, str]) -> dict[str, Any]:
    """对 from_hint 的键做 next_action 对照（hint_only / hint_diff）。"""
    props = {str(k) for k in (schema.get("properties") or {})}
    allowed = props | {str(x) for x in (schema.get("required") or [])}
    from_action = compile_module._from_next_action(frame, allowed)
    hint_won: list[str] = []
    hint_only: list[str] = []
    hint_diff: list[str] = []
    for key, source in (sources or {}).items():
        if source != compile_module.SOURCE_HINT:
            continue
        hint_won.append(key)
        if key not in from_action or from_action.get(key) in (None, "", [], {}):
            hint_only.append(key)
        elif from_action.get(key) != hint.get(key):
            hint_diff.append(f"{key}: hint={hint.get(key)!r} action={from_action.get(key)!r}")
    return {
        "hint_keys": sorted(hint_won),
        "hint_only_keys": sorted(hint_only),
        "hint_diff": hint_diff,
    }


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--task-id", required=True)
    parser.add_argument("--steps", type=int, default=8)
    parser.add_argument("--intent", default="")
    args = parser.parse_args()

    client = TaskRuntimeClient()
    reasoner = RecordingReasoner(LLMClient())
    runtime = ReasoningRuntime(reasoner=reasoner, router=ToolRouter(), client=client)
    task = await client.get_task(args.task_id)
    target = str(task.get("target") or "")

    steps: list[dict[str, Any]] = []
    for index in range(args.steps):
        try:
            result = await runtime.step(args.task_id, user_intent=args.intent)
        except Exception as exc:  # noqa: BLE001 单步失败不能中断取证
            steps.append({"step": index + 1, "error": f"{type(exc).__name__}: {exc}"})
            continue
        frame_dict = (reasoner.frames or [{}])[-1]
        tool = str(result.get("tool") or "")
        observation = result.get("observation") or {}
        events = (await client.get_events(args.task_id, 0)).get("events") or []
        compiled = [e for e in events if e.get("type") == "compiled_args"]
        compiled_payload: dict[str, Any] = {}
        if compiled:
            raw_payload = compiled[-1].get("payload")
            if isinstance(raw_payload, dict):
                compiled_payload = raw_payload
            elif isinstance(raw_payload, str):
                try:
                    parsed = json.loads(raw_payload)
                    compiled_payload = parsed if isinstance(parsed, dict) else {}
                except json.JSONDecodeError:
                    compiled_payload = {}
        from app.agent.manifest import manifest_for

        manifest = manifest_for(tool) or {}
        schema = manifest.get("input_schema") or {}
        analysis = {"hint_keys": [], "hint_only_keys": [], "hint_diff": []}
        try:
            frame_obj = DecisionFrame.model_validate(
                {**(frame_dict.get("frame") or {}), "task_id": args.task_id})
        except Exception:  # noqa: BLE001 记录型 frame 缺字段时退化为空 hint
            frame_obj = None
        if frame_obj is not None:
            analysis = _hint_analysis(frame_obj, schema, frame_obj.args_hint,
                                      compiled_payload.get("args") or {},
                                      compiled_payload.get("sources") or {})
        steps.append({
            "step": index + 1,
            "tool": tool,
            "ok": observation.get("ok"),
            "error": observation.get("error"),
            "capability": frame_dict.get("capability"),
            "fallback": frame_dict.get("fallback"),
            "hint_len": len(frame_dict.get("args_hint") or {}),
            "hint_keys": sorted((frame_dict.get("args_hint") or {}).keys()),
            "next_action": str(frame_dict.get("next_action") or "")[:200],
            "args": compiled_payload.get("args") or {},
            "sources": compiled_payload.get("sources") or {},
            "hint_only_keys": analysis["hint_only_keys"],
            "hint_diff": analysis["hint_diff"],
        })
        print(json.dumps(steps[-1], ensure_ascii=False))

    # 汇总：出现率、来源分布、hint 胜出场景
    n = len([s for s in steps if "exception" not in s])
    with_hint = [s for s in steps if s.get("hint_len")]
    source_counter: dict[str, int] = {}
    for step in steps:
        for source in (step.get("sources") or {}).values():
            source_counter[source] = source_counter.get(source, 0) + 1
    hint_only = [s for s in steps if s.get("hint_only_keys")]
    hint_diff = [s for s in steps if s.get("hint_diff")]
    summary = {
        "task_id": args.task_id,
        "target": target,
        "steps_run": n,
        "steps_with_args_hint": len(with_hint),
        "hint_rate": round(len(with_hint) / n, 3) if n else 0,
        "hint_key_histogram": _histogram([len(s.get("hint_keys") or []) for s in with_hint]),
        "source_counter": source_counter,
        "steps_hint_only": len(hint_only),
        "steps_hint_diff": len(hint_diff),
        "examples_hint_only": hint_only[:3],
        "examples_hint_diff": hint_diff[:3],
        "fallback_steps": len([s for s in steps if s.get("fallback")]),
        "llm_available": bool(getattr(reasoner.llm, "available", False)),
        "model": getattr(reasoner.llm, "model", ""),
    }
    print(json.dumps({"summary": summary}, ensure_ascii=False))
    return 0


def _histogram(values: list[int]) -> dict[str, int]:
    out: dict[str, int] = {}
    for value in values:
        out[str(value)] = out.get(str(value), 0) + 1
    return out


if __name__ == "__main__":
    sys.exit(asyncio.run(main()) or 0)
