"""``app/routers/company_api`` 的单测：八条端点走真 FastAPI + 真 sqlite 的全链路。

**为什么不用 mock store**：这一层要证明的正是"HTTP → service → store → 库"这条链
是通的（JSON 字段名对不对、错误码是不是 400/404/409、``delete_assets`` 这类查询参数
有没有真的生效）。mock 掉 store 以后这些一条都证明不了。

覆盖的语义：

* 创建时非法范围**不阻断**合法范围（201 + ``result.invalid`` 计数）；
* 同名创建 409、空名 400、超 200 条 400（``code`` 字段逐个断言）；
* 删除两种模式：``delete_assets=false`` 资产脱钩保留、``=true`` 连资产一起删；
* ``POST/PUT /scope`` 的追加 vs 替换，以及"有非法项整批拒绝、旧规则不动"；
* ``POST /reattribute`` 真的把 ``assets.company_id`` 写进库（不是只返回个数）；
* 资产图降级：图抛异常也**不许**回滚已提交的库，响应体里 ``graph="degraded"``。
"""

from __future__ import annotations

import sqlite3
import time
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.company.service import CompanyService
from app.company.store import CompanyStore
from app.db.conn import open_db
from app.routers import company_api


class RecordingGraph:
    """鸭子类型的资产图替身：记录调用，并按协议返回。"""

    def __init__(self) -> None:
        self.upserts: list[dict[str, Any]] = []
        self.deletes: list[int] = []
        self.resolves: list[dict[str, str]] = []

    def upsert_company(self, name: str, *, icp: Any = (), domains: Any = (),
                       cidrs: Any = ()) -> int:
        self.upserts.append({"name": name, "icp": list(icp),
                             "domains": list(domains), "cidrs": list(cidrs)})
        return len(self.upserts)

    def delete_by_company(self, company_id: int) -> int:
        self.deletes.append(int(company_id))
        return 0

    def resolve_company(self, root_domain: str = "", ip: str = "",
                        icp: str = "") -> int | None:
        self.resolves.append({"root_domain": root_domain, "ip": ip, "icp": icp})
        return 42 if root_domain else None


class BrokenGraph:
    """图写失败替身：库已提交，图这一侧炸掉时必须降级而不是 500。"""

    def upsert_company(self, name: str, **kwargs: Any) -> int:
        raise RuntimeError("graph is down")

    def delete_by_company(self, company_id: int) -> int:
        raise RuntimeError("graph is down")


@pytest.fixture(autouse=True)
def _reset_service() -> Any:
    """每个用例结束后把模块级单例清掉，避免用例之间串库。"""
    yield
    company_api.set_service(None)


@pytest.fixture()
def db() -> sqlite3.Connection:
    conn = open_db(":memory:")
    yield conn
    conn.close()


def _client(service: CompanyService) -> TestClient:
    """把 service 注入 router，挂到一个最小 FastAPI 上（不碰 app.main）。"""
    company_api.set_service(service)
    app = FastAPI()
    app.include_router(company_api.router)
    return TestClient(app)


@pytest.fixture()
def service(db: sqlite3.Connection) -> CompanyService:
    return CompanyService(CompanyStore(db))


@pytest.fixture()
def client(service: CompanyService) -> TestClient:
    return _client(service)


def _create(client: TestClient, name: str = "Acme 科技", **extra: Any) -> dict[str, Any]:
    response = client.post("/api/v1/companies", json={"name": name, **extra})
    assert response.status_code == 201, response.text
    return response.json()


# --------------------------------------------------------------------- 全链路


def test_create_list_get_scope_roundtrip(client: TestClient) -> None:
    body = _create(client, "Acme 科技", logo="http://cdn/logo.png", scope=[
        {"value": "acme.com"},
        {"value": "10.0.0.0/24"},
        {"kind": "icp", "value": "京ICP备1234号-1"},
        {"value": "10.0.0.0/8"},          # 网段过宽 → 非法，但不阻断其它三条
    ], reason="首批")

    assert body["company"]["name"] == "Acme 科技"
    assert body["company"]["nkey"] == "acme 科技"
    assert body["company"]["logo"] == "http://cdn/logo.png"
    assert body["result"]["added"] == 3
    assert body["result"]["invalid"] == 1
    assert [rule["kind"] for rule in body["scope"]] == ["domain", "cidr", "icp"]
    assert body["graph"] == "skipped"      # 没配图

    company_id = body["company"]["id"]
    listed = client.get("/api/v1/companies").json()
    assert listed["count"] == 1
    assert listed["companies"][0]["company"]["id"] == company_id
    assert listed["companies"][0]["asset_count"] == 0

    detail = client.get(f"/api/v1/companies/{company_id}").json()
    assert detail["company"]["nkey"] == "acme 科技"
    assert len(detail["scope"]) == 3
    assert detail["warning"] is None

    scope = client.get(f"/api/v1/companies/{company_id}/scope").json()
    assert scope["count"] == 3
    assert {rule["kind"] for rule in scope["scope"]} == {"domain", "cidr", "icp"}
    assert scope["warning"] is None


