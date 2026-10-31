"""P5 Web 域包：CORS/安全头/方法/重定向分析。"""
from __future__ import annotations

from app.agent.executor import TOOL_NAMES
from app.agent.web_tools import (
    EVIL_ORIGIN,
    analyze_cors,
    analyze_methods,
    analyze_redirect,
    analyze_security_headers,
)


def test_cors_reflection_with_credentials_is_high():
    out = analyze_cors({
        "Access-Control-Allow-Origin": EVIL_ORIGIN,
        "Access-Control-Allow-Credentials": "true",
    })
    assert out["reflected"] is True
    assert out["findings"][0]["risk"] == "high"


def test_security_headers_score():
    out = analyze_security_headers({"Strict-Transport-Security": "max-age=31536000"})
    assert "strict-transport-security" in out["present"]
    assert 0 < out["score"] < 1
    assert analyze_security_headers({})["score"] == 0


def test_methods_and_redirect():
    assert analyze_methods(200, "GET, PUT, TRACE")["risky"] == ["PUT", "TRACE"]
    assert analyze_methods(200, "GET, POST")["finding"] is False

    assert analyze_redirect(302, "//evil.example/x")["open_redirect"] is True
    assert analyze_redirect(302, "/login")["open_redirect"] is False
    assert analyze_redirect(200, "//evil.example/x")["open_redirect"] is False


def test_web_tools_registered():
    assert {"cors_check", "security_headers_check", "http_methods_check",
            "open_redirect_check"} <= TOOL_NAMES
