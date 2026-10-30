"""自动执行链测试（P3 第三波）：三元组 / 断点 / 失败剪枝 / 无实现器降级。

用假工具（fake tool_fn）验证逻辑，不依赖网络；真实靶场验证另有脚本。
"""
from __future__ import annotations

import pytest

from app.planner.autoplan import (
    BREAK_EVERY,
    BREAK_HIGH,
    BREAK_NONE,
    run_chain,
)
from app.planner.loop import LoopAdvisor
from app.planner.realize import has_realizer, realize


def _advisor_chain3() -> LoopAdvisor:
    """SSRF → 云元数据：前置事实齐备。"""
    advisor = LoopAdvisor({"predicate": "has_credential",
                           "args": {"principal": "*", "kind": "cloud"}})
    advisor.add_fact("can_control_input", {"where": "/api/fetch", "kind": "url"})
    advisor.add_fact("can_ssrf", {"host_port": "169.254.169.254"})
    return advisor


@pytest.mark.asyncio
async def test_chain3_completes_with_triad_evidence():
    advisor = _advisor_chain3()
    calls = {"n": 0}

    async def tool(name, args):
        calls["n"] += 1
        if "security-credentials" in str(args):
            return {"status": 200, "body": '{"AccessKeyId":"FAKE-AKIA","SecretAccessKey":"x"}'}
        return {"status": 200, "body": "not found"}

    run = await run_chain(advisor, base_url="http://lab", tool_fn=tool)
    assert run.finished is True
    assert len(run.steps) == 1
    step = run.steps[0]
    assert step.ok is True
    assert step.rule == "signal_without_control"
    assert step.probe["matched"] is True
    assert step.control["matched"] is False     # 对照没命中，才算成立
    # probe + control 两次调用
    assert calls["n"] == 2
    # 事实落库：拿到了云元数据 + 凭据
    preds = {f["predicate"] for f in run.facts}
    assert "can_cloud_metadata" in preds
    assert "has_credential" in preds


@pytest.mark.asyncio
async def test_step_without_signal_is_not_confirmed():
    advisor = _advisor_chain3()

    async def tool(name, args):
        return {"status": 200, "body": "nothing useful"}

    run = await run_chain(advisor, base_url="http://lab", tool_fn=tool, max_steps=1)
    assert run.finished is False
    assert run.steps[0].ok is False
    assert run.steps[0].rule == "no_signal"


@pytest.mark.asyncio
async def test_control_also_matching_means_false_positive():
    advisor = _advisor_chain3()

    async def tool(name, args):
        # 对照也命中 → 说明这个"信号"没有区分度，不能算成立
        return {"status": 200, "body": '{"AccessKeyId":"X"}'}

    run = await run_chain(advisor, base_url="http://lab", tool_fn=tool, max_steps=1)
    assert run.steps[0].ok is False
    assert run.steps[0].rule == "control_also_matched"


@pytest.mark.asyncio
async def test_failure_prunes_and_does_not_retry_forever():
    advisor = _advisor_chain3()

    async def tool(name, args):
        return {"status": 500, "body": "boom"}

    run = await run_chain(advisor, base_url="http://lab", tool_fn=tool, max_steps=2)
    assert run.finished is False
    assert "cloud.metadata" in advisor.failed_primitives
    assert run.stopped_for in ("no_plan", "limit")
    # 同一个原语不应被重复执行两次
    assert len([s for s in run.steps if s.primitive == "cloud.metadata"]) == 1


@pytest.mark.asyncio
async def test_breakpoint_stops_before_execution():
    advisor = _advisor_chain3()
    calls = {"n": 0}

    async def tool(name, args):
        calls["n"] += 1
        return {"status": 200, "body": "x"}

    run = await run_chain(advisor, base_url="http://lab", tool_fn=tool,
                          breakpoint_mode=BREAK_HIGH, approved=set())
    assert run.stopped_for == "breakpoint"
    assert run.steps == []
    assert calls["n"] == 0, "断点必须发生在执行之前"
    assert run.next_action["primitive"] == "cloud.metadata"


@pytest.mark.asyncio
async def test_breakpoint_passes_when_preapproved():
    advisor = _advisor_chain3()

    async def tool(name, args):
        # 只有 probe（元数据地址）命中；control（不可达地址）不命中
        if "security-credentials" in str(args):
            return {"status": 200, "body": '{"AccessKeyId":"A"}'}
        return {"status": 200, "body": "connect failed"}

    run = await run_chain(advisor, base_url="http://lab", tool_fn=tool,
                          breakpoint_mode=BREAK_HIGH, approved={"cloud.metadata"})
    assert run.steps and run.steps[0].ok is True
    assert run.finished is True


@pytest.mark.asyncio
async def test_every_step_breakpoint_mode():
    advisor = _advisor_chain3()

    async def tool(name, args):
        return {"status": 200, "body": "x"}

    run = await run_chain(advisor, base_url="http://lab", tool_fn=tool,
                          breakpoint_mode=BREAK_EVERY, approved=set())
    assert run.stopped_for == "breakpoint"


@pytest.mark.asyncio
async def test_missing_goal_stops_cleanly():
    advisor = LoopAdvisor()

    async def tool(name, args):
        return {"status": 200, "body": "x"}

    run = await run_chain(advisor, base_url="http://lab", tool_fn=tool)
    assert run.stopped_for == "no_plan"
    assert run.steps == []


@pytest.mark.asyncio
async def test_no_realizer_degrades_to_llm_hint():
    advisor = LoopAdvisor({"predicate": "has_session", "args": {"role": "admin"}})
    advisor.add_fact("can_read_file", {"path": "/a"})
    advisor.add_fact("has_secret", {"kind": "jwt_secret"})

    async def tool(name, args):
        return {"status": 200, "body": "x"}

    run = await run_chain(advisor, base_url="http://lab", tool_fn=tool)
    # auth.session_forge 没有实现器 → 停下来交给 LLM，而不是硬编码
    assert run.stopped_for == "no_realizer"


def test_realizers_cover_expected_primitives():
    assert has_realizer("http.read_file")
    assert has_realizer("cloud.metadata")
    assert has_realizer("cmd.exec")
    assert not has_realizer("auth.session_forge")


def test_realize_builds_control_args():
    from app.planner.graph import Fact

    plan = realize("http.read_file", [Fact.of("has_secret", kind="db")], "http://lab")
    assert plan.tool == "http_request"
    assert "name=secret.txt" in plan.args["url"]
    assert plan.args["url"] != plan.control_args["url"]
    assert plan.signal["kind"] == "body_regex"