def test_create_conflict_is_409_and_empty_name_is_400(client: TestClient) -> None:
    _create(client, "Acme Corp")

    conflict = client.post("/api/v1/companies", json={"name": " acme   corp "})
    assert conflict.status_code == 409
    assert conflict.json()["detail"]["code"] == "company_name_conflict"

    blank = client.post("/api/v1/companies", json={"name": "   "})
    assert blank.status_code == 400
    assert blank.json()["detail"]["code"] == "invalid_company"


def test_create_rejects_more_than_200_inputs(client: TestClient) -> None:
    too_many = [{"value": f"h{index}.example.com"} for index in range(201)]
    response = client.post("/api/v1/companies",
                           json={"name": "Too Many", "scope": too_many})
    assert response.status_code == 400
    detail = response.json()["detail"]
    assert detail["code"] == "invalid_scope"
    assert "200" in detail["message"]
    # 整批拒绝：公司一行都不该被建出来
    assert client.get("/api/v1/companies").json()["count"] == 0


def test_missing_company_returns_404(client: TestClient) -> None:
    for method, path, kwargs in (
        ("get", "/api/v1/companies/999", {}),
        ("delete", "/api/v1/companies/999", {}),
        ("get", "/api/v1/companies/999/scope", {}),
        ("post", "/api/v1/companies/999/scope", {"json": {"inputs": []}}),
        ("put", "/api/v1/companies/999/scope", {"json": {"inputs": []}}),
    ):
        response = getattr(client, method)(path, **kwargs)
        assert response.status_code == 404, (method, path, response.text)
        assert response.json()["detail"]["code"] == "company_not_found"


# --------------------------------------------------------------------- 删除


def test_delete_detaches_assets_by_default(service: CompanyService,
                                           client: TestClient,
                                           db: sqlite3.Connection) -> None:
    company_id = _create(client)["company"]["id"]
    db.execute(
        "INSERT INTO assets(id, kind, name, company_id, company_source, created_at) "
        "VALUES ('a1', 'host', 'www.acme.com', ?, 'scope', ?)",
        (company_id, time.time()))

    response = client.delete(f"/api/v1/companies/{company_id}")
    assert response.status_code == 200
    body = response.json()
    assert body["deleted"] is True
    assert body["assets_deleted"] == 0
    # 资产还在，只是脱钩
    row = db.execute("SELECT company_id FROM assets WHERE id = 'a1'").fetchone()
    assert row is not None and row["company_id"] is None
    assert client.get(f"/api/v1/companies/{company_id}").status_code == 404

    again = client.delete(f"/api/v1/companies/{company_id}")
    assert again.status_code == 404


def test_delete_with_assets_purges(service: CompanyService, client: TestClient,
                                   db: sqlite3.Connection) -> None:
    company_id = _create(client)["company"]["id"]
    for index in range(3):
        db.execute(
            "INSERT INTO assets(id, kind, name, company_id, company_source, created_at) "
            "VALUES (?, 'host', ?, ?, 'scope', ?)",
            (f"a{index}", f"h{index}.acme.com", company_id, time.time()))

    response = client.delete(f"/api/v1/companies/{company_id}?delete_assets=true")
    assert response.status_code == 200
    assert response.json()["assets_deleted"] == 3
    remaining = db.execute("SELECT COUNT(*) AS n FROM assets").fetchone()["n"]
    assert remaining == 0


# --------------------------------------------------------------------- 范围写入


