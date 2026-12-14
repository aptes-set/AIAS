"""S5-01 单测：资产图核心（``app.runtime.asset_graph``）。

断言的是**语义**，不是实现细节：

1. **七层 ↔ 七种类型**：``LAYERS`` 七层齐全、每层声明它由哪些类型承载，七种类型都能
   落进恰一层；``Asset`` 的 39 个事实字段 + ``src`` 一个不少（与 S5-01b 门禁同源）；
2. **七种 upsert 各自真存**：root_domain / ip / subdomain / app / http_service /
   other_service / endpoint 都能落库，且 host/port/service_name 从 URL 真抽得出来；
3. **同自然键幂等**：重复 upsert 不新增资产、不换 id，只把新事实并进来（COALESCE +
   数组并集 + params/auth 按自然键合并），不覆盖旧结论；
4. **公司归并**：同 ICP（去空白折叠大小写后相等）与同 C 段各归并成同一主体；不同主体
   绝不合并；显式 company_id 永远赢；依据写进 ``src["company"]`` 可审；
5. **关系程序算、方向固定**：root_domain → subdomain → ip → service → endpoint，
   app → server，actor → company，endpoint → object，boundary → asset；删完资产不留悬空边；
6. **四种 delete 语义**：按任务（独占即删、共享摘链）、按公司、按主机（按类型计数）、
   按 id；
7. **provenance 只追加**：``src`` 记工具/尝试/节点/原话，``history`` 留每一次观测；
8. **序列化往返**：``to_dict`` → ``from_dict`` 后资产、公司、自然键索引全在，去重仍生效；
9. **入参校验**：非法 IP / 缺必填字段抛 ``AssetValidationError`` 家族，而不是静默存脏数据。
"""
from __future__ import annotations

import copy
import json
from dataclasses import fields

import pytest

from app.runtime import asset_graph as ag

FIXED = 1_700_000_000.0
ICP = "京ICP备12345678号-1"

# S5-01b 门禁要求的 39 个 Asset 字段（与 scripts/acceptance_gate.py 同源）
ASSET_FIELDS = [
    "id", "type", "company_id", "task_ids", "c_segment",
    "domain", "root_domain", "ip", "bound_domains", "port", "open_ports",
    "service_type", "service_name", "record_type", "record_value",
    "url", "status_code", "content_length", "page_title", "technologies",
    "favicon_mmh3", "bundle_id", "app_name", "category", "app_description",
    "app_icp", "icp", "method", "params", "auth", "extra",
    "last_seen", "task_source", "task_source_summary", "task_source_node_id",
    "matrix_cell_ids", "evidence_ids", "injection_points", "first_seen_ts",
]
AUTH_FIELDS = ["type", "username", "password", "token", "description",
               "expires_at", "scope_hint"]
PARAM_FIELDS = ["location", "name", "value", "sink", "precondition_ref"]


class _Clock:
    """确定性时钟：每次调用前进 1 秒，测试里不读墙钟。"""

    def __init__(self, start: float = FIXED) -> None:
        self.now = start

    def __call__(self) -> float:
        self.now += 1.0
        return self.now


def _graph() -> ag.AssetGraph:
    return ag.AssetGraph(clock=_Clock())


def _chain(g: ag.AssetGraph) -> dict:
    """搭一条完整链路：根域 → 子域 → IP → HTTP 服务 → 接口，外加 app 与同主体。"""
    cid = g.upsert_company("示例科技", icp=ICP, c_segment="203.0.113.0/24")
    root = g.upsert_root_domain("example.com", icp=ICP, task_id=1)
    sub = g.upsert_subdomain("api.example.com", record_type="A",
                             record_value=["203.0.113.10"], icp=ICP, task_id=1)
    svc = g.upsert_http_service(
        "https://api.example.com/v1", ip="203.0.113.10", technologies=["nginx"],
        page_title="API", task_id=1,
        auth=[{"type": "cookie", "username": "admin", "scope_hint": "/v1"}],
        src={"tool": "httpx", "attempt": 1, "node_id": 4})
    ep = g.upsert_endpoint(
        "https://api.example.com/v1/users?id=1", "post", task_id=1,
        params=[{"location": "query", "name": "id", "value": "1",
                 "sink": "sqli", "precondition_ref": "auth:user"}])
    app = g.upsert_app("示例 App", bundle_id="com.example.app",
                       server_hosts=["api.example.com"], task_id=1)
    return {"company": cid, "root": root, "sub": sub, "svc": svc, "ep": ep, "app": app}


