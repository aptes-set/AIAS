"""S2-03：reasoner + planner 都吃 ``recent_intents``，reasoner 产出 ``negative`` 负记忆。

这里断言的是**渲染结果**而不是字段存在：
* reasoner 的 payload / system prompt 里能查到 intent 的目标、摘要与结果；
* refuted/exhausted 的假设进 ``negative`` 且带 reason + source；
* recent_intents 为空时 payload 与 prompt 与改动前逐字一致（回归口径）；
* planner 的计划里不再出现 refuted/exhausted 的 intent，confirmed 的允许作为后续步骤；
* 同一输入两次 → 同一份 ``plan_hash``，且与 ``app/intent/planner.plan_hash`` 同语义；
* 非法输入给可读错误或安全忽略。
"""
from __future__ import annotations

import asyncio
import json

import pytest
from pydantic import Field

from reference.legacy import planner
from app.intent import planner as intent_planner
from app.runtime.models import TaskContext
from app.runtime.reasoner import (
    CAPABILITY_ORDER,
    NEGATIVE_NOTE,
    RECENT_INTENTS_NOTE,
    SYSTEM_PROMPT,
    Reasoner,
    build_negative,
    build_prompt_payload,
    guard_note,
    normalize_recent_intents,
    recent_intents_from_context,
)

REFUTED_INTENT = {
    "intent_id": "i-1",
    "goal": "尝试 /api/users?id=1 的越权读取",
    "result": "refuted",
    "summary": "两个身份拿到同一份响应（200/同样长度）",
    "reason": "两个身份响应一致，判据不成立",
}


class IntentContext(TaskContext):
    """带显式 ``recent_intents`` 的上下文。

    models.py 是红线文件，字段加在测试这一侧；reasoner 用 ``getattr`` 读取，
    所以生产里 TaskContext 长出同名字段时行为不变，没有该字段时走 session /
    recent_decisions 这两条活路径（下面各有用例覆盖）。
    """

    recent_intents: list = Field(default_factory=list)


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
            "claim": "目标存在可验证的授权边界问题",
            "required_capability": "recon.http",
            "next_action": f"采集第 {len(self.calls)} 组基线响应",
            "decision": "continue",
        }


def _ctx(**kwargs) -> IntentContext:
    kwargs.setdefault("task_id", "t-s2-03")
    kwargs.setdefault("target", "https://app.example/api/users/1")
    kwargs.setdefault("user_intent", "检查 /api/users?id=1 的越权读取")
    return IntentContext(**kwargs)


# --------------------------------------------------------------------------
# 1) reasoner：recent_intents 真的进了 prompt / 决策输入
# --------------------------------------------------------------------------


def test_reasoner_payload_renders_recent_intents_summary():
    context = _ctx(recent_intents=[REFUTED_INTENT])
    payload = build_prompt_payload(context)

    rendered = json.dumps(payload["recent_intents"], ensure_ascii=False)
    # 不是只存字段：目标 / 结果 / 摘要都要能在决策输入里查到
    assert "/api/users?id=1" in rendered
    assert "refuted" in rendered
    assert "两个身份拿到同一份响应" in rendered
    assert payload["recent_intents"][0]["intent_id"] == "i-1"
    assert payload["recent_intents"][0]["source"] == "recent_intents"


def test_reasoner_prompt_carries_intent_memory_and_negative_note():
    llm = FakeLLM()
    context = _ctx(recent_intents=[
        REFUTED_INTENT,
        {"intent_id": "i-2", "goal": "authz.idor 枚举 /api/orders",
         "result": "exhausted", "reason": "全部返回 404"},
        {"intent_id": "i-3", "goal": "检查 /login 的 JWT 校验",
         "result": "confirmed", "summary": "缺少 alg 校验"},
    ])
    asyncio.run(Reasoner(llm).decide(context))

    call = llm.calls[0]
    # system prompt 里出现"做过什么/别再重复"的约束段
    assert RECENT_INTENTS_NOTE.strip() in call["system"]
    assert NEGATIVE_NOTE.strip() in call["system"]
    # 决策输入（payload）里能查到每一条 intent 的摘要
    sent = json.dumps(call["payload"], ensure_ascii=False)
    assert "/api/users?id=1" in sent
    assert "/api/orders" in sent
    assert "/login 的 JWT 校验" in sent
    assert "缺少 alg 校验" in sent
    assert call["payload"]["negative"], "refuted/exhausted 必须落进负记忆段"
    assert guard_note(context) == llm.calls[0]["system"].replace(SYSTEM_PROMPT, "", 1)


