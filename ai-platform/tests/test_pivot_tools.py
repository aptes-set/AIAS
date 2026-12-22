"""P7-2 / P7-3 单测：pivot 通道 + 内网资产图 + 越界拒绝。

负向用例是重点（契约 I5/I6）：越界目标、跨 task 的会话、跨 task 的通道、过期通道
都必须被拒，而且**越界时一个请求都不许发出去**（这里用假的 httpx 客户端断言 0 次调用）。
"""
from __future__ import annotations

import pytest

from app.agent.pivot_tools import PIVOT_HANDLERS, PIVOT_TOOL_SCHEMAS
from app.runtime import pivot

ENTRY = "http://lab-l2-edge:18200/proxy"
TARGET = "http://lab-l2-app-internal:18201"
# C6：后端 /scope 现在会带 roe 块；这里模拟"授权有效"的正常形态。
SCOPE = {"allow_hosts": ["lab-l2-edge", "lab-l2-app-internal"], "allow_ports": [18200, 18201],
         "roe": {"active": True, "code": "active", "engagement_id": 7, "status": "active",
                 "reason": "engagement active within window"}}
# 无授权形态（任务没有 engagement / 窗口过期 / 状态非 active）——fail-closed 必须拒
SCOPE_NO_ROE = {"allow_hosts": ["lab-l2-edge", "lab-l2-app-internal"], "allow_ports": [18200, 18201],
                "roe": {"active": False, "code": "no_engagement", "engagement_id": None,
                        "reason": "task has no engagement"}}


class _FakeResponse:
    def __init__(self, payload: dict, status: int = 200) -> None:
        self._payload = payload
        self.status_code = status
        self.text = __import__("json").dumps(payload)
        self.content = self.text.encode()

    def json(self) -> dict:
        return self._payload


class _FakeClient:
    """记录所有出站请求的假客户端：负向用例断言 calls 为空。"""

    calls: list[tuple] = []
    response = _FakeResponse({})

    def __init__(self, *args, **kwargs) -> None:
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        return None

    async def request(self, method, url, headers=None, cookies=None):
        _FakeClient.calls.append((method, url, dict(cookies or {})))
        return _FakeClient.response

    async def get(self, url, headers=None, **kwargs):
        _FakeClient.calls.append(("GET", url, kwargs))
        return _FakeClient.response

    async def post(self, url, headers=None, **kwargs):
        _FakeClient.calls.append(("POST", url, kwargs))
        return _FakeClient.response


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    pivot.reset_channels()
    _FakeClient.calls = []
    _FakeClient.response = _FakeResponse({})
    monkeypatch.setenv("ALLOW_INTERNAL_TARGETS", "1")
    monkeypatch.setattr(pivot.httpx, "AsyncClient", _FakeClient)
    yield
    pivot.reset_channels()


def _patch_session(monkeypatch, *, ok: bool = True) -> None:
    async def _fetch(task_id, session_id, user_id=0):
        if not ok:
            raise pivot.SessionUnavailable("session not found for this task")
        return {"id": session_id, "label": "reader", "role_tag": "user",
                "cookies": {"labsess": "abc123"}, "headers": {"X-Role": "user"}}

    monkeypatch.setattr(pivot, "fetch_auth_session", _fetch)


def _patch_scope(monkeypatch, scope: dict | None = None) -> None:
    async def _scope(task_id, user_id=0):
        base = dict(scope if scope is not None else SCOPE)
        # 只测 scope 层的用例不该被 ROE 层先拦掉：没显式声明 roe 时补"授权有效"。
        base.setdefault("roe", SCOPE["roe"])
        return base

    monkeypatch.setattr(pivot, "fetch_task_scope", _scope)


def _patch_asset(monkeypatch, *, ok: bool = True) -> None:
    async def _write(task_id, node, user_id=0):
        if not ok:
            raise pivot.AssetGraphError("boom")
        return {"task_id": task_id, "hosts": [{"host": node["host"]}]}

    monkeypatch.setattr(pivot, "write_asset_node", _write)


# ------------------------------------------------------------------ 注册契约

