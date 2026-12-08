"""模块三/四测试：AI 黑盒数据流追踪 + 心理学优先级（单元测试 + 集成测试）。

运行方式（与既有引擎测试一致）：
    python test_dataflow_blackbox.py
单测覆盖：响应脱敏 / 请求规整 / 数据流图查询 / AI 载荷 / URL 构造 / 心理学排序 /
浏览器捕获降级；集成测试：本地 aiohttp mock 站点 + 授权会话 + AI 测试建议
注入 → AuthorizedPentestEngine.ai_blackbox_test 全链路验证 IDOR。
"""
import asyncio

import pytest
import sys
from typing import Any, Dict, List

from aiohttp import web

from core.ai_blackbox import build_test_url, prioritize_by_psychology, shift_id_static
from core.dataflow_capture import DataflowCapture, mask_secrets, normalize_request
from core.dataflow_graph import DataflowGraph
from core.pentest_engine import AuthorizedPentestEngine

PASS, FAIL = [], []

def _run(coro):
    """在同步单测中执行协程的辅助函数。"""
    return asyncio.run(coro)


def _sync(fn):
    def wrapper():
        try:
            fn()
            PASS.append(fn.__name__)
            print(f"[PASS] {fn.__name__}")
        except AssertionError as e:
            FAIL.append((fn.__name__, str(e)))
            print(f"[FAIL] {fn.__name__}: {e}")
        except Exception as e:  # noqa: BLE001
            FAIL.append((fn.__name__, repr(e)))
            print(f"[ERROR] {fn.__name__}: {e!r}")
    wrapper.__name__ = fn.__name__
    return wrapper


# ------------------------------------------------------------------
# 单元测试：数据流捕获（脱敏 / 规整 / 离线注入）
# ------------------------------------------------------------------

@_sync
def test_mask_secrets_hides_token_and_password():
    text = "login ok, token=abcdef123456 and password: p@ssw0rd! end"
    masked = mask_secrets(text)
    assert "abcdef123456" not in masked, masked
    assert "p@ssw0rd!" not in masked, masked
    assert "token=" in masked and "password" in masked


@_sync
def test_normalize_request_masks_auth_header_and_extracts_params():
    raw = {
        "url": "https://t.com/api/order/detail?id=12345",
        "method": "get",
        "headers": {"Authorization": "Bearer real-token-value", "Cookie": "sid=secret", "Accept": "application/json"},
        "response_status": 200,
        "response_body_sample": '{"data":{"phone":"138****1234"}} token=qazwsxedc',
        "trigger_page": "/order/list",
    }
    rec = normalize_request(raw)
    assert rec["request_id"] and rec["timestamp"]
    assert rec["method"] == "GET"
    assert rec["params"] == {"id": "12345"}
    assert rec["headers"]["Authorization"].endswith("***")
    assert "real-token-value" not in rec["headers"]["Authorization"]
    assert rec["headers"]["Cookie"] == "***"
    assert "qazwsxedc" not in rec["response_body_sample"]
    assert rec["trigger_page"] == "/order/list"


@_sync
def test_capture_offline_injection_mode():
    capture = _run(DataflowCapture().capture("http://unit-test-target", {
        "captured_requests": [
            {"url": "http://t.com/api/a?id=1", "method": "GET", "response_status": 200, "trigger_page": "/x"},
            {"url": "http://t.com/api/b?id=2", "method": "GET", "response_status": 200, "trigger_page": "/x"},
        ],
    }))
    assert capture["enabled"] is False
    assert len(capture["requests"]) == 2
    assert capture["requests"][0]["params"] == {"id": "1"}


# ------------------------------------------------------------------
# 单元测试：数据流图
# ------------------------------------------------------------------

def _sample_requests() -> List[Dict[str, Any]]:
    return [
        {"url": "http://t.com/api/order/detail?order_id=101", "method": "GET",
         "response_status": 200, "response_body_sample": '{"order":{"user_id":9,"phone":"138"}}',
         "trigger_page": "/order/list"},
        {"url": "http://t.com/api/user/me", "method": "GET",
         "response_status": 200, "response_body_sample": '{"user":{"id":9},"token":"tk"}',
         "trigger_page": "/home"},
        {"url": "http://t.com/api/bill/pay?bill_no=B2024&user_id=9", "method": "POST",
         "response_status": 200, "response_body_sample": '{"ok":true}',
         "trigger_page": "/order/list"},
    ]


