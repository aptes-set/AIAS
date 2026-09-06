"""模块三：AI 黑盒数据流追踪接口测试（extract-keywords + analyze-dataflow）。"""
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import dataflow as df

client = TestClient(app)


@pytest.fixture(autouse=True)
def no_llm(monkeypatch):
    monkeypatch.setattr(df.llm, "available", False)


CAPTURED_REQUESTS = [
    {
        "request_id": "r1",
        "url": "https://example-target.com/api/order/detail?id=12345",
        "method": "GET",
        "headers": {"Authorization": "Bearer ***"},
        "params": {"id": "12345"},
        "response_status": 200,
        "response_body_sample": '{"data":{"user_id":"67890","phone":"13812341234"}}',
        "trigger_page": "/order/list",
    },
    {
        "request_id": "r2",
        "url": "https://example-target.com/api/user/login",
        "method": "POST",
        "headers": {},
        "params": {"username": "demo", "password": "***", "token": "abc"},
        "response_status": 200,
        "response_body_sample": '{"code":200}',
        "trigger_page": "/login",
    },
    {
        "request_id": "r3",
        "url": "https://example-target.com/api/bill/query?bill_no=SN20260906001",
        "method": "GET",
        "headers": {},
        "response_status": 200,
        "response_body_sample": '{"amount":99.5,"status":1}',
        "trigger_page": "/bill",
    },
]


def _extract(payload):
    return client.post("/api/v1/extract-keywords", json=payload)


def _analyze(payload):
    return client.post("/api/v1/analyze-dataflow", json=payload)


def test_extract_keywords_from_requests():
    """从捕获请求中提取关键词并正确分类。"""
    data = _extract({"requests": CAPTURED_REQUESTS}).json()
    kw_map = {k["name"]: k for k in data["keywords"]}
    assert kw_map["id"]["type"] == "resource_id" and kw_map["id"]["risk_level"] == "high"
    assert kw_map["token"]["type"] == "session_credential" and kw_map["token"]["risk_level"] == "none"
    assert kw_map["bill_no"]["type"] == "business_ref" and kw_map["bill_no"]["risk_level"] == "medium"
    assert kw_map["id"]["risk_level"] == "high"
    assert "敏感数据" in kw_map["id"]["evidence"] or "响应样例" in kw_map["id"]["evidence"]


def test_extract_keywords_from_html():
    """页面 HTML/JS 中出现的 id 后缀参数同样被标注。"""
    data = _extract({"page_html": "<script>var order_id='123'; var phone='13812341234';</script>", "requests": []}).json()
    kw_map = {k["name"]: k for k in data["keywords"]}
    assert "order_id" in kw_map and kw_map["order_id"]["type"] == "resource_id"
    assert "phone" in kw_map and kw_map["phone"]["type"] == "pii"


def test_extract_empty_input_rejected():
    """三类输入全空时返回 422。"""
    resp = _extract({"page_html": "", "js_snippets": [], "requests": []})
    assert resp.status_code == 422


def test_extract_numeric_path_segment_as_resource_id():
    """URL 路径末段纯数字被识别为资源标识。"""
    data = _extract({"requests": [{"url": "https://example-target.com/api/user/10086/profile", "method": "GET",
                                   "response_status": 200, "response_body_sample": "{}"}]}).json()
    names = {k["name"] for k in data["keywords"]}
    assert "10086" in names


def test_analyze_dataflow_produces_idor_findings():
    """数据流推理输出 idor 风险发现与测试建议。"""
    kw = _extract({"requests": CAPTURED_REQUESTS}).json()["keywords"]
    data = _analyze({"requests": CAPTURED_REQUESTS, "keywords": kw}).json()
    findings = data["risk_findings"]
    assert findings, "应产出至少一条风险发现"
    top = findings[0]
    assert top["param"] and top["endpoint"] and top["risk_type"]
    assert 0.0 <= top["confidence"] <= 1.0
    assert top["reasoning"] and top["test_suggestion"]
    assert any(f["risk_type"] == "idor" for f in findings)
    assert data["analyzed_requests"] == 3


def test_analyze_dataflow_confidence_ordering():
    """风险发现按置信度降序排列。"""
    kw = _extract({"requests": CAPTURED_REQUESTS}).json()["keywords"]
    data = _analyze({"requests": CAPTURED_REQUESTS, "keywords": kw}).json()
    confs = [f["confidence"] for f in data["risk_findings"]]
    assert confs == sorted(confs, reverse=True)


def test_analyze_dataflow_requires_requests():
    """数据流图缺少 requests 时返回 422。"""
    resp = _analyze({"nodes": [], "requests": [], "keywords": []})
    assert resp.status_code == 422


def test_analyze_dataflow_pii_detection():
    """响应含 PII 时置信度更高（0.82 档）。"""
    kw = _extract({"requests": [CAPTURED_REQUESTS[0]]}).json()["keywords"]
    data = _analyze({"requests": [CAPTURED_REQUESTS[0]], "keywords": kw}).json()
    idor = next(f for f in data["risk_findings"] if f["risk_type"] == "idor")
    assert idor["confidence"] >= 0.8


def test_analyze_dataflow_state_field_logic_bypass():
    """状态字段提交 → logic_bypass 发现。"""
    req = {"url": "https://example-target.com/api/order/pay", "method": "POST",
           "params": {"order_id": "1", "status": "paid"},
           "response_status": 200, "response_body_sample": "{}"}
    kw = _extract({"requests": [req]}).json()["keywords"]
    data = _analyze({"requests": [req], "keywords": kw}).json()
    assert any(f["risk_type"] == "logic_bypass" for f in data["risk_findings"])


def test_analyze_dataflow_dedupes_param_endpoint_pairs():
    """同参数+同端点不重复产出发现。"""
    req = {"url": "https://example-target.com/api/order/detail?id=1", "method": "GET",
           "response_status": 200, "response_body_sample": "x" * 60}
    kw = _extract({"requests": [req]}).json()["keywords"]
    data = _analyze({"requests": [req, dict(req)], "keywords": kw}).json()
    pairs = [(f["param"], f["endpoint"]) for f in data["risk_findings"]]
    assert len(pairs) == len(set(pairs))


def test_analyze_dataflow_llm_merge(monkeypatch):
    """LLM 可用时输出被合并：新参数追加、同端点取更高置信度。"""
    async def fake_chat_json(system_prompt, user_prompt, history=None, temperature=0.2):
        return {"risk_findings": [
            {"param": "coupon_code", "endpoint": "GET /api/order/detail?id=12345", "risk_type": "logic_bypass",
             "confidence": 0.9, "reasoning": "优惠券码可复用", "test_suggestion": "重放优惠码"},
        ]}

    monkeypatch.setattr(df.llm, "available", True)
    monkeypatch.setattr(df.llm, "chat_json", fake_chat_json)
    kw = _extract({"requests": CAPTURED_REQUESTS}).json()["keywords"]
    data = _analyze({"requests": CAPTURED_REQUESTS, "keywords": kw}).json()
    assert data["model"] != "rule-engine"
    assert any(f["param"] == "coupon_code" for f in data["risk_findings"])
