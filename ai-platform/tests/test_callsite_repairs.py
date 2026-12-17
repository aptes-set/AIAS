"""CALL-SITE 修复回归：任务意图、目标注入、内核上下文、工具同一事实源。"""
from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.kernel import registry, hooks  # noqa: E402
from app.kernel.catalog import reset_sources  # noqa: E402
from app.kernel.invoke import invoke_tool  # noqa: E402
from app.kernel.policy import Decision, Policy  # noqa: E402
from app.kernel.types import InvocationContext, ToolSpec  # noqa: E402
from app.runtime.executor import Executor  # noqa: E402
from app.runtime.models import DecisionFrame  # noqa: E402
from app.runtime.models import RoutedTool  # noqa: E402
from app.runtime.tool_custom import register_custom_tool, unregister_custom_tool  # noqa: E402
from app.runtime.tool_router import ToolRouter  # noqa: E402
from app.runtime.tool_usage import reset_usage, tool_usage_rows, tool_usage_stats  # noqa: E402


@pytest.fixture(autouse=True)
def _clean_tool_state():
    from app.runtime import tool_custom, tool_usage

    tool_custom.reset_registry()
    tool_usage.reset_usage()
    reset_sources()
    hooks.reset_stats()
    try:
        yield
    finally:
        tool_custom.reset_registry()
        tool_usage.reset_usage()
        reset_sources()
        hooks.reset_stats()


def _frame(task_id: str = "t1") -> DecisionFrame:
    return DecisionFrame(
        task_id=task_id,
        current_hypothesis="H1",
        claim="probe",
        required_capability="code.exec",
        next_action="run a probe",
    )


# ---------------------------------------------------------------- task userIntent

class _IntentClient:
    """worker.list_tasks 返回带真实 userIntent 的任务。"""

    async def list_tasks(self, state: str, limit: int = 50):
        if state != "running":
            return []
        return [{"taskId": "t1", "mode": "recon", "state": state,
                 "userIntent": "检查 /orders/7 的越权读取"}]

    async def get_task_ai_config(self, task_id: str):
        return {"configured": False}

    async def get_context(self, task_id: str):
        return {"steps": 0, "seconds_spent": 0, "tokens_spent": 0, "context": {}}

    async def put_context(self, task_id: str, **kwargs):
        return {"ok": True}

    async def append_event(self, task_id: str, event_type: str, payload):
        return {"type": event_type}

    async def transition(self, task_id: str, to_state: str, **kwargs):
        return {"taskId": task_id, "state": to_state}

    async def finalize(self, task_id: str, **kwargs):
        return {"taskId": task_id}


@pytest.mark.parametrize("fanout", ["0", "1"])
def test_worker_uses_task_user_intent_over_default(monkeypatch, tmp_path, fanout):
    from test_fanout_worker import _KwRuntime, _three_intents, _worker

    monkeypatch.setenv("AIAS_ENGINE_TICK", "0")
    monkeypatch.setenv("AIAS_RUNTIME_MAX_CONCURRENT_TASKS", "1")
    monkeypatch.setenv("AIAS_FANOUT", fanout)
    monkeypatch.setenv("AIAS_FANOUT_CONCURRENCY", "1")
    monkeypatch.setenv("RUNTIME_USER_INTENT", "GLOBAL-DEFAULT")
    client = _IntentClient()
    runtime = _KwRuntime(graph=_three_intents("t1"))
    worker = _worker(client, runtime, monkeypatch, tmp_path)

    asyncio.run(worker._tick_tasks())

    calls = runtime.many_calls or runtime.step_calls
    assert calls, "这一轮必须真的有调度调用"
    assert calls[0]["user_intent"] == "检查 /orders/7 的越权读取"


