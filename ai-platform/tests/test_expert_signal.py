"""模块二：人工研判信号化接口测试（convert-expert-signal）。"""
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import expert_signal as es

client = TestClient(app)


@pytest.fixture(autouse=True)
def no_llm(monkeypatch):
    monkeypatch.setattr(es.llm, "available", False)


VALID_RECORD = {
    "expert_analysis_id": "ea-1001",
    "target_url": "https://example-target.com/api/order/detail?id=123",
    "vuln_type": "idor",
    "attack_chain": [
        {"step": 1, "action": "登录普通用户 A", "result": "获取 session"},
        {"step": 2, "action": "抓取订单接口 GET /api/order/detail?id=123", "result": "返回 A 的订单"},
        {"step": 3, "action": "替换 id=124", "result": "返回 B 的订单，越权确认"},
    ],
    "key_params": [{"name": "order_id", "type": "resource_id", "risk": "idor"}],
    "key_evidence": [{"type": "response_diff", "description": "替换 ID 后响应包含其他用户手机号"}],
    "conclusion": "confirmed",
    "expert_notes": "服务端未做归属校验，横向遍历可拖取全部订单。",
    "timestamp": "2026-09-06T10:00:00+08:00",
}


def _post(record):
    return client.post("/api/v1/convert-expert-signal", json=record)


def test_convert_valid_record():
    """合法记录转化为结构化信号。"""
    resp = _post(VALID_RECORD)
    assert resp.status_code == 200
    data = resp.json()
    assert data["signal_type"] == "idor_attack_pattern"
    assert data["vuln_type"] == "idor"
    assert data["abstract_pattern"]
    assert "resource_id_in_url" in data["key_indicators"]
    assert "no_ownership_check" in data["key_indicators"]
    assert "response_contains_other_user_data" in data["key_indicators"]
    assert data["test_template"].startswith("登录低权限用户")
    assert "CWE-639" in data["knowledge_refs"]
    assert 0.0 <= data["quality_score"] <= 1.0


def test_signal_type_mapping():
    """不同漏洞类型映射到不同 signal_type。"""
    record = {**VALID_RECORD, "vuln_type": "privilege_escalation"}
    data = _post(record).json()
    assert data["signal_type"] == "privilege_escalation_pattern"


def test_invalid_vuln_type_rejected():
    """漏洞类型越界返回 422。"""
    record = {**VALID_RECORD, "vuln_type": "not_a_type"}
    resp = _post(record)
    assert resp.status_code == 422


def test_invalid_conclusion_rejected():
    """结论枚举校验（confirmed/suspected/false_positive 之外拒绝）。"""
    record = {**VALID_RECORD, "conclusion": "maybe"}
    resp = _post(record)
    assert resp.status_code == 422


def test_empty_attack_chain_rejected():
    """攻击链为空返回 422（后端写库前同样校验）。"""
    record = {**VALID_RECORD, "attack_chain": []}
    resp = _post(record)
    assert resp.status_code == 422


def test_quality_score_reflects_completeness():
    """质量评分随记录完整度变化：confirmed + 证据齐全 > suspected 缺证据。"""
    rich = _post(VALID_RECORD).json()["quality_score"]
    poor_record = {
        "vuln_type": "idor",
        "attack_chain": [{"step": 1, "action": "访问接口", "result": ""}],
        "conclusion": "suspected",
        "key_params": [],
        "key_evidence": [],
        "expert_notes": "",
    }
    poor = _post(poor_record).json()["quality_score"]
    assert rich > poor


def test_knowledge_refs_include_dev_mindset_pattern():
    """knowledge_refs 引用开发者思维库匹配的模式（模块一联动）。"""
    data = _post(VALID_RECORD).json()
    mindset_refs = [r for r in data["knowledge_refs"] if r.startswith("dev_mindset/")]
    assert mindset_refs, f"应引用至少一个思维模式，实际：{data['knowledge_refs']}"


def test_false_positive_still_produces_signal():
    """误报记录同样产出信号（作为反向样本），但标注在抽象描述中。"""
    record = {**VALID_RECORD, "conclusion": "false_positive"}
    data = _post(record).json()
    assert data["abstract_pattern"]
    assert "误报" in data["abstract_pattern"]


def test_llm_enriches_abstract_pattern(monkeypatch):
    """LLM 可用时润色抽象描述与测试模板。"""
    async def fake_chat_json(system_prompt, user_prompt, history=None, temperature=0.2):
        return {"abstract_pattern": "低权限用户替换资源 ID 后读取他人订单数据", "test_template": "登录 → 抓包 → 改 ID → 比对响应"}

    monkeypatch.setattr(es.llm, "available", True)
    monkeypatch.setattr(es.llm, "chat_json", fake_chat_json)
    data = _post(VALID_RECORD).json()
    assert data["abstract_pattern"].startswith("低权限用户")
    assert data["model"] != "rule-engine"
    assert data["fallback"] is False
