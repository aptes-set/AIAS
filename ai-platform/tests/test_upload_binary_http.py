"""CP-5 补强：二进制请求体（bodyBase64）与证据记录。"""
import base64

import pytest

from app.agent import executor
from app.collector import http_engine
from app.collector.http_engine import _body_for_evidence
from app.collector.spec import ResponseSpec, RequestSpec


class FakeEngine:
    def __init__(self):
        self.specs = []

    async def execute(self, spec, user_id=0, task_id=""):
        self.specs.append(spec)
        return ResponseSpec(status=200, body="ok", exchange_id="ex-1")


def test_request_spec_accepts_bytes():
    spec = RequestSpec(method="POST", url="http://t", body=b"\x89PNG")
    assert isinstance(spec.body, bytes)


def test_body_for_evidence_masks_binary():
    assert _body_for_evidence(b"\x89PNG\r\n") == "[binary 6 bytes]"
    assert _body_for_evidence("plain") == "plain"
    assert _body_for_evidence(None) is None


@pytest.mark.asyncio
async def test_dispatch_http_request_decodes_body_base64(monkeypatch):
    engine = FakeEngine()
    monkeypatch.setattr(http_engine, "get_engine", lambda: engine)
    raw = b"\x89PNG\r\n\x1a\n----BOUNDARY----\x00\x01"
    result = await executor.execute_tool("http_request", {
        "method": "POST",
        "url": "http://t/upload",
        "headers": {"Content-Type": "multipart/form-data; boundary=B",
                    "Content-Length": "999"},
        "bodyBase64": base64.b64encode(raw).decode("ascii"),
    }, user_id=0, task_id="1")
    assert result["status"] == 200
    spec = engine.specs[0]
    assert isinstance(spec.body, bytes) and spec.body == raw
    assert "Content-Length" not in spec.headers
    assert "content-length" not in spec.headers


@pytest.mark.asyncio
async def test_dispatch_http_request_bad_base64(monkeypatch):
    engine = FakeEngine()
    monkeypatch.setattr(http_engine, "get_engine", lambda: engine)
    result = await executor.execute_tool("http_request", {
        "method": "POST", "url": "http://t/upload", "bodyBase64": "!!!not-base64!!!",
    }, user_id=0, task_id="1")
    assert "error" in result
    assert not engine.specs


@pytest.mark.asyncio
async def test_dispatch_http_request_text_body_unchanged(monkeypatch):
    engine = FakeEngine()
    monkeypatch.setattr(http_engine, "get_engine", lambda: engine)
    await executor.execute_tool("http_request", {
        "method": "POST", "url": "http://t/x", "body": "a=1",
    }, user_id=0, task_id="1")
    assert engine.specs[0].body == "a=1"