def test_schemas_and_handlers_are_in_sync():
    names = [schema["function"]["name"] for schema in PIVOT_TOOL_SCHEMAS]
    assert names == ["pivot_open", "pivot_exec", "pivot_close", "asset_graph_get"]
    assert set(names) == set(PIVOT_HANDLERS)
    for schema in PIVOT_TOOL_SCHEMAS:
        assert schema["function"]["parameters"]["type"] == "object"


# ------------------------------------------------------------------ scope 纯函数

def test_scope_decision_allows_exact_and_wildcard_hosts():
    assert pivot.scope_decision(SCOPE, "lab-l2-edge", 18200) == (True, "")
    wildcard = {"allow_hosts": ["*.lab.local"]}
    assert pivot.scope_decision(wildcard, "a.lab.local", 80)[0] is True


def test_scope_decision_denies_without_allow_hosts():
    allowed, reason = pivot.scope_decision({}, "lab-l2-edge", 18200)
    assert allowed is False
    assert "no allow_hosts" in reason


def test_scope_decision_denies_host_outside_list_and_denied_hosts():
    allowed, reason = pivot.scope_decision(SCOPE, "10.9.9.9", 80)
    assert allowed is False and "not in task scope" in reason
    denied = {"allow_hosts": ["lab-l2-edge"], "deny_hosts": ["lab-l2-edge"]}
    allowed, reason = pivot.scope_decision(denied, "lab-l2-edge", 18200)
    assert allowed is False and "deny_hosts" in reason


def test_scope_decision_enforces_allow_ports():
    allowed, reason = pivot.scope_decision(SCOPE, "lab-l2-edge", 19999)
    assert allowed is False and "allow_ports" in reason


# ------------------------------------------------------------------ 双重检查

def test_check_target_no_longer_egress_blocks_cloud_metadata():
    allowed, reason, layer = pivot.check_target("http://169.254.169.254/latest/meta-data/", SCOPE)
    assert allowed is False
    # Egress policy removed; remaining denial is the explicit pivot scope/ROE layer.
    assert layer != "egress"


def test_check_target_blocks_scope_outside_host_at_scope_layer(monkeypatch):
    monkeypatch.setenv("ALLOW_INTERNAL_TARGETS", "1")
    scope = {"allow_hosts": ["127.0.0.1"], "roe": SCOPE["roe"]}
    allowed, reason, layer = pivot.check_target("http://127.0.0.2:18999/", scope)
    assert allowed is False
    assert layer == "scope"
    assert "127.0.0.2" in reason


def test_check_target_rejects_non_http_scheme():
    allowed, _reason, layer = pivot.check_target("file:///etc/passwd", SCOPE)
    assert allowed is False and layer == "egress"


# ------------------------------------------------------------------ pivot_open

@pytest.mark.asyncio
async def test_open_channel_requires_task_context():
    result = await pivot.open_channel(task_id="", session_id="s", entry_url=ENTRY, target=TARGET)
    assert result["ok"] is False and result["error"] == "task_id_required"


@pytest.mark.asyncio
async def test_open_channel_rejects_cross_task_session(monkeypatch):
    _patch_session(monkeypatch, ok=False)
    _patch_scope(monkeypatch)
    result = await pivot.open_channel(task_id="task-a", session_id="sess-of-b",
                                      entry_url=ENTRY, target=TARGET)
    assert result["ok"] is False
    assert result["error"] == "session_not_available"


@pytest.mark.asyncio
async def test_open_channel_rejects_out_of_scope_target(monkeypatch):
    _patch_session(monkeypatch)
    _patch_scope(monkeypatch, {"allow_hosts": ["10.0.0.5"]})
    result = await pivot.open_channel(task_id="task-a", session_id="s1",
                                      entry_url=ENTRY, target=TARGET)
    assert result["ok"] is False
    assert result["error"] == "out_of_scope"
    assert result["layer"] == "scope"


@pytest.mark.asyncio
async def test_open_channel_succeeds_and_registers_channel(monkeypatch):
    _patch_session(monkeypatch)
    _patch_scope(monkeypatch)
    result = await pivot.open_channel(task_id="task-a", session_id="s1",
                                      entry_url=ENTRY, target=TARGET, ttl_seconds=120)
    assert result["ok"] is True
    assert result["channel_id"].startswith("ch-")
    assert result["cookies_count"] == 1
    listed = pivot.list_channels("task-a")
    assert len(listed) == 1 and listed[0]["channel_id"] == result["channel_id"]
    assert listed[0]["closed"] is False
    # 通道视图不许带 cookie 明文
    assert "abc123" not in str(listed)


