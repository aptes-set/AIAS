"""P7 AgentSolver：LLM 决策 JSON + 工具循环。"""
from __future__ import annotations

import json

import pytest

from app.ctf.solver import AgentSolver


@pytest.mark.asyncio
async def test_solver_returns_flag_directly():
    async def llm(_system, _payload):
        return json.dumps({"flag": "flag{direct}", "confidence": 0.95})

    solver = AgentSolver(llm_fn=llm, tool_fn=_unused, allowed_tools=("hash_text",))
    out = await solver.solve({"title": "x"}, [])
    assert out["flag"] == "flag{direct}"
    assert out["confidence"] == 0.95


@pytest.mark.asyncio
async def test_solver_calls_tool_then_returns_flag():
    calls = []

    async def tool(name, args, **_):
        calls.append((name, args))
        return {"hex": "abc"}

    responses = iter([
        json.dumps({"thought": "hash it", "action": "tool", "tool": "hash_text",
                    "args": {"text": "x", "algorithm": "sha256"}}),
        json.dumps({"thought": "done", "flag": "flag{tool}", "confidence": 0.8}),
    ])

    async def llm(_system, _payload):
        return next(responses)

    solver = AgentSolver(llm_fn=llm, tool_fn=tool, allowed_tools=("hash_text",),
                         max_steps=4)
    out = await solver.solve({"title": "x"}, [])
    assert out["flag"] == "flag{tool}"
    assert calls == [("hash_text", {"text": "x", "algorithm": "sha256"})]


@pytest.mark.asyncio
async def test_solver_rejects_unknown_tool():
    calls = []

    async def tool(name, args, **_):
        calls.append(name)
        return {}

    responses = iter([
        json.dumps({"action": "tool", "tool": "rm_rf", "args": {}}),
        json.dumps({"flag": "flag{ok}", "confidence": 1.0}),
    ])

    async def llm(_system, _payload):
        return next(responses)

    solver = AgentSolver(llm_fn=llm, tool_fn=tool, allowed_tools=("hash_text",))
    out = await solver.solve({}, [])
    assert out["flag"] == "flag{ok}"
    assert calls == []


async def _unused(*args, **kwargs):
    return {}