@_sync
def test_graph_build_nodes_and_edges():
    g = DataflowGraph(_sample_requests())
    s = g.stats()
    assert s["requests"] == 3
    assert s["pages"] == 2          # /order/list, /home
    assert s["endpoints"] == 3
    assert len(g.requests) == 3


@_sync
def test_graph_keyword_requests_finds_across_url_params_and_body():
    g = DataflowGraph(_sample_requests())
    hits = g.keyword_requests("order_id")
    assert len(hits) == 1 and "order/detail" in hits[0]["url"]
    hits_user = g.keyword_requests("user_id")
    # user_id 同时出现在 order/detail 响应样例与 bill/pay 查询串中
    assert len(hits_user) == 2 and any("/api/bill/pay" in h["url"] for h in hits_user)
    hits_phone = g.keyword_requests("phone")
    assert len(hits_phone) == 1 and "/api/order/detail" in hits_phone[0]["url"]


@_sync
def test_graph_endpoints_receiving_resource_ids():
    g = DataflowGraph(_sample_requests())
    eps = g.endpoints_receiving_resource_ids()
    names = {e["endpoint"] for e in eps}
    assert "GET /api/order/detail" in names       # 查询串资源 ID
    assert "POST /api/bill/pay" in names          # user_id 资源 ID
    assert "GET /api/user/me" not in names        # 无资源 ID


@_sync
def test_graph_keyword_flow_and_ai_payload():
    g = DataflowGraph(_sample_requests())
    flows = g.keyword_flow("order_id")
    assert flows and flows[0]["from"] == "/order/list"
    payload = g.to_ai_payload([{"name": "order_id", "type": "resource_id", "risk_level": "high"}])
    assert payload["requests"] and payload["nodes"]
    assert payload["keywords"][0]["name"] == "order_id"
    req0 = payload["requests"][0]
    assert req0["source_node"] == "/order/list" and req0["target_node"].startswith("api:")
    assert "order_id" in req0["params"]


# ------------------------------------------------------------------
# 单元测试：黑盒测试 URL 构造与心理学优先级
# ------------------------------------------------------------------

@_sync
def test_shift_id_static_variants():
    assert shift_id_static("12345") == "12344"    # 奇数 -1
    assert shift_id_static("12346") == "12347"    # 偶数 +1
    u = shift_id_static("550e8400-e29b-41d4-a716-446655440000")
    assert u and u != "550e8400-e29b-41d4-a716-446655440000" and len(u) == 36
    assert shift_id_static("abc") is None


@_sync
def test_build_test_url_query_param_shift():
    url = build_test_url("http://t.com", {
        "param": "order_id", "endpoint": "GET /api/order/detail",
        "request_url": "http://t.com/api/order/detail?order_id=12345",
    })
    assert url and "order_id=12344" in url


@_sync
def test_build_test_url_path_id_and_fallback_append():
    url = build_test_url("http://t.com", {
        "param": "id", "endpoint": "GET /api/user/8",
    })
    assert url and url.endswith("/api/user/9")   # 路径尾部 ID 偶数 +1
    url2 = build_test_url("http://t.com", {
        "param": "ref", "endpoint": "GET /api/report/view",
    })
    assert url2 and "ref=2" in url2               # 无可替换位置 → 追加参数


@_sync
def test_prioritize_by_psychology_reorders():
    suggestions = [
        {"param": "a", "risk_type": "logic_bypass", "confidence": 0.9},
        {"param": "b", "risk_type": "idor", "confidence": 0.6},
    ]
    profile = {"predicted_vuln_priorities": [
        {"type": "idor", "probability": 0.9},
        {"type": "logic_bypass", "probability": 0.2},
    ]}
    ordered = prioritize_by_psychology(suggestions, profile)
    assert ordered[0]["param"] == "b"             # idor 得 0.6*0.6+0.9*0.4=0.72 > 0.62
    # 空画像不改顺序
    assert prioritize_by_psychology(suggestions, {})[0]["param"] == "a"


# ------------------------------------------------------------------
# 集成测试：mock 站点 + 授权会话 + AI 建议注入 → 黑盒执行全链路
# ------------------------------------------------------------------