def test_reasoner_negative_keeps_reason_and_source():
    context = _ctx(recent_intents=[REFUTED_INTENT])
    negative = build_prompt_payload(context)["negative"]

    first = negative[0]
    assert first["goal"] == REFUTED_INTENT["goal"]
    assert first["reason"] == REFUTED_INTENT["reason"]
    assert first["source"] == "recent_intents"
    # 没有理由的负结论也要给一句可读理由，不能留空
    fallback = build_negative(None, [{"intent_id": "i-9", "goal": "探测 /admin", "result": "exhausted"}])
    assert fallback and fallback[0]["reason"]


def test_reasoner_without_recent_intents_keeps_old_shape():
    plain = TaskContext(task_id="t-plain", target="https://app.example")
    payload = build_prompt_payload(plain)

    assert "recent_intents" not in payload
    assert "negative" not in payload
    assert guard_note(plain) == ""

    llm = FakeLLM()
    asyncio.run(Reasoner(llm).decide(plain))
    assert llm.calls[0]["system"] == SYSTEM_PROMPT


# --------------------------------------------------------------------------
# 2) reasoner：生产活路径（session 摘要 / recent_decisions / exhausted_summary）
# --------------------------------------------------------------------------


def test_reasoner_reads_memory_from_session_and_decisions():
    session_ctx = TaskContext(
        task_id="t-session", target="https://app.example",
        session={"recent_intents": [
            {"goal": "尝试 /admin 未授权访问", "result": "refuted", "reason": "403 稳定"},
        ]},
    )
    payload = build_prompt_payload(session_ctx)
    assert payload["recent_intents"][0]["source"] == "session.recent_intents"
    assert payload["negative"][0]["reason"] == "403 稳定"

    decision_ctx = TaskContext(
        task_id="t-decisions", target="https://app.example",
        recent_decisions=[{
            "frame_id": "f1", "next_action": "用同一身份读取 /api/orders/9",
            "decision": "blocked", "expected_result": "403",
        }],
    )
    derived = recent_intents_from_context(decision_ctx)
    assert derived and derived[0]["result"] == "exhausted"
    assert derived[0]["source"] == "recent_decisions"
    assert build_prompt_payload(decision_ctx)["negative"][0]["goal"] == "用同一身份读取 /api/orders/9"


def test_reasoner_negative_covers_exhausted_summary_and_frontier():
    context = TaskContext(
        task_id="t-exhausted", target="https://app.example",
        exhausted_summary=["/api/v1/export 目录不可枚举"],
        frontier=[{"id": "h7", "claim": "旧版接口存在 SQL 注入", "status": "exhausted"}],
    )
    negative = build_negative(context, [])

    sources = {item["source"] for item in negative}
    assert sources == {"exhausted_summary", "frontier"}
    assert all(item["reason"] for item in negative)


def test_reasoner_fallback_switches_away_from_refuted_capability():
    context = _ctx(
        user_intent="在搜索参数上做 SQL 注入测试",
        recent_intents=[{
            "intent_id": "i-sqli", "goal": "web.sqli 布尔/报错基线对照",
            "result": "refuted", "reason": "两种 payload 响应完全一致",
        }],
    )
    frame = Reasoner()._fallback(context)  # noqa: SLF001

    assert frame.required_capability != "web.sqli", "已证伪的 capability 不许再当默认方向"
    assert frame.required_capability in CAPABILITY_ORDER


# --------------------------------------------------------------------------
# 3) reasoner：N 的 env 覆盖与非法输入
# --------------------------------------------------------------------------


def test_recent_intents_limit_is_overridable_by_env(monkeypatch):
    intents = [
        {"intent_id": f"i-{index}", "goal": f"探测路径 /p{index}", "result": "refuted",
         "reason": f"路径 /p{index} 404"}
        for index in range(3)
    ]
    monkeypatch.setenv("AIAS_RECENT_INTENTS_LIMIT", "2")
    payload = build_prompt_payload(_ctx(recent_intents=intents))

    kept = [item["intent_id"] for item in payload["recent_intents"]]
    assert kept == ["i-1", "i-2"], "只保留最近 2 条"
    assert len(normalize_recent_intents(intents)) == 2