# ---------------------------------------------------------------------------
# 1. 七层 ↔ 七种类型 + 39 字段：契约先行
# ---------------------------------------------------------------------------


def test_layers_and_asset_types_contract():
    assert len(ag.LAYER_ORDER) == 7
    assert set(ag.LAYERS) == set(ag.LAYER_ORDER)
    assert tuple(ag.LAYERS) == ag.LAYER_ORDER

    types = {t.value for t in ag.AssetType}
    assert types == {"root_domain", "ip", "subdomain", "app", "http_service",
                     "other_service", "endpoint"}
    assert set(ag.ASSET_TYPE_TO_LAYER) == types
    assert set(ag.ASSET_TYPE_TO_LAYER.values()) <= set(ag.LAYERS)
    # 每层声明的承载类型必须真实存在，且不许抢别的层的类型
    for layer, spec in ag.LAYERS.items():
        assert spec["asset_types"], f"{layer} 层没有承载类型"
        assert set(spec["asset_types"]) <= types
        assert spec["label"] and spec["question"] and spec["anchors"]
    assert ag.ASSET_TYPE_TO_LAYER["root_domain"] == "host"
    assert ag.ASSET_TYPE_TO_LAYER["http_service"] == "service"
    assert ag.ASSET_TYPE_TO_LAYER["endpoint"] == "endpoint"
    # actor / object / boundary 三层没有独立资产类型：由字段推导，而不是凭空造类型
    declared = {t for spec in ag.LAYERS.values() for t in spec["asset_types"]}
    assert declared == types


def test_asset_auth_param_fields_match_gate():
    names = {f.name for f in fields(ag.Asset)}
    missing = [name for name in ASSET_FIELDS if name not in names]
    assert missing == []
    assert "src" in names, "src provenance 字段必须在 Asset 上"
    assert len(names) == len(ASSET_FIELDS) + 1  # 39 + src
    assert [f.name for f in fields(ag.AuthItem)] == AUTH_FIELDS
    assert [f.name for f in fields(ag.ParamItem)] == PARAM_FIELDS


# ---------------------------------------------------------------------------
# 2. 七种 upsert：各显一次真实存储
# ---------------------------------------------------------------------------


def test_upsert_root_domain_persists_and_normalizes():
    g = _graph()
    aid = g.upsert_root_domain("  Example.COM. ", icp=" " + ICP + " ", task_id=7)
    asset = g.get(aid)
    assert asset is not None and asset.type == ag.AssetType.ROOT_DOMAIN.value
    assert asset.domain == "example.com" and asset.root_domain == "example.com"
    assert asset.icp == " " + ICP + " "
    assert asset.task_ids == [7]
    assert asset.first_seen_ts > 0 and asset.last_seen.startswith("2023-11-14")
    assert asset.layer() == "host"


def test_upsert_ip_persists_c_segment_ports_and_bound_domains():
    g = _graph()
    aid = g.upsert_ip("203.0.113.10", bound_domains=["API.example.com", "api.example.com"],
                      open_ports=[22, (443, "https"), {"port": 80}], task_id=3)
    asset = g.get(aid)
    assert asset.type == ag.AssetType.IP.value
    assert asset.c_segment == "203.0.113.0/24"
    assert asset.bound_domains == ["api.example.com"]  # 归一后去重
    assert [p["port"] for p in asset.open_ports] == [22, 80, 443]
    assert {p["port"]: p["service"] for p in asset.open_ports}[443] == "https"


def test_upsert_subdomain_creates_root_and_ip_side_effects():
    g = _graph()
    aid = g.upsert_subdomain("api.example.com", record_type="a",
                             record_value=["203.0.113.10", "203.0.113.11"], task_id=5)
    sub = g.get(aid)
    assert sub.type == ag.AssetType.SUBDOMAIN.value
    assert sub.record_type == "A" and sub.root_domain == "example.com"
    assert sub.ip == "203.0.113.10"  # 第一个有效地址回填到子域行
    assert sub.c_segment == "203.0.113.0/24"
    assert len(g.by_type("root_domain")) == 1
    assert len(g.by_type("ip")) == 2  # 两条 A 记录都要有 IP 资产
    ip_asset = g.by_type("ip")[0]
    assert "api.example.com" in ip_asset.bound_domains


