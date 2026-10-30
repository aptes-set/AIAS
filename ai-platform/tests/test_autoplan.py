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
async def test_no_realizer_degrades_to_llm_hint(monkeypatch):
    # 12 个原语现在都有实现器；用 monkeypatch 模拟"实现器缺失"分支仍要降级为 LLM 提示
    import app.planner.autoplan as autoplan_mod

    monkeypatch.setattr(autoplan_mod, "realize", lambda *a, **k: None)
    advisor = LoopAdvisor({"predicate": "has_pivot", "args": {"network": "*"}})
    advisor.add_fact("can_exec_cmd", {"user": "www-data"})

    async def tool(name, args):
        return {"status": 200, "body": "x"}

    run = await run_chain(advisor, base_url="http://lab", tool_fn=tool)
    assert run.stopped_for == "no_realizer"


def test_realizers_cover_expected_primitives():
    assert has_realizer("http.read_file")
    assert has_realizer("cloud.metadata")
    assert has_realizer("cmd.exec")
    assert has_realizer("python.pickle")
    assert has_realizer("auth.session_forge")
    assert has_realizer("upload.write")
    assert has_realizer("http.write_file")
    # A7-5：靶场可验证的四个新实现器
    assert has_realizer("ssrf.fetch")
    assert has_realizer("ssti.eval")
    assert has_realizer("deser.php")
    assert has_realizer("deser.java")
    # 凭据经纪（工具层解析，明文不出平台）
    assert has_realizer("credential.use")
    # 黑盒 pivot（应用层 relay；raw 隧道仍属 P5）
    assert has_realizer("pivot.blackbox")


def test_all_primitives_have_realizers():
    """A7-5 收口：12 个原语全部有实现器（不再依赖 LLM 提示兜底）。"""
    from app.catalog import PRIMITIVE_IDS
    from app.planner.realize import REALIZERS

    assert set(PRIMITIVE_IDS) <= set(REALIZERS)
    assert "python.pickle" in REALIZERS  # gadget 节点也走实现器


def test_new_realizers_have_control_and_signal():
    facts = []
    for primitive in ("ssrf.fetch", "ssti.eval", "deser.php", "deser.java"):
        plan = realize(primitive, facts, "http://sx-lab-web:8080")
        assert plan is not None, primitive
        assert plan.tool == "http_request", primitive
        assert plan.signal and plan.signal.get("pattern"), primitive
        assert plan.args and plan.control_args, primitive
        assert plan.args != plan.control_args, primitive
        assert plan.bind, primitive


# ---------------------------------------------------------------- 链 2：反序列化 → RCE

@pytest.mark.asyncio
async def test_chain2_deser_to_rce_with_triad():
    advisor = LoopAdvisor({"predicate": "can_exec_cmd", "args": {"user": "*"}})
    advisor.add_fact("can_deserialize", {"ecosystem": "python"})

    async def tool(name, args):
        # probe 的 pickle 载荷里有 eval；对照只是普通字符串
        import base64

        raw = base64.b64decode(args.get("body") or "")
        if b"eval" in raw:
            return {"status": 200, "body": '{"ok": true, "result": "42"}'}
        return {"status": 200, "body": '{"ok": true, "result": "benign-control"}'}

    run = await run_chain(advisor, base_url="http://lab", tool_fn=tool, max_steps=2)
    assert run.finished is True
    assert [s.primitive for s in run.steps] == ["python.pickle"]
    assert run.steps[0].ok is True
    assert run.steps[0].probe["matched"] is True
    assert run.steps[0].control["matched"] is False
    assert any(f["predicate"] == "can_exec_cmd" and not f["negated"] for f in run.facts)


# ---------------------------------------------------------------- 断点续跑

