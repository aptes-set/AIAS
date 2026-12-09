"""CP-5 新增 API 路由测试（TestClient，不依赖真实目标/LLM）。"""
import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture
def client():
    return TestClient(app)


def test_plan_upload_endpoint(client):
    r = client.post("/api/v1/agent/users/1/pentest/plan", json={
        "signal": "POST https://t.example/upload.php multipart 文件上传",
        "family": "upload",
        "uploadUrl": "https://t.example/upload.php",
        "fieldName": "file",
        "landingTemplate": "https://t.example/files/{filename}",
        "marker": "UNITMARK",
        "maxBranches": 1,
    })
    body = r.json()
    assert body["code"] == 200
    data = body["data"]
    assert data["family"] == "upload"
    assert data["count"] == 1
    b = data["branches"][0]
    assert b["judge"]["kind"] == "upload_stored"
    assert len(b["steps"]) == 2


def test_plan_lfi_endpoint(client):
    r = client.post("/api/v1/agent/users/1/pentest/plan", json={
        "signal": "http://t.example/download?file=report.pdf 目录穿越",
        "family": "lfi",
        "maxBranches": 2,
    })
    data = r.json()["data"]
    assert data["family"] == "lfi"
    assert data["count"] == 2
    assert data["branches"][0]["judge"]["kind"] == "lfi"


def test_plan_deser_endpoint(client):
    r = client.post("/api/v1/agent/users/1/pentest/plan", json={
        "signal": "POST http://t.example/api?token=rO0ABXQABHRlc3Q= java serialized",
        "family": "deser",
        "maxBranches": 2,
    })
    data = r.json()["data"]
    assert data["family"] == "deser"
    assert data["count"] == 2
    assert data["details"]["format"] == "java"


def test_plan_deser_dotnet_uses_safe_probe(client):
    r = client.post("/api/v1/agent/users/1/pentest/plan", json={
        "signal": "http://t.example/api?viewstate=AAEAAAD/////AQAAAAAAAAAM BinaryFormatter",
    })
    data = r.json()["data"]
    assert data["ok"] is True
    assert data["details"]["format"] == "dotnet"


def test_attack_chain_endpoint(client):
    r = client.post("/api/v1/agent/users/1/pentest/attack-chain", json={
        "target": "http://t.example",
        "findings": [
            {"vuln_type": "sqli", "finding_id": 1, "confidence": 0.9,
             "location": "http://t/login"},
            {"vuln_type": "file_upload", "finding_id": 2, "confidence": 0.8,
             "location": "http://t/upload"},
            {"vuln_type": "business_logic", "finding_id": 3, "confidence": 0.7,
             "location": "http://t/pay"},
        ],
    })
    data = r.json()["data"]
    assert [s["vuln_type"] for s in data["steps"]] == ["sqli", "file_upload", "business_logic"]
    assert len(data["edges"]) == 2
    assert data["entry_tactic"] == "initial-access"
    assert data["terminal_tactic"] == "impact"
    assert data["confidence"] == 0.7


def test_attack_chain_endpoint_empty(client):
    r = client.post("/api/v1/agent/users/1/pentest/attack-chain",
                    json={"target": "http://t", "findings": []})
    data = r.json()["data"]
    assert data["steps"] == []
    assert len(data["missing"]) == 12
