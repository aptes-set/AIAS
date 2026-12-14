"""S1-06：``authz_compare`` 越权对比工具（接线 + 薄适配）的契约与判定测试。

铁律：**不打公网**。请求层用 ``httpx.MockTransport`` 注入（``authz_tools._TRANSPORT``），
判定层直接喂纯函数探针 dict，会话标签模式把引擎的 ``_fetch`` 换成假实现。

覆盖：
1. tools.py 的注册表 / 内核注册表 / ROE 族**真的**能查到 authz_compare（查对象，不查源码字符串）；
2. A=403 / B=200 ⇒ ``bypass``，且 ``identity_pair`` 两侧都在；
3. 两侧 200 且 body 摘要相同 ⇒ ``allowed_both``（防误报的关键断言，不许报成越权）；
4. 缺身份 ⇒ 结构化 error，不抛异常；坏 URL / 传输失败 ⇒ ``insufficient``；
5. 反例：纯函数对非 dict 入参抛 ``TypeError``；404 vs 200 不判 bypass。
"""
from __future__ import annotations

import hashlib
import json

import httpx
import pytest

from app.agent import authz_tools
from app.agent.authz_tools import (
    AUTHZ_VERDICTS,
    authz_compare,
    authz_compare_spec,
    classify_authz_diff,
)
from app.agent.tools import (
    ALL_TOOLS,
    TOOL_AUTHZ_COMPARE,
    TOOL_AUTHZ_COMPARE_SPEC,
    TOOL_NAMES,
    TOOL_HANDLERS,
)
from app.engagement.roe_gate import FAMILY_AUTHZ, family_of
from app.kernel import registry

URL = "https://app.test/api/orders/4711"
ALICE = {"Authorization": "Bearer alice-low-privilege"}
BOB = {"Authorization": "Bearer bob-owner"}
ORDER = {"id": 4711, "owner": "bob", "email": "bob@example.test", "total": 99.5}


# ---------------------------------------------------------------------------
# 工具函数：探针 dict / transport 注入 / 本地假目标（不触网）
# ---------------------------------------------------------------------------


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _ok_probe(payload: dict) -> dict:
    body = json.dumps(payload, ensure_ascii=False)
    return {"status": 200, "length": len(body.encode("utf-8")),
            "sha256": _sha(body), "snippet": body}


def _install(monkeypatch, handler) -> httpx.MockTransport:
    """把请求层换成 MockTransport：真实代码路径照跑，只是不出网。"""
    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(authz_tools, "_TRANSPORT", transport)
    return transport


def _two_tenant_handler(request: httpx.Request) -> httpx.Response:
    """alice（低权）→ 403；bob（资源所有者）→ 200 + 业务数据。"""
    auth = request.headers.get("authorization", "")
    if "alice" in auth:
        return httpx.Response(403, json={"error": "forbidden"})
    return httpx.Response(200, json=ORDER)


# ---------------------------------------------------------------------------
# 1. 注册表接线：tools.py / 内核注册表 / ROE 族（真查对象）
# ---------------------------------------------------------------------------


def test_tools_registry_really_contains_authz_compare():
    names = [item["function"]["name"] for item in ALL_TOOLS]
    assert names.count("authz_compare") == 1, "ALL_TOOLS 里必须恰好登记一次"
    assert "authz_compare" in TOOL_NAMES
    assert TOOL_AUTHZ_COMPARE["function"]["name"] == "authz_compare"
    assert TOOL_AUTHZ_COMPARE["function"]["parameters"]["required"] == ["url"]
    assert callable(TOOL_HANDLERS["authz_compare"])
    assert TOOL_HANDLERS["authz_compare"] is authz_compare