def test_invalid_recent_intents_raise_readably_or_are_ignored():
    with pytest.raises(TypeError) as excinfo:
        normalize_recent_intents("not-a-list", strict=True)
    assert "recent_intents 必须是 list" in str(excinfo.value)

    # 非 list：日安全忽略，payload 不变形
    class _Duck:
        task_id = "t-duck"
        target = "https://app.example"
        user_intent = ""
        scope: dict = {}
        tree_digest: dict = {}
        target_model: dict = {}
        frontier: list = []
        exhausted_summary: list = []
        evidence_digest: list = []
        recent_decisions: list = []
        budget: dict = {}
        session: dict = {}
        previous_next_action = ""
        read_only = False
        max_risk = "high"
        allowed_capabilities: list = []
        denied_domains: list = []
        stagnation: dict = {}
        projection: dict = {}
        critic_note: dict = {}
        disabled_tools: list = []
        recent_intents = "not-a-list"

    payload = build_prompt_payload(_Duck())
    assert "recent_intents" not in payload and "negative" not in payload

    # 元素缺字段：逐条安全忽略，只留能参与去重的记录
    records = normalize_recent_intents([{"note": "只有备注"}, "", {"intent_id": "i-ok", "goal": "g"}])
    assert [item["intent_id"] for item in records] == ["i-ok"]


# --------------------------------------------------------------------------
# 4) planner：计划去重 / confirmed 允许跟进 / plan_hash 确定性 / 非法输入
# --------------------------------------------------------------------------

CANDIDATES = [
    {"intent_id": "i-1", "goal": "尝试 /api/users?id=1 的越权读取"},
    {"intent_id": "i-2", "goal": "authz.idor 枚举 /api/orders"},
    {"intent_id": "i-3", "goal": "检查 /login 的 JWT 校验"},
]

MEMORY = [
    {"intent_id": "i-1", "goal": "尝试 /api/users?id=1 的越权读取",
     "result": "refuted", "reason": "两个身份响应一致"},
    {"intent_id": "i-2", "goal": "authz.idor 枚举 /api/orders",
     "result": "exhausted", "reason": "全部 404"},
]


def _plan_actions(plan: dict) -> list[str]:
    return [str(step.get("action") or "")
            for phase in plan.get("phases") or []
            for step in phase.get("steps") or []]


def test_planner_plan_drops_refuted_and_exhausted_intents():
    plan = planner.plan_from_intents(CANDIDATES, recent_intents=MEMORY)

    assert _plan_actions(plan) == ["检查 /login 的 JWT 校验"]
    rendered = json.dumps(plan["phases"], ensure_ascii=False)
    assert "/api/users?id=1" not in rendered
    assert "/api/orders" not in rendered
    assert plan["intent_memory_size"] == 2
    assert plan["blocked_intents"], "被排除的方向要留在计划里做审计，但不能排进步骤"


def test_planner_plan_keeps_confirmed_intent_as_followup():
    goal = "检查 /login 的 JWT 校验"
    candidates = [{"intent_id": "i-3", "goal": goal}]

    confirmed_plan = planner.plan_from_intents(
        candidates, recent_intents=[{"intent_id": "i-3", "goal": goal, "result": "confirmed"}],
    )
    steps = confirmed_plan["phases"][0]["steps"]
    assert [step["action"] for step in steps] == [goal]
    assert steps[0]["followup_of_confirmed"] == "i-3"

    refuted_plan = planner.plan_from_intents(
        candidates, recent_intents=[{"intent_id": "i-3", "goal": goal, "result": "refuted"}],
    )
    assert refuted_plan["phases"][0]["steps"] == [], "同样的 intent 一旦 refuted 就不再排进计划"


def test_planner_plan_hash_is_deterministic_and_matches_intent_planner():
    first = planner.plan_from_intents(CANDIDATES, recent_intents=MEMORY)
    second = planner.plan_from_intents(CANDIDATES, recent_intents=MEMORY)

    assert first["plan_hash"] == second["plan_hash"]
    assert planner.plan_hash(first) == first["plan_hash"]
    assert intent_planner.plan_hash(first) == first["plan_hash"], "plan_hash 语义必须与 intent 侧一致"
    changed = planner.plan_from_intents(CANDIDATES[:2], recent_intents=MEMORY)
    assert changed["plan_hash"] != first["plan_hash"]
    for key in ("mode", "summary", "phases", "tools", "stop_conditions", "checks",
                "budget", "plan_version", "plan_hash"):
        assert key in first


def test_planner_invalid_recent_intents_raise_readably_or_are_ignored():
    with pytest.raises(TypeError) as excinfo:
        planner.normalize_recent_intents(123, strict=True)
    assert "recent_intents 必须是 list" in str(excinfo.value)

    plan = planner.plan_from_intents(CANDIDATES, recent_intents="broken")
    assert plan["intent_memory_size"] == 0
    assert _plan_actions(plan) == [item["goal"] for item in CANDIDATES], "非法输入不能误删候选"

    records = planner.normalize_recent_intents([{"note": "x"}, {"goal": "", "id": ""}, "目标 A"])
    assert [item["goal"] for item in records] == ["目标 A"]


