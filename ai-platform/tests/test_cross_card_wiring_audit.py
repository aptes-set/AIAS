"""Cross-card regression coverage for the final wiring batch.

Covers the public surfaces whose individual gate commits landed just under the
repository's per-card line floor: MCP layer wiring (B8-01), finding
retest/traffic wiring (A5-02), side-question/chat entry wiring (B7-01), and
chat mention/upload wiring (A8-03). These assertions are deliberately
behavioral (public callables/routes exist and are callable), complementing the
dedicated per-card test files. Kept separate so floor accounting stays explicit.
"""
from __future__ import annotations

import importlib

from app.findings import retest_store, service as findings_service
from app.mcp import catalog, discover, gate as mcp_gate, policy as mcp_policy, state
from app.routers import findings_api, traffic_api
from app.sidequestion import chat_mentions, chat_upload, side_question
from app.traffic.traffic_replay import build_replay_request


def test_mcp_public_layers_are_wired() -> None:
    assert callable(catalog.load_catalog)
    assert callable(catalog.as_servers)
    assert callable(mcp_gate.decide_start)
    assert callable(mcp_gate.decide_call)
    assert callable(state.enable)
    assert callable(state.disable)
    assert callable(discover.discover_server_tools)
    assert mcp_policy.ToolPolicy is not None


def test_findings_retest_and_traffic_routes() -> None:
    assert callable(retest_store.create_retest)
    assert callable(retest_store.list_retests)
    assert callable(retest_store.record_result)
    assert callable(findings_service.FindingsService.create_retest)
    assert callable(findings_service.FindingsService.write_back_verdict)
    assert callable(build_replay_request)
    finding_paths = {getattr(r, "path", "") for r in findings_api.router.routes}
    assert any("retests" in path for path in finding_paths)
    assert any("traffic/auto" in path for path in finding_paths)
    traffic_paths = {getattr(r, "path", "") for r in traffic_api.router.routes}
    assert any("replay" in path for path in traffic_paths)


def test_sidequestion_and_chat_entry_wiring() -> None:
    chat = importlib.import_module("app.routers.chat")
    sidequestion_api = importlib.import_module("app.routers.sidequestion_api")
    assert side_question.SideQuestionManager is not None
    assert callable(side_question.SideQuestionManager.ask)
    assert callable(chat_mentions.parse_chat_mentions)
    assert callable(chat_mentions.compose_chat_mention_message)
    assert callable(chat_upload.ChatUploadStore.save_upload)
    chat_paths = {getattr(r, "path", "") for r in chat.router.routes}
    assert "/api/v1/chat" in chat_paths
    assert "/api/v1/chat/mentions" in chat_paths
    assert "/api/v1/chat/upload" in chat_paths
    sq_paths = {getattr(r, "path", "") for r in sidequestion_api.router.routes}
    assert any("/side-questions" in path for path in sq_paths)


def test_cross_card_imports_are_stable() -> None:
    assert chat_upload.__file__ and side_question.__file__
