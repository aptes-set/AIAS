"""Process code sandbox after removing network-isolation refusal."""
import asyncio

from app.agent import sandbox as sb


def test_unsupported_language():
    r = asyncio.run(sb.CodeSandbox().run("ruby", "puts 1"))
    assert "unsupported language" in r["error"]


def test_empty_code():
    r = asyncio.run(sb.CodeSandbox().run("python", "   "))
    assert r["error"] == "empty code"


def test_code_too_large():
    big = "x" * (sb.MAX_CODE_BYTES + 1)
    r = asyncio.run(sb.CodeSandbox().run("python", big))
    assert "too large" in r["error"]


def test_runs_even_when_netns_unavailable(monkeypatch):
    monkeypatch.setattr(sb, "_netns_available", lambda: False)
    monkeypatch.setenv("SANDBOX_STRICT", "1")
    r = asyncio.run(sb.CodeSandbox().run("python", "print(1)"))
    assert "error" not in r
    assert r["exit_code"] == 0
    assert r["network_isolated"] is False


def test_default_executes_without_network_gate(monkeypatch):
    monkeypatch.setattr(sb, "_netns_available", lambda: False)
    r = asyncio.run(sb.CodeSandbox().run("python", "print(2)"))
    assert r["exit_code"] == 0
    assert "2" in r["stdout"]


def test_minimal_env_has_no_secrets_or_blackhole_proxy():
    env = sb.CodeSandbox()._minimal_env()
    for leaked in ("OPENAI_API_KEY", "DEEPSEEK_API_KEY", "MYSQL_PASSWORD", "REDIS_PASSWORD",
                   "INTERNAL_API_TOKEN", "JWT_SECRET"):
        assert leaked not in env
    assert "HTTP_PROXY" not in env
    assert "HTTPS_PROXY" not in env
