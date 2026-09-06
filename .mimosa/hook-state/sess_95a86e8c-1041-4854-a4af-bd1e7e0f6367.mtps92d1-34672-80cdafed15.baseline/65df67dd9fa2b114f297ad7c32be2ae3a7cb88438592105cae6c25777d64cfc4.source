"""模块一验收测试：/health 与 /api/v1/chat 占位行为。"""
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_health_ok():
    res = client.get("/health")
    assert res.status_code == 200
    assert res.json() == {"status": "ok"}


def test_chat_placeholder():
    # 模块六后 chat 为真实 RAG 实现（LLM 未配置时退回知识库摘录模式），断言更新为真实契约
    res = client.post("/api/v1/chat", json={"question": "什么是SQL注入？"})
    assert res.status_code == 200
    body = res.json()
    assert body["answer"]
    assert isinstance(body["sources"], list)
    assert "fallback" in body and "model" in body


def test_chat_empty_question_rejected():
    res = client.post("/api/v1/chat", json={"question": ""})
    assert res.status_code == 422


def test_chat_overlong_question_rejected():
    res = client.post("/api/v1/chat", json={"question": "a" * 4001})
    assert res.status_code == 422
