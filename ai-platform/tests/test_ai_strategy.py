"""CP-9.3 专家策略元数据测试。"""

from fastapi.testclient import TestClient

from app.agents.strategy import build_strategy
from app.main import app


def test_families_sorted_by_weight():
    data = build_strategy()
    weights = [f["weight"] for f in data["families"]]
    assert weights == sorted(weights, reverse=True)
    assert len(data["families"]) == 8


def test_family_fields_complete():
    data = build_strategy()
    for f in data["families"]:
        assert f["name"] and f["label"] and f["group"]
        assert 0 < f["weight"] <= 1
        assert f["keywords"] and f["description"]


def test_layers_and_ranking():
    data = build_strategy()
    assert [l["name"] for l in data["layers"]] == ["规则层", "信号层", "分支层"]
    assert data["ranking"] == ["authz", "web", "business"]
    assert data["weights"]["idor"] == 1.0


def test_strategy_api():
    client = TestClient(app)
    r = client.get("/api/v1/agent/users/1/pentest/strategy")
    body = r.json()
    assert body["code"] == 200
    assert body["data"]["families"][0]["name"] == "idor"


def test_families_stay_in_sync_with_planners():
    from app.agents.authz import planner as authz
    from app.agents.web import planner as web
    names = {f["name"] for f in build_strategy()["families"]}
    assert names == set(authz.FAMILIES) | set(web.FAMILIES) | {"business"}
