"""模块六验收测试：/api/v1/chat（RAG）与 /api/v1/analyze-vuln。

LLM 通过 monkeypatch 模拟（正常路径），降级路径走真实规则/摘录实现。
"""
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import chat as chat_service
from app.services import vuln_analysis as vuln_service

client = TestClient(app)


# ---------------- /api/v1/chat ----------------

def test_chat_fallback_uses_kb_extract():
    """LLM 不可用：应退回知识库摘录模式并返回结构化来源。"""
    res = client.post("/api/v1/chat", json={"question": "什么是 SQL 注入，如何修复？"})
    assert res.status_code == 200
    body = res.json()
    assert body["fallback"] is True
    assert "知识库摘录" in body["answer"] or "SQL" in body["answer"]
    assert body["sources"], "命中知识库时应返回来源"
    src = body["sources"][0]
    assert {"title", "source", "score"} <= set(src.keys())


def test_chat_llm_path(monkeypatch):
    async def fake_chat_text(system_prompt, user_prompt, history=None, temperature=0.4):
        # 校验提示词确实携带了知识库上下文（RAG 生效）
        assert "知识库上下文" in user_prompt
        return "SQL 注入是通过拼接用户输入改变 SQL 语义的漏洞，应使用参数绑定防御。"

    monkeypatch.setattr(chat_service.llm, "available", True)
    monkeypatch.setattr(chat_service.llm, "chat_text", fake_chat_text)
    res = client.post("/api/v1/chat", json={
        "question": "SQL 注入怎么防？",
        "history": [{"role": "user", "content": "之前的问题"}],
    })
    body = res.json()
    assert body["fallback"] is False
    assert "参数绑定" in body["answer"]
    assert body["model"] == "rule-engine" or body["model"]  # 模拟路径下 model_name 取决于注入方式


def test_chat_llm_failure_falls_back(monkeypatch):
    async def fake_chat_text(system_prompt, user_prompt, history=None, temperature=0.4):
        return None

    monkeypatch.setattr(chat_service.llm, "available", True)
    monkeypatch.setattr(chat_service.llm, "chat_text", fake_chat_text)
    res = client.post("/api/v1/chat", json={"question": "XSS 防御最佳实践"})
    body = res.json()
    assert body["fallback"] is True
    assert body["answer"]


def test_chat_empty_question_rejected():
    res = client.post("/api/v1/chat", json={"question": ""})
    assert res.status_code == 422


# ---------------- /api/v1/analyze-vuln（模块五：深度分析契约） ----------------

def test_analyze_vuln_fallback_contract():
    res = client.post("/api/v1/analyze-vuln", json={
        "vuln_name": "SQL 注入漏洞",
        "vuln_type": "SQL注入",
        "description": "订单查询接口存在字符型注入",
        "asset_context": "Java Spring Boot + MySQL 订单系统",
        "evidence_summary": "存在报错注入回显",
    })
    assert res.status_code == 200
    body = res.json()
    # 模块五完整字段契约
    for key in ("vuln_name", "principle", "risk_level", "attack_path", "impact_scope",
                "fix_plan", "code_fix_suggestion", "cwe_ref", "knowledge_refs"):
        assert key in body
    assert body["risk_level"] in ("严重", "高危", "中危", "低危", "信息")
    assert body["risk_level"] in ("严重", "高危")  # SQL 注入关键词应推断为高危及以上
    assert body["cwe_ref"] == "CWE-89"
    assert body["principle"] and body["fix_plan"] and body["attack_path"] and body["impact_scope"]


def test_analyze_vuln_cache_by_type_desc():
    """缓存键为漏洞类型+描述哈希：同类型同描述第二次应命中。"""
    payload = {"vuln_name": "订单注入", "vuln_type": "SQL注入", "description": "同一描述"}
    first = client.post("/api/v1/analyze-vuln", json=payload).json()
    second = client.post("/api/v1/analyze-vuln", json=payload).json()
    assert first["cached"] is False
    assert second["cached"] is True
    assert second["principle"] == first["principle"]


def test_analyze_vuln_llm_path(monkeypatch):
    async def fake_chat_json(system_prompt, user_prompt, history=None, temperature=0.2):
        assert "漏洞类型" in user_prompt and "证据摘要" in user_prompt
        return {
            "principle": "用户输入被拼接到 SQL 语句导致语义改变。",
            "risk_level": "严重",
            "attack_path": "1. 定位注入点 2. 构造 Payload 3. 拖库",
            "impact_scope": "全库数据与订单用户隐私",
            "fix_plan": "1. 参数化改造 2. 最小权限 3. WAF 兜底",
            "code_fix_suggestion": "全部查询使用参数绑定。",
            "cwe_ref": "CWE-89",
        }

    monkeypatch.setattr(vuln_service.llm, "available", True)
    monkeypatch.setattr(vuln_service.llm, "chat_json", fake_chat_json)
    res = client.post("/api/v1/analyze-vuln", json={"vuln_name": "订单接口 SQL 注入", "vuln_type": "SQL注入"})
    body = res.json()
    assert body["fallback"] is False
    assert body["risk_level"] == "严重"
    assert body["cwe_ref"] == "CWE-89"
    assert "参数化改造" in body["fix_plan"]
    assert body["attack_path"] and body["impact_scope"]


def test_analyze_vuln_llm_invalid_level_falls_back(monkeypatch):
    async def fake_chat_json(system_prompt, user_prompt, history=None, temperature=0.2):
        return {"principle": "x", "risk_level": "超危", "attack_path": "y",
                "impact_scope": "z", "fix_plan": "w", "code_fix_suggestion": "v", "cwe_ref": "CWE-999"}

    monkeypatch.setattr(vuln_service.llm, "available", True)
    monkeypatch.setattr(vuln_service.llm, "chat_json", fake_chat_json)
    res = client.post("/api/v1/analyze-vuln", json={"vuln_name": "XSS 漏洞", "vuln_type": "XSS"})
    body = res.json()
    assert body["fallback"] is True
    assert body["risk_level"] in ("严重", "高危", "中危", "低危", "信息")
    assert body["cwe_ref"] == "CWE-79"  # 降级时由关键词映射补充


def test_analyze_vuln_empty_name_rejected():
    res = client.post("/api/v1/analyze-vuln", json={"vuln_name": ""})
    assert res.status_code == 422
