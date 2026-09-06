"""模块一：开发者思维库接口测试（analyze-dev-mindset）。"""
import pytest
from fastapi.testclient import TestClient

from app.cache import TTLCache
from app.main import app
from app.services import dev_mindset as dm

client = TestClient(app)

VULN_TYPES_ALLOWED = {"idor", "privilege_escalation", "unauthorized_access", "logic_bypass",
                      "injection", "info_disclosure", "insecure_config", "data_exposure", "dos", "other"}


@pytest.fixture(autouse=True)
def fresh_cache(monkeypatch):
    monkeypatch.setattr(dm, "cache", TTLCache())


@pytest.fixture(autouse=True)
def no_llm(monkeypatch):
    monkeypatch.setattr(dm.llm, "available", False)


def _post(payload):
    return client.post("/api/v1/analyze-dev-mindset", json=payload)


def test_match_permission_postponed_pattern():
    """代码特征命中"权限校验后置"模式：返回该模式与 idor 预判。"""
    resp = _post({
        "code_features": ["Controller 直接 selectById 无归属校验", "前端隐藏按钮而非后端拦截"],
        "api_patterns": ["GET /api/order/detail?id=123"],
        "framework_hints": ["Spring Boot"],
    })
    assert resp.status_code == 200
    data = resp.json()
    names = [p["pattern_name"] for p in data["matched_patterns"]]
    assert any("权限校验后置" in n for n in names), names
    assert data["predicted_vuln_types"]
    assert all(t in VULN_TYPES_ALLOWED for t in data["predicted_vuln_types"])
    assert data["fallback"] is True          # 未配置 LLM 时走规则引擎
    assert data["model"] == "rule-engine"


def test_match_returns_confidence_and_cwe():
    """匹配模式携带置信度与 CWE 引用。"""
    resp = _post({
        "code_features": ["越权访问他人订单数据", "资源 ID 直接传入未校验归属"],
        "api_patterns": [],
        "framework_hints": [],
    })
    data = resp.json()
    assert data["matched_patterns"], "至少应命中一个思维模式"
    top = data["matched_patterns"][0]
    assert 0.0 <= top["confidence"] <= 1.0
    assert isinstance(top["cwe_refs"], list)
    assert top["evidence"]


def test_empty_input_rejected():
    """三类线索全部为空时返回 422。"""
    resp = _post({"code_features": [], "api_patterns": [], "framework_hints": []})
    assert resp.status_code == 422


def test_risk_modules_extracted_from_api_patterns():
    """风险模块从 API 模式中提取路径。"""
    resp = _post({
        "code_features": ["无权限注解"],
        "api_patterns": ["GET /api/order/detail?id=123", "POST /api/user/update"],
        "framework_hints": [],
    })
    data = resp.json()
    assert any("/api/order" in m for m in data["risk_modules"]), data["risk_modules"]


def test_cache_hit_on_repeat():
    """相同输入第二次请求命中缓存。"""
    payload = {
        "code_features": ["硬编码密钥 password=123456"],
        "api_patterns": [],
        "framework_hints": [],
    }
    first = _post(payload).json()
    second = _post(payload).json()
    assert first["cached"] is False
    assert second["cached"] is True
    assert first["matched_patterns"] == second["matched_patterns"]


def test_insecure_config_pattern_predicted():
    """Spring Security 配置错误特征 → insecure_config 类预判。"""
    resp = _post({
        "code_features": ["antMatchers /** permitAll", "csrf disable"],
        "api_patterns": ["GET /api/admin/users"],
        "framework_hints": ["Spring Security"],
    })
    data = resp.json()
    assert data["matched_patterns"]
    assert any(t in ("insecure_config", "unauthorized_access", "idor") for t in data["predicted_vuln_types"])


def test_llm_enrichment_used_when_available(monkeypatch):
    """LLM 可用时采用其推理结果（predicted_vuln_types/risk_modules/explanation）。"""
    async def fake_chat_json(system_prompt, user_prompt, history=None, temperature=0.2):
        return {
            "predicted_vuln_types": ["idor", "logic_bypass"],
            "risk_modules": ["/api/order/**"],
            "explanation": "权限校验后置模式导致订单接口可越权遍历。",
        }

    monkeypatch.setattr(dm.llm, "available", True)
    monkeypatch.setattr(dm.llm, "chat_json", fake_chat_json)
    resp = _post({
        "code_features": ["Controller 无 @PreAuthorize"],
        "api_patterns": ["GET /api/order/detail?id=1"],
        "framework_hints": [],
    })
    data = resp.json()
    assert data["fallback"] is False
    assert data["predicted_vuln_types"] == ["idor", "logic_bypass"]
    assert "/api/order/**" in data["risk_modules"]
    assert "越权" in data["explanation"]


def test_llm_invalid_output_falls_back(monkeypatch):
    """LLM 输出不合规（漏洞类型越界）时降级规则引擎。"""
    async def fake_chat_json(system_prompt, user_prompt, history=None, temperature=0.2):
        return {"predicted_vuln_types": ["made_up_type"], "risk_modules": [], "explanation": ""}

    monkeypatch.setattr(dm.llm, "available", True)
    monkeypatch.setattr(dm.llm, "chat_json", fake_chat_json)
    resp = _post({
        "code_features": ["Controller 无 @PreAuthorize"],
        "api_patterns": ["GET /api/order/detail?id=1"],
        "framework_hints": [],
    })
    data = resp.json()
    assert data["fallback"] is True
    assert all(t in VULN_TYPES_ALLOWED for t in data["predicted_vuln_types"])


def test_overlong_input_truncated_not_error():
    """超长输入被安全截断而非报错。"""
    resp = _post({
        "code_features": ["x" * 4000],
        "api_patterns": [],
        "framework_hints": [],
    })
    assert resp.status_code == 200
