"""M8 五维假设生成测试（mock 5 个 service，不依赖 LLM/Qdrant）。"""
from __future__ import annotations

import pytest

import app.agent.executor as ex_mod
from app.agent.executor import (
    execute_tool,
    _attach_hypothesis,
    _insufficient,
    _dispatch_analyze_js,
    _dispatch_analyze_crypto,
    _dispatch_analyze_dev_mindset,
    _dispatch_analyze_psychology,
    _dispatch_analyze_dataflow,
)


# ---------- helper ----------

def test_insufficient_structure():
    r = _insufficient("x")
    assert r["insufficient_data"] == "x"
    assert r["hypothesis_id"] is None
    assert r["status"] == "insufficient"


def test_attach_hypothesis_basic():
    r = _attach_hypothesis(
        {"risk_type": "idor", "confidence": 0.8},
        prefix="js", tool_hint=["http_request"], dimension="js",
    )
    assert r["hypothesis_id"].startswith("js-")
    assert r["status"] == "pending"
    assert r["tool_hint"] == ["http_request"]
    assert r["dimension"] == "js"
    assert r["evidence_ids"] == []
    assert r["risk_type"] == "idor"  # 原始字段保留


def test_attach_hypothesis_skip_insufficient():
    raw = {"insufficient_data": "no data"}
    assert _attach_hypothesis(raw, prefix="js", tool_hint=[]) is raw


def test_attach_hypothesis_stable_id():
    raw = {"risk_type": "x", "confidence": 0.5}
    r1 = _attach_hypothesis(raw, prefix="js", tool_hint=[])
    r2 = _attach_hypothesis(raw, prefix="js", tool_hint=[])
    assert r1["hypothesis_id"] == r2["hypothesis_id"]  # 相同输入相同 ID


# ---------- 5 个门控 ----------

@pytest.mark.asyncio
async def test_js_insufficient_empty():
    r = await _dispatch_analyze_js({"code_snippet": ""})
    assert r["insufficient_data"]


@pytest.mark.asyncio
async def test_js_insufficient_short():
    r = await _dispatch_analyze_js({"code_snippet": "var a=1"})
    assert r["insufficient_data"]


@pytest.mark.asyncio
async def test_crypto_insufficient_empty():
    r = await _dispatch_analyze_crypto({"code_snippet": ""})
    assert r["insufficient_data"]


@pytest.mark.asyncio
async def test_crypto_insufficient_unknown_algo(monkeypatch):
    async def fake(code, asset=None):
        return {"algorithm": "unknown", "risk_level": "low",
                "explanation": "", "fix_suggestion": ""}
    monkeypatch.setattr("app.services.crypto_audit.analyze_crypto", fake, raising=True)
    r = await _dispatch_analyze_crypto({"code_snippet": "CryptoJS.AES.encrypt(x)"})
    assert r["insufficient_data"]


@pytest.mark.asyncio
async def test_mindset_insufficient_all_empty():
    r = await _dispatch_analyze_dev_mindset({})
    assert r["insufficient_data"]


@pytest.mark.asyncio
async def test_psychology_insufficient_empty():
    r = await _dispatch_analyze_psychology({"code_snippets": []})
    assert r["insufficient_data"]


@pytest.mark.asyncio
async def test_psychology_insufficient_all_short():
    r = await _dispatch_analyze_psychology({"code_snippets": ["x", "yy"]})
    assert r["insufficient_data"]


@pytest.mark.asyncio
async def test_dataflow_insufficient_all_empty():
    r = await _dispatch_analyze_dataflow({})
    assert r["insufficient_data"]


# ---------- 5 个正常路径（mock service） ----------

@pytest.mark.asyncio
async def test_js_hypothesis(monkeypatch):
    async def fake(code_snippet="", file_path="", line_number=None, context=None):
        return {"risk_type": "idor", "confidence": 0.7,
                "explanation": "用户可控 id", "fix_suggestion": "加权限校验"}
    monkeypatch.setattr("app.services.analyzer.analyze_js", fake, raising=True)
    r = await _dispatch_analyze_js({"code_snippet": "fetch('/api/user/'+id)"})
    assert r["hypothesis_id"].startswith("js-")
    assert r["dimension"] == "js"
    assert r["status"] == "pending"


@pytest.mark.asyncio
async def test_crypto_hypothesis(monkeypatch):
    async def fake(code, asset=None):
        return {"algorithm": "AES-CBC", "risk_level": "high",
                "explanation": "固定 IV", "fix_suggestion": "随机 IV"}
    monkeypatch.setattr("app.services.crypto_audit.analyze_crypto", fake, raising=True)
    r = await _dispatch_analyze_crypto({"code_snippet": "CryptoJS.AES.encrypt(x,k,{iv:'0000'})"})
    assert r["hypothesis_id"].startswith("crypto-")
    assert r["dimension"] == "crypto"


@pytest.mark.asyncio
async def test_mindset_hypothesis(monkeypatch):
    async def fake(code_features=None, api_patterns=None, framework_hints=None):
        return {"predicted_vuln_types": ["idor"],
                "risk_modules": ["order"], "explanation": "无 @PreAuthorize"}
    monkeypatch.setattr("app.services.dev_mindset.analyze_dev_mindset", fake, raising=True)
    r = await _dispatch_analyze_dev_mindset({"code_features": ["no auth"]})
    assert r["hypothesis_id"].startswith("mindset-")


