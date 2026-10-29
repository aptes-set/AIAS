"""CP-2 1.1/1.2/1.3：工具框架（重试/输出上限/finding 归一化）。"""
import pytest

from app.agent import executor
from app.agent.executor import (
    _cap_tool_output,
    _is_transient,
    normalize_findings,
)


def test_cap_tool_output_truncates_strings_and_lists():
    big = "x" * 10000
    assert len(_cap_tool_output(big)) <= executor.MAX_TOOL_STRING + 20
    rows = _cap_tool_output([{"i": i} for i in range(200)])
    assert len(rows) == executor.MAX_TOOL_FINDINGS


def test_is_transient_classification():
    import httpx

    assert _is_transient(httpx.ConnectError("x"))
    assert _is_transient(httpx.ReadTimeout("x"))
    assert not _is_transient(ValueError("x"))


@pytest.mark.asyncio
async def test_call_engine_tool_retries_transient(monkeypatch):
    import httpx

    calls = {"n": 0}

    class FakeResp:
        status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return {"ok": True}

    class FakeClient:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, *a, **k):
            calls["n"] += 1
            if calls["n"] == 1:
                raise httpx.ConnectError("boom")
            return FakeResp()

    monkeypatch.setattr(executor.httpx, "AsyncClient", FakeClient)
    out = await executor._call_engine_tool("/x", {}, 1, retries=1, backoff=0)
    assert out == {"ok": True}
    assert calls["n"] == 2


@pytest.mark.asyncio
async def test_call_engine_tool_no_retry_on_4xx(monkeypatch):
    import httpx

    calls = {"n": 0}

    class FakeResp:
        status_code = 400
        text = "bad"

        def raise_for_status(self):
            raise httpx.HTTPStatusError("bad", request=None, response=self)

        def json(self):
            return {"error": "bad request"}

    class FakeClient:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, *a, **k):
            calls["n"] += 1
            return FakeResp()

    monkeypatch.setattr(executor.httpx, "AsyncClient", FakeClient)
    out = await executor._call_engine_tool("/x", {}, 1, retries=2, backoff=0)
    assert "error" in out
    assert calls["n"] == 1


def test_normalize_nuclei_finding():
    raw = [{
        "template-id": "CVE-2021-44228",
        "matched-at": "http://t/api?x=1",
        "info": {"name": "Log4j RCE", "severity": "critical"},
    }, {
        "template-id": "CVE-2021-44228",
        "matched-at": "http://t/api?x=1",
        "info": {"name": "Log4j RCE", "severity": "critical"},
    }]
    out = normalize_findings(raw, "nuclei")
    assert len(out) == 1  # 去重
    assert out[0]["severity"] == "critical"
    assert out[0]["url"] == "http://t/api?x=1"
    assert out[0]["vuln_type_hint"] in ("command_injection", "unknown")


def test_normalize_nikto_raw_line():
    out = normalize_findings([{"raw": "/admin/: Admin login page"}], "nikto")
    assert out[0]["title"].startswith("/admin")
    assert out[0]["source"] == "nikto"


def test_normalize_sqlmap_finding():
    out = normalize_findings([{
        "source": "/tmp/out/log", "injectable": True,
        "excerpt": "Parameter: id (GET) is vulnerable",
    }], "sqlmap")
    assert out[0]["source"] == "sqlmap"
    assert out[0]["vuln_type_hint"] == "sqli" or out[0]["url"].endswith("log")


def test_normalize_ignores_non_dicts():
    assert normalize_findings([1, "x", None], "nuclei") == []
