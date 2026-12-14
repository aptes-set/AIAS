"""``app/routers/findings_api.py`` 验收：16 条路由全链路（TestClient + 内存库）。

跑的是**真路由 + 真 store**，注入的只是数据库（``FindingsService`` 持一个
``:memory:`` 连接）。因此每条断言都能落到具体数值上：

- 分页/过滤：``total`` / ``count`` / ``pages`` 与页内 id；
- 路由顺序：``/stats``、``/groups``、``/export``、``/asset-tree``、
  ``/retests/active`` 不会被 ``/{finding_id}`` 吃掉（全部 200 且形状正确）；
- 白名单：非法 status/severity → 400 且 ``detail.code`` 可分支；
- 复测：第二次 POST 409 + ``duplicate_active``，活跃列表条数对得上；
- 证据：绑定 → 列表 → 解绑，position 与条数逐步收敛。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_AI_PLATFORM = Path(__file__).resolve().parents[1]
if str(_AI_PLATFORM) not in sys.path:
    sys.path.insert(0, str(_AI_PLATFORM))

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.db import open_db, transaction  # noqa: E402
from app.findings.service import FindingsService  # noqa: E402
from app.routers import findings_api  # noqa: E402

PREFIX = findings_api.PREFIX


@pytest.fixture()
def svc():
    service = FindingsService(open_db(":memory:"))
    findings_api.set_service(service)
    yield service
    findings_api.set_service(None)
    service.close()


@pytest.fixture()
def client(svc: FindingsService) -> TestClient:
    app = FastAPI()
    app.include_router(findings_api.router)
    return TestClient(app)


def _seed(svc: FindingsService) -> list[int]:
    """三条 finding：t1 两条（critical/open + low/confirmed），t2 一条（medium/open）。"""
    first = svc.add("t1", node_id=1, vulnclass="CWE-639", name="越权读单",
                    severity="critical", summary="甲看乙的单", evidence="GET /o/9001",
                    asset_ids=["asset-a"])
    second = svc.add("t1", node_id=2, vulnclass="CWE-79", name="存储型 XSS",
                     severity="low", summary="评论未转义", evidence="POST /comment",
                     asset_ids=["asset-b"])
    third = svc.add("t2", node_id=1, vulnclass="CWE-89", name="SQL 注入",
                    severity="medium", summary="id 未参数化", evidence="GET /q?id=1'",
                    asset_ids=["asset-b"])
    svc.patch(second, {"status": "confirmed"})
    return [first, second, third]


def _company_and_assets(svc: FindingsService) -> int:
    with transaction(svc.conn) as cur:
        cur.execute("INSERT INTO companies(name, nkey, created_at, updated_at) "
                    "VALUES ('Acme', 'acme', 1, 1)")
        company_id = int(cur.lastrowid)
        cur.execute("INSERT INTO assets(id, kind, name, company_id, created_at) "
                    "VALUES ('asset-a', 'host', 'a.acme.example', ?, 1)", (company_id,))
        cur.execute("INSERT INTO assets(id, kind, name, created_at) "
                    "VALUES ('asset-b', 'endpoint', '/comment', 1)")
    return company_id


# ------------------------------------------------------------------ 列表/过滤


def test_list_pagination_shape(client: TestClient, svc: FindingsService):
    ids = _seed(svc)
    response = client.get(PREFIX, params={"page": 1, "page_size": 2})
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 3
    assert body["count"] == 2
    assert body["pages"] == 2
    assert body["page_size"] == 2
    assert [item["id"] for item in body["items"]] == [ids[2], ids[1]]
    assert body["items"][0]["name"] == "SQL 注入"

    page2 = client.get(PREFIX, params={"page": 2, "page_size": 2}).json()
    assert [item["id"] for item in page2["items"]] == [ids[0]]
    assert page2["total"] == 3


def test_list_filters(client: TestClient, svc: FindingsService):
    _seed(svc)
    by_task = client.get(PREFIX, params={"task_id": "t1"}).json()
    assert by_task["total"] == 2

    by_severity = client.get(PREFIX, params={"severity": "critical"}).json()
    assert by_severity["total"] == 1
    assert by_severity["items"][0]["vulnclass"] == "CWE-639"

    by_status = client.get(PREFIX, params={"status": "confirmed"}).json()
    assert by_status["total"] == 1

    by_q = client.get(PREFIX, params={"q": "注入"}).json()
    assert by_q["total"] == 1
    assert by_q["items"][0]["name"] == "SQL 注入"

    by_asset = client.get(PREFIX, params={"asset_ids": "asset-b"}).json()
    assert by_asset["total"] == 2


def test_list_rejects_bad_sort(client: TestClient, svc: FindingsService):
    _seed(svc)
    response = client.get(PREFIX, params={"sort": "evidence ASC"})
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "invalid_sort"


def test_company_filter(client: TestClient, svc: FindingsService):
    _seed(svc)
    company_id = _company_and_assets(svc)
    body = client.get(PREFIX, params={"company_id": company_id}).json()
    assert body["total"] == 1
    assert body["items"][0]["asset_ids"] == ["asset-a"]


# -------------------------------------------------- 静态段不被路径参数吃掉


def test_static_routes_win_over_finding_id(client: TestClient, svc: FindingsService):
    _seed(svc)
    for path, keys in (
        ("/stats", {"stats"}),
        ("/groups", {"groups", "total_groups", "total_findings"}),
        ("/asset-tree", {"tree"}),
        ("/export", {"items", "count"}),
        ("/retests/active", {"retests", "count"}),
    ):
        response = client.get(PREFIX + path)
        assert response.status_code == 200, path
        body = response.json()
        assert keys <= set(body), path
        assert body["code"] == 200


def test_stats_numbers(client: TestClient, svc: FindingsService):
    _seed(svc)
    stats = client.get(PREFIX + "/stats").json()["stats"]
    assert stats["total"] == 3
    assert stats["tasks"] == 2
    assert stats["by_severity"] == {"critical": 1, "high": 0, "medium": 1, "low": 1, "info": 0}
    assert stats["by_status"]["open"] == 2
    assert stats["by_status"]["confirmed"] == 1
    assert stats["with_evidence"] == 3
    assert stats["asset_refs"] == 3


def test_groups_numbers(client: TestClient, svc: FindingsService):
    _seed(svc)
    body = client.get(PREFIX + "/groups").json()
    assert body["total_groups"] == 2
    assert body["total_findings"] == 3
    by_key = {group["key"]: group for group in body["groups"]}
    assert by_key["t1"]["count"] == 2
    assert by_key["t1"]["max_severity"] == "critical"
    assert by_key["t2"]["count"] == 1

    by_class = client.get(PREFIX + "/groups", params={"group_by": "vulnclass"}).json()
    assert by_class["total_groups"] == 3


def test_asset_tree(client: TestClient, svc: FindingsService):
    _seed(svc)
    company_id = _company_and_assets(svc)
    body = client.get(PREFIX + "/asset-tree").json()
    tree = body["tree"]
    assert tree["total_assets"] == 2
    assert tree["total_findings"] == 3
    assert tree["truncated"] is False
    nodes = {node["asset_id"]: node for node in tree["nodes"]}
    assert nodes["asset-a"]["company_id"] == company_id
    assert nodes["asset-a"]["company_name"] == "Acme"
    assert nodes["asset-a"]["kind"] == "host"
    assert nodes["asset-a"]["count"] == 1
    assert nodes["asset-b"]["count"] == 2
    assert nodes["asset-b"]["company_name"] == ""
    assert [item["name"] for item in nodes["asset-b"]["findings"]] == [
        "SQL 注入", "存储型 XSS"], "同一资产下按 created_at_desc 排"

    truncated = client.get(PREFIX + "/asset-tree", params={"max_nodes": 1}).json()["tree"]
    assert truncated["truncated"] is True
    assert len(truncated["nodes"]) == 1
    assert truncated["total_assets"] == 2, "总量按截断前计"


def test_export(client: TestClient, svc: FindingsService):
    ids = _seed(svc)
    body = client.get(PREFIX + "/export").json()
    assert body["count"] == 3
    assert len(body["items"]) == 3
    assert body["generated_at"] > 0

    narrowed = client.get(PREFIX + "/export", params={"ids": f"{ids[0]},{ids[2]}"}).json()
    assert {item["id"] for item in narrowed["items"]} == {ids[0], ids[2]}

    bad = client.get(PREFIX + "/export", params={"ids": "1,abc"})
    assert bad.status_code == 400
    assert bad.json()["detail"]["code"] == "invalid_request"


# ------------------------------------------------------------------ 单条/血缘


def test_get_finding_and_missing(client: TestClient, svc: FindingsService):
    ids = _seed(svc)
    body = client.get(f"{PREFIX}/{ids[0]}").json()
    assert body["finding"]["id"] == ids[0]
    assert body["finding"]["node_id"] == 1
    assert body["finding"]["report_stale"] is False

    missing = client.get(f"{PREFIX}/9999")
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "finding_not_found"


def test_deepen_and_lineage(client: TestClient, svc: FindingsService):
    ids = _seed(svc)
    parent_id = ids[0]

    created = client.post(f"{PREFIX}/{parent_id}/deepen", json={"description": "换身份再试"})
    assert created.status_code == 200
    child_id = created.json()["finding_id"]
    assert child_id != parent_id
    assert created.json()["created"] is True

    child = client.get(f"{PREFIX}/{child_id}").json()["finding"]
    parent = client.get(f"{PREFIX}/{parent_id}").json()["finding"]
    assert child["node_id"] > parent["node_id"]
    assert child["severity"] == parent["severity"] == "critical"
    assert f"[deepen_of:{parent_id}]" in child["evidence"]

    again = client.post(f"{PREFIX}/{parent_id}/deepen", json={}).json()
    assert again["finding_id"] == child_id, "重复深化返回已有条目"

    lineage_parent = client.get(f"{PREFIX}/{parent_id}/lineage").json()
    assert [item["id"] for item in lineage_parent["children"]] == [child_id]
    assert lineage_parent["depth"] == 0

    lineage_child = client.get(f"{PREFIX}/{child_id}/lineage").json()
    assert [item["id"] for item in lineage_child["ancestors"]] == [parent_id]
    assert lineage_child["depth"] == 1

    assert client.get(f"{PREFIX}/9999/lineage").status_code == 404
    assert client.post(f"{PREFIX}/9999/deepen", json={}).status_code == 404


# ------------------------------------------------------------------ PATCH/DELETE


def test_patch_whitelist_and_validation(client: TestClient, svc: FindingsService):
    ids = _seed(svc)
    target = ids[1]

    ok = client.patch(f"{PREFIX}/{target}", json={"status": "triaged", "severity": "high"})
    assert ok.status_code == 200
    assert ok.json()["applied"] == {"status": "triaged", "severity": "high"}
    assert ok.json()["finding"]["status"] == "triaged"
    assert ok.json()["finding"]["severity"] == "high"

    bad_status = client.patch(f"{PREFIX}/{target}", json={"status": "done"})
    assert bad_status.status_code == 400
    assert bad_status.json()["detail"]["code"] == "invalid_status"
    assert "archived" in bad_status.json()["detail"]["message"]

    bad_severity = client.patch(f"{PREFIX}/{target}", json={"severity": "urgent"})
    assert bad_severity.status_code == 400
    assert bad_severity.json()["detail"]["code"] == "invalid_severity"

    blank_name = client.patch(f"{PREFIX}/{target}", json={"name": "   "})
    assert blank_name.status_code == 400
    assert blank_name.json()["detail"]["code"] == "invalid_name"

    empty = client.patch(f"{PREFIX}/{target}", json={})
    assert empty.status_code == 400
    assert empty.json()["detail"]["code"] == "invalid_request"

    unknown = client.patch(f"{PREFIX}/{target}", json={"report": "x"})
    assert unknown.status_code == 422, "extra=forbid：多给的字段不许静默忽略"

    assert client.patch(f"{PREFIX}/9999", json={"status": "triaged"}).status_code == 404


def test_delete_finding(client: TestClient, svc: FindingsService):
    ids = _seed(svc)
    response = client.delete(f"{PREFIX}/{ids[1]}")
    assert response.status_code == 200
    assert response.json()["deleted"] == 1
    assert client.get(f"{PREFIX}/{ids[1]}").status_code == 404
    assert client.delete(f"{PREFIX}/{ids[1]}").status_code == 404
    assert client.get(PREFIX).json()["total"] == 2


# --------------------------------------------------------------------- 复测


def test_retest_lifecycle_through_http(client: TestClient, svc: FindingsService):
    ids = _seed(svc)
    target = ids[0]

    created = client.post(f"{PREFIX}/{target}/retests", json={"notes": "复测一次"})
    assert created.status_code == 201
    retest = created.json()["retest"]
    assert retest["status"] == "pending"
    assert retest["finding_id"] == target
    assert retest["notes"] == "复测一次"

    duplicate = client.post(f"{PREFIX}/{target}/retests", json={})
    assert duplicate.status_code == 409
    detail = duplicate.json()["detail"]
    assert detail["code"] == "duplicate_active"
    assert detail["retest"]["id"] == retest["id"], "409 里要带出已存在的那条"

    history = client.get(f"{PREFIX}/{target}/retests").json()
    assert history["count"] == 1
    assert history["finding"]["id"] == target

    active = client.get(PREFIX + "/retests/active").json()
    assert active["count"] == 1
    assert active["retests"][0]["conversation_id"] == retest["conversation_id"]

    assert client.get(f"{PREFIX}/9999/retests").status_code == 404
    assert client.post(f"{PREFIX}/9999/retests", json={}).status_code == 404


def test_retest_history_grows_after_finish(client: TestClient, svc: FindingsService):
    ids = _seed(svc)
    target = ids[0]
    first = client.post(f"{PREFIX}/{target}/retests", json={}).json()["retest"]
    assert svc.start_retest(first["id"]) is True
    svc.record_result(first["conversation_id"], "fixed", summary="已修")
    svc.finish_retest(first["id"], "completed")

    assert client.get(PREFIX + "/retests/active").json()["count"] == 0
    second = client.post(f"{PREFIX}/{target}/retests", json={"notes": "第二次"})
    assert second.status_code == 201, "终态之后允许再开一次"
    history = client.get(f"{PREFIX}/{target}/retests").json()
    assert history["count"] == 2
    assert [item["status"] for item in history["retests"]] == ["completed", "pending"]


# --------------------------------------------------------------------- 证据


def test_traffic_binding_through_http(client: TestClient, svc: FindingsService):
    ids = _seed(svc)
    target = ids[0]
    snapshot_a = svc.put_snapshot({"req_hash": "r1", "resp_hash": "p1",
                                   "url": "https://target.example/a", "status": 200})
    snapshot_b = svc.put_snapshot({"req_hash": "r2", "resp_hash": "p2",
                                   "url": "https://target.example/b", "status": 403})

    bound = client.post(f"{PREFIX}/{target}/traffic",
                        json={"snapshot_ids": [snapshot_a, snapshot_b], "role": "baseline",
                              "note": "甲乙两侧"})
    assert bound.status_code == 201
    body = bound.json()
    assert body["count"] == 2
    assert [item["position"] for item in body["bindings"]] == [0, 1]
    assert [item["snapshot_id"] for item in body["bindings"]] == [snapshot_a, snapshot_b]

    again = client.post(f"{PREFIX}/{target}/traffic",
                        json={"snapshot_ids": [snapshot_a], "role": "poc"})
    assert again.status_code == 201
    assert again.json()["count"] == 2, "重复绑定幂等"
    assert again.json()["bindings"][0]["role"] == "baseline"

    listed = client.get(f"{PREFIX}/{target}/traffic").json()
    assert listed["count"] == 2
    assert listed["bindings"][1]["http_status"] == 403

    binding_id = listed["bindings"][0]["binding_id"]
    removed = client.delete(f"{PREFIX}/{target}/traffic/{binding_id}")
    assert removed.status_code == 200
    assert removed.json()["deleted"] == 1
    assert client.get(f"{PREFIX}/{target}/traffic").json()["count"] == 1
    assert client.delete(f"{PREFIX}/{target}/traffic/{binding_id}").status_code == 404


def test_traffic_errors(client: TestClient, svc: FindingsService):
    ids = _seed(svc)
    target = ids[0]

    missing_snapshot = client.post(f"{PREFIX}/{target}/traffic",
                                   json={"snapshot_ids": ["deadbeefdeadbeef"]})
    assert missing_snapshot.status_code == 404
    assert missing_snapshot.json()["detail"]["code"] == "snapshot_not_found"

    bad_role = client.post(f"{PREFIX}/{target}/traffic",
                           json={"snapshot_ids": ["deadbeefdeadbeef"], "role": "proof"})
    assert bad_role.status_code == 400, "角色白名单先于快照存在性校验"
    assert bad_role.json()["detail"]["code"] == "invalid_role"

    snapshot = svc.put_snapshot({"req_hash": "r1", "resp_hash": "p1", "url": "u"})
    bad_role2 = client.post(f"{PREFIX}/{target}/traffic",
                            json={"snapshot_ids": [snapshot], "role": "proof"})
    assert bad_role2.status_code == 400
    assert bad_role2.json()["detail"]["code"] == "invalid_role"

    assert client.post(f"{PREFIX}/9999/traffic",
                       json={"snapshot_ids": [snapshot]}).status_code == 404
    assert client.get(f"{PREFIX}/9999/traffic").status_code == 404