@pytest.mark.asyncio
async def test_psychology_hypothesis(monkeypatch):
    def fake(snippets, meta=None):
        return {"ai_code_ratio": 0.1, "developer_profile": {},
                "predicted_vuln_priorities": [], "profile_confidence": 0.6}
    monkeypatch.setattr("app.services.psychology.analyze_developer_psychology", fake, raising=True)
    r = await _dispatch_analyze_psychology({"code_snippets": ["function f(){return 1}"]})
    assert r["hypothesis_id"].startswith("psych-")


@pytest.mark.asyncio
async def test_dataflow_hypothesis_per_finding(monkeypatch):
    async def fake(graph, keywords):
        return {"risk_findings": [
            {"endpoint": "/api/a", "risk_type": "idor"},
            {"endpoint": "/api/b", "risk_type": "horizontal"},
        ], "analyzed_requests": 2}
    monkeypatch.setattr("app.services.dataflow.analyze_dataflow", fake, raising=True)
    r = await _dispatch_analyze_dataflow({
        "nodes": [{"id": 1}], "requests": [{"url": "http://t/a"}],
        "keywords": [{"name": "id"}],
    })
    assert r["hypothesis_id"].startswith("dataflow-")
    assert len(r["risk_findings"]) == 2
    for f in r["risk_findings"]:
        assert f["hypothesis_id"].startswith("dataflow-")
        assert f["status"] == "pending"
        assert f["tool_hint"]


# ---------- TaskRegistry 假设池 ----------

@pytest.mark.asyncio
async def test_registry_collects_hypotheses(tmp_path):
    from app.agent.task_registry import TaskRegistry
    reg = TaskRegistry(str(tmp_path))
    t = reg.create_task(user_id=1, url="http://t/", hint="", mode="auto")
    reg.append_event(t.task_id, {
        "type": "tool_result",
        "name": "analyze_js",
        "result": {"hypothesis_id": "js-abc123", "dimension": "js",
                   "explanation": "idor", "confidence": 0.7,
                   "verification_suggestion": "x", "tool_hint": ["http_request"],
                   "status": "pending", "evidence_ids": []},
    })
    assert len(t.hypotheses) == 1
    assert t.hypotheses[0]["hypothesis_id"] == "js-abc123"
    assert t.hypotheses[0]["tool"] == "analyze_js"


@pytest.mark.asyncio
async def test_registry_ignores_non_hypothesis(tmp_path):
    from app.agent.task_registry import TaskRegistry
    reg = TaskRegistry(str(tmp_path))
    t = reg.create_task(user_id=1, url="http://t/", hint="", mode="auto")
    reg.append_event(t.task_id, {
        "type": "tool_result", "name": "http_request",
        "result": {"status": 200, "exchange_id": "1"},
    })
    assert t.hypotheses == []


@pytest.mark.asyncio
async def test_registry_persists_hypotheses(tmp_path):
    from app.agent.task_registry import TaskRegistry
    reg = TaskRegistry(str(tmp_path))
    t = reg.create_task(user_id=1, url="http://t/", hint="", mode="auto")
    reg.append_event(t.task_id, {
        "type": "tool_result", "name": "analyze_crypto",
        "result": {"hypothesis_id": "crypto-x", "status": "pending"},
    })
    reg._write_json(t)
    # 重新加载
    reg2 = TaskRegistry(str(tmp_path))
    await reg2.load_from_disk()
    t2 = reg2.get(t.task_id)
    assert t2 is not None
    assert len(t2.hypotheses) == 1


# ---------- M8.5 证据回填 ----------

def test_evidence_backfill(registry=None):
    from app.agent.task_registry import TaskRegistry
    import tempfile, os
    with tempfile.TemporaryDirectory() as td:
        reg = TaskRegistry(td)
        t = reg.create_task(user_id=1, url="http://t/", hint="", mode="auto")
        # 先有假设
        reg.append_event(t.task_id, {
            "type": "tool_result", "name": "analyze_js",
            "result": {"hypothesis_id": "js-abc", "status": "pending", "evidence_ids": []},
        })
        # 再用 verify: 调用
        reg.append_event(t.task_id, {
            "type": "tool_result", "name": "http_request",
            "result": {"label": "verify:js-abc", "exchange_id": "e42", "status": 200},
        })
        assert len(t.hypotheses) == 1
        h = t.hypotheses[0]
        assert h["evidence_ids"] == ["e42"]
        assert h["status"] == "verifying"


def test_evidence_backfill_dedup():
    from app.agent.task_registry import TaskRegistry
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        reg = TaskRegistry(td)
        t = reg.create_task(user_id=1, url="http://t/", hint="", mode="auto")
        reg.append_event(t.task_id, {
            "type": "tool_result", "name": "analyze_js",
            "result": {"hypothesis_id": "js-x", "status": "pending", "evidence_ids": []},
        })
        for _ in range(2):
            reg.append_event(t.task_id, {
                "type": "tool_result", "name": "http_request",
                "result": {"label": "verify:js-x", "exchange_id": "e1", "status": 200},
            })
        assert t.hypotheses[0]["evidence_ids"] == ["e1"]  # 不重复


def test_evidence_backfill_unknown_hyp():
    from app.agent.task_registry import TaskRegistry
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        reg = TaskRegistry(td)
        t = reg.create_task(user_id=1, url="http://t/", hint="", mode="auto")
        # 没有对应假设，verify: 不报错也不产生记录
        reg.append_event(t.task_id, {
            "type": "tool_result", "name": "http_request",
            "result": {"label": "verify:not-exist", "exchange_id": "e1", "status": 200},
        })
        assert t.hypotheses == []
