"""P5 内部报告路由自测（lead 负责在 main.py 接线，这里用 TestClient 保证 router 本身正确）。

覆盖契约 §4：空 markdown → 400；渲染异常 → 503 ``{"code":"PDF_UNAVAILABLE"}``；成功 →
``application/pdf`` + ``Content-Disposition: inline; filename=report-{task_id}.pdf``；
``/compose`` 直接返回九段 JSON；``AI_REQUIRE_INTERNAL_TOKEN=1`` 时缺 token → 401。
"""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.report.pdf import weasyprint_available
from app.routers import report_internal

PDF_URL = "/api/internal/v1/report/pdf"
COMPOSE_URL = "/api/internal/v1/report/compose"

SAMPLE_DATA = {
    "task": {"id": "t-1", "target_url": "http://lab.local:18100", "mode": "continuous",
             "state": "stopped", "authorization_ref": "ENG-2026-001"},
    "tree": {"target": {"base_url": "http://lab.local:18100"},
             "hypotheses": [{"id": "h-1", "claim": "introspection", "status": "open"}]},
    "findings": [{"id": "f-1", "title": "introspection 开放", "severity": "medium",
                  "status": "confirmed", "evidence_ids": ["ev-1"]}],
    "evidence": [{"id": "ev-1", "type": "http_exchange", "source": "POST /graphql",
                  "summary": "200"}],
    "kind": "final",
    "reason": "模型 ready_to_report",
}


@pytest.fixture()
def client() -> TestClient:
    app = FastAPI()
    app.include_router(report_internal.router)
    return TestClient(app)


def test_pdf_rejects_empty_markdown(client):
    response = client.post(PDF_URL, json={"task_id": "t-1", "title": "x", "markdown": "   "})
    assert response.status_code == 400


def test_pdf_returns_503_when_render_fails(client, monkeypatch):
    def boom(title: str, markdown: str) -> bytes:
        raise RuntimeError("weasyprint unavailable: simulated")

    monkeypatch.setattr(report_internal, "render_pdf", boom)
    response = client.post(PDF_URL, json={"task_id": "t-1", "title": "x",
                                          "markdown": "# 执行摘要\n正文"})
    assert response.status_code == 503
    assert response.json()["code"] == "PDF_UNAVAILABLE"


def test_compose_returns_nine_sections(client):
    response = client.post(COMPOSE_URL, json=SAMPLE_DATA)
    assert response.status_code == 200
    payload = response.json()
    assert [item["order"] for item in payload["sections"]] == list(range(1, 10))
    assert payload["sections"][0]["title"] == "一、执行摘要"
    assert "## 一、执行摘要" in payload["markdown"]
    assert set(payload["five_lens"]) == {"attack_surface", "dataflow", "code_audit",
                                         "business", "evidence_chain"}


def test_compose_accepts_empty_body(client):
    response = client.post(COMPOSE_URL, json={})
    assert response.status_code == 200
    assert response.json()["markdown"].count("insufficient_data") >= 9


def test_internal_token_required_when_enabled(client, monkeypatch):
    monkeypatch.setenv("AI_REQUIRE_INTERNAL_TOKEN", "1")
    monkeypatch.setenv("INTERNAL_API_TOKEN", "s3cr3t")
    assert client.post(COMPOSE_URL, json=SAMPLE_DATA).status_code == 401
    assert client.post(COMPOSE_URL, json=SAMPLE_DATA,
                       headers={"X-Internal-Token": "wrong"}).status_code == 401
    ok = client.post(COMPOSE_URL, json=SAMPLE_DATA, headers={"X-Internal-Token": "s3cr3t"})
    assert ok.status_code == 200


def test_pdf_returns_real_pdf(client):
    if not weasyprint_available():
        pytest.skip("宿主无 weasyprint；容器内 aias-ai 覆盖此用例")
    response = client.post(PDF_URL, json={
        "task_id": "task-abc",
        "title": "测试报告",
        "markdown": "# 执行摘要\n\n中文正文。\n\n## 五、发现详情\n\n- 项目\n",
    })
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"] == 'inline; filename="report-task-abc.pdf"'
    assert response.content[:4] == b"%PDF"
    assert len(response.content) > 5 * 1024