def test_worker_reads_legacy_scope_user_intent(monkeypatch, tmp_path):
    from test_fanout_worker import _KwRuntime, _three_intents, _worker

    class _ScopeClient(_IntentClient):
        async def list_tasks(self, state: str, limit: int = 50):
            if state != "running":
                return []
            return [{"taskId": "t1", "mode": "recon", "state": state,
                     "scope": {"user_intent": "只检查 /api 的鉴权"}}]

    monkeypatch.setenv("AIAS_ENGINE_TICK", "0")
    monkeypatch.setenv("AIAS_RUNTIME_MAX_CONCURRENT_TASKS", "1")
    monkeypatch.setenv("AIAS_FANOUT", "0")
    monkeypatch.setenv("AIAS_FANOUT_CONCURRENCY", "1")
    monkeypatch.delenv("RUNTIME_USER_INTENT", raising=False)
    runtime = _KwRuntime(graph=_three_intents("t1"))
    worker = _worker(_ScopeClient(), runtime, monkeypatch, tmp_path)
    asyncio.run(worker._tick_tasks())
    assert runtime.step_calls[0]["user_intent"] == "只检查 /api 的鉴权"


# ---------------------------------------------------------------- goals injection

def test_task_goal_store_renders_open_goals_and_reloads(tmp_path, monkeypatch):
    from app.runtime.runtime_settings import RuntimeSettings, set_runtime_settings
    from app.runtime.task_goals import TaskGoalStore, get_task_goal_store, set_task_goal_store

    store = TaskGoalStore(path=tmp_path / "goals.json", clock=lambda: 100.0)
    reader = TaskGoalStore(path=tmp_path / "goals.json")
    old_store = set_task_goal_store(store)
    old_settings = set_runtime_settings(RuntimeSettings())
    try:
        store.add_goal("t-goal", "验证订单越权", status="open")
        store.add_goal("t-goal", "已经完成的目标", status="done")
        store.add_goal("t-goal", "放弃的目标", status="abandoned")
        block = get_task_goal_store().render_for_task("t-goal")
        assert "验证订单越权" in block
        assert "已经完成的目标" not in block and "放弃的目标" not in block
        assert "不构成授权" in block

        # API 写、worker 另一进程读：mtime 刷新后能看到新目标。
        store.add_goal("t-goal", "跨进程新增目标", status="open")
        assert "跨进程新增目标" in reader.render_for_task("t-goal")

        from app.runtime.runtime_settings import get_runtime_settings
        get_runtime_settings().update({"goals_inject_worker": False})
        assert get_task_goal_store().render_for_task("t-goal") == ""
        get_runtime_settings().update({"goals_inject_worker": True})

        for index in range(12):
            store.add_goal("t-many", f"目标-{index}", status="open")
        block = store.render_for_task("t-many")
        assert len(block.splitlines()) == 9  # 标题 + 最多 8 条
        assert len(block) <= 1400
    finally:
        set_task_goal_store(old_store)
        set_runtime_settings(old_settings)


def test_reasoner_injects_open_goals_only(tmp_path):
    import app.runtime.reasoner as reasoner_mod
    from app.runtime.reasoner import Reasoner
    from app.runtime.runtime_settings import RuntimeSettings, set_runtime_settings
    from app.runtime.task_goals import TaskGoalStore, set_task_goal_store

    store = TaskGoalStore(path=tmp_path / "goals.json", clock=lambda: 100.0)
    store.add_goal("t-reason", "确认 IDOR 的证据链", status="open")
    store.add_goal("t-reason", "不要注入这个已完成目标", status="done")
    old_store = set_task_goal_store(store)
    old_settings = set_runtime_settings(RuntimeSettings())
    captured: list[str] = []

    class _Llm:
        available = True
        last_usage = {}

        async def chat_json(self, system_prompt, _payload):
            captured.append(system_prompt)
            return {
                "task_id": "t-reason", "current_hypothesis": "H1",
                "claim": "ok", "required_capability": "recon.http",
                "next_action": "GET /", "decision": "continue",
            }

    class _Ctx:
        task_id = "t-reason"
        previous_next_action = None

    old_payload = reasoner_mod.build_prompt_payload
    old_guard = reasoner_mod.guard_note
    reasoner_mod.build_prompt_payload = lambda _ctx: {}
    reasoner_mod.guard_note = lambda _ctx: ""
    try:
        frame = asyncio.run(Reasoner(_Llm())._from_provider(_Ctx()))  # noqa: SLF001
        assert frame is not None
        assert "确认 IDOR 的证据链" in captured[0]
        assert "不要注入这个已完成目标" not in captured[0]
        assert "【任务目标】" in captured[0]
    finally:
        reasoner_mod.build_prompt_payload = old_payload
        reasoner_mod.guard_note = old_guard
        set_task_goal_store(old_store)
        set_runtime_settings(old_settings)