@pytest.mark.asyncio
async def test_breakpoint_snapshot_can_resume():
    from app.planner.loop import LoopAdvisor as Advisor

    advisor = _advisor_chain3()

    async def tool(name, args):
        return {"status": 200, "body": "x"}

    paused = await run_chain(advisor, base_url="http://lab", tool_fn=tool,
                             breakpoint_mode=BREAK_HIGH, approved=set())
    assert paused.stopped_for == "breakpoint"
    snapshot = paused.snapshot
    assert snapshot and snapshot["facts"]

    # 用快照恢复：事实与剪枝集合都在，可以直接继续
    resumed = Advisor.restore(snapshot)
    assert len(resumed.store) == len(advisor.store)
    assert resumed.goal == advisor.goal

    async def tool_ok(name, args):
        if "security-credentials" in str(args):
            return {"status": 200, "body": '{"AccessKeyId":"A"}'}
        return {"status": 200, "body": "nope"}

    done = await run_chain(resumed, base_url="http://lab", tool_fn=tool_ok,
                           breakpoint_mode=BREAK_HIGH,
                           approved={"cloud.metadata"})
    assert done.finished is True


@pytest.mark.asyncio
async def test_failed_primitives_survive_snapshot():
    advisor = _advisor_chain3()

    async def tool(name, args):
        return {"status": 500, "body": "boom"}

    run = await run_chain(advisor, base_url="http://lab", tool_fn=tool, max_steps=1)
    snap = run.snapshot
    assert "cloud.metadata" in snap["failed_primitives"]
    restored = LoopAdvisor.restore(snap)
    assert "cloud.metadata" in restored.failed_primitives


def test_realize_builds_control_args():
    from app.planner.graph import Fact

    plan = realize("http.read_file", [Fact.of("has_secret", kind="db")], "http://lab")
    assert plan.tool == "http_request"
    assert "name=secret.txt" in plan.args["url"]
    assert plan.args["url"] != plan.control_args["url"]
    assert plan.signal["kind"] == "body_regex"


# ---------------------------------------------------------------- 上传（需要先登录）

@pytest.mark.asyncio
async def test_upload_prelude_login_then_upload():
    advisor = LoopAdvisor({"predicate": "can_upload", "args": {"dir": "*"}})
    advisor.add_fact("can_control_input", {"where": "/upload", "kind": "file"})

    calls = []

    async def tool(name, args):
        url = str(args.get("url", ""))
        calls.append(url)
        if url.endswith("/login"):
            return {"status": 200, "set_cookies": ["sid=abc123; Path=/"],
                    "body": '{"ok": true}'}
        if url.endswith("/upload?name=probe.txt"):
            return {"status": 200, "body": '{"ok": true, "url": "/uploads/probe.txt"}'}
        if url.endswith("/uploads/probe.txt"):
            return {"status": 200, "body": "SXLAB_UPLOAD_PROBE"}
        return {"status": 404, "body": '{"error": "no such upload"}'}

    run = await run_chain(advisor, base_url="http://lab", tool_fn=tool, max_steps=2)
    assert run.steps and run.steps[0].ok is True
    assert run.steps[0].rule == "signal_without_control"
    assert any("login" in u for u in calls), "应当先登录"
    assert any("/upload?" in u for u in calls), "应当先上传"
    # 对照是"回读不存在的文件" -> 404 未命中
    assert run.steps[0].control["status"] == 404


@pytest.mark.asyncio
async def test_upload_prelude_failure_is_reported():
    advisor = LoopAdvisor({"predicate": "can_upload", "args": {"dir": "*"}})
    advisor.add_fact("can_control_input", {"where": "/upload", "kind": "file"})

    async def tool(name, args):
        raise RuntimeError("backend down")

    run = await run_chain(advisor, base_url="http://lab", tool_fn=tool, max_steps=1)
    assert run.steps[0].ok is False
    # 前置调用出错必须显式报出来，而不是静默继续
    assert "prelude_failed" in (run.steps[0].error or "")


def test_substitute_replaces_placeholders():
    from app.planner.autoplan import _substitute

    out = _substitute({"headers": {"Cookie": "sid={{sid}}"}, "n": 1}, {"sid": "abc"})
    assert out["headers"]["Cookie"] == "sid=abc"
    assert out["n"] == 1
