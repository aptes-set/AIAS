"""A8-02 regression suite: opt-in same-asker side-question history memory."""
from __future__ import annotations

import importlib

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.sidequestion.side_question import (
    STATE_ANSWERED,
    SideQuestionManager,
    build_side_prompt,
)


def _provider():
    return {"summary": "main slice", "facts": ["fact-1"], "messages": [], "token_count": 3}


def test_history_is_opt_in_bounded_and_asker_scoped():
    prompts: list[str] = []

    def answer_fn(prompt: str) -> tuple[str, int]:
        prompts.append(prompt)
        return f"answer-{len(prompts)}", 7

    manager = SideQuestionManager(task_id="t-history", answer_fn=answer_fn)
    ctx = _provider()
    manager.bind_main_context(ctx)
    old = manager.ask("first question", asker="alice", context_provider=_provider)
    assert old.state == STATE_ANSWERED
    assert "旁路历史" not in prompts[0]

    second = manager.ask("second question", asker="alice",
                         context_provider=_provider, include_history=True, history_limit=5)
    assert second.state == STATE_ANSWERED
    assert "旁路历史" in prompts[1]
    assert "first question" in prompts[1] and "answer-1" in prompts[1]
    assert "answer-1" not in prompts[0]

    # 默认不开启历史：prompt 与旧行为一致
    manager.ask("third question", asker="alice", context_provider=_provider)
    assert "旁路历史" not in prompts[2]

    # 只取最近 history_limit 条
    manager.ask("fourth question", asker="alice", context_provider=_provider,
                include_history=True, history_limit=1)
    assert "third question" in prompts[3] and "answer-3" in prompts[3]
    assert "second question" not in prompts[3]

    # 另一个 asker 看不到 alice 的旁路历史
    manager.ask("bob question", asker="bob", context_provider=_provider,
                include_history=True)
    assert "旁路历史" not in prompts[4]
    assert len(manager.store.for_asker("alice", states=(STATE_ANSWERED,))) == 4


def test_build_side_prompt_accepts_history_block():
    text = build_side_prompt("q", {"summary": "s", "facts": []}, asker="a",
                             history=[{"question": "old q", "answer": "old a"}])
    assert "旁路历史" in text and "old q" in text and "old a" in text


def test_http_include_history_flag_roundtrip():
    api = importlib.import_module("app.routers.sidequestion_api")
    prompts: list[str] = []

    def answer_fn(prompt: str) -> tuple[str, int]:
        prompts.append(prompt)
        return f"http-answer-{len(prompts)}", 3

    manager = SideQuestionManager(task_id="t-http", answer_fn=answer_fn)
    api.set_manager("t-http", manager)
    api.configure(context_provider=lambda _task: _provider(), reset=False)
    app = FastAPI()
    app.include_router(api.router)
    client = TestClient(app)
    try:
        first = client.post("/tasks/t-http/side-questions",
                            json={"question": "q1", "asker": "alice"})
        assert first.status_code == 200, first.text
        second = client.post("/tasks/t-http/side-questions",
                             json={"question": "q2", "asker": "alice",
                                   "include_history": True, "history_limit": 2})
        assert second.status_code == 200, second.text
        assert "旁路历史" in prompts[1] and "q1" in prompts[1]
        assert first.json()["question"]["state"] == STATE_ANSWERED
    finally:
        api.configure(answer_fn=api.default_answer_fn,
                      context_provider=api.default_context_provider, reset=True)