# ---------------------------------------------------------------- kernel context / custom

def _register_marker_tool(tmp_path):
    name = "custom_callsite_marker"
    marker = tmp_path / "marker.txt"
    code = ("from pathlib import Path; "
            f"Path({str(marker)!r}).write_text('ran', encoding='utf-8')")
    result = register_custom_tool({
        "name": name, "kind": "command",
        "exec": {"command": [sys.executable, "-c", code]},
    })
    assert result["ok"] is True, result
    return name, marker


def test_runtime_executor_passes_read_only_to_kernel_and_blocks_custom(monkeypatch, tmp_path):
    for flag in ("KERNEL_SCOPE_ENABLED", "KERNEL_APPROVAL_ENABLED",
                 "KERNEL_BUDGET_ENABLED", "KERNEL_EGRESS_ENABLED"):
        monkeypatch.delenv(flag, raising=False)
    name, marker = _register_marker_tool(tmp_path)
    frame = _frame()
    routed = [RoutedTool(name=name, score=1.0, risk="high", side_effects="exec")]

    blocked = asyncio.run(Executor().execute(frame, routed, name, {}, read_only=True))
    assert blocked.get("blocked") is True
    assert blocked.get("rule") == "roe.read_only"
    assert blocked.get("ok") is False
    assert marker.exists() is False

    ran = asyncio.run(Executor().execute(frame, routed, name, {}, read_only=False))
    assert ran.get("ok") is True, ran
    assert marker.exists() is True


def test_custom_tool_is_resolvable_by_kernel_and_routed_without_registry_pollution(tmp_path):
    registered = register_custom_tool({
        "name": "custom_callsite_router",
        "kind": "command",
        "exec": {"command": [sys.executable, "-c", "print('ok')"]},
    })
    assert registered["ok"] is True
    assert "custom_callsite_router" not in registry.registered_names()

    router = ToolRouter()
    names = {m["name"] for m in router.manifests()}
    assert "custom_callsite_router" in names
    unregister_custom_tool("custom_callsite_router")
    names_after = {m["name"] for m in router.manifests()}
    assert "custom_callsite_router" not in names_after, "同一 Router 实例必须看到注销"


# ---------------------------------------------------------------- usage

def test_kernel_meters_success_and_failure_once():
    async def _ok(args):
        return {"ok": True, "summary": "ok"}

    async def _boom(args):
        raise ValueError("boom")

    registry.register(ToolSpec("_callsite_ok", _ok))
    registry.register(ToolSpec("_callsite_boom", _boom))
    try:
        asyncio.run(invoke_tool("_callsite_ok", {}, InvocationContext(task_id="T-usage")))
        asyncio.run(invoke_tool("_callsite_boom", {}, InvocationContext(task_id="T-usage")))
    finally:
        registry.unregister("_callsite_ok")
        registry.unregister("_callsite_boom")
    ok_stats = tool_usage_stats("_callsite_ok")
    bad_stats = tool_usage_stats("_callsite_boom")
    assert ok_stats["calls"] == 1 and ok_stats["ok"] == 1
    assert bad_stats["calls"] == 1 and bad_stats["failed"] == 1
    assert tool_usage_rows(tool="_callsite_ok")[0]["task_id"] == "T-usage"


