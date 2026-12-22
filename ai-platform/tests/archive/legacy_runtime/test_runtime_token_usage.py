"""P4.5 欠账回归：LLM 用量必须进 task_context.tokens_spent。

背景（2026-12-09 实测）：worker 真跑 29 步、真调 DeepSeek，但 tokens_spent 一直 0 ——
`ReasoningRuntime.step()` 没把 reasoner 的 usage 交给 worker，导致 token 预算形同虚设，
continuous 模式下任务不会因额度耗尽而停（有烧额度风险）。
"""
from __future__ import annotations

import asyncio

from app.runtime.worker import RuntimeWorker

USAGE = {"prompt_tokens": 120, "completion_tokens": 30, "total_tokens": 150}


class _FakeReasoner:
    """只提供 decide 与 last_usage，模拟真实 Reasoner 的接口。"""

    last_usage = dict(USAGE)

    async def decide(self, context):
        from app.runtime.models import DecisionFrame

        return DecisionFrame(
            task_id=context.task_id,
            current_hypothesis="h1",
            claim="token 记账回归",
            required_capability="utility.decode",
            next_action="decode_base64",
        )


class _FakeRuntime:
    def __init__(self, reasoner):
        self.reasoner = reasoner

    async def step(self, task_id, **kwargs):
        # 与真实 ReasoningRuntime.step 的返回契约一致：带上 usage
        return {"task_id": task_id, "tool": "decode_base64", "usage": dict(self.reasoner.last_usage),
                "observation": {"ok": True}, "decision": "need_more_evidence"}


class _FakeClient:
    def __init__(self):
        self.saved: list[dict] = []
        self.state = {"steps": 0, "seconds_spent": 0, "tokens_spent": 0, "context": {}}

    async def list_tasks(self, state, limit=50):
        return [{"taskId": "t1", "mode": "recon", "state": "running"}] if state == "running" else []

    async def get_context(self, task_id):
        return dict(self.state)

    async def put_context(self, task_id, *, context=None, steps=None, seconds_spent=None, tokens_spent=None):
        self.state.update({"steps": steps or 0, "seconds_spent": seconds_spent or 0,
                           "tokens_spent": tokens_spent or 0, "context": context or {}})
        self.saved.append({"steps": steps, "tokens": tokens_spent})
        return dict(self.state)

    async def finalize(self, *a, **k):
        raise AssertionError("token 预算耗尽前不应 finalize")

    async def transition(self, *a, **k):
        return {}

    async def append_event(self, *a, **k):
        return {}


def test_worker_writes_llm_usage_into_tokens_spent():
    client = _FakeClient()
    worker = RuntimeWorker(runtime=_FakeRuntime(_FakeReasoner()), client=client)
    worker.lease_seconds = 5

    async def fake_claim(task_id):
        return True

    worker._claim = fake_claim  # noqa: SLF001 测试桩

    asyncio.run(worker.tick())
    assert client.saved, "worker 没有写 task_context"
    assert client.state["tokens_spent"] == USAGE["total_tokens"], client.state