def test_scope_post_appends_and_put_replaces(client: TestClient) -> None:
    company_id = _create(client)["company"]["id"]

    added = client.post(f"/api/v1/companies/{company_id}/scope",
                        json={"inputs": [{"value": "a.com"}, {"value": "b.com"}]})
    assert added.status_code == 200
    assert (added.json()["added"], added.json()["skipped"]) == (2, 0)

    duplicate = client.post(f"/api/v1/companies/{company_id}/scope",
                            json={"inputs": [{"value": "a.com"}]})
    assert (duplicate.json()["added"], duplicate.json()["skipped"]) == (0, 1)

    replaced = client.put(f"/api/v1/companies/{company_id}/scope",
                          json={"inputs": [{"value": "c.com"}]})
    assert replaced.status_code == 200
    assert replaced.json()["added"] == 1
    scope = client.get(f"/api/v1/companies/{company_id}/scope").json()
    assert [rule["domain"] for rule in scope["scope"]] == ["c.com"]


def test_scope_put_rejects_invalid_without_touching_old_rules(client: TestClient) -> None:
    company_id = _create(client, scope=[{"value": "a.com"}])["company"]["id"]

    rejected = client.put(f"/api/v1/companies/{company_id}/scope",
                          json={"inputs": [{"value": "d.com"}, {"value": "1.2.3.4/8"}]})
    assert rejected.status_code == 400
    assert rejected.json()["detail"]["code"] == "invalid_scope"
    scope = client.get(f"/api/v1/companies/{company_id}/scope").json()
    assert [rule["domain"] for rule in scope["scope"]] == ["a.com"]


# --------------------------------------------------------------------- 重算


def test_reattribute_endpoint_writes_company_id(client: TestClient,
                                                service: CompanyService,
                                                db: sqlite3.Connection) -> None:
    company_id = _create(client, scope=[{"value": "acme.com"}])["company"]["id"]
    db.execute(
        "INSERT INTO assets(id, kind, name, company_id, company_source, created_at) "
        "VALUES ('a1', 'host', 'www.acme.com', NULL, NULL, ?)", (time.time(),))
    db.execute(
        "INSERT INTO assets(id, kind, name, company_id, company_source, created_at) "
        "VALUES ('a2', 'host', 'other.test', NULL, NULL, ?)", (time.time(),))

    response = client.post("/api/v1/companies/reattribute")
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["scanned"], body["attributed"], body["skipped"]) == (2, 1, 1)
    assert body["warning"] is None

    rows = {row["id"]: (row["company_id"], row["company_source"])
            for row in db.execute("SELECT id, company_id, company_source FROM assets")}
    assert rows == {"a1": (company_id, "scope"), "a2": (None, None)}


# --------------------------------------------------------------------- 资产图


def test_graph_failure_degrades_but_keeps_db(db: sqlite3.Connection) -> None:
    store = CompanyStore(db)
    client = _client(CompanyService(store, graph=BrokenGraph()))

    created = client.post("/api/v1/companies",
                          json={"name": "Acme", "scope": [{"value": "acme.com"}]})
    assert created.status_code == 201
    assert created.json()["graph"] == "degraded"
    # 图炸了但库必须留着：这是"先写库、图是派生视图"的全部意义
    assert len(store.list_companies()) == 1

    company_id = created.json()["company"]["id"]
    deleted = client.delete(f"/api/v1/companies/{company_id}")
    assert deleted.status_code == 200
    assert deleted.json()["graph"] == "degraded"
    assert store.list_companies() == []


def test_graph_receives_identity_keys_and_resolve_falls_back(db: sqlite3.Connection) -> None:
    graph = RecordingGraph()
    service = CompanyService(CompanyStore(db), graph=graph)
    client = _client(service)

    created = client.post("/api/v1/companies", json={
        "name": "Acme",
        "scope": [{"value": "acme.com"}, {"value": "10.0.0.0/24"},
                  {"kind": "icp", "value": "京ICP备1234号-1"}],
    })
    assert created.status_code == 201
    assert created.json()["graph"] == "ok"
    assert graph.upserts == [{"name": "Acme", "icp": ["京icp备1234号-1"],
                              "domains": ["acme.com"], "cidrs": ["10.0.0.0/24"]}]

    company_id = created.json()["company"]["id"]
    assert service.resolve("www.acme.com") == {"company_id": company_id, "source": "store"}
    # 库里没有的域名才问图（图可能比库新），并如实标出来源
    assert service.resolve("graph-only.test") == {"company_id": 42, "source": "graph"}
    assert service.resolve("") == {"company_id": None, "source": "none"}
    assert graph.resolves == [{"root_domain": "graph-only.test", "ip": "", "icp": ""}]

    client.delete(f"/api/v1/companies/{company_id}")
    assert graph.deletes == [company_id]