def test_kernel_registry_exposes_executable_spec():
    spec = registry.get_spec("authz_compare")
    assert spec is not None, "内核注册表里查不到 authz_compare（调用会是 unknown tool）"
    assert spec.handler is authz_compare
    assert spec.extra == ("user_id", "task_id")
    assert spec.side_effects == "read"
    assert spec.risk == "medium"
    assert "authz" in spec.domains
    # 内核不变式：LLM 可见的工具名必须都可执行（注册表不能比 TOOL_NAMES 少）
    assert TOOL_NAMES <= registry.registered_names()


def test_roe_gate_maps_authz_compare_to_authz_family():
    assert FAMILY_AUTHZ == "authz"
    assert family_of("authz_compare") == FAMILY_AUTHZ, "ROE 拿不到族就会当未分类工具放行"
    assert family_of("authz_compare:noise") == ""


def test_tool_spec_describes_identity_and_evidence_contract():
    spec = authz_compare_spec()
    assert spec["name"] == "authz_compare"
    assert spec["family"] == FAMILY_AUTHZ
    assert spec["verdicts"] == list(AUTHZ_VERDICTS)
    assert set(spec["evidence_keys"]) == {
        "baseline_ref", "payload_ref", "expected_delta", "identity_pair"}
    properties = spec["parameters"]["properties"]
    assert {"headers_a", "headers_b", "identity_a", "identity_b"} <= set(properties)
    assert {"headers_a", "headers_b", "identity_a", "identity_b"} <= set(spec["identity_keys"])
    assert spec["returns"][0] == "verdict"
    assert TOOL_AUTHZ_COMPARE_SPEC["evidence_keys"] == spec["evidence_keys"]


# ---------------------------------------------------------------------------
# 2. 纯判定函数：bypass / allowed_both / denied_both / insufficient
# ---------------------------------------------------------------------------


def test_classify_bypass_when_a_denied_and_b_allowed():
    out = classify_authz_diff(
        {"status": 403, "length": 24, "sha256": _sha("forbidden"), "snippet": "denied"},
        _ok_probe(ORDER),
    )
    assert out["verdict"] == "bypass"
    assert out["allowed_side"] == "b"
    assert out["confidence"] >= 0.85
    assert out["checks"]["denied_a"] is True
    assert out["checks"]["ok_b"] is True


def test_classify_bypass_reverse_direction():
    out = classify_authz_diff(_ok_probe(ORDER), {"status": 401, "length": 0})
    assert out["verdict"] == "bypass"
    assert out["allowed_side"] == "a"


def test_classify_allowed_both_when_bodies_are_identical():
    probe = _ok_probe({"id": 4711, "title": "public price list"})
    out = classify_authz_diff(dict(probe), dict(probe))
    assert out["verdict"] == "allowed_both"
    assert out["same_resource"] is True
    assert out["checks"]["body_identical"] is True
    assert out["verdict"] != "bypass"


def test_classify_denied_both_and_insufficient():
    assert classify_authz_diff({"status": 401}, {"status": 403})["verdict"] == "denied_both"
    assert classify_authz_diff(
        {"status": None, "error": "ConnectError: refused"},
        _ok_probe(ORDER),
    )["verdict"] == "insufficient"
    assert classify_authz_diff(
        {"status": 200, "length": 10, "snippet": "hello world"},
        {"status": 503},
    )["verdict"] == "insufficient"
    assert classify_authz_diff({"status": 429}, {"status": 200, "length": 9, "snippet": "hello"})[
        "verdict"] == "insufficient"


def test_classify_404_vs_200_is_not_reported_as_bypass():
    out = classify_authz_diff(
        {"status": 404, "length": 9, "snippet": "not found"},
        _ok_probe(ORDER),
    )
    assert out["verdict"] == "inconsistent"
    assert out["verdict"] != "bypass"


def test_classify_two_sided_different_bodies_without_baseline_is_inconsistent():
    out = classify_authz_diff(
        {"status": 200, "length": 18, "sha256": _sha("alice-view"),
         "snippet": '{"user":"alice"}'},
        {"status": 200, "length": 30, "sha256": _sha("bob-view"),
         "snippet": '{"user":"bob","orders":11}'},
    )
    assert out["verdict"] == "inconsistent"
    assert out["verdict"] != "bypass"