def test_upsert_app_dedupes_by_bundle_id_and_keeps_server_hosts():
    g = _graph()
    first = g.upsert_app("示例 App", bundle_id="com.example.app", category="办公",
                         description="v1", icp=ICP, server_hosts=["API.example.com"])
    second = g.upsert_app("示例 App 改名", bundle_id="com.example.app",
                          server_hosts=["www.example.com"])
    assert first == second
    assert len(g.by_type("app")) == 1
    app = g.get(first)
    assert app.app_name == "示例 App 改名"  # COALESCE：新值非空才覆盖
    assert app.bundle_id == "com.example.app"
    assert app.category == "办公" and app.app_description == "v1"
    assert app.app_icp == ICP
    assert app.extra["server_hosts"] == ["api.example.com", "www.example.com"]


def test_upsert_http_service_extracts_host_port_and_merges_technologies():
    g = _graph()
    aid = g.upsert_http_service("HTTPS://API.Example.com:8443/login?x=1",
                                technologies=["nginx"], status_code=200,
                                content_length=1234, page_title="Login",
                                ip="203.0.113.10", task_id=1)
    svc = g.get(aid)
    assert svc.url == "https://api.example.com:8443/login?x=1"
    assert svc.domain == "api.example.com" and svc.root_domain == "example.com"
    assert svc.port == 8443 and svc.service_name == "HTTPS" and svc.service_type == "http"
    assert svc.status_code == 200 and svc.content_length == 1234
    assert svc.c_segment == "203.0.113.0/24"

    again = g.upsert_http_service("https://api.example.com:8443/login?x=1",
                                  technologies=["nginx", "PHP"], favicon_mmh3="-123",
                                  task_id=1)
    assert again == aid
    svc = g.get(aid)
    assert svc.technologies == ["nginx", "PHP"]  # 并集，不重复
    assert svc.status_code == 200  # 后到的空值不抹掉旧结论
    assert svc.favicon_mmh3 == "-123"


def test_upsert_other_service_lowercases_name_and_merges_auth():
    g = _graph()
    aid = g.upsert_other_service(domain="db.example.com", ip="203.0.113.20", port=3306,
                                 service_name="MySQL", task_id=1,
                                 auth=[{"type": "password", "username": "root"}])
    same = g.upsert_other_service(domain="db.example.com", ip="203.0.113.20", port=3306,
                                  service_name="mysql", task_id=2,
                                  auth=[{"type": "password", "username": "root",
                                         "password": "toor"}])
    assert aid == same
    assert len(g.by_type("other_service")) == 1
    svc = g.get(aid)
    assert svc.service_name == "mysql" and svc.service_type == "other"
    assert svc.task_ids == [1, 2]
    # auth 按 (type, username, password, token, scope_hint) 去重：观测到"无密码"与
    # "带密码"两种状态是两条真事实，都留着，不合成一条假记录
    assert len(svc.auth) == 2
    assert sorted(a.password for a in svc.auth) == ["", "toor"]
    ip_asset = [a for a in g.by_type("ip") if a.ip == "203.0.113.20"][0]
    assert {"port": 3306, "service": "mysql"} in ip_asset.open_ports


def test_upsert_endpoint_merges_params_by_location_and_name():
    g = _graph()
    aid = g.upsert_endpoint("https://api.example.com/v1/users", "post", task_id=1,
                            params=[{"location": "query", "name": "id", "value": "1",
                                     "sink": "sqli"}])
    same = g.upsert_endpoint("https://api.example.com/v1/users", "POST", task_id=2,
                             params=[{"location": "query", "name": "id", "value": "2",
                                      "precondition_ref": "auth:admin"},
                                     {"location": "header", "name": "X-Tenant",
                                      "value": "acme"}])
    assert aid == same
    ep = g.get(aid)
    assert ep.method == "POST" and ep.domain == "api.example.com" and ep.port == 443
    assert len(ep.params) == 2
    by_name = {p.name: p for p in ep.params}
    assert by_name["id"].value == "2"          # 后到覆盖
    assert by_name["id"].sink == "sqli"        # 只补不清
    assert by_name["id"].precondition_ref == "auth:admin"
    assert by_name["X-Tenant"].location == "header"
    assert ep.layer() == "endpoint"


