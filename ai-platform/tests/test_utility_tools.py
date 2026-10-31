"""P4：工具目录补充的 15 个本地工具。"""
from __future__ import annotations

import base64
import json

import pytest

from app.agent.executor import TOOL_NAMES
from app.agent.utility_tools import dispatch


@pytest.mark.asyncio
async def test_tool_search_finds_catalog_entries():
    out = await dispatch("tool_search", {"query": "browser"})
    assert out["ok"] is True
    assert any(t["name"] == "browser_capture" for t in out["tools"])


@pytest.mark.asyncio
async def test_decode_js_strings_fish_rc4():
    out = await dispatch("decode_js_strings", {
        "encoded": [
            "w53DhVRWw6XDjcOJCMOOw7TDq8OfwrbDlzh5TCXDpsOzw5o0wpzComjDv2zDucO/w4nDsMODwpLDk8Kpw60eK07ChgzDmGpTJcOPECZowp0Gwq0awrp9wodQw5RuwoEPw74FJ3nDg2x8IkvCuMO4w5PCjMKJZMKF"
        ],
        "key": "dhCd", "mode": "auto",
    })
    assert out["ok"] is True
    assert any("DASCTF{" in r["decoded"] for r in out["results"])


@pytest.mark.asyncio
async def test_utility_tools_are_registered():
    assert len(TOOL_NAMES) >= 40
    for name in ("decode_jwt", "hash_text", "json_query", "risk_matrix"):
        assert name in TOOL_NAMES


@pytest.mark.asyncio
async def test_decode_and_encode_helpers():
    token = ("eyJhbGciOiJIUzI1NiJ9."
             + base64.urlsafe_b64encode(json.dumps({"sub": "u1"}).encode()).decode().rstrip("=")
             + ".sig")
    out = await dispatch("decode_jwt", {"token": token})
    assert out["payload"]["sub"] == "u1"

    enc = await dispatch("encode_base64", {"data": "hello"})
    dec = await dispatch("decode_base64", {"data": enc["text"]})
    assert dec["text"] == "hello"
    assert (await dispatch("hash_text", {"text": "a", "algorithm": "sha256"}))["hex"] == \
        "ca978112ca1bbdcafac231b39a23dc4da786eff8147c4e72b9807785afee48bb"


@pytest.mark.asyncio
async def test_parse_and_query_helpers():
    urls = await dispatch("extract_urls", {"text": "see https://a.test/x and https://a.test/x"})
    assert urls["urls"] == ["https://a.test/x"]

    found = await dispatch("regex_search", {"pattern": r"id=(\d+)", "text": "id=42 id=7"})
    assert [m["groups"][0] for m in found["matches"]] == ["42", "7"]

    headers = await dispatch("parse_headers", {"raw": "HTTP/1.1 200 OK\nX-A: 1\nContent-Type: text/html"})
    assert headers["headers"][0] == {"name": "X-A", "value": "1"}

    query = await dispatch("json_query", {"data": '{"a":{"b":[{"c":7}]}}', "path": "a.b[0].c"})
    assert query["value"] == 7


@pytest.mark.asyncio
async def test_scoring_helpers():
    assert (await dispatch("cve_normalize", {"cve": "cve-2024-1234"}))["valid"] is True
    assert (await dispatch("cvss_severity", {"score": 9.8}))["severity"] == "critical"
    assert (await dispatch("risk_matrix", {"likelihood": "high", "impact": "high"}))["level"] == "critical"