# ------------------------------------------------------------------ pivot_exec

@pytest.mark.asyncio
async def test_exec_channel_cross_task_is_rejected(monkeypatch):
    _patch_session(monkeypatch)
    _patch_scope(monkeypatch)
    opened = await pivot.open_channel(task_id="task-a", session_id="s1",
                                      entry_url=ENTRY, target=TARGET)
    result = await pivot.exec_channel(task_id="task-b", channel_id=opened["channel_id"],
                                      path="/internal/flag")
    assert result["ok"] is False
    assert result["error"] == "out_of_scope"
    assert result["layer"] == "channel_owner"
    assert _FakeClient.calls == []


@pytest.mark.asyncio
async def test_exec_channel_out_of_scope_sends_no_request(monkeypatch):
    _patch_session(monkeypatch)
    _patch_scope(monkeypatch)
    _patch_asset(monkeypatch)
    opened = await pivot.open_channel(task_id="task-a", session_id="s1",
                                      entry_url=ENTRY, target=TARGET)
    result = await pivot.exec_channel(task_id="task-a", channel_id=opened["channel_id"],
                                      url="http://127.0.0.2:18999/steal")
    assert result["ok"] is False
    assert result["error"] == "out_of_scope"
    assert result["layer"] == "scope"
    assert _FakeClient.calls == [], "越界时一个请求都不许发出去"


@pytest.mark.asyncio
async def test_exec_channel_expired_is_rejected(monkeypatch):
    _patch_session(monkeypatch)
    _patch_scope(monkeypatch)
    opened = await pivot.open_channel(task_id="task-a", session_id="s1",
                                      entry_url=ENTRY, target=TARGET)
    channel = pivot._CHANNELS[opened["channel_id"]]
    channel.expires_at = channel.created_at - 1
    result = await pivot.exec_channel(task_id="task-a", channel_id=opened["channel_id"],
                                      path="/internal/flag")
    assert result["ok"] is False and result["error"] == "channel_expired"
    assert _FakeClient.calls == []


@pytest.mark.asyncio
async def test_check_target_denies_without_roe(monkeypatch):
    """C6 负向：没有 engagement（roe.active=false）时，任何目标都必须被拒。

    拒绝层是 `roe`（不是 scope），因为"有没有授权"先于"任务允许打哪里"。
    """
    allowed, reason, layer = pivot.check_target(TARGET, SCOPE_NO_ROE)
    assert allowed is False
    assert layer == "roe"
    assert "ROE denied" in reason


@pytest.mark.asyncio
async def test_open_channel_denied_without_roe(monkeypatch):
    _patch_session(monkeypatch)
    _patch_scope(monkeypatch, SCOPE_NO_ROE)
    result = await pivot.open_channel(task_id="task-a", session_id="s1",
                                      entry_url=ENTRY, target=TARGET)
    assert result["ok"] is False
    assert result["error"] == "out_of_scope"
    assert result["layer"] == "roe"


@pytest.mark.asyncio
async def test_exec_channel_rejects_destructive_methods(monkeypatch):
    """B6 边界（N-25 修订）：通道放开 GET/HEAD/POST/PUT/PATCH，破坏性方法仍拒。

    改动原因：2026-12-10 Phase-4 N-25 明确要求放开写方法（POST/PUT/PATCH）以支持
    "登录 / 改密 / 越权写 / 表单注入"这类必须带 body 的验证；本用例因此从"拒绝所有
    写方法"收窄为"拒绝破坏性方法"。写方法放开的正面用例见 ``tests/test_pivot_post.py``。

    仍然成立的部分：DELETE/CONNECT/TRACE 必须在**发出请求之前**被拒，且不许留下
    任何出站痕迹；通道依然不是任意 TCP 隧道（非 HTTP 协议走 mode=proto 单次请求）。
    """
    _patch_session(monkeypatch)
    _patch_scope(monkeypatch)
    _patch_asset(monkeypatch)
    opened = await pivot.open_channel(task_id="task-a", session_id="s1",
                                      entry_url=ENTRY, target=TARGET)
    for verb in ("DELETE", "CONNECT", "TRACE"):
        result = await pivot.exec_channel(task_id="task-a", channel_id=opened["channel_id"],
                                          method=verb, path="/internal/flag")
        assert result["ok"] is False, verb
        assert result["error"] == "method_not_supported_by_channel", verb
        assert result["method"] == verb
        assert result["destructive"] is True, verb
    assert _FakeClient.calls == [], "破坏性动词一个请求都不许发出去"