def test_upsert_is_idempotent_for_all_seven_types():
    g = _graph()
    calls = [
        lambda: g.upsert_root_domain("example.com", icp=ICP),
        lambda: g.upsert_ip("203.0.113.10"),
        lambda: g.upsert_subdomain("www.example.com", record_type="A",
                                   record_value=["203.0.113.11"]),
        lambda: g.upsert_app("示例 App", bundle_id="com.example.app"),
        lambda: g.upsert_http_service("https://www.example.com/", ip="203.0.113.11"),
        lambda: g.upsert_other_service(ip="203.0.113.11", port=22, service_name="ssh"),
        lambda: g.upsert_endpoint("https://www.example.com/login", "get"),
    ]
    ids = [call() for call in calls]
    before = len(g)
    for index, call in enumerate(calls):
        assert call() == ids[index], f"第 {index} 类重复 upsert 换了 id"
    assert len(g) == before, "重复 upsert 不许新增资产"
    assert len(g.by_type("endpoint")) == 1  # 七类型都真落库
    assert len(g.by_type("http_service")) == 1 and len(g.by_type("app")) == 1


# ---------------------------------------------------------------------------
# 3. 公司归并：同 ICP / 同 C 段各归一条，不同主体不合并
# ---------------------------------------------------------------------------


def test_company_merge_by_same_icp():
    g = _graph()
    first = g.upsert_company("示例科技", icp="京 ICP 备 12345678 号-1")
    second = g.upsert_company("示例科技（另一写法）", icp="京icp备12345678号-1")
    assert first == second, "同一 ICP 备案号必须归并成同一主体"
    assert len(g.to_dict()["companies"]) == 1

    aid = g.upsert_root_domain("example.com", icp="京 ICP备12345678 号-1")
    asset = g.get(aid)
    assert asset.company_id == first
    assert asset.src["company"]["source"] == "icp"
    assert g.resolve_company(icp=ICP) == first


def test_company_merge_by_same_c_segment():
    g = _graph()
    cid = g.upsert_company("C 段主体", c_segment="203.0.113.0/24")
    same = g.upsert_company("C 段主体（同段）", c_segment="203.0.113.0/24")
    assert cid == same
    one = g.upsert_ip("203.0.113.10")
    two = g.upsert_ip("203.0.113.20")
    assert g.get(one).company_id == cid
    assert g.get(two).company_id == cid
    assert g.get(one).src["company"]["source"] == "c_segment"
    assert g.resolve_company(ip="203.0.113.99") == cid


def test_company_not_merged_for_different_subjects():
    g = _graph()
    a = g.upsert_company("甲科技", icp="京ICP备11111111号-1")
    b = g.upsert_company("乙科技", icp="沪ICP备22222222号-2", c_segment="198.51.100.0/24")
    assert a != b
    assert g.resolve_company(icp="粤ICP备33333333号-3") is None
    assert g.resolve_company(ip="192.0.2.5") is None
    # 显式指定永远赢：即使域名范围命中了别的主体
    c = g.upsert_company("丙科技", domains=["example.com"])
    aid = g.upsert_root_domain("example.com", company_id=a)
    assert g.get(aid).company_id == a
    assert g.get(aid).src["company"]["source"] == "explicit"
    assert c != a


# ---------------------------------------------------------------------------
# 4. 关系：方向固定、边数可数、删后不悬空
# ---------------------------------------------------------------------------


