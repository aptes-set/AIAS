"""HTTP API contract tests for research + intent routers."""
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_research_capabilities():
    r = client.get("/api/v1/research/capabilities")
    assert r.status_code == 200
    data = r.json()["data"]
    assert "campaign" in data["stages"]
    assert data["safety"]["metadata_blocked"] is True


def test_surface_endpoint():
    r = client.post("/api/v1/research/surface",
                    json={"js": 'fetch("/api/user/1?id=1")'})
    assert r.status_code == 200
    assert r.json()["data"]["stats"]["endpoints"] >= 1


def test_taint_endpoint():
    r = client.post("/api/v1/research/taint", json={
        "code": "const id = req.query.id; db.query('select * from u where id=' + id)",
        "language": "javascript",
    })
    assert r.status_code == 200
    data = r.json()["data"]
    assert data["summary"]["flows"] >= 1
    assert data["flows"][0]["cwe"] == "CWE-89"


def test_patchdiff_endpoint():
    diff = (
        "--- a/x.py\n+++ b/x.py\n@@ -1,1 +1,2 @@\n"
        "-    db.execute('select * from u where id=' + uid)\n"
        "+    uid = int(uid)\n+    db.execute('select * from u where id = ?', (uid,))\n"
    )
    r = client.post("/api/v1/research/patch-diff", json={"diff": diff})
    assert r.status_code == 200
    assert r.json()["data"]["summary"]["fixed_vuln"] >= 1


def test_plan_endpoint_is_offline():
    r = client.post("/api/v1/research/plan", json={
        "target": "http://127.0.0.1:8000",
        "js": 'fetch("/api/item?id=1")',
        "allowlist": ["127.0.0.1"],
        "allowPrivate": True,
        "budget": 10,
    })
    assert r.status_code == 200
    data = r.json()["data"]
    assert data["plan"]["probes"]
    assert data["precheck"]["ok"] is False  # authorization not confirmed in plan


def test_campaign_requires_authorization():
    r = client.post("/api/v1/research/campaign", json={
        "target": "http://127.0.0.1:8000",
        "js": 'fetch("/api/item?id=1")',
        "allowlist": ["127.0.0.1"],
        "allowPrivate": True,
        "authorizationConfirmed": False,
    })
    assert r.status_code == 200
    assert r.json()["code"] == 400


def test_campaign_requires_allowlist():
    r = client.post("/api/v1/research/campaign", json={
        "target": "http://127.0.0.1:8000",
        "authorizationConfirmed": True,
    })
    assert r.json()["code"] == 400


def test_chain_endpoint():
    r = client.post("/api/v1/research/chain", json={
        "findings": [{"id": "R-1", "cwe": "CWE-22", "endpoint": "GET /download"}],
    })
    assert r.status_code == 200
    assert r.json()["data"]["stats"]["nodes"] == 1


def test_intent_endpoint_chinese_ctf():
    r = client.post("/api/v1/intent/analyze", json={
        "text": "CTF web 题，源码给了，目标拿 flag",
    })
    assert r.status_code == 200
    data = r.json()["data"]
    assert data["task_type"] == "ctf"
    assert data["ctf"]["category"] == "web"
    assert data["plan"]["phases"]


def test_intent_requires_text():
    r = client.post("/api/v1/intent/analyze", json={"text": ""})
    assert r.status_code == 422
