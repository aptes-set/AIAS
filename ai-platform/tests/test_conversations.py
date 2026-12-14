"""A2 ``conversations`` 验收测试：实体 / 线程 store / 游标 / 原子持久化 / 回答回合 / HTTP。

测试原则（决定这些用例值不值得留）：

1. **不 mock 被测对象本身**：``ConversationStore`` 用真实实现，路由用真 FastAPI
   + 真 store；唯一注入的两样是**回答函数**（LLM 边界，绝不能真打网络）和**临时路径**。
2. **原子写要能证明"失败不毁旧数据"**：写一半就抛异常时，目标文件必须还是旧版本，
   临时文件也不能留在目录里 —— 这是 ``atomic`` 存在的全部理由。
3. **seq 游标语义逐条钉死**：``since`` 是"已看到的最大 seq"，裁剪最旧消息不能让
   seq 回退，否则客户端会漏消息或重复消费。
4. **回答失败不能伪造 assistant**：LLM 挂了要保住 user 消息（用户说的话不能丢），
   assistant 一条都不能多。
5. **HTTP 层只断言形状与状态码**：404 / 400 / 502 与稳定 ``code``，避免前端靠猜。
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.conversations import (  # noqa: E402
    DEFAULT_CONVERSATION_TITLE,
    MAX_CONVERSATION_MESSAGES,
    MAX_CONVERSATION_MESSAGE_CHARS,
    MAX_CONVERSATION_REQUEST_BYTES,
    MAX_CONVERSATION_TITLE,
    ConversationAnswerError,
    ConversationError,
    ConversationNotFound,
    ConversationStore,
    atomic,
    ensure_request_bytes,
)
from app.routers import conversations_api  # noqa: E402

PREFIX = conversations_api.CONVERSATIONS_PATH


class _Clock:
    """可重复的假时钟：每次调用 +1 微秒，``updated_at`` 的先后关系可断言。"""

    def __init__(self) -> None:
        self.ticks = 0

    def __call__(self) -> str:
        self.ticks += 1
        return f"2026-01-01T00:00:00.{self.ticks:06d}Z"


# ---------------------------------------------------------------- 1. 常量契约


def test_artex_limit_contract() -> None:
    assert MAX_CONVERSATION_TITLE == 200
    assert MAX_CONVERSATION_REQUEST_BYTES == 64 * 1024
    assert MAX_CONVERSATION_MESSAGE_CHARS == 64_000
    assert MAX_CONVERSATION_MESSAGES == 2_000
    assert DEFAULT_CONVERSATION_TITLE == "新对话"


# ---------------------------------------------------------------- 2. 会话 CRUD


def test_create_list_update_delete(tmp_path: Path) -> None:
    path = tmp_path / "conversations.json"
    store = ConversationStore(path, clock=_Clock())

    first = store.create_conversation("agent-a", title="  第一  ")
    assert len(first.id) == 32
    assert first.title == "第一"
    assert first.message_count == 0
    assert first.llm_profile_id is None

    second = store.create_conversation("agent-b")
    assert second.title == DEFAULT_CONVERSATION_TITLE

    # 追加消息会把 first 的 updated_at 顶到最新 → 列表按 updated_at 倒序。
    store.append_message(first.id, "user", "hi")
    listed = store.list_conversations()
    assert [item.id for item in listed] == [first.id, second.id]
    assert [item["id"] for item in store.list_summaries(agent_key="agent-b")] == [
        second.id
    ]

    updated = store.update_conversation(first.id, title="改名")
    assert updated.title == "改名"
    assert updated.llm_profile_id is None
    assert store.update_conversation(first.id, llm_profile_id=7).llm_profile_id == 7
    # 缺省不动
    assert store.update_conversation(first.id).llm_profile_id == 7
    assert store.update_conversation(first.id).title == "改名"
    # 显式 None 清除
    assert store.update_conversation(first.id, llm_profile_id=None).llm_profile_id is None
    store.update_conversation(first.id, llm_profile_id=7)

    assert store.delete_conversation(second.id) is True
    with pytest.raises(ConversationNotFound) as excinfo:
        store.get_conversation(second.id)
    assert excinfo.value.code == "conversation_not_found"
    assert [item.id for item in store.list_conversations()] == [first.id]

    # 重开：会话、标题、profile、消息都在
    reopened = ConversationStore(path)
    loaded = reopened.get_conversation(first.id)
    assert loaded.title == "改名"
    assert loaded.llm_profile_id == 7
    assert [message.content for message in loaded.messages] == ["hi"]


def test_update_with_blank_title_resets_to_default(tmp_path: Path) -> None:
    store = ConversationStore(tmp_path / "conversations.json")
    created = store.create_conversation("agent-a", title="原标题")
    assert store.update_conversation(created.id, title="").title == DEFAULT_CONVERSATION_TITLE
    assert store.update_conversation(created.id, title="   ").title == DEFAULT_CONVERSATION_TITLE


# ---------------------------------------------------------------- 3. seq / since


def test_message_seq_and_since_cursor() -> None:
    store = ConversationStore(None)
    conversation = store.create_conversation("agent-a")
    appended = [
        store.append_message(
            conversation.id, "user" if index % 2 == 0 else "assistant", f"m{index}"
        )
        for index in range(5)
    ]
    assert [message.seq for message in appended] == [1, 2, 3, 4, 5]

    assert [m.seq for m in store.messages_since(conversation.id, since=0, limit=10)] == [
        1,
        2,
        3,
        4,
        5,
    ]
    assert [m.seq for m in store.messages_since(conversation.id, since=2, limit=10)] == [
        3,
        4,
        5,
    ]
    # limit 是"一页"，不是过滤条件：继续拉要带 next_since
    assert [m.seq for m in store.messages_since(conversation.id, since=0, limit=2)] == [1, 2]
    assert store.messages_since(conversation.id, since=99) == []
    assert [m.seq for m in store.get_conversation(conversation.id, since=3).messages] == [4, 5]
    assert store.message_count(conversation.id) == 5

    with pytest.raises(ConversationError) as bad_since:
        store.messages_since(conversation.id, since=-1)
    assert bad_since.value.code == "invalid_since"
    with pytest.raises(ConversationError) as bad_limit:
        store.messages_since(conversation.id, since=0, limit=0)
    assert bad_limit.value.code == "invalid_limit"


def test_append_message_validates_and_returns_copies() -> None:
    store = ConversationStore(None)
    conversation = store.create_conversation("agent-a")

    message = store.append_message(conversation.id, "user", "原文", {"source": "upload"})
    assert message.metadata == {"source": "upload"}
    message.content = "被外部改掉"
    message.metadata["source"] = "changed"
    fresh = store.messages_since(conversation.id, since=0)
    assert fresh[0].content == "原文"
    assert fresh[0].metadata == {"source": "upload"}

    listed = store.list_conversations()[0]
    listed.messages.clear()
    assert store.message_count(conversation.id) == 1

    # get_conversation 返回的也是副本：改消息内容不影响 store
    fetched = store.get_conversation(conversation.id)
    fetched.messages[0].content = "又被改掉"
    assert store.messages_since(conversation.id, since=0)[0].content == "原文"

    with pytest.raises(ConversationError) as bad_role:
        store.append_message(conversation.id, "hacker", "x")
    assert bad_role.value.code == "invalid_role"
    with pytest.raises(ConversationError) as empty:
        store.append_message(conversation.id, "user", "   ")
    assert empty.value.code == "empty_message"
    with pytest.raises(ConversationError) as huge:
        store.append_message(conversation.id, "user", "x" * (MAX_CONVERSATION_MESSAGE_CHARS + 1))
    assert huge.value.code == "message_too_large"
    with pytest.raises(ConversationError) as bad_metadata:
        store.append_message(conversation.id, "user", "x", ["not", "a", "dict"])  # type: ignore[arg-type]
    assert bad_metadata.value.code == "invalid_metadata"
    with pytest.raises(ConversationNotFound):
        store.append_message("missing-conversation", "user", "x")


def test_create_conversation_validates_agent_key_and_title() -> None:
    store = ConversationStore(None)
    with pytest.raises(ConversationError) as empty:
        store.create_conversation("")
    assert empty.value.code == "empty_agent_key"
    with pytest.raises(ConversationError) as too_long:
        store.create_conversation("a" * 121)
    assert too_long.value.code == "agent_key_too_long"

    long_title = "长" * (MAX_CONVERSATION_TITLE + 37)
    created = store.create_conversation("agent-a", title=long_title)
    assert len(created.title) == MAX_CONVERSATION_TITLE
    assert created.title == long_title[:MAX_CONVERSATION_TITLE]
    assert store.create_conversation("agent-a", title="").title == DEFAULT_CONVERSATION_TITLE
    assert store.create_conversation("agent-a", title="   ").title == DEFAULT_CONVERSATION_TITLE


# ---------------------------------------------------------------- 4. 条数上限


def test_message_cap_drops_oldest_but_keeps_seq_monotonic() -> None:
    store = ConversationStore(None)
    conversation = store.create_conversation("agent-a")
    for index in range(MAX_CONVERSATION_MESSAGES + 5):
        store.append_message(conversation.id, "user", f"m{index}")

    rows = store.messages_since(conversation.id, since=0, limit=MAX_CONVERSATION_MESSAGES)
    assert len(rows) == MAX_CONVERSATION_MESSAGES
    assert store.message_count(conversation.id) == MAX_CONVERSATION_MESSAGES
    # 丢最旧、seq 不回退：剩下的正好是后 2000 条
    assert rows[0].seq == 6
    assert rows[-1].seq == MAX_CONVERSATION_MESSAGES + 5

    small = ConversationStore(None, max_messages=3)
    tiny = small.create_conversation("agent-a")
    for index in range(5):
        small.append_message(tiny.id, "user", f"m{index}")
    assert [m.seq for m in small.get_conversation(tiny.id).messages] == [3, 4, 5]


# ---------------------------------------------------------------- 5. 持久化


def test_atomic_persistence_and_reopen(tmp_path: Path) -> None:
    path = tmp_path / "nested" / "conversations.json"  # 父目录不存在：由 atomic 负责建
    store = ConversationStore(path)
    conversation = store.create_conversation("agent-a", title="第一")
    store.append_message(conversation.id, "user", "你好")
    store.append_message(
        conversation.id,
        "assistant",
        "你好，我在",
        {"provider": "openai", "model": "gpt-x", "usage": {"prompt_tokens": 3}},
    )

    assert path.exists()
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["schema_version"] == 1
    assert payload["conversations"][0]["id"] == conversation.id
    assert [m["seq"] for m in payload["conversations"][0]["messages"]] == [1, 2]

    reopened = ConversationStore(path)
    loaded = reopened.get_conversation(conversation.id)
    assert loaded.title == "第一"
    assert [message.role for message in loaded.messages] == ["user", "assistant"]
    assert loaded.messages[1].metadata["model"] == "gpt-x"
    # 重开后接着写，seq 继续单调
    assert reopened.append_message(conversation.id, "user", "继续").seq == 3


def test_atomic_keeps_previous_file_when_write_fails(tmp_path: Path) -> None:
    path = tmp_path / "conversations.json"
    store = ConversationStore(path)
    store.create_conversation("agent-a")
    before = path.read_text(encoding="utf-8")

    with pytest.raises(RuntimeError, match="boom"):
        with atomic(path) as handle:
            handle.write('{"conversations": [')
            raise RuntimeError("boom")

    # 目标文件还是旧版本，临时文件没留下
    assert path.read_text(encoding="utf-8") == before
    leftovers = sorted(p.name for p in tmp_path.iterdir() if p.name != "conversations.json")
    assert leftovers == []


def test_bad_json_starts_empty_with_warning(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    path = tmp_path / "conversations.json"
    path.write_text('{"conversations": [ this is not json', encoding="utf-8")
    with caplog.at_level(logging.WARNING, logger="app.conversations"):
        store = ConversationStore(path)
    assert store.list_conversations() == []
    assert any("JSON 损坏" in record.getMessage() for record in caplog.records)

    # 结构不对也不崩
    path.write_text('{"conversations": 42}', encoding="utf-8")
    with caplog.at_level(logging.WARNING, logger="app.conversations"):
        structural = ConversationStore(path)
    assert structural.list_conversations() == []
    assert any("结构不符合预期" in record.getMessage() for record in caplog.records)

    # 写操作把坏文件覆盖成合法 JSON
    conversation = store.create_conversation("agent-a")
    written = json.loads(path.read_text(encoding="utf-8"))
    assert written["conversations"][0]["id"] == conversation.id


def test_request_byte_cap() -> None:
    assert ensure_request_bytes("x" * MAX_CONVERSATION_REQUEST_BYTES) == MAX_CONVERSATION_REQUEST_BYTES
    with pytest.raises(ConversationError) as too_big:
        ensure_request_bytes("x" * (MAX_CONVERSATION_REQUEST_BYTES + 1))
    assert too_big.value.code == "request_too_large"


# ---------------------------------------------------------------- 6. 回答回合


def test_answer_turn_success_records_history_and_metadata() -> None:
    store = ConversationStore(None)
    conversation = store.create_conversation("agent-a")
    store.append_message(conversation.id, "user", "旧问题")
    calls: list[dict[str, Any]] = []

    def fake_answer(content: str, *, history: Any = None, provider: Any = None, model: Any = None) -> dict[str, Any]:
        calls.append(
            {
                "content": content,
                "history": list(history or []),
                "provider": provider,
                "model": model,
            }
        )
        return {
            "answer": "新回答",
            "provider": "p-x",
            "model": "m-1",
            "usage": {"prompt_tokens": 11, "completion_tokens": 5},
            "sources": [{"title": "kb"}],
        }

    turn = asyncio.run(
        store.answer_turn(
            conversation.id,
            "新问题",
            answer_fn=fake_answer,
            provider="openai",
            model="gpt-4o-mini",
        )
    )

    assert turn.user.seq == 2
    assert turn.user.role == "user"
    assert turn.user.content == "新问题"
    assert turn.assistant.seq == 3
    assert turn.assistant.role == "assistant"
    assert turn.assistant.content == "新回答"
    # 回答侧返回的 provider/model 覆盖请求参数，usage 原样落 metadata
    assert turn.assistant.metadata["provider"] == "p-x"
    assert turn.assistant.metadata["model"] == "m-1"
    assert turn.assistant.metadata["usage"] == {"prompt_tokens": 11, "completion_tokens": 5}
    assert turn.assistant.metadata["sources"] == [{"title": "kb"}]
    # 历史是"新消息之前"的最近消息，且回给 answer_fn 的 provider/model 是请求值
    assert calls[0]["history"] == [{"seq": 1, "role": "user", "content": "旧问题"}]
    assert calls[0]["provider"] == "openai"
    assert calls[0]["model"] == "gpt-4o-mini"
    assert store.is_running(conversation.id) is False

    data = turn.to_dict()
    assert data["answer"] == "新回答"
    assert data["assistant"]["metadata"]["model"] == "m-1"


def test_answer_turn_accepts_async_answer_fn() -> None:
    store = ConversationStore(None)
    conversation = store.create_conversation("agent-a")

    async def fake_answer(content: str, *, history: Any = None, provider: Any = None, model: Any = None) -> str:
        await asyncio.sleep(0)
        return f"异步答：{content}"

    turn = asyncio.run(
        store.answer_turn(conversation.id, "问", answer_fn=fake_answer, history_limit=5)
    )
    assert turn.assistant.content == "异步答：问"


def test_answer_fn_history_limit_is_respected() -> None:
    store = ConversationStore(None)
    conversation = store.create_conversation("agent-a")
    for index in range(10):
        store.append_message(conversation.id, "user", f"h{index}")
    seen: dict[str, Any] = {}

    def fake_answer(content: str, *, history: Any = None, provider: Any = None, model: Any = None) -> str:
        seen["history"] = list(history or [])
        return "ok"

    asyncio.run(store.answer_turn(conversation.id, "新", answer_fn=fake_answer, history_limit=3))
    assert [item["content"] for item in seen["history"]] == ["h7", "h8", "h9"]


def test_running_flag_is_set_during_turn() -> None:
    store = ConversationStore(None)
    conversation = store.create_conversation("agent-a")
    seen: dict[str, Any] = {}

    def fake_answer(content: str, *, history: Any = None, provider: Any = None, model: Any = None) -> str:
        seen["running"] = store.is_running(conversation.id)
        seen["summary_running"] = store.summary(conversation.id)["running"]
        return "ok"

    asyncio.run(store.answer_turn(conversation.id, "问", answer_fn=fake_answer))
    assert seen == {"running": True, "summary_running": True}
    assert store.is_running(conversation.id) is False


def test_answer_turn_failure_keeps_user_message_and_skips_assistant() -> None:
    store = ConversationStore(None)
    conversation = store.create_conversation("agent-a")

    def boom(content: str, *, history: Any = None, provider: Any = None, model: Any = None) -> str:
        raise RuntimeError("llm down")

    with pytest.raises(RuntimeError, match="llm down"):
        asyncio.run(store.answer_turn(conversation.id, "会失败的问题", answer_fn=boom))

    rows = store.messages_since(conversation.id, since=0)
    assert [message.role for message in rows] == ["user"]
    assert rows[0].content == "会失败的问题"
    assert store.message_count(conversation.id) == 1
    assert store.is_running(conversation.id) is False


def test_answer_turn_empty_answer_is_answer_error() -> None:
    store = ConversationStore(None)
    conversation = store.create_conversation("agent-a")
    with pytest.raises(ConversationAnswerError) as excinfo:
        asyncio.run(store.answer_turn(conversation.id, "问", answer_fn=lambda *a, **k: ""))
    assert excinfo.value.code == "answer_failed"
    assert [message.role for message in store.messages_since(conversation.id, since=0)] == ["user"]


def test_answer_turn_missing_conversation_does_not_write_message() -> None:
    store = ConversationStore(None)
    with pytest.raises(ConversationNotFound):
        asyncio.run(store.answer_turn("missing", "问", answer_fn=lambda *a, **k: "x"))
    assert len(store) == 0


def test_default_answer_fn_resolves_to_chat_answer() -> None:
    """默认路径必须真的指向 ``app.services.chat.answer``（不是占位 lambda）。"""
    from app import conversations as conversations_module
    from app.services import chat as chat_service

    fn = conversations_module._default_answer_fn()
    assert fn is chat_service.answer


# ---------------------------------------------------------------- 7. HTTP 面


@pytest.fixture()
def store(tmp_path: Path) -> ConversationStore:
    return ConversationStore(tmp_path / "conversations.json")


@pytest.fixture()
def client(store: ConversationStore):
    conversations_api.configure_store(store)
    conversations_api.configure_answer_fn(None)
    app = FastAPI()
    app.include_router(conversations_api.router)
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        conversations_api.reset_store()
        conversations_api.configure_answer_fn(None)


def _create(client: TestClient, **body: Any) -> dict[str, Any]:
    response = client.post(PREFIX, json=body)
    assert response.status_code == 201, response.text
    return response.json()


def _url(conversation_id: str) -> str:
    return f"{PREFIX}/{conversation_id}"


def _messages_url(conversation_id: str) -> str:
    return f"{PREFIX}/{conversation_id}/messages"


def test_routes_create_list_get_patch_delete(client: TestClient) -> None:
    created = _create(client, agent_key="agent-a", title="第一")
    conversation_id = created["id"]
    assert created["title"] == "第一"
    assert created["message_count"] == 0
    assert created["messages"] == []
    assert created["running"] is False

    listed = client.get(PREFIX)
    assert listed.status_code == 200
    body = listed.json()
    assert [item["id"] for item in body["conversations"]] == [conversation_id]
    assert "messages" not in body["conversations"][0]
    assert body["conversations"][0]["message_count"] == 0
    assert body["conversations"][0]["running"] is False

    _create(client, agent_key="agent-b")
    filtered = client.get(PREFIX, params={"agent_key": "agent-b"}).json()
    assert [item["agent_key"] for item in filtered["conversations"]] == ["agent-b"]

    patched = client.patch(_url(conversation_id), json={"title": "改名", "llm_profile_id": 7})
    assert patched.status_code == 200
    assert patched.json()["title"] == "改名"
    assert patched.json()["llm_profile_id"] == 7

    # 空 PATCH：两样都不动
    untouched = client.patch(_url(conversation_id), json={})
    assert untouched.json()["title"] == "改名"
    assert untouched.json()["llm_profile_id"] == 7

    # 显式 null 清除 llm_profile_id，标题不动
    cleared = client.patch(_url(conversation_id), json={"llm_profile_id": None})
    assert cleared.json()["llm_profile_id"] is None
    assert cleared.json()["title"] == "改名"

    # 显式 null 标题 → 归位默认
    reset_title = client.patch(_url(conversation_id), json={"title": None})
    assert reset_title.json()["title"] == DEFAULT_CONVERSATION_TITLE

    single = client.get(_url(conversation_id), params={"since": 0, "limit": 100})
    assert single.status_code == 200
    payload = single.json()
    assert payload["messages"] == []
    assert payload["message_count"] == 0
    assert payload["next_since"] == 0

    deleted = client.delete(_url(conversation_id))
    assert deleted.status_code == 200
    assert deleted.json() == {"deleted": True, "id": conversation_id}

    missing = client.get(_url(conversation_id))
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "conversation_not_found"


def test_routes_post_message_without_generate(client: TestClient) -> None:
    conversation_id = _create(client, agent_key="agent-a")["id"]
    response = client.post(
        _messages_url(conversation_id), json={"content": "只入库", "generate": False}
    )
    assert response.status_code == 201
    body = response.json()
    assert body["generate"] is False
    assert body["message"]["role"] == "user"
    assert body["message"]["seq"] == 1
    assert body["message_count"] == 1

    page = client.get(_messages_url(conversation_id), params={"since": 0, "limit": 100})
    assert page.status_code == 200
    page_body = page.json()
    assert [message["content"] for message in page_body["messages"]] == ["只入库"]
    assert page_body["next_since"] == 1
    assert page_body["message_count"] == 1

    empty = client.get(_messages_url(conversation_id), params={"since": 1})
    assert empty.json()["messages"] == []
    assert empty.json()["next_since"] == 1


def test_routes_post_message_generate_uses_injected_answer(client: TestClient) -> None:
    conversations_api.configure_answer_fn(
        lambda content, *, history=None, provider=None, model=None: {
            "answer": f"回答：{content}",
            "model": model or "m-default",
            "provider": provider or "p-default",
            "usage": {"prompt_tokens": 2, "completion_tokens": 3},
        }
    )
    conversation_id = _create(client, agent_key="agent-a", llm_profile_id=5)["id"]
    response = client.post(
        _messages_url(conversation_id),
        json={"content": "你好", "provider": "openai", "model": "gpt-x"},
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["generate"] is True
    assert body["answer"] == "回答：你好"
    assert body["user"]["seq"] == 1
    assert body["assistant"]["seq"] == 2
    assert body["assistant"]["metadata"]["provider"] == "openai"
    assert body["assistant"]["metadata"]["model"] == "gpt-x"
    assert body["assistant"]["metadata"]["usage"] == {"prompt_tokens": 2, "completion_tokens": 3}
    assert body["message_count"] == 2

    page = client.get(_messages_url(conversation_id), params={"since": 1})
    assert [message["seq"] for message in page.json()["messages"]] == [2]


def test_routes_answer_failure_is_502_and_keeps_user_message(
    client: TestClient, store: ConversationStore
) -> None:
    def boom(content, *, history=None, provider=None, model=None):
        raise RuntimeError("provider down")

    conversations_api.configure_answer_fn(boom)
    conversation_id = _create(client, agent_key="agent-a")["id"]
    response = client.post(_messages_url(conversation_id), json={"content": "会失败"})
    assert response.status_code == 502
    assert response.json()["detail"]["code"] == "answer_failed"

    rows = store.messages_since(conversation_id, since=0)
    assert [message.role for message in rows] == ["user"]
    assert rows[0].content == "会失败"


def test_routes_validation_errors(client: TestClient) -> None:
    bad_create = client.post(PREFIX, json={"agent_key": "", "title": "x"})
    assert bad_create.status_code == 400
    assert bad_create.json()["detail"]["code"] == "empty_agent_key"

    conversation_id = _create(client, agent_key="agent-a")["id"]

    empty = client.post(_messages_url(conversation_id), json={"content": "   "})
    assert empty.status_code == 400
    assert empty.json()["detail"]["code"] == "empty_message"

    chars_over = client.post(
        _messages_url(conversation_id),
        json={"content": "x" * (MAX_CONVERSATION_MESSAGE_CHARS + 1), "generate": False},
    )
    assert chars_over.status_code == 400
    assert chars_over.json()["detail"]["code"] == "message_too_large"

    # 字符数没超（30000 < 64000），但 UTF-8 字节数超 64 KiB
    bytes_over = client.post(
        _messages_url(conversation_id),
        json={"content": "汉" * 30000, "generate": False},
    )
    assert bytes_over.status_code == 400
    assert bytes_over.json()["detail"]["code"] == "request_too_large"

    unknown_patch = client.patch("/api/v1/conversations/not-a-real-id", json={"title": "x"})
    assert unknown_patch.status_code == 404
    assert unknown_patch.json()["detail"]["code"] == "conversation_not_found"


def test_routes_messages_missing_conversation_is_404(client: TestClient) -> None:
    page = client.get(_messages_url("missing-conversation"))
    assert page.status_code == 404
    assert page.json()["detail"]["code"] == "conversation_not_found"

    posted = client.post(
        _messages_url("missing-conversation"), json={"content": "x", "generate": False}
    )
    assert posted.status_code == 404


def test_routes_reject_wrong_type_payload(client: TestClient) -> None:
    """类型层面由 Pydantic 拦（422）；语义层面才走 store 的 400 + 稳定 code。"""
    conversation_id = _create(client, agent_key="agent-a")["id"]
    response = client.patch(_url(conversation_id), json={"title": 123})
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", "title"]


# ---------------------------------------------------------------- 8. main 挂载


def test_main_registers_conversations_api() -> None:
    from app.main import _register_routers

    app = FastAPI()
    _register_routers(app)
    paths = set(app.openapi().get("paths", {}))
    assert PREFIX in paths
    assert f"{PREFIX}/{{conversation_id}}" in paths
    assert f"{PREFIX}/{{conversation_id}}/messages" in paths
    assert set(app.openapi()["paths"][f"{PREFIX}/{{conversation_id}}/messages"]) >= {
        "get",
        "post",
    }