def test_build_relations_edges_and_direction():
    g = _graph()
    ids = _chain(g)
    rels = g.build_relations()

    def find(relation: str):
        return [e for e in rels if e.relation == relation]

    assert find("root_domain_subdomain"), "缺 root_domain → subdomain"
    edge = find("root_domain_subdomain")[0]
    assert edge.source_id == ids["root"] and edge.target_id == ids["sub"]
    assert edge.source_ref.startswith("root_domain:") and edge.layer == "host"

    assert find("subdomain_ip")[0].source_ref.startswith("subdomain:")
    assert find("subdomain_ip")[0].target_ref == "ip:203.0.113.10"
    assert find("ip_service")[0].source_ref == "ip:203.0.113.10"
    assert find("ip_service")[0].target_id == ids["svc"]
    assert find("service_endpoint")[0].target_id == ids["ep"]
    assert find("app_server")[0].source_id == ids["app"]
    assert find("actor_company")[0].source_id == ids["svc"]
    assert find("actor_company")[0].target_ref == f"company:{ids['company']}"
    assert find("endpoint_object")[0].target_ref == "object:auth:user"
    boundary = find("boundary_asset")
    assert boundary and all(e.source_ref.startswith("company:") for e in boundary)

    # 方向唯一：父子链路只朝一个方向，不出现反向边
    pairs = {(e.relation, e.source_ref, e.target_ref) for e in rels}
    assert ("root_domain_subdomain", "subdomain:api.example.com/A",
            "root_domain:example.com") not in pairs
    # 确定性：同图两次计算结果逐条相同
    snapshot = [(e.relation, e.source_ref, e.target_ref, e.source_id, e.target_id)
                for e in rels]
    assert snapshot == [(e.relation, e.source_ref, e.target_ref, e.source_id, e.target_id)
                        for e in g.build_relations()]


def test_relations_recomputed_after_deletes():
    g = _graph()
    _chain(g)
    assert g.build_relations()
    g.delete_by_host("example.com")
    rels = g.build_relations()
    assert [e for e in rels if e.relation in ("root_domain_subdomain", "subdomain_ip",
                                              "service_endpoint")] == []
    g.delete_by_company(g.to_dict()["companies"][0]["id"])
    assert g.build_relations() == []


# ---------------------------------------------------------------------------
# 5. 四种 delete
# ---------------------------------------------------------------------------


def test_delete_by_task_keeps_shared_asset():
    g = _graph()
    only_one = g.upsert_root_domain("solo.example", task_id=1)
    shared = g.upsert_root_domain("shared.example", task_id=1)
    g.upsert_root_domain("shared.example", task_id=2)
    assert g.get(shared).task_ids == [1, 2]

    removed = g.delete_by_task(1)
    assert removed == 1, "只有独占资产被删"
    assert g.get(only_one) is None
    survivor = g.get(shared)
    assert survivor is not None and survivor.task_ids == [2]


def test_delete_by_company_removes_only_that_subject():
    g = _graph()
    a = g.upsert_company("甲", icp="京ICP备1号")
    b = g.upsert_company("乙", icp="京ICP备2号")
    first = g.upsert_root_domain("a.example", icp="京ICP备1号")
    second = g.upsert_root_domain("b.example", icp="京ICP备2号")
    assert g.get(first).company_id == a and g.get(second).company_id == b

    assert g.delete_by_company(a) == 1
    assert g.get(first) is None and g.get(second) is not None
    assert g.resolve_company(icp="京ICP备2号") == b


def test_delete_by_host_counts_by_type():
    g = _graph()
    _chain(g)
    counts = g.delete_by_host("example.com")
    assert counts.get("root_domain") == 1
    assert counts.get("subdomain") == 1
    assert counts.get("http_service") == 1 and counts.get("endpoint") == 1
    assert g.by_type("root_domain") == [] and g.by_type("http_service") == []
    # IP 不带该根域，必须留下
    assert [a.ip for a in g.by_type("ip")] == ["203.0.113.10"]
    with pytest.raises(ag.AssetValidationError):
        g.delete_by_host("   ")


def test_delete_by_ids_removes_exact_rows():
    g = _graph()
    first = g.upsert_root_domain("a.example")
    second = g.upsert_root_domain("b.example")
    assert g.delete_by_ids([first, 9999]) == 1
    assert g.get(first) is None and g.get(second) is not None
    # 删干净后再观测同一资产：分配新 id（自然键索引也已清掉）
    again = g.upsert_root_domain("a.example")
    assert again != first
    assert g.get(again).domain == "a.example"


# ---------------------------------------------------------------------------
# 6. provenance / 证据 / 批量
# ---------------------------------------------------------------------------


