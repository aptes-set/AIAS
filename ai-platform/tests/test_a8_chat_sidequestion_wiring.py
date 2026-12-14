"""A8-03 regression suite: chat @mention/upload + sidequestion entry wiring audit."""
from __future__ import annotations

import importlib

chat = importlib.import_module("app.routers.chat")
sidequestion_api = importlib.import_module("app.routers.sidequestion_api")
from app.sidequestion import chat_mentions, chat_upload


def test_chat_and_sidequestion_entry_modules():
    assert callable(chat_mentions.parse_chat_mentions)
    assert callable(chat_mentions.compose_chat_mention_message)
    assert chat_upload.ChatUploadStore is not None
    assert callable(chat_upload.ChatUploadStore.save_upload)


def test_chat_and_sidequestion_routes_present():
    chat_paths = {getattr(route, "path", "") for route in chat.router.routes}
    assert "/api/v1/chat" in chat_paths
    assert "/api/v1/chat/mentions" in chat_paths
    assert "/api/v1/chat/upload" in chat_paths
    sq_paths = {getattr(route, "path", "") for route in sidequestion_api.router.routes}
    assert any("/side-questions" in path for path in sq_paths)
