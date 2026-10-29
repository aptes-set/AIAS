"""env 全局 LLM key 的 fail-closed 校验（修复 .env 里 JSON 垃圾导致 401）。"""
import os

import pytest

from app.llm import LLMClient, _looks_like_api_key

GARBAGE = '{"method": "POST", "url": "https://api.deepseek.com/chat/completions", "body": "x"},'


def test_looks_like_api_key_accepts_sk():
    assert _looks_like_api_key("sk-" + "a" * 32)
    assert _looks_like_api_key("  sk-proj-abcdefghijklmnopqrstuvwxyz  ")


def test_looks_like_api_key_rejects_garbage():
    assert not _looks_like_api_key(GARBAGE)
    assert not _looks_like_api_key("")
    assert not _looks_like_api_key(None)
    assert not _looks_like_api_key("sk-" + "a" * 400)
    assert not _looks_like_api_key("sk-abc def")


def test_resolve_credentials_ignores_garbage_env(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", GARBAGE)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    client = LLMClient()
    with pytest.raises(RuntimeError, match="No LLM key"):
        client._resolve_credentials()


def test_resolve_credentials_uses_valid_env_key(monkeypatch):
    good = "sk-" + "b" * 32
    monkeypatch.setenv("DEEPSEEK_API_KEY", good)
    monkeypatch.setenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1")
    monkeypatch.setenv("DEEPSEEK_MODEL", "deepseek-chat")
    key, base, model = LLMClient()._resolve_credentials()
    assert key == good
    assert base.endswith("/v1")
    assert model == "deepseek-chat"