def test_src_provenance_is_appended_not_overwritten():
    g = _graph()
    aid = g.upsert_root_domain(
        "example.com", task_id=1,
        src={"tool": "subfinder", "attempt": 1, "node_id": 3, "summary": "A 203.0.113.10"})
    asset = g.get(aid)
    assert asset.task_source == "subfinder"
    assert asset.task_source_summary == "A 203.0.113.10"
    assert asset.task_source_node_id == 3
    assert len(asset.src["history"]) == 1

    g.upsert_root_domain("example.com", task_id=2,
                         src={"tool": "httpx", "attempt": 2})
    asset = g.get(aid)
    assert asset.task_source == "httpx"                    # 平铺字段跟最近的观测
    assert asset.task_source_summary == "httpx@attempt2#task2"
    assert len(asset.src["history"]) == 2                  # history 留全部
    assert asset.src["history"][0]["tool"] == "subfinder"  # 第一条没被覆盖
    assert asset.task_ids == [1, 2]
    assert asset.src["history"][1]["at"].endswith("Z")


def test_attach_evidence_and_upsert_many():
    g = _graph()
    aid = g.upsert_root_domain("example.com")
    assert g.attach_evidence(aid, evidence_ids=[5, 6], matrix_cell_ids=[2],
                             injection_points=[{"param": "id", "sink": "sqli"}]) == 2
    g.attach_evidence(aid, evidence_ids=[6, 7])
    asset = g.get(aid)
    assert asset.evidence_ids == [5, 6, 7] and asset.matrix_cell_ids == [2]
    assert len(asset.injection_points) == 1

    ids = g.upsert_many([
        {"type": "root_domain", "domain": "bulk.example", "note": "批量观测"},
        {"type": "service/http", "url": "https://bulk.example/", "ip": "203.0.113.30"},
        {"type": "endpoint", "url": "https://bulk.example/login", "method": "post"},
    ])
    assert len(ids) == 3 and len(set(ids)) == 3
    assert g.get(ids[0]).extra["note"] == "批量观测"  # 未知键进 extra，不丢
    assert g.get(ids[1]).type == ag.AssetType.HTTP_SERVICE.value  # 别名归一
    with pytest.raises(ag.AssetValidationError):
        g.upsert_many([{"type": "root_domain", "domain": ""}])


# ---------------------------------------------------------------------------
# 7. 序列化往返
# ---------------------------------------------------------------------------


def test_serialization_roundtrip_keeps_assets_and_dedupe():
    g = _graph()
    ids = _chain(g)
    g.attach_evidence(ids["svc"], evidence_ids=[9], matrix_cell_ids=[4])

    payload = copy.deepcopy(g.to_dict())
    restored = ag.AssetGraph.from_dict(payload)
    assert len(restored) == len(g)
    assert [a.as_dict() for a in restored.iter_assets()] == [
        a.as_dict() for a in g.iter_assets()]
    assert restored.to_dict()["companies"] == g.to_dict()["companies"]
    # 自然键索引也重建了：重复 upsert 仍然不新增
    before = len(restored)
    again = restored.upsert_http_service("https://api.example.com/v1", ip="203.0.113.10")
    assert again == ids["svc"] and len(restored) == before
    # JSON 文本也真的能落盘再读回
    assert len(ag.AssetGraph.from_dict(json.loads(json.dumps(g.to_dict())))) == len(g)


# ---------------------------------------------------------------------------
# 8. 入参校验：脏数据必须抛，不许静默存
# ---------------------------------------------------------------------------


def test_validation_errors_are_raised():
    g = _graph()
    with pytest.raises(ag.AssetIPInvalid):
        g.upsert_ip("api.example.com")
    with pytest.raises(ag.AssetValidationError):
        g.upsert_root_domain("")
    with pytest.raises(ag.AssetValidationError):
        g.upsert_http_service("")
    with pytest.raises(ag.AssetValidationError):
        g.upsert_endpoint("https://example.com/", "")
    with pytest.raises(ag.AssetValidationError):
        g.upsert_other_service(ip="203.0.113.10", service_name="ssh")
    with pytest.raises(ag.AssetValidationError):
        g.upsert_other_service(ip="203.0.113.10", port=70000, service_name="ssh")
    with pytest.raises(ag.AssetValidationError):
        g.upsert_app("   ")
    with pytest.raises(ag.AssetValidationError):
        ag.coerce_asset_type("nope")
    assert len(g) == 0, "校验失败不许留下半个资产"
