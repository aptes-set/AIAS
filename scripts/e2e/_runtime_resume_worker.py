"""P5-10 断点续跑 worker（在 aias-ai 容器内执行）。

为什么这样测：真栈里杀掉 worker 再用新进程续跑，才是"打了一半能接着跑"的证据；
用同一个 fake runtime 跑两遍、只看内存计数，是测不出"重启即重置"的。

做法：
- 用**真实** ReasoningRuntime / ToolRouter / executor / TaskRuntimeClient
  （真路由、真工具执行、真 task_* 落库、真 task_context 记账、真指纹去重）；
- 只把模型换成 deterministic reasoner，并显式指定同一个动作（同一个 URL），
  这样每一步的 fingerprint 相同 → runtime 只执行一次、其余记 duplicate（P4-03 语义）；
- 每步自己写 task_context.steps（worker._save_state 同口径），然后 `--hard-exit` 用
  os._exit(137) 模拟被 kill -9（不走优雅退出、不释放租约）。

用法：
    docker exec -w /app -e PYTHONPATH=/app -e ALLOW_INTERNAL_TARGETS=1 aias-ai \
        python scripts/e2e/_runtime_resume_worker.py --task-id <uuid> --steps 2 --marker run1 --hard-exit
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


class DeterministicReasoner:
    """固定决策：对同一个动作反复取证（用于验证指纹去重 + 断点续跑）。"""

    def __init__(self, task_id: str, hypothesis_id: str):
        self.task_id = task_id
        self.hypothesis_id = hypothesis_id
        self.calls = 0

    async def decide(self, context) -> DecisionFrame:
        self.calls += 1
        return DecisionFrame(
            task_id=self.task_id,
            current_hypothesis=self.hypothesis_id,
            claim="healthz 可匿名访问（P5-10 断点续跑 fixture）",
            required_capability="http.request",
            next_action="GET /healthz",
            expected_result="200",
            stop_condition="拿到 200 即停止探测",
            decision="need_more_evidence",
        )


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--task-id", required=True)
    parser.add_argument("--steps", type=int, default=2)
    parser.add_argument("--marker", default="run")
    parser.add_argument("--url", default=os.getenv("P510_URL", "http://lab-l1:18100/healthz"))
    parser.add_argument("--hard-exit", action="store_true")
    args = parser.parse_args()

    client = TaskRuntimeClient()
    context_before = await client.get_context(args.task_id)
    steps = int(context_before.get("steps") or 0)

    # attempt 必须挂在树里真实存在的假设上（后端会拒 "假设不存在"）
    tree = await client.get_tree(args.task_id)
    hypotheses = tree.get("hypotheses") or []
    hypothesis_id = ""
    for item in hypotheses:
        if "P5-10" in str(item.get("claim") or ""):
            hypothesis_id = str(item.get("id") or "")
            break
    if not hypothesis_id:
        created = await client.add_hypothesis(
            args.task_id, "P5-10 断点续跑：healthz 可匿名访问",
            dimension="business", confidence=0.5, impact=0.5, cost=0.2,
        )
        hypothesis_id = str((created or {}).get("id") or "")
    if not hypothesis_id:
        print(json.dumps({"error": "hypothesis_seed_failed"}, ensure_ascii=False))
        return 2

    runtime = ReasoningRuntime(reasoner=DeterministicReasoner(args.task_id, hypothesis_id),
                               client=client)
    tool_args = {"url": args.url, "method": "GET", "timeout": 10}

    records = []
    for _ in range(args.steps):
        result = await runtime.step(args.task_id, tool_name="http_request", tool_args=tool_args)
        observation = (result or {}).get("observation") or {}
        attempt = (result or {}).get("attempt") or {}
        records.append({
            "fingerprint": (result or {}).get("fingerprint"),
            "attempt_status": attempt.get("status"),
            "duplicate": bool((result or {}).get("duplicate")),
            "evidence_ids": (result or {}).get("evidence_ids") or observation.get("evidence_ids") or [],
            "ok": observation.get("ok"),
            "error": observation.get("error"),
        })
        # worker._save_state 同口径：步数落 task_context（重启续跑依据）
        steps += 1
        await client.put_context(args.task_id, steps=steps)

    context = await client.get_context(args.task_id)
    try:
        tree_after = await client.get_tree(args.task_id)
        tree_attempts = len(tree_after.get("attempts") or [])
    except Exception:  # noqa: BLE001
        tree_attempts = -1
    print(json.dumps({
        "marker": args.marker,
        "hypothesis_id": hypothesis_id,
        "records": records,
        "tree_attempts": tree_attempts,
        "context_before": {
            "steps": context_before.get("steps"),
            "seconds_spent": context_before.get("seconds_spent"),
            "tokens_spent": context_before.get("tokens_spent"),
        },
        "context": {
            "steps": context.get("steps"),
            "seconds_spent": context.get("seconds_spent"),
            "tokens_spent": context.get("tokens_spent"),
        },
        "pid": os.getpid(),
    }, ensure_ascii=False))
    sys.stdout.flush()

    if args.hard_exit:
        os._exit(137)  # 模拟被 kill -9：不给 finally / 不刷缓冲
    return 0


if __name__ == "__main__":
    try:
        sys.exit(asyncio.run(main()) or 0)
    except Exception as exc:  # noqa: BLE001 把异常变成可读 JSON，方便宿主机 driver 判定
        import traceback

        print(json.dumps({
            "error": f"{type(exc).__name__}: {exc}",
            "traceback": traceback.format_exc()[-1500:],
        }, ensure_ascii=False))
        sys.stdout.flush()
        sys.exit(1)