def test_classify_marker_crossing_is_bypass():
    out = classify_authz_diff(
        {"status": 200, "length": 44, "sha256": _sha("a"),
         "snippet": '{"user":"bob@example.test","total":99}'},
        {"status": 200, "length": 30, "sha256": _sha("b"),
         "snippet": '{"user":"bob@example.test"}'},
        markers_b=["bob@example.test"],
    )
    assert out["verdict"] == "bypass"
    assert out["checks"]["markers_b_in_a"] == ["bob@example.test"]


def test_classifier_rejects_non_probe_input():
    with pytest.raises(TypeError):
        classify_authz_diff("403", {"status": 200})  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        classify_authz_diff({"status": 403}, None)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# 3. 工具端到端（MockTransport）：真实请求构造 + 真实判定 + 四键证据
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_tool_reports_bypass_with_both_identities(monkeypatch):
    _install(monkeypatch, _two_tenant_handler)
    out = await authz_compare({"url": URL, "headers_a": dict(ALICE), "headers_b": dict(BOB)})

    assert out["ok"] is True
    assert out["mode"] == "identities"
    assert out["verdict"] == "bypass"
    assert out["allowed_side"] == "b"

    pair = out["identity_pair"]
    assert set(pair) == {"a", "b"}, "identity_pair 必须两侧都在"
    assert pair["a"]["status"] == 403
    assert pair["b"]["status"] == 200
    assert pair["a"]["ref"].endswith("/identity-a")
    assert pair["b"]["ref"].endswith("/identity-b")
    assert pair["a"]["auth"] and pair["b"]["auth"], "身份凭据摘要必须非空（且已脱敏）"

    for key in ("baseline_ref", "payload_ref", "expected_delta", "identity_pair"):
        assert key in out, f"证据结构缺少 {key}"
    assert out["baseline_ref"] and out["baseline_ref"] != out["payload_ref"]
    assert "403" in out["expected_delta"] and "200" in out["expected_delta"]

    response_b = out["responses"]["b"]
    assert response_b["status"] == 200 and response_b["length"] > 0
    assert len(response_b["snippet"]) <= 321, "证据里只放摘要，不放全文"
    assert "body_text" not in response_b
    assert out["checks"]["status_a"] == 403 and out["checks"]["status_b"] == 200
    assert out["finding"]["severity"] == "high"
    assert out["engine"]["verdict"] in ("confirmed", "refuted", "partial", "inconclusive")


@pytest.mark.asyncio
async def test_tool_identical_bodies_are_allowed_both_not_bypass(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"id": 4711, "title": "public catalog"})

    _install(monkeypatch, handler)
    out = await authz_compare({"url": URL, "headers_a": dict(ALICE), "headers_b": dict(BOB)})

    assert out["ok"] is True
    assert out["verdict"] == "allowed_both", "两侧 body 相同必须判共享资源，不许误报越权"
    assert out["verdict"] != "bypass"
    assert out["same_resource"] is True
    assert out["checks"]["body_identical"] is True
    assert out["checks"]["sha256_a"] == out["checks"]["sha256_b"]
    assert out["finding"]["severity"] == "info"


@pytest.mark.asyncio
async def test_tool_missing_identity_returns_error_not_exception():
    only_a = await authz_compare({"url": URL, "headers_a": dict(ALICE)})
    assert only_a["ok"] is False
    assert only_a["error"] == "identity required"
    assert only_a["missing"] == ["B"]
    assert set(only_a["identity_pair"]) == {"a", "b"}
    assert only_a["expected_delta"]

    neither = await authz_compare({"url": URL, "headers": {"Accept": "application/json"}})
    assert neither["ok"] is False
    assert neither["missing"] == ["A", "B"]

    no_url = await authz_compare({"headers_a": dict(ALICE), "headers_b": dict(BOB)})
    assert no_url["ok"] is False and no_url["error"] == "url required"


