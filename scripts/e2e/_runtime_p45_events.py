"""P4.5 事件级验证（在 aias-ai 容器内执行）：停滞事件 / critic 拒绝 / 上下文投影。

为什么需要：P45-07/08 原来的证据是"单测 + 容器里调一下函数"，不是真栈 E2E。
这里用**真实** RuntimeWorker/ReasoningRuntime/executor/backend 走完整链路，只把模型换成
deterministic reasoner（夜间无 LLM key），断言：
  1) 连续 N 步无新证据 → 后端 task_event 里出现 stagnation（且任务**没有**被 finalize/转 waiting）；
  2) 准备写 confirmed 但没证据 → critic 降级 + critic_rejected 事件，且任务状态不变；
  3) 每一步 reasoner 收到的 TaskContext 里 projection 有界（<= max_chars）且含必需段。

用法（由 scripts/e2e/verify_p45_events.py 调用）：
    docker exec -w /app -e PYTHONPATH=/app -e ALLOW_INTERNAL_TARGETS=1 aias-ai \
        python scripts/e2e/_runtime_p45_events.py --task-id <uuid>
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys

from app.runtime.client import TaskRuntimeClient
from app.runtime.models import DecisionFrame
from app.runtime.service import ReasoningRuntime


class RecordingReasoner:
    """只负责给出决策并记录"runtime 交给了模型什么"。"""

    def __init__(self, task_id: str, hypothesis_id: str, capability: str = "utility.decode"):
        self.task_id = task_id
        self.hypothesis_id = hypothesis_id
        self.capability = capability
        self.seen: list[dict] = []

    async def decide(self, context) -> DecisionFrame:
        projection = getattr(context, "projection", {}) or {}
        stagnation = getattr(context, "stagnation", {}) or {}
        self.seen.append({
            "projection_keys": sorted(projection),
            "projection_chars": len(json.dumps(projection, ensure_ascii=False)),
            "stagnation": stagnation,
            "critic_note": getattr(context, "critic_note", {}) or {},
        })
        return DecisionFrame(
            task_id=self.task_id,
            current_hypothesis=self.hypothesis_id,
            claim="P4.5 事件级验证：无新证据的重复探测",
            required_capability=self.capability,
            next_action="decode_base64(b64:YWJj)",
            expected_result="abc",
            stop_condition="不适用",
            decision="need_more_evidence",
        )


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--task-id", required=True)
    parser.add_argument("--no-evidence-steps", type=int, default=3)
    args = parser.parse_args()

    client = TaskRuntimeClient()
    tree = await client.get_tree(args.task_id)
    hypothesis_id = ""
    for item in tree.get("hypotheses") or []:
        if "事件级" in str(item.get("claim") or "") or "P4.5" in str(item.get("claim") or ""):
            hypothesis_id = str(item.get("id") or "")
            break
    if not hypothesis_id:
        created = await client.add_hypothesis(
            args.task_id, "P4.5 事件级：重复动作不产生新证据",
            dimension="business", confidence=0.5, impact=0.3, cost=0.2)
        hypothesis_id = str((created or {}).get("id") or "")

    reasoner = RecordingReasoner(args.task_id, hypothesis_id)
    runtime = ReasoningRuntime(reasoner=reasoner, client=client)

    steps = []
    # 1) 连续 N 步"工具成功但不产生证据" → 应触发 stagnation
    for _ in range(args.no_evidence_steps):
        result = await runtime.step(args.task_id, tool_name="decode_base64",
                                    tool_args={"text": "YWJj", "encoding": "b64"})
        observation = (result or {}).get("observation") or {}
        steps.append({
            "tool": (result or {}).get("tool"),
            "ok": observation.get("ok"),
            "evidence_ids": (result or {}).get("evidence_ids") or [],
            "error": observation.get("error"),
        })

    # 2) 准备写 confirmed 但没有 evidence → critic 必须降级
    #    finding_create 属于 report.poc 能力族（router 的 top-k 由能力决定，否则 executor 拒收）
    reasoner.capability = "report.poc"
    try:
        critic_result = await runtime.step(
            args.task_id, tool_name="finding_create",
            tool_args={"title": "P4.5 critic 验证：无证据的 confirmed",
                       "vulnType": "authz", "severity": "high", "status": "confirmed",
                       "hypothesisId": hypothesis_id, "evidenceIds": []})
    except Exception as exc:  # noqa: BLE001 失败原因要带出来，不能静默退出
        critic_result = {"error": f"{type(exc).__name__}: {exc}"}

    context = await client.get_context(args.task_id)
    task = await client.get_task(args.task_id)
    events = (await client.get_events(args.task_id, 0)).get("events") or []

    print(json.dumps({
        "hypothesis_id": hypothesis_id,
        "steps": steps,
        "critic": {
            "tool": (critic_result or {}).get("tool"),
            "observation": (critic_result or {}).get("observation"),
            "error": (critic_result or {}).get("error"),
        },
        "event_types": [e.get("type") for e in events],
        "task_state": task.get("state"),
        "reasoner_seen": reasoner.seen[-2:],
        "context_keys": sorted((context.get("context") or {})),
        "context_stagnation": (context.get("context") or {}).get("stagnation"),
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()) or 0)
