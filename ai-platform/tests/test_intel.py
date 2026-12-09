"""模块九/十/十一验收测试：规则生成、扫描任务归纳、越权研判与证据融合。

LLM 通过 monkeypatch 模拟；降级路径走真实规则实现。
"""
import pytest
from fastapi.testclient import TestClient

from app.cache import TTLCache
from app.main import app
from app.services import batch as batch_module

client = TestClient(app)


@pytest.fixture(autouse=True)
def fresh_cache(monkeypatch):
    monkeypatch.setattr(batch_module, "cache", TTLCache())


# ---------------- 模块九：generate-rule ----------------

def test_generate_rule_fallback_redis_unauthorized():
    res = client.post("/api/v1/generate-rule", json={
        "vuln_description": "检测未授权访问 Redis 服务，验证是否可无需密码执行命令",
        "target_type": "response",
    })
    assert res.status_code == 200
    body = res.json()
    for key in ("rule_name", "rule_type", "rule_content", "explanation"):
        assert key in body and body[key]
    assert body["rule_type"] in ("regex", "ast", "semantic")
    if body["rule_type"] == "regex":
        assert body["regex_valid"] is True  # 正则必须编译通过
        import json as _json
        parsed = _json.loads(body["rule_content"])
        assert "pattern" in parsed and "target" in parsed


def test_generate_rule_llm_path(monkeypatch):
    from app.services import rule_gen as rule_gen_module

    async def fake_chat_json(system_prompt, user_prompt, history=None, temperature=0.2):
        assert "漏洞描述" in user_prompt
        return {
            "rule_name": "unauth-redis-detect",
            "rule_type": "regex",
            "rule_content": '{"pattern": "(?i)(-ERR|redis_version)", "flags": "i", "target": "body"}',
            "explanation": "匹配 Redis 未授权响应特征。",
        }

    monkeypatch.setattr(rule_gen_module.llm, "available", True)
    monkeypatch.setattr(rule_gen_module.llm, "chat_json", fake_chat_json)
    body = client.post("/api/v1/generate-rule", json={
        "vuln_description": "检测 Redis 未授权访问", "target_type": "body"
    }).json()
    assert body["fallback"] is False
    assert body["rule_name"] == "unauth-redis-detect"
    assert body["regex_valid"] is True


def test_generate_rule_llm_invalid_type_falls_back(monkeypatch):
    from app.services import rule_gen as rule_gen_module

    async def fake_chat_json(system_prompt, user_prompt, history=None, temperature=0.2):
        return {"rule_name": "x", "rule_type": "unknown-kind", "rule_content": "y", "explanation": "z"}

    monkeypatch.setattr(rule_gen_module.llm, "available", True)
    monkeypatch.setattr(rule_gen_module.llm, "chat_json", fake_chat_json)
    body = client.post("/api/v1/generate-rule", json={"vuln_description": "检测未授权访问 Redis"}).json()
    assert body["fallback"] is True
    assert body["rule_type"] in ("regex", "ast", "semantic")


# ---------------- 模块十：summarize-scan ----------------

def _scan_items(n):
    levels = ["严重", "高危", "中危", "低危", "信息"]
    return [
        {"vuln_name": f"SQL注入-{i}" if i % 2 == 0 else f"越权访问-{i}",
         "level": levels[i % 5], "status": "待处理", "description": "自动化验证条目"}
        for i in range(n)
    ]


def test_summarize_scan_fallback_50_items(monkeypatch):
    # ???NEW-06?????? LLM????????? API key ?? LLM ???
    from app.services import batch as batch_module
    monkeypatch.setattr(batch_module.llm, "available", False)
    res = client.post("/api/v1/summarize-scan", json={"scan_task_id": "task-001", "vulnerabilities": _scan_items(50)})
    assert res.status_code == 200
    body = res.json()
    assert body["total"] == 50
    assert body["batch_count"] == 3  # 50 条 / 每批 20 → 3 批
    assert body["fallback"] is True
    # 风险分布覆盖全部条目
    assert sum(body["risk_distribution"].values()) == 50
    assert body["risk_distribution"].get("严重") == 10 and body["risk_distribution"].get("高危") == 10
    assert body["summary"] and body["key_findings"] and body["recommendations"]


def test_summarize_scan_cache_by_task_id():
    payload = {"scan_task_id": "task-cache-1", "vulnerabilities": _scan_items(5)}
    first = client.post("/api/v1/summarize-scan", json=payload).json()
    second = client.post("/api/v1/summarize-scan", json=payload).json()
    assert first["cached"] is False
    assert second["cached"] is True
    assert second["summary"] == first["summary"]


def test_summarize_scan_llm_path(monkeypatch):
    calls = {"n": 0}

    async def fake_chat_json(system_prompt, user_prompt, history=None, temperature=0.2):
        calls["n"] += 1
        return {
            "batch_summary": f"第 {calls['n']} 批：以注入与越权为主",
            "key_findings": [f"重点发现{calls['n']}：批量注入风险"],
            "recommendations": [f"建议{calls['n']}：优先参数化改造"],
        }

    monkeypatch.setattr(batch_module.llm, "available", True)
    monkeypatch.setattr(batch_module.llm, "chat_json", fake_chat_json)
    body = client.post("/api/v1/summarize-scan", json={"scan_task_id": "task-llm", "vulnerabilities": _scan_items(40)}).json()
    assert body["fallback"] is False
    assert body["batch_count"] == 2 and calls["n"] == 2
    assert len(body["key_findings"]) == 2 and len(body["recommendations"]) == 2