def test_policy_block_is_not_metered():
    class _Deny(Policy):
        name = "test_deny"

        @property
        def enabled(self) -> bool:
            return True

        async def check(self, inv):
            return Decision.deny("test.deny", "denied")

    register_custom_tool({
        "name": "custom_callsite_blocked",
        "kind": "command",
        "exec": {"command": [sys.executable, "-c", "print('never')"]},
    })
    out = asyncio.run(invoke_tool("custom_callsite_blocked", {}, policies=[_Deny()]))
    assert out.get("blocked") is True
    assert tool_usage_stats("custom_callsite_blocked")["calls"] == 0


def test_custom_tool_through_kernel_gets_one_usage_and_visible_output():
    register_custom_tool({
        "name": "custom_callsite_echo",
        "kind": "command",
        "exec": {"command": [sys.executable, "-c", "print('kernel-visible')"]},
    })
    out = asyncio.run(invoke_tool(
        "custom_callsite_echo", {}, InvocationContext(task_id="T-custom"),
    ))
    assert out["ok"] is True
    assert "kernel-visible" in out["output"]
    stats = tool_usage_stats("custom_callsite_echo")
    assert stats["calls"] == 1 and stats["by_task"]["T-custom"]["calls"] == 1


# ---------------------------------------------------------------- MCP / Skill

def _write_mcp_catalog(tmp_path: Path) -> Path:
    path = tmp_path / "mcp_builtin.json"
    path.write_text(json.dumps({
        "version": 1, "transport": "stdio", "servers": [{
            "name": "fsmock", "title": "fake", "description": "fake MCP",
            "command": [sys.executable, "-c", "pass"],
            "enabled": False, "read_only": True, "target": str(tmp_path),
            "allow": ["read_demo", "write_demo", "not_cached"],
            "read_only_tools": ["read_demo"], "deny": [],
            "env": {"AIAS_MCP_SERVER": "fsmock"}, "timeout": 5,
        }],
    }), encoding="utf-8")
    return path


def test_mcp_discovered_tool_routes_and_executes_with_gate(tmp_path, monkeypatch):
    from app.mcp import client as mcp_client
    from app.mcp import state as mcp_state
    from app.mcp.discover import MCPToolCache, set_tool_cache
    from app.runtime.tool_sources import mcp_public_name

    catalog_path = _write_mcp_catalog(tmp_path)
    state_path = tmp_path / "mcp_state.json"
    monkeypatch.setenv("MCP_BUILTIN_CONFIG", str(catalog_path))
    monkeypatch.setenv("MCP_USER_STATE", str(state_path))
    mcp_state.enable("fsmock")
    cache = MCPToolCache(path=tmp_path / "mcp_cache.json")
    cache.put("fsmock", ok=True, tools=[
        {"name": "read_demo", "description": "read demo", "input_schema": {}},
        {"name": "write_demo", "description": "write demo", "input_schema": {}},
        {"name": "other_bad", "description": "not allowed", "input_schema": {}},
    ], fetched_at=time.time())
    old_cache = set_tool_cache(cache)
    calls: list[tuple[str, str, dict]] = []

    class _FakeClient:
        def __init__(self, command, *, env=None, timeout=10.0, cwd=None, server=""):
            self.server = server

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def initialize(self):
            return {}

        def call_tool(self, name, arguments=None):
            calls.append((self.server, name, dict(arguments or {})))
            return {"isError": False, "content": [{"type": "text", "text": "mcp-ok"}]}

    monkeypatch.setattr(mcp_client, "StdioMcpClient", _FakeClient)
    try:
        reset_sources()
        names = {m["name"]: m for m in ToolRouter().manifests()}
        public = mcp_public_name("fsmock", "read_demo")
        assert public in names
        assert names[public]["mcp_server"] == "fsmock"
        assert mcp_public_name("fsmock", "write_demo") not in names, "危险名必须被 ToolPolicy 挡在清单外"
        assert mcp_public_name("fsmock", "other_bad") not in names, "不在 allow 的工具必须不可见"

        out = asyncio.run(invoke_tool(public, {"q": "x"}, InvocationContext(task_id="T-mcp")))
        assert out["ok"] is True and "mcp-ok" in out["summary"]
        assert calls == [("fsmock", "read_demo", {"q": "x"})]
        usage = tool_usage_stats(public)
        assert usage["calls"] == 1 and usage["by_task"]["T-mcp"]["calls"] == 1

        mcp_state.disable("fsmock")
        assert mcp_public_name("fsmock", "read_demo") not in {
            m["name"] for m in ToolRouter().manifests()}
        reset_sources()
    finally:
        set_tool_cache(old_cache)
        reset_sources()


