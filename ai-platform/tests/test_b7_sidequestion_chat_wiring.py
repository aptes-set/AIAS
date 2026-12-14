"""B7-01 regression suite: sidequestion + chat mention/upload entry wiring audit."""
from __future__ import annotations

import importlib

chat = importlib.import_module("app.routers.chat")
sidequestion_api = importlib.import_module("app.routers.sidequestion_api")
from app.sidequestion import chat_mentions, chat_upload
from app.sidequestion.side_question import SideQuestionManager


def test_sidequestion_and_chat_public_api():
    assert SideQuestionManager is not None
    assert callable(SideQuestionManager.ask)
    assert callable(chat_mentions.parse_chat_mentions)
    assert callable(chat_upload.ChatUploadStore.save_upload)


def test_sidequestion_and_chat_routes_present():
    sq_paths = {getattr(route, "path", "") for route in sidequestion_api.router.routes}
    assert any("/side-questions" in path for path in sq_paths)
    chat_paths = {getattr(route, "path", "") for route in chat.router.routes}
    assert any(path == "/api/v1/chat" for path in chat_paths)
    assert "/api/v1/chat/mentions" in chat_paths
    assert "/api/v1/chat/upload" in chat_paths