def test_summarize_scan_empty_rejected():
    res = client.post("/api/v1/summarize-scan", json={"scan_task_id": "t", "vulnerabilities": []})
    assert res.status_code == 422


# ---------------- 模块十一：assess-authz / fuse-evidence ----------------

def test_assess_authz_anon_allowed_same_body():
    """匿名返回与授权态高度一致的 2xx → unauthorized_access 高置信度。"""
    res = client.post("/api/v1/assess-authz", json={
        "url": "https://target.example.com/api/orders/1001",
        "method": "GET",
        "authz_response": {"status_code": 200, "body": '{"orderId":1001,"amount":99.5,"owner":"userA"}'},
        "anon_response": {"status_code": 200, "body": '{"orderId":1001,"amount":99.5,"owner":"userA"}'},
    })
    body = res.json()
    assert body["risk_type"] == "unauthorized_access"
    assert body["confidence"] >= 0.8
    # 规则层与最终结论均应给出判定
    assert body["rule_verdict"]["risk_type"] == "unauthorized_access"


def test_assess_authz_anon_denied():
    res = client.post("/api/v1/assess-authz", json={
        "url": "https://target.example.com/api/admin/users",
        "method": "GET",
        "authz_response": {"status_code": 200, "body": "[]"},
        "anon_response": {"status_code": 403, "body": "denied"},
    })
    body = res.json()
    assert body["risk_type"] == "none"
    assert body["confidence"] >= 0.8


def test_assess_authz_llm_path(monkeypatch):
    from app.services import assessment as assessment_module

    async def fake_chat_json(system_prompt, user_prompt, history=None, temperature=0.2):
        assert "匿名态响应" in user_prompt
        return {"risk_type": "idor", "confidence": 0.82, "explanation": "匿名可读取他人订单 ID 数据，存在 IDOR。"}

    monkeypatch.setattr(assessment_module.llm, "available", True)
    monkeypatch.setattr(assessment_module.llm, "chat_json", fake_chat_json)
    body = client.post("/api/v1/assess-authz", json={
        "url": "https://target.example.com/api/orders/1001",
        "method": "GET",
        "authz_response": {"status_code": 200, "body": '{"orderId":1001}'},
        "anon_response": {"status_code": 200, "body": '{"orderId":1001}'},
    }).json()
    assert body["fallback"] is False
    assert body["risk_type"] == "idor"
    assert body["confidence"] == pytest.approx(0.82)


def test_assess_authz_invalid_risk_type_falls_back(monkeypatch):
    from app.services import assessment as assessment_module

    async def fake_chat_json(system_prompt, user_prompt, history=None, temperature=0.2):
        return {"risk_type": "magic", "confidence": 0.9, "explanation": "x"}

    monkeypatch.setattr(assessment_module.llm, "available", True)
    monkeypatch.setattr(assessment_module.llm, "chat_json", fake_chat_json)
    body = client.post("/api/v1/assess-authz", json={
        "authz_response": {"status_code": 200, "body": "data"},
        "anon_response": {"status_code": 200, "body": "data"},
    }).json()
    assert body["fallback"] is True
    assert body["risk_type"] in ("idor", "privilege_escalation", "unauthorized_access", "none")


def test_fuse_evidence_weighted_score():
    """加权融合：响应类证据权重高于请求类，多源一致给予加成。"""
    res = client.post("/api/v1/fuse-evidence", json={
        "evidence_list": [
            {"type": "response", "data": "响应包含他人订单数据", "confidence": 0.9},
            {"type": "js_analysis", "data": "JS 中订单 ID 路径拼接", "confidence": 0.7},
            {"type": "authz_compare", "data": "匿名可访问", "confidence": 0.85},
        ]
    })
    body = res.json()
    assert body["evidence_count"] == 3
    assert 0.6 <= body["fused_score"] <= 0.95
    assert body["risk_level"] in ("critical", "high", "medium")  # ≥.85 为 critical（新阈值）
    assert len(body["contributions"]) == 3
    assert body["rule_score"] > 0


def test_fuse_evidence_llm_path(monkeypatch):
    from app.services import assessment as assessment_module

    async def fake_chat_json(system_prompt, user_prompt, history=None, temperature=0.2):
        return {"score": 0.9, "reasoning": "三类证据相互印证，匿名访问与静态分析结论一致。"}

    monkeypatch.setattr(assessment_module.llm, "available", True)
    monkeypatch.setattr(assessment_module.llm, "chat_json", fake_chat_json)
    body = client.post("/api/v1/fuse-evidence", json={
        "evidence_list": [
            {"type": "response", "data": "a", "confidence": 0.9},
            {"type": "js_analysis", "data": "b", "confidence": 0.7},
        ]
    }).json()
    assert body["fallback"] is False
    assert body["llm_score"] == pytest.approx(0.9)
    assert body["rule_score"] == pytest.approx((0.7 * 0.9 + 0.75 * 0.7) / 1.45, abs=1e-3)  # 权重 0.7/0.75
    assert body["fused_score"] == pytest.approx((body["rule_score"] + 0.9) / 2, abs=1e-3)