def test_skill_read_is_a_visible_read_only_tool_with_usage(tmp_path):
    from app.skillpkg import skill_service as skill_mod
    from app.skillpkg.skill_usage import MemorySkillUsageStore

    root = tmp_path / "skills"
    skill_dir = root / "demo-skill"
    skill_dir.mkdir(parents=True)
    skill_text = (
        "---\nname: demo-skill\nversion: 1.0.0\nentry: SKILL.md\n"
        "permissions: [fs:read]\ndescription: demo instructions\n---\n\n"
        "# Demo\nALPHA-CONTENT " + ("x" * 80) + "\n"
    )
    (skill_dir / "SKILL.md").write_text(skill_text, encoding="utf-8")
    content_offset = skill_text.index("ALPHA-CONTENT")
    old_service = skill_mod._SERVICE
    service = skill_mod.configure(root=root, usage_store=MemorySkillUsageStore())
    try:
        reset_sources()
        router = ToolRouter()
        manifests = {m["name"]: m for m in router.manifests()}
        assert "skill_read" in manifests
        assert "demo-skill" in manifests["skill_read"]["description"]
        assert manifests["skill_read"]["side_effects"] == "read"

        out = asyncio.run(invoke_tool("skill_read", {"skill": "demo-skill",
                                                     "offset": content_offset, "limit": 20},
                                      InvocationContext(task_id="T-skill")))
        assert out["ok"] is True
        assert out["skill"] == "demo-skill"
        assert "ALPHA-CONTENT" in out["body_preview"]
        assert len(out["body_preview"]) == 20
        assert out["next_offset"] == content_offset + 20
        assert service.usage_summary(limit=5)["total_calls"] == 1

        service.set_visibility("demo-skill", False)
        # AI-first: the tool remains visible/callable; hiding a skill package
        # returns a normal tool error to the AI instead of hiding the tool.
        assert "skill_read" in {m["name"] for m in ToolRouter().manifests()}
        denied = asyncio.run(invoke_tool("skill_read", {"skill": "demo-skill"}))
        assert denied.get("ok") is False
        assert denied.get("error") == "skill_hidden"
    finally:
        skill_mod.reset_service()
        skill_mod._SERVICE = old_service
        reset_sources()


# ---------------------------------------------------------------- shared asset view in prompt / lineage

def _with_asset_graph():
    from app.runtime.asset_graph import AssetGraph
    from app.runtime.asset_service import set_asset_graph

    graph = AssetGraph()
    old = set_asset_graph(graph)
    return graph, old


def test_task_context_and_reasoner_payload_include_shared_asset_summary():
    from app.runtime.asset_service import set_asset_graph
    from app.runtime.reasoner import build_prompt_payload
    from app.runtime.service import ReasoningRuntime
    from app.runtime.task_identity import task_graph_key

    task_id = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    graph, old = _with_asset_graph()
    try:
        graph.upsert_endpoint("https://app.example/api/orders/7", "GET",
                              task_id=task_graph_key(task_id), src={"tool": "traffic"})
        ctx = ReasoningRuntime._build_context(
            {"taskId": task_id, "target": "https://app.example", "scope": {}},
            [], user_intent="check orders", budget={}, read_only=False, max_risk="high",
        )
        assert ctx.asset_digest["asset_count"] >= 1
        assert any("app.example" in str(a) for a in ctx.asset_digest["assets"])
        payload = build_prompt_payload(ctx)
        assert "asset_digest" in payload
        assert "app.example" in str(payload["asset_digest"])
    finally:
        set_asset_graph(old)