@pytest.mark.asyncio
async def test_exec_channel_success_returns_preview_and_writes_graph(monkeypatch):
    _patch_session(monkeypatch)
    _patch_scope(monkeypatch)
    _patch_asset(monkeypatch)
    _FakeClient.response = _FakeResponse({
        "ok": True, "target": TARGET, "status": 200, "length": 64,
        "body": '{"ok":true,"flag":"flag{pivot_deadbeef}"}',
    })
    opened = await pivot.open_channel(task_id="task-a", session_id="s1",
                                      entry_url=ENTRY, target=TARGET)
    result = await pivot.exec_channel(task_id="task-a", channel_id=opened["channel_id"],
                                      path="/internal/flag")
    assert result["ok"] is True
    assert result["upstream_status"] == 200
    assert "flag{pivot_deadbeef}" in result["body_preview"]
    assert result["asset_graph"]["written"] is True
    assert result["asset_graph"]["host"] == "lab-l2-app-internal"
    # 通道带上了会话 cookie
    assert _FakeClient.calls and _FakeClient.calls[0][2].get("labsess") == "abc123"


@pytest.mark.asyncio
async def test_exec_channel_upstream_denied_is_reported(monkeypatch):
    _patch_session(monkeypatch)
    _patch_scope(monkeypatch)
    _patch_asset(monkeypatch)
    _FakeClient.response = _FakeResponse({"ok": False, "error": "login_required"}, status=401)
    opened = await pivot.open_channel(task_id="task-a", session_id="s1",
                                      entry_url=ENTRY, target=TARGET)
    result = await pivot.exec_channel(task_id="task-a", channel_id=opened["channel_id"],
                                      path="/internal/flag")
    assert result["ok"] is False and result["error"] == "login_required"


# ------------------------------------------------------------------ close / 资产图

@pytest.mark.asyncio
async def test_close_channel_then_exec_is_closed(monkeypatch):
    _patch_session(monkeypatch)
    _patch_scope(monkeypatch)
    opened = await pivot.open_channel(task_id="task-a", session_id="s1",
                                      entry_url=ENTRY, target=TARGET)
    closed = pivot.close_channel(task_id="task-a", channel_id=opened["channel_id"])
    assert closed["ok"] is True and closed["closed"] is True
    result = await pivot.exec_channel(task_id="task-a", channel_id=opened["channel_id"],
                                      path="/internal/flag")
    assert result["ok"] is False and result["error"] == "channel_closed"


@pytest.mark.asyncio
async def test_close_channel_of_another_task_is_rejected(monkeypatch):
    _patch_session(monkeypatch)
    _patch_scope(monkeypatch)
    opened = await pivot.open_channel(task_id="task-a", session_id="s1",
                                      entry_url=ENTRY, target=TARGET)
    result = pivot.close_channel(task_id="task-b", channel_id=opened["channel_id"])
    assert result["ok"] is False and result["error"] == "out_of_scope"


@pytest.mark.asyncio
async def test_asset_graph_get_surfaces_hosts_and_credentials(monkeypatch):
    async def _read(task_id, user_id=0):
        return {"task_id": task_id, "version": 3, "hosts": [
            {"host": "lab-l2-app-internal",
             "services": [{"port": 18201, "protocol": "http", "last_status": 200}],
             "credentials": [{"session_id": "s1", "label": "reader", "role_tag": "user"}]},
        ], "edges": [{"from": "host:lab-l2-app-internal",
                      "to": "service:lab-l2-app-internal:18201/http"}]}

    monkeypatch.setattr(pivot, "read_asset_graph", _read)
    result = await PIVOT_HANDLERS["asset_graph_get"]({}, user_id=1, task_id="task-a")
    assert result["ok"] is True
    assert result["host_count"] == 1
    assert result["service_count"] == 1
    assert result["credential_count"] == 1
    assert result["edges"][0]["from"].startswith("host:")