@pytest.mark.asyncio
async def test_tool_bad_url_and_transport_failure_do_not_raise(monkeypatch):
    bad = await authz_compare(
        {"url": "ftp://app.test/x", "headers_a": dict(ALICE), "headers_b": dict(BOB)})
    assert bad["ok"] is False
    assert bad["error"].startswith("url:")

    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    _install(monkeypatch, boom)
    out = await authz_compare({"url": URL, "headers_a": dict(ALICE), "headers_b": dict(BOB)})
    assert out["ok"] is True
    assert out["verdict"] == "insufficient"
    assert out["responses"]["a"]["error"]
    assert out["engine"]["verdict"] in ("inconclusive", "unavailable")


@pytest.mark.asyncio
async def test_tool_sends_the_same_request_for_both_identities(monkeypatch):
    seen: list[tuple] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, str(request.url),
                     request.headers.get("authorization"), request.content))
        return httpx.Response(200, json={"ok": True})

    _install(monkeypatch, handler)
    out = await authz_compare({
        "url": URL, "method": "POST", "params": {"page": 2}, "body": {"amount": 10},
        "headers": {"Accept": "application/json"},
        "headers_a": dict(ALICE), "headers_b": dict(BOB),
    })
    assert out["ok"] is True
    assert len(seen) == 2, "每个身份各发一次"
    assert seen[0][0] == seen[1][0] == "POST"
    assert seen[0][1] == seen[1][1] and "page=2" in seen[0][1]
    assert json.loads(seen[0][3]) == json.loads(seen[1][3]) == {"amount": 10}
    assert seen[0][2] != seen[1][2], "两次请求的身份必须不同"


# ---------------------------------------------------------------------------
# 4. 会话标签模式：复用 app.runtime.authz_compare.compare（接线的另一半）
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_session_mode_reuses_engine_compare(monkeypatch):
    from app.runtime import authz_compare as engine

    class _Resolver:
        async def cookies_for(self, label: str) -> dict:
            return {label: "1"}

        async def headers_for(self, label: str) -> dict:
            return {"Authorization": f"Bearer {label}"}

    monkeypatch.setattr(authz_tools, "_session_resolver", lambda user_id: _Resolver())

    async def fake_fetch(client, *, role, url, method, cookies=None, headers=None, body=None):
        status = 403 if role == "A" else 200
        text = '{"error":"forbidden"}' if status == 403 else json.dumps(ORDER)
        return engine.Probe(role=role, url=url, status=status,
                            length=len(text.encode("utf-8")),
                            sha256="sha256:" + _sha(text), body=text)

    monkeypatch.setattr(engine, "_fetch", fake_fetch)
    out = await authz_compare({"url": URL, "session_a": "alice", "session_b": "bob"})

    assert out["ok"] is True
    assert out["mode"] == "sessions"
    assert out["verdict"] == "bypass"
    assert out["identity_pair"]["a"]["label"] == "alice"
    assert out["identity_pair"]["b"]["label"] == "bob"
    assert out["identity_pair"]["a"]["source"] == "session_store"
    assert out["engine"]["verdict"] in ("refuted", "partial", "inconclusive")
    assert set(out) >= {"baseline_ref", "payload_ref", "expected_delta", "identity_pair"}


@pytest.mark.asyncio
async def test_session_mode_engine_failure_is_structured(monkeypatch):
    from app.runtime import authz_compare as engine

    async def broken_compare(*args, **kwargs):
        raise RuntimeError("engine exploded")

    monkeypatch.setattr(engine, "compare", broken_compare)
    out = await authz_compare({"url": URL, "session_a": "alice", "session_b": "bob"})
    assert out["ok"] is False
    assert "engine exploded" in out["error"]
