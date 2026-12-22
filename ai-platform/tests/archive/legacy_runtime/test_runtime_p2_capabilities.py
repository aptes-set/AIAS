"""P2-4 验收：能力枚举补全 + tool_search/execute_code 可达。

背景：reasoner prompt 只列了 11 个 capability，cloud/ics/web3/ctf/crypto 等
模型只能“自发输出非白名单能力”；同时 execute_code / tool_search 没有任何 boost，
实际永远进不了 top-k —— 模型想找工具或写脚本时看不到它们。

这里用真实工具清单（97 个 manifest）跑路由，避免用测试桩掩盖问题。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.agent.manifest import all_manifests
from app.runtime.models import DecisionFrame, TaskContext
from app.runtime.reasoner import SYSTEM_PROMPT
from app.runtime.tool_router import CAPABILITY_RULES, ToolRouter, _FALLBACK_TOOLS


def _frame(capability: str) -> DecisionFrame:
    return DecisionFrame(
        task_id="t1",
        current_hypothesis="h1",
        claim="probe claim",
        required_capability=capability,
        next_action="probe",
        decision="continue",
    )


def _context(capability: str) -> TaskContext:
    return TaskContext(
        task_id="t1",
        target="https://app.example",
        allowed_capabilities=[capability],
        scope={"allowed_capabilities": [capability]},
    )


def _route(capability: str, top_k: int = 5) -> list[str]:
    router = ToolRouter(all_manifests(), top_k=top_k)
    outcome = router.route_detailed(_frame(capability), _context(capability))
    return [item.name for item in outcome.tools]


def test_prompt_lists_non_web_capabilities():
    for capability in ("cloud.aws", "cloud.k8s", "ics.ot", "web3.chain",
                       "ctf.flag", "crypto.attack", "binary.exploit",
                       "tool.discover", "code.exec"):
        assert capability in SYSTEM_PROMPT, capability


def test_new_capabilities_have_rules():
    for capability in ("cloud.aws", "cloud.k8s", "ics.ot", "web3.chain",
                       "ctf.flag", "crypto.attack", "binary.exploit",
                       "forensics.evidence", "endpoint.host", "privacy.scan",
                       "tool.discover", "code.exec"):
        assert capability in CAPABILITY_RULES, capability


def test_tool_discover_routes_tool_search():
    names = _route("tool.discover")
    assert "tool_search" in names, names


def test_code_exec_routes_execute_code():
    names = _route("code.exec")
    assert "execute_code" in names, names


def test_weak_match_adds_fallback_tools():
    """没有任何专用工具的能力（如 cloud.azure）必须补进兜底工具。"""
    router = ToolRouter(all_manifests(), top_k=5)
    outcome = router.route_detailed(_frame("cloud.azure"), _context("cloud.azure"))
    names = [item.name for item in outcome.tools]
    assert "tool_search" in names or "execute_code" in names, names
    if outcome.tools[0].score < 0.55:
        assert any(item.reasons.get("fallback") for item in outcome.tools), names


def test_fallback_tools_are_declared():
    assert "tool_search" in _FALLBACK_TOOLS
    assert "execute_code" in _FALLBACK_TOOLS
