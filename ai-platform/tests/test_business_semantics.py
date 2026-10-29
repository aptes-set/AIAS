"""CP-2 1.5 业务语义抽取 / 状态机推导测试。"""
import pytest

from app.services import js_extractor
from app.services import state_machine as sm


JS_SAMPLE = """
axios.post('/api/order/create', {sku: 1});
axios.get("/api/order/detail", {params: {id}});
fetch('/api/payment/callback', {method: 'POST'});
$.ajax({url: "/api/user/profile", type: "GET"});
var xhr = new XMLHttpRequest(); xhr.open('DELETE', '/api/cart/remove');
const u = "/api/coupon/redeem";
"""


def test_extract_apis_finds_methods_and_paths():
    apis = js_extractor.extract_api_paths(JS_SAMPLE, source="app.js")
    pairs = {(a["path"], a["method"]) for a in apis}
    assert ("/api/order/create", "POST") in pairs
    assert ("/api/order/detail", "GET") in pairs
    assert ("/api/payment/callback", "POST") in pairs
    assert ("/api/user/profile", "GET") in pairs
    assert ("/api/cart/remove", "DELETE") in pairs
    assert all(a["file"] == "app.js" for a in apis)


def test_extract_apis_dedupes():
    text = "axios.get('/api/a'); axios.get('/api/a');"
    apis = js_extractor.extract_api_paths(text)
    assert len([a for a in apis if a["path"] == "/api/a"]) == 1


def test_extract_apis_ignores_noise():
    assert js_extractor.extract_api_paths("") == []
    assert js_extractor.extract_api_paths("var x = 1; // nothing here") == []


def test_extract_business_entities():
    apis = js_extractor.extract_api_paths(JS_SAMPLE)
    entities = {e["name"]: e for e in js_extractor.extract_business_entities(apis)}
    assert "order" in entities
    assert "create" in entities["order"]["actions"]
    assert "payment" in entities or "coupon" in entities


def test_analyze_shape():
    out = js_extractor.analyze(JS_SAMPLE, source="app.js")
    assert out["api_count"] == len(out["apis"])
    assert out["entity_count"] == len(out["entities"])
    assert out["api_count"] >= 5


# ---------------- state machine ----------------

def _order_entity():
    apis = js_extractor.extract_api_paths(JS_SAMPLE)
    return [e for e in js_extractor.extract_business_entities(apis) if e["name"] == "order"]


def test_fallback_state_machine_order():
    out = sm._fallback_state_machine(_order_entity())
    assert out["source"] == "fallback_rule"
    order = out["entities"][0]
    assert order["states"]
    assert order["transitions"]
    assert order["risk_hypotheses"]


def test_fallback_unknown_entity_is_marked():
    out = sm._fallback_state_machine([{"name": "unknown_thing", "actions": {}, "apis": []}])
    assert out["entities"][0]["states"] == ["unknown"]


@pytest.mark.asyncio
async def test_infer_empty_entities():
    out = await sm.infer_state_machine([])
    assert out == {"entities": [], "source": "empty"}


@pytest.mark.asyncio
async def test_infer_uses_llm(monkeypatch):
    async def fake_chat_json(system, payload):
        return {"entities": [{"name": "order", "states": ["created", "paid"],
                              "transitions": [], "risk_hypotheses": []}]}

    monkeypatch.setattr("app.llm.chat_json", fake_chat_json)
    out = await sm.infer_state_machine(_order_entity())
    assert out["source"] == "llm"
    assert out["entities"][0]["states"] == ["created", "paid"]


@pytest.mark.asyncio
async def test_infer_falls_back_on_llm_error(monkeypatch):
    async def boom(system, payload):
        raise RuntimeError("llm down")

    monkeypatch.setattr("app.llm.chat_json", boom)
    out = await sm.infer_state_machine(_order_entity())
    assert out["source"] == "fallback_rule"
