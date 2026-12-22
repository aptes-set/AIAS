"""L6 ⑦ 改动 1+2：结构化动作记忆（tried_actions）+ 重复反馈（duplicate_of）。

任务书 B3 的三条单测要求：
  ① `tried_actions` 去重、压缩、上限裁剪各一条
  ② `duplicate_of` 能正确找到最接近的历史动作（含 diff 描述）
另外补两条端到端断言，证明这两件事真的在 runtime 里生效（不是只有纯函数）：

  ④ 一步执行完之后 `tried_actions` 落进 task_context.context，并且进入下一步的 payload
  ⑤ 重复调用返回 `duplicate_of {step, action, result, diff}` + `hint`，且事件里也带 closest

红线自证：本文件只碰 action_memory / reasoner / service 的**新增字段**，
models / compile_args / arg_hints / spec / tool_router 评分公式都没动（见 B3 报告 git diff --stat）。
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.runtime import action_memory
from app.runtime.models import RoutedTool, TaskContext
from app.runtime.reasoner import Reasoner, build_prompt_payload
from app.runtime.service import ReasoningRuntime
from app.runtime.tool_router import RouteOutcome


# --------------------------------------------------------------------------
# 1) 纯函数：去重 / 压缩 / 上限裁剪
# --------------------------------------------------------------------------


def test_dedupes_by_fingerprint_and_keeps_first_step():
    state = action_memory.empty_state()
    state = action_memory.record(state, {
        "step": 3, "action": "http_request GET /api/users/1", "result": "403",
        "fingerprint": "fp-1", "ok": False, "args": {"url": "/api/users/1"},
    })
    state = action_memory.record(state, {
        "step": 7, "action": "http_request GET /api/users/1", "result": "401",
        "fingerprint": "fp-1", "ok": False, "args": {"url": "/api/users/1"},
    })

    assert len(state) == 1, "同一 fingerprint 只能留一行"
    entry = state[0]
    assert entry["step"] == 3, "步号保留第一次（duplicate_of 要回答最早第几步试过）"
    assert entry["result"] == "401", "结果取最新一次"
    assert entry["repeats"] == 1, "重复次数要记下来，提示里能说'又撞了一次'"
    # 压缩成一行：action + 结果 + 步号，不带原始 body
    assert action_memory.prompt_items(state) == ["3. http_request GET /api/users/1 → 401（已重复）"]


def _entries(count: int, failed_steps: set[int] | None = None) -> list[dict]:
    failed_steps = failed_steps or set()
    return [
        {"step": step, "action": f"http_request GET /p{step}",
         "result": "500" if step in failed_steps else "200",
         "fingerprint": f"fp-{step}", "ok": step not in failed_steps,
         "args": {"url": f"/p{step}"}}
        for step in range(1, count + 1)
    ]


def test_prunes_to_recent_20_plus_failed_10():
    # 一次读回 40 条（模拟库里攒下来的记忆）→ 裁到「最近 20 + 失败过的至多 10」
    state = action_memory.load_state({"tried_actions": _entries(40, {5})})

    assert len(state) == 21, "最近 20 条 + 失败过的 1 条（这里只有 1 条失败）"
    steps = [item["step"] for item in state]
    assert steps == [5] + list(range(21, 41)), "失败过的保留，最近的 20 条保留，中间段被裁掉"
    assert steps == sorted(steps), "裁剪之后仍按步号有序（prompt 里要读得懂）"

    # 失败很多时，失败段最多留 10 条（按步号取最近的 10 条失败）
    many = action_memory.load_state({"tried_actions": _entries(60, set(range(1, 21)))})
    assert len(many) == 30, "最近 20 + 失败过的 10 = 上限 30"
    assert [item["step"] for item in many][-10:] == list(range(51, 61))


def test_record_never_exceeds_the_cap():
    state = action_memory.empty_state()
    for entry in _entries(40, {5}):
        state = action_memory.record(state, entry)
        assert len(state) <= action_memory.MAX_ENTRIES, "任何一步之后都不能超过上限 30"
    assert any(item["step"] == 5 for item in state), "失败过的动作不许被裁掉"


def test_duplicate_note_finds_closest_action_and_describes_diff():
    state = action_memory.empty_state()
    state = action_memory.record(state, {
        "step": 3, "action": "http_request GET /api/users/1", "result": "403",
        "fingerprint": "fp-1", "ok": False,
        "args": {"url": "https://app.example/api/users/1?role=user", "method": "GET"},
    })

    note = action_memory.duplicate_note(
        state, "fp-1",
        {"url": "https://app.example/api/users/1?role=admin", "method": "GET"},
    )
    assert note is not None
    assert note["step"] == 3
    assert note["action"] == "http_request GET /api/users/1"
    assert note["result"] == "403"
    assert note["diff"] == "仅 query 参数不同"
    assert "第 3 步" in note["hint"] and "换攻击面" in note["hint"]

    # 真的是"最接近"：换了路径要能说清是路径不同，不能一律"参数不同"
    assert action_memory.describe_diff(
        {"url": "https://a/api/users/1"}, {"url": "https://a/api/users/2"}
    ) == "路径不同：/api/users/1 → /api/users/2"


# --------------------------------------------------------------------------
# 2) prompt 侧：tried_actions 真的进了 payload
# --------------------------------------------------------------------------


def test_payload_carries_tried_actions_as_one_line_each():
    context = TaskContext(task_id="t1", target="https://app.example")
    state = action_memory.empty_state()
    state = action_memory.record(state, {
        "step": 2, "action": "http_request GET /api/users/1", "result": "403",
        "fingerprint": "fp-1", "ok": False, "args": {"url": "/api/users/1"},
    })

    payload = build_prompt_payload(context, tried_actions=state)
    assert payload["tried_actions"] == ["2. http_request GET /api/users/1 → 403"]
    # 空记忆时整段不出现（payload 不变形）
    assert "tried_actions" not in build_prompt_payload(context)


# --------------------------------------------------------------------------
# 3) 端到端：runtime 里生效（用假 backend，不碰网络/redis/真 LLM）
# --------------------------------------------------------------------------


class FakeLLM:
    def __init__(self):
        self.available = True
        self.model = "fake-llm"
        self.calls: list[dict] = []

    async def chat_json(self, system_prompt: str, user_payload: dict) -> dict:
        self.calls.append({
            "system": system_prompt,
            "payload": json.loads(json.dumps(user_payload, ensure_ascii=False, default=str)),
        })
        return {
            "current_hypothesis": "h1",
            "claim": "目标存在可验证的边界问题",
            "required_capability": "recon.http",
            "next_action": f"采集第 {len(self.calls)} 组基线响应",
            "decision": "continue",
        }


class FakeRouter:
    def route_detailed(self, frame, context, history=None, exclude=None, **_kwargs):
        return RouteOutcome(tools=[RoutedTool(name="http_request", score=1.0)],
                            filtered_reasons=[])


class FakeExecutor:
    def __init__(self, observation: dict | None = None):
        self.calls: list[dict] = []
        self.observation = observation or {
            "tool": "http_request", "ok": False, "summary": "403", "data": {"status": 403},
            "evidence_ids": [], "artifacts": [],
        }

    async def execute(self, frame, routed, tool_name, args, approved=None, available=None,
                      **_kwargs):
        self.calls.append({"tool": tool_name, "args": args})
        return dict(self.observation)


class FakeClient:
    """最小 backend 桩：只实现 step() 用到的接口 + V26 context 读写。"""

    def __init__(self, task_id: str = "t1"):
        self.task_id = task_id
        self.task = {"taskId": task_id, "target": "https://app.example",
                     "state": "running", "scope": {}}
        self.tree = {"hypotheses": [{"id": "h1", "claim": "根假设", "status": "open"}],
                     "attempts": [], "target": {}}
        self.appended: list[dict] = []
        self.state = {"steps": 0, "seconds_spent": 0, "tokens_spent": 0, "context": {}}

    async def get_task(self, task_id):
        return dict(self.task)

    async def get_events(self, task_id, since=0):
        return {"events": [dict(item) for item in self.appended]}

    async def get_tree(self, task_id):
        return json.loads(json.dumps(self.tree))

    async def append_event(self, task_id, event_type, payload):
        record = {"type": event_type, "payload": payload}
        self.appended.append(record)
        return {"seq": len(self.appended)}

    async def add_evidence(self, task_id, evidence_type, source, summary, payload=None):
        return {"id": "EV-1", "type": evidence_type, "source": source, "summary": summary}

    async def update_target_model(self, task_id, patch):
        return {"target": patch}

    async def add_hypothesis(self, task_id, claim, **kwargs):
        item = {"id": f"h{len(self.tree['hypotheses']) + 1}", "claim": claim, **kwargs}
        self.tree["hypotheses"].append(item)
        return item

    async def record_attempt(self, task_id, hypothesis_id, tool, fingerprint, status,
                             evidence_ids=None, args_hash=None, result_hash=None,
                             duplicate_of=None):
        self.tree["attempts"].append({"id": f"a{len(self.tree['attempts']) + 1}",
                                      "tool": tool, "status": status,
                                      "fingerprint": fingerprint})
        return {"duplicate": status == "duplicate",
                "attempt_id": f"a{len(self.tree['attempts'])}"}

    async def verify_hypothesis(self, *args, **kwargs):
        return {"id": "f1"}

    async def transition(self, task_id, to_state, **kwargs):
        self.task["state"] = to_state
        return {"state": to_state}

    async def get_context(self, task_id):
        return json.loads(json.dumps(self.state))

    async def put_context(self, task_id, *, context=None, **kwargs):
        if context is not None:
            self.state["context"] = json.loads(json.dumps(context))
        return json.loads(json.dumps(self.state))


def _runtime(client: FakeClient, llm: FakeLLM | None = None,
             executor: FakeExecutor | None = None) -> ReasoningRuntime:
    return ReasoningRuntime(reasoner=Reasoner(llm or FakeLLM()), router=FakeRouter(),
                            executor=executor or FakeExecutor(), client=client)


def test_step_records_action_and_next_payload_sees_it():
    client = FakeClient()
    llm = FakeLLM()
    runtime = _runtime(client, llm=llm)

    asyncio.run(runtime.step("t1", tool_args={"url": "https://app.example/api/users/1"}))

    stored = client.state["context"]["tried_actions"]
    assert len(stored) == 1
    assert stored[0]["action"] == "http_request GET https://app.example/api/users/1"
    assert stored[0]["result"] == "403"
    assert stored[0]["fingerprint"]

    # 第二步的 payload 里带上一行的历史动作（这是"动作记忆"真正的效果）
    asyncio.run(runtime.step("t1", tool_args={"url": "https://app.example/api/users/2"}))
    second_payload = llm.calls[-1]["payload"]
    assert second_payload["tried_actions"] == [
        "1. http_request GET https://app.example/api/users/1 → 403"
    ]


def test_duplicate_returns_closest_action_with_diff_and_hint():
    client = FakeClient()
    llm = FakeLLM()
    runtime = _runtime(client, llm=llm)
    args = {"url": "https://app.example/api/users/1", "method": "GET"}

    asyncio.run(runtime.step("t1", tool_args=dict(args)))
    # 同一动作再提一次：runtime 必须拒，并且说清跟哪一步重复、差在哪
    result = asyncio.run(runtime.step("t1", tool_args=dict(args)))

    assert result["duplicate"] is True
    assert result["observation"]["error"] == "duplicate fingerprint"
    note = result["observation"]["duplicate_of"]
    assert note["step"] == 1
    assert note["action"] == "http_request GET https://app.example/api/users/1"
    assert note["result"] == "403"
    assert note["diff"] == "参数完全一致（同一请求再发一次）"
    assert "第 1 步" in result["observation"]["hint"]

    events = [item for item in client.appended if item["type"] == "duplicate_attempt"]
    assert events and events[0]["payload"]["closest"]["step"] == 1
    # 重复也进记忆（repeats+1），下次提示会说"已重复"
    stored = client.state["context"]["tried_actions"]
    assert stored[0]["repeats"] == 1