@pytest.mark.asyncio
async def test_integration_blackbox_end_to_end():
    """数据流捕获（离线注入）→ 数据流图 → AI 建议注入 → 黑盒执行验证 IDOR。"""
    owner_phone, other_phone = "13800000001", "13900000002"

    async def order_detail(request: web.Request):
        # 会话校验：未授权（匿名）返回 401，模拟真实业务的前置登录拦截
        if "sid=" not in request.headers.get("Cookie", ""):
            return web.json_response({"error": "unauthorized"}, status=401)
        order_id = request.query.get("order_id", "")
        # 漏洞目标：未做归属校验；102/103 是真实订单（相邻值替换后仍命中），其余 404
        if order_id == "102":
            return web.json_response({"order_id": order_id, "phone": owner_phone, "owner": "userA"})
        if order_id == "103":
            return web.json_response({"order_id": order_id, "phone": other_phone, "owner": "userB"})
        return web.json_response({"error": "not found"}, status=404)

    async def baseline(request: web.Request):
        return web.json_response({"error": "not found"})

    app = web.Application()
    app.router.add_get("/api/order/detail", order_detail)
    app.router.add_get("/api/order/detail2", baseline)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 18091)  # 绑定回环；客户端用 localhost 访问（aiohttp CookieJar 拒绝为 IP 存 Cookie）
    await site.start()
    try:
        base = "http://localhost:18091"
        engine = AuthorizedPentestEngine()
        session, session_info = await engine._create_authorized_session(
            base, {"cookie": "sid=authorized"}, 5)
        try:
            # 匿名对照会话
            import aiohttp
            async with aiohttp.ClientSession(
                    timeout=aiohttp.ClientTimeout(total=5),
                    connector=aiohttp.TCPConnector(ssl=False)) as anon:
                # --- 数据流捕获（离线注入）→ 数据流图 ---
                capture = await DataflowCapture().capture(base, {
                    "captured_requests": [
                        {"url": f"{base}/api/order/detail?order_id=102", "method": "GET",
                         "response_status": 200, "response_body_sample": '{"phone":"13800000001"}',
                         "trigger_page": "/order/list"},
                    ],
                })
                graph = DataflowGraph(capture["requests"])
                assert graph.stats()["requests"] == 1
                assert graph.endpoints_receiving_resource_ids()

                # --- AI 推理建议（模拟 analyze-dataflow 输出）→ 黑盒执行 ---
                suggestions = [{
                    "param": "order_id",
                    "endpoint": "GET /api/order/detail",
                    "request_url": f"{base}/api/order/detail?order_id=102",
                    "risk_type": "idor",
                    "confidence": 0.82,
                    "reasoning": "order_id 直接传入且响应含手机号，疑似无归属校验",
                    "test_suggestion": "替换 order_id 观察响应差异",
                }]
                findings = await engine.ai_blackbox_test(
                    session, anon, session_info, base, suggestions,
                    {"idor_min_confidence": 0.6}, 5)
                assert findings, "黑盒执行应发现越权"
                f = findings[0]
                assert f["confidence"] >= 0.6
                assert f["evidence"]["type"] == "ai_blackbox_idor"
                assert f["evidence"]["ai_blackbox"]["param"] == "order_id"
                # 响应差异证据：授权态替换 ID 后拿到他人数据
                assert other_phone[:3] in f["evidence"]["authorized_response"]["snippet"]
        finally:
            await session.close()
    finally:
        await runner.cleanup()


def _main():
    # 先跑同步单元测试（无事件循环），再单独跑异步集成测试
    for fn in [
        test_mask_secrets_hides_token_and_password,
        test_normalize_request_masks_auth_header_and_extracts_params,
        test_capture_offline_injection_mode,
        test_graph_build_nodes_and_edges,
        test_graph_keyword_requests_finds_across_url_params_and_body,
        test_graph_endpoints_receiving_resource_ids,
        test_graph_keyword_flow_and_ai_payload,
        test_shift_id_static_variants,
        test_build_test_url_query_param_shift,
        test_build_test_url_path_id_and_fallback_append,
        test_prioritize_by_psychology_reorders,
    ]:
        fn()
    asyncio.run(test_integration_blackbox_end_to_end())
    PASS.append("test_integration_blackbox_end_to_end")
    print(f"\n单元+集成测试完成：PASS={len(PASS)} FAIL={len(FAIL)}")
    if FAIL:
        for name, err in FAIL:
            print(f"  - {name}: {err}")
        sys.exit(1)


if __name__ == "__main__":
    _main()
