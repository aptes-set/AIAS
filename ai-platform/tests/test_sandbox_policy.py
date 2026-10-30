"""代码执行沙箱策略测试（不依赖真实网络）。"""

import pytest

from app.agent import sandbox as sb


def test_unsupported_language():
    r = __import__("asyncio").run(sb.CodeSandbox().run("ruby", "puts 1"))
    assert "unsupported language" in r["error"]


def test_empty_code():
    r = __import__("asyncio").run(sb.CodeSandbox().run("python", "   "))
    assert r["error"] == "empty code"


def test_code_too_large():
    big = "x" * (sb.MAX_CODE_BYTES + 1)
    r = __import__("asyncio").run(sb.CodeSandbox().run("python", big))
    assert "too large" in r["error"]


def test_strict_mode_refuses_without_netns(monkeypatch):
    monkeypatch.setattr(sb, "_netns_available", lambda: False)
    monkeypatch.setenv("SANDBOX_STRICT", "1")
    r = __import__("asyncio").run(sb.CodeSandbox().run("python", "print(1)"))
    assert "network isolation unavailable" in r["error"]
    assert r["network_isolated"] is False


def test_default_is_fail_closed(monkeypatch):
    monkeypatch.setattr(sb, "_netns_available", lambda: False)
    monkeypatch.delenv("SANDBOX_STRICT", raising=False)
    monkeypatch.delenv("SANDBOX_ALLOW_UNISOLATED", raising=False)
    r = __import__("asyncio").run(sb.CodeSandbox().run("python", "print(2)"))
    assert r["network_isolated"] is False
    assert r.get("strict") is True
    assert "refusing to execute" in r["error"]


def test_explicit_unisolated_optin(monkeypatch):
    monkeypatch.setattr(sb, "_netns_available", lambda: False)
    monkeypatch.setenv("SANDBOX_STRICT", "0")
    monkeypatch.delenv("SANDBOX_ALLOW_UNISOLATED", raising=False)
    r = __import__("asyncio").run(sb.CodeSandbox().run("python", "print(2)"))
    assert r["network_isolated"] is False
    assert r["exit_code"] == 0
    assert "2" in r["stdout"]


def test_allow_unisolated_flag(monkeypatch):
    monkeypatch.setattr(sb, "_netns_available", lambda: False)
    monkeypatch.delenv("SANDBOX_STRICT", raising=False)
    monkeypatch.setenv("SANDBOX_ALLOW_UNISOLATED", "1")
    r = __import__("asyncio").run(sb.CodeSandbox().run("python", "print(3)"))
    assert r["exit_code"] == 0
    assert "3" in r["stdout"]


def test_minimal_env_has_no_secrets():
    env = sb.CodeSandbox()._minimal_env()
    for leaked in ("OPENAI_API_KEY", "DEEPSEEK_API_KEY", "MYSQL_PASSWORD", "REDIS_PASSWORD",
                   "INTERNAL_API_TOKEN", "JWT_SECRET"):
        assert leaked not in env
    assert env["HTTP_PROXY"].startswith("http://127.0.0.1:9")