def test_exploration_lineage_gets_asset_anchor_when_asset_matches():
    from test_wiring_service import FakeClient, _runtime

    from app.runtime.asset_service import set_asset_graph
    from app.runtime.task_identity import task_graph_key

    task_id = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    graph, old = _with_asset_graph()
    try:
        graph.upsert_endpoint("https://app.example/api/orders/7", "GET",
                              task_id=task_graph_key(task_id), src={"tool": "traffic"})
        client = FakeClient(task_id=task_id)
        runtime = _runtime(
            client,
            observation={
                "tool": "http_request", "ok": True, "summary": "SQLi confirmed",
                "data": {"url": "https://app.example/api/orders/7"}, "verified": True,
                "evidence_ids": [], "artifacts": [],
                "verification": {"title": "SQL injection", "severity": "high"},
            },
        )
        result = asyncio.run(runtime.step(task_id))
        assert result["exploration"]["asset_node_ids"], "matching task asset must be anchored"
        exploration = runtime._exploration_graphs[task_id]
        finding_id = result["exploration"]["finding_node_ids"][0]
        lineage = exploration.finding_lineage(finding_id)
        assert lineage.asset_ids
        assert lineage.complete is True
    finally:
        set_asset_graph(old)


def test_task_asset_bindings_reach_decision_context(tmp_path):
    from app.runtime.asset_service import set_asset_graph
    from app.runtime.service import ReasoningRuntime
    from app.runtime.task_assets import TaskAssetStore, set_task_asset_store

    task_id = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    graph, old = _with_asset_graph()
    store = TaskAssetStore(path=tmp_path / "bindings.json")
    old_store = set_task_asset_store(store)
    try:
        asset_id = graph.upsert_endpoint(
            "https://bound.example/api/orders/7", "GET", src={"tool": "traffic"})
        store.attach(task_id, [asset_id])
        # a second store instance simulating another process must refresh from disk
        reader = TaskAssetStore(path=tmp_path / "bindings.json")
        assert reader.list_bindings(task_id) == [asset_id]

        ctx = ReasoningRuntime._build_context(
            {"taskId": task_id, "target": "https://app.example", "scope": {}},
            [], user_intent="check bound assets", budget={}, read_only=False, max_risk="high",
        )
        assert ctx.asset_digest["bound_asset_count"] == 1
        assert ctx.asset_digest["bound_assets"][0]["asset_id"] == asset_id
        assert "bound.example" in str(ctx.asset_digest["bound_assets"])
    finally:
        set_task_asset_store(old_store)
        set_asset_graph(old)


def test_runtime_asset_graph_survives_process_cold_start(tmp_path, monkeypatch):
    from app.runtime import asset_ledger, asset_service

    monkeypatch.setenv("AIAS_ASSET_LEDGER_DB", str(tmp_path / "asset_ledger.sqlite3"))
    asset_ledger.reset_asset_ledger_store()
    old_graph = asset_service._GRAPH  # noqa: SLF001 - isolate the process singleton
    try:
        asset_service._GRAPH = None  # noqa: SLF001
        graph = asset_service.get_asset_graph()
        graph.upsert_endpoint("http://persist.example/api/orders/7", "GET",
                              src={"tool": "traffic"})
        asset_service._GRAPH = None  # noqa: SLF001 - simulate a fresh process
        restored = asset_service.get_asset_graph()
        assert any(asset.url == "http://persist.example/api/orders/7"
                   for asset in restored.iter_assets())
        payload = asset_ledger.get_asset_ledger_store().load()
        assert payload and payload.get("assets")
    finally:
        asset_service._GRAPH = old_graph  # noqa: SLF001
        asset_ledger.reset_asset_ledger_store()