def test_planner_prompt_block_states_what_not_to_repeat():
    block = planner.recent_intents_block(planner.normalize_recent_intents(MEMORY))

    assert "已证伪/耗尽，除非有新证据不要重试" in block
    assert "/api/users?id=1" in block and "/api/orders" in block
    assert "结果=refuted" in block
    assert planner.recent_intents_block([]) == ""


def test_planner_tree_statuses_feed_the_same_intent_memory():
    tree = {"hypotheses": [
        {"id": "H1", "claim": "尝试 /api/users?id=1 的越权读取", "status": "open"},
        {"id": "H2", "claim": "authz.idor 枚举 /api/orders", "status": "exhausted", "failure_count": 3},
        {"id": "H3", "claim": "旧版导出接口存在 SQL 注入", "status": "rejected"},
    ]}
    memory = planner.intent_memory_from_tree(tree)

    assert {item["result"] for item in memory} == {"exhausted", "refuted"}
    assert all(item["reason"] for item in memory)

    candidates = [{"intent_id": h["id"], "goal": h["claim"]} for h in tree["hypotheses"]]
    plan = planner.plan_from_intents(candidates, recent_intents=memory)
    assert _plan_actions(plan) == ["尝试 /api/users?id=1 的越权读取"]
    blocked = set(plan["blocked_intents"])
    assert {"id:H2", "id:H3"} <= blocked
    assert {"authz.idor 枚举 /api/orders", "旧版导出接口存在 sql 注入"} <= blocked


# --------------------------------------------------------------------------
# 5) 端到端：run_agent 在建计划前就把 recent_intents 吃进去
# --------------------------------------------------------------------------


def test_run_agent_publishes_filtered_plan_from_recent_intents():
    async def _collect() -> list[dict]:
        events: list[dict] = []
        async for event in planner.run_agent(
            "https://app.example", "检查越权",
            resume_context={"recent_intents": MEMORY},
        ):
            events.append(event)
            if event.get("type") == "plan":
                break
        return events

    events = asyncio.run(_collect())
    plan_events = [event for event in events if event.get("type") == "plan"]
    assert plan_events, "有 intent 记忆时必须产出过滤后的计划"
    plan = plan_events[0]["plan"]
    assert plan_events[0]["recentIntents"] == 2
    assert plan["plan_hash"] == planner.plan_hash(plan)
    actions = _plan_actions(plan)
    assert actions, "假设树里未被证伪的假设仍应排进计划"
    assert all("/api/users?id=1" not in action and "/api/orders" not in action
               for action in actions), "已 refuted/exhausted 的 intent 不许出现在计划步骤里"
    assert plan_events[0]["blockedIntents"], "被排除的方向要随计划一起上报"


def test_run_agent_puts_plan_and_blocked_intents_into_llm_messages(monkeypatch):
    """最强的一条：记忆最终出现在**真的发给 LLM 的 messages** 里。"""

    class FakeChat:
        def __init__(self):
            self.messages = None

        async def chat_with_tools(self, messages, tools, tool_choice="auto"):
            self.messages = json.loads(json.dumps(messages, ensure_ascii=False, default=str))
            return {"content": "先确认越权边界", "tool_calls": [], "finish_reason": "stop"}

    fake = FakeChat()
    monkeypatch.setattr(planner, "llm", fake)

    async def _run_until_first_llm_call():
        async for _event in planner.run_agent(
            "https://app.example", "检查越权",
            resume_context={"recent_intents": MEMORY},
        ):
            if fake.messages is not None:
                break

    asyncio.run(_run_until_first_llm_call())
    assert fake.messages, "run_agent 必须真的调用 LLM"
    blob = json.dumps(fake.messages, ensure_ascii=False)

    # 1) intent 记忆段进了消息（做过什么、结果如何、别再排）
    assert "最近尝试过的 intent" in blob
    assert "已证伪/耗尽，除非有新证据不要重试" in blob
    assert "/api/users?id=1" in blob and "/api/orders" in blob
    # 2) 控制面约束里带的是**过滤后**的计划与已排除方向
    control = fake.messages[-1]["content"]
    assert "本轮计划（已按 recent_intents 去掉 refuted/exhausted 的方向）" in control
    assert "已排除方向：" in control and "/api/orders" in control
