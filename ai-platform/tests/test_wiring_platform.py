"""门禁第 60 项 WIRING 的接线证据：四个孤儿包都**真的被调用**，不是被 import。

门禁只看"包被包外文件 import"，这一份补它看不见的另一半：

1. **intercept → kernel/policy.py**：``ApprovalPolicy.check`` 先跑
   ``DangerClassifier.classify``，high/critical 才进 ``InterceptGate.before_call``。
   spy 计数器断言两者都被调用，且返回的 ``Decision`` 与门的结论一致；
   安全动作（GET）走原有 allow 路径，门零调用，decision 与接线前逐位相同。
2. **notify → routers/notify_api.py**：``POST /notify/events`` + ``POST /notify/deliver``
   打到本地 ``http.server``，断言 webhook **真的收到**了报文 + HMAC 签名头，
   并且 ``GET /notify/audit`` 里有这次投递的记录。
3. **selfupdate → routers/update_api.py**：``GET /update/check`` 拿到
   current/latest；``POST /update`` 默认 dry_run，目标文件 mtime/内容一字节不变；
   没有 ``.old`` 时 ``POST /update/rollback`` 给 409 明确错误（不是 500）。
4. **sidequestion → routers/sidequestion_api.py**：POST 后 GET 能读回同一问题与
   回答，DELETE 后清空，主任务上下文（同一个 ctx 对象）逐位未变。

应用用 ``FastAPI(); app.include_router(module.router)`` 自建，不 import app.main。
"""
from __future__ import annotations

import asyncio
import http.server
import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import intercept as intercept_pkg
from app.kernel import policy as kernel_policy
from app.kernel.types import Decision, Invocation, InvocationContext, ToolSpec
from app.notify import (
    ChannelConfig,
    ChannelKind,
    MemoryDeliveryStore,
    Notifier,
    NotifyEvent,
    NotifyKind,
)
from app.notify.notify_channels import webhook_signature
from app.routers import notify_api, sidequestion_api, update_api
from app.selfupdate import SelfUpdateService, asset_name
from app.sidequestion import SideQuestionManager


# ---------------------------------------------------------------- 通用小工具


async def _noop_handler(args: dict) -> dict:
    """策略用例不会真的执行工具，所以 handler 只用来满足 ToolSpec 的签名。"""
    return {"ok": True, "args": args}


def _spec(name: str = "http_request", **kwargs: Any) -> ToolSpec:
    kwargs.setdefault("risk", "high")
    kwargs.setdefault("side_effects", "write")
    return ToolSpec(name, _noop_handler, **kwargs)


def _inv(name: str, args: dict, *, task_id: str = "42", user_id: int = 7,
         approved: tuple[str, ...] = (), requires_approval: bool = False,
         extra: dict | None = None) -> Invocation:
    ctx = InvocationContext(user_id=user_id, task_id=task_id,
                            approved=set(approved), extra=dict(extra or {}))
    return Invocation(
        spec=_spec(name, requires_approval=requires_approval), args=dict(args), ctx=ctx
    )


def _check(policy: kernel_policy.ApprovalPolicy, inv: Invocation) -> Decision:
    """同步跑一次 async 策略（避免给每条断言都套一个 async 测试）。"""
    return asyncio.run(policy.check(inv))


def _client(module: Any) -> TestClient:
    app = FastAPI()
    app.include_router(module.router)
    return TestClient(app)


def _delete_inv() -> Invocation:
    """一个真的危险的动作：HTTP DELETE（HTTP_TOOLS + 破坏性方法 → high）。"""
    return _inv("http_request", {"url": "https://app.example.com/api/users/7",
                                "method": "DELETE"})


def _get_inv() -> Invocation:
    """一个安全动作：HTTP GET（同级工具，但零危险理由）。"""
    return _inv("http_request", {"url": "https://app.example.com/health",
                                "method": "GET"})


# ------------------------------------------------------------------ spy 组件


class _RecordingClassifier:
    """真分级器 + 调用记账：证明 classify 真的跑了，且结论就是接线判据。"""

    def __init__(self) -> None:
        self.inner = intercept_pkg.DangerClassifier()
        self.calls: list[dict[str, Any]] = []

    def classify(self, tool: str, args: Any = None, target: str = "") -> Any:
        verdict = self.inner.classify(tool, args or {}, target)
        self.calls.append(
            {"tool": tool, "args": dict(args or {}), "target": target,
             "danger": verdict.danger, "codes": verdict.codes}
        )
        return verdict


class _RecordingGate:
    """真 InterceptGate 的记账外壳：透传真实实现，只额外记下入参。

    刻意不手写 GateOutcome：这样"decision 与 gate 一致"证明的是**真门**的结论。
    """

    def __init__(self, classifier: Any = None) -> None:
        self.inner = intercept_pkg.InterceptGate(
            classifier=classifier or intercept_pkg.DangerClassifier()
        )
        self.calls: list[dict[str, Any]] = []

    def before_call(self, tool: str, args: Any = None, target: str = "",
                    evidence_ids: Any = None, *, task_id: Any = None,
                    now: Any = None) -> Any:
        self.calls.append(
            {"tool": tool, "args": dict(args or {}), "target": target,
             "task_id": task_id}
        )
        return self.inner.before_call(
            tool, args, target, evidence_ids, task_id=task_id, now=now
        )

    @property
    def pending(self) -> list[Any]:
        return self.inner.pending_requests()


class _StubGate:
    """结论固定的门：只为覆盖 allow / deny / 异常三条映射分支。"""

    def __init__(self, outcome: Any = None, error: Exception | None = None) -> None:
        self.outcome = outcome
        self.error = error
        self.calls: list[dict[str, Any]] = []

    def before_call(self, tool: str, args: Any = None, target: str = "",
                    **_kwargs: Any) -> Any:
        self.calls.append({"tool": tool, "args": dict(args or {}), "target": target})
        if self.error is not None:
            raise self.error
        return self.outcome


def _outcome(allowed: bool, decision: str, tool: str = "http_request",
             note: str = "", request: Any = None) -> Any:
    verdict = intercept_pkg.DangerClassifier().classify(
        tool, {"method": "DELETE"}, ""
    )
    return intercept_pkg.GateOutcome(
        allowed=allowed, decision=decision, tool=tool,
        args={"method": "DELETE"}, target="", verdict=verdict,
        request=request, note=note,
    )


# ============================================================ 1. intercept 接线


def test_dangerous_delete_runs_classifier_and_gate():
    """DELETE：classifier 与 gate 各被调用一次，decision 与门的结论一致。"""
    classifier = _RecordingClassifier()
    gate = _RecordingGate(classifier=classifier.inner)
    policy = kernel_policy.ApprovalPolicy(gate=gate, classifier=classifier)

    decision = _check(policy, _delete_inv())

    # 1) 分级器真的跑了，且判定为 high（http.destructive_method）
    assert len(classifier.calls) == 1
    assert classifier.calls[0]["tool"] == "http_request"
    assert classifier.calls[0]["args"]["method"] == "DELETE"
    assert classifier.calls[0]["danger"] == intercept_pkg.HIGH
    assert "http.destructive_method" in classifier.calls[0]["codes"]

    # 2) 门真的被调用了，入参与 invocation 对得上
    assert len(gate.calls) == 1
    assert gate.calls[0]["tool"] == "http_request"
    assert gate.calls[0]["args"]["method"] == "DELETE"
    assert gate.calls[0]["task_id"] == "42"

    # 3) 门挂了请求 → decision 是既有 defer 语义，approval_id 就是门里的 request_id
    assert len(gate.pending) == 1
    request = gate.pending[0]
    assert decision.deferred is True
    assert decision.allowed is False
    assert decision.rule == "intercept.suspended"
    assert decision.approval_id == request.id
    assert request.tool == "http_request"
    assert request.state == intercept_pkg.STATE_PENDING


def test_gate_allow_maps_to_allow():
    """门放行（remembered）→ Decision.allow()，不再走后端审批。"""
    classifier = _RecordingClassifier()
    gate = _StubGate(_outcome(True, intercept_pkg.DECISION_REMEMBERED,
                              note="本任务内同类已批准"))
    policy = kernel_policy.ApprovalPolicy(gate=gate, classifier=classifier)

    decision = _check(policy, _delete_inv())

    assert len(classifier.calls) == 1
    assert len(gate.calls) == 1
    assert decision == Decision.allow()


def test_gate_deny_maps_to_deny():
    """门拒绝 → Decision.deny("intercept.rejected")，denied 为真。"""
    gate = _StubGate(_outcome(False, "rejected", note="人工拒绝：不许删用户"))
    policy = kernel_policy.ApprovalPolicy(gate=gate, classifier=_RecordingClassifier())

    decision = _check(policy, _delete_inv())

    assert len(gate.calls) == 1
    assert decision.allowed is False
    assert decision.deferred is False
    assert decision.denied is True
    assert decision.rule == "intercept.rejected"
    assert "不许删用户" in decision.reason


def test_gate_exception_is_fail_closed():
    """门自己炸了 → 按 fail-closed 拒绝（与 Policy.fail_closed=True 一致）。"""
    gate = _StubGate(error=RuntimeError("audit disk full"))
    policy = kernel_policy.ApprovalPolicy(gate=gate, classifier=_RecordingClassifier())

    decision = _check(policy, _delete_inv())

    assert len(gate.calls) == 1
    assert decision.denied is True
    assert decision.rule == "intercept.error"
    assert "fail-closed" in decision.reason


def test_safe_get_skips_gate_and_matches_pre_wiring_decision(monkeypatch):
    """安全 GET：门零调用；decision 与"没接线"的策略逐位相同。"""
    classifier = _RecordingClassifier()
    gate = _RecordingGate(classifier=classifier.inner)
    wired = kernel_policy.ApprovalPolicy(gate=gate, classifier=classifier)
    pre_wiring = kernel_policy.ApprovalPolicy(intercept_enabled=False)

    monkeypatch.setenv("KERNEL_APPROVAL_ENABLED", "0")
    off_wired = _check(wired, _get_inv())
    off_plain = _check(pre_wiring, _get_inv())
    assert gate.calls == []
    assert off_wired == off_plain == Decision.allow()

    monkeypatch.setenv("KERNEL_APPROVAL_ENABLED", "1")
    on_wired = _check(wired, _get_inv())
    on_plain = _check(pre_wiring, _get_inv())
    assert gate.calls == []
    assert on_wired == on_plain

    # 分级器本身仍然被调用（这是接线的第一跳），只是判成 safe 后不接管
    assert len(classifier.calls) == 2
    assert all(call["danger"] == intercept_pkg.SAFE for call in classifier.calls)

    # 已批准的同类动作也走原逻辑，同样不进门
    approved = _inv("http_request", {"url": "https://app.example.com/health",
                                     "method": "GET"}, approved=("http_request",))
    assert _check(wired, approved) == _check(pre_wiring, approved) == Decision.allow()
    assert gate.calls == []


def test_low_risk_does_not_enter_gate():
    """只读 + 低风险（HTTP POST 属 low）不进门：门只接 high/critical。"""
    classifier = _RecordingClassifier()
    gate = _RecordingGate(classifier=classifier.inner)
    policy = kernel_policy.ApprovalPolicy(gate=gate, classifier=classifier)

    decision = _check(policy, _inv("http_request",
                                   {"url": "https://app.example.com/search",
                                    "method": "POST"}))

    assert classifier.calls[0]["danger"] == intercept_pkg.LOW
    assert gate.calls == []
    assert decision == Decision.allow()


def test_default_policy_uses_lazily_built_module_singleton():
    """默认构造（不注入）也会走到模块级懒建的门，并把请求真的留在门里。"""
    kernel_policy.set_intercept_gate(None)
    kernel_policy.set_intercept_classifier(None)
    try:
        first = kernel_policy.get_intercept_gate()
        second = kernel_policy.get_intercept_gate()
        assert isinstance(first, intercept_pkg.InterceptGate)
        assert first is second  # 懒建 + 单例：不是每次调用新建一个

        decision = _check(kernel_policy.ApprovalPolicy(), _delete_inv())
        assert decision.deferred is True
        assert decision.rule == "intercept.suspended"
        assert len(first.pending_requests()) == 1
        assert decision.approval_id == first.pending_requests()[0].id
    finally:
        kernel_policy.set_intercept_gate(None)
        kernel_policy.set_intercept_classifier(None)


# ============================================================== 2. notify 接线


class _WebhookReceiver(http.server.BaseHTTPRequestHandler):
    """本地 webhook 接收端：把收到的报文原样留在类属性上供断言。"""

    records: list[dict[str, Any]] = []

    def do_POST(self) -> None:  # noqa: N802 - http.server 的钩子名
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        # 存 Message（不是 dict）：HTTP 头大小写不敏感，urllib 会写成 X-Aias-Event
        type(self).records.append(
            {"path": self.path, "headers": self.headers, "body": body}
        )
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"ok":true}')

    def log_message(self, *args: Any) -> None:  # 静音：不要把 80 行访问日志刷进测试
        pass


@pytest.fixture()
def webhook_receiver():
    _WebhookReceiver.records = []
    server = http.server.HTTPServer(("127.0.0.1", 0), _WebhookReceiver)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.fixture()
def notify_client(webhook_receiver):
    port = webhook_receiver
    notifier = Notifier(
        MemoryDeliveryStore(),
        [
            ChannelConfig(
                "ops-hook",
                ChannelKind.WEBHOOK,
                target=f"http://127.0.0.1:{port}/aias-notify",
                secret="s3cr3t",
            )
        ],
    )
    notify_api.configure(notifier=notifier)
    try:
        yield _client(notify_api)
    finally:
        notify_api.reset_notifier()


def test_emit_then_deliver_really_hits_webhook(notify_client):
    """POST /notify/events → POST /notify/deliver：webhook 真的收到报文与签名。"""
    event = {
        "kind": "finding_created",
        "severity": "high",
        "task_id": "T-777",
        "finding_id": "F-9",
        "payload": {"target": "https://app.example.com",
                    "finding_title": "未授权访问 /admin",
                    "link": "https://aias.local/findings/F-9"},
    }
    created = notify_client.post("/notify/events", json=event)
    assert created.status_code == 200, created.text
    body = created.json()
    assert body["queued"] == 1
    assert body["deliveries"][0]["channel_id"] == "ops-hook"
    assert body["deliveries"][0]["state"] == "queued"
    assert body["event"]["kind"] == "finding_created"
    event_id = body["event"]["event_id"]

    delivered = notify_client.post("/notify/deliver", json={"owner": "pytest"})
    assert delivered.status_code == 200, delivered.text
    report = delivered.json()
    assert report["sent"] == 1
    assert report["claimed"] == 1
    assert report["rounds"][0]["items"][0]["ok"] is True

    # 接收端真的收到了（不是"入队成功"冒充"发出去"）
    deadline = time.time() + 5
    while not _WebhookReceiver.records and time.time() < deadline:
        time.sleep(0.02)
    assert len(_WebhookReceiver.records) == 1
    record = _WebhookReceiver.records[0]
    assert record["path"] == "/aias-notify"

    headers = record["headers"]
    assert headers.get("X-AIAS-Event") == "finding_created"
    assert headers.get("X-AIAS-Delivery").startswith(event_id)
    signature = headers.get("X-AIAS-Signature")
    assert signature.startswith("sha256=")
    expected = webhook_signature("s3cr3t", headers.get("X-AIAS-Timestamp"),
                                 record["body"])
    assert signature == f"sha256={expected}"

    payload = json.loads(record["body"].decode("utf-8"))
    assert payload["event_id"] == event_id
    assert payload["kind"] == "finding_created"
    assert payload["severity"] == "high"
    assert payload["task_id"] == "T-777"
    assert "未授权访问 /admin" in payload["text"]

    audit = notify_client.get("/notify/audit")
    assert audit.status_code == 200, audit.text
    entries = audit.json()["entries"]
    actions = {item["action"] for item in entries}
    assert "sent" in actions and "enqueue" in actions
    sent_row = next(item for item in entries if item["action"] == "sent")
    assert sent_row["channel_id"] == "ops-hook"
    assert sent_row["event_id"] == event_id


def test_channels_endpoint_masks_secret(notify_client):
    res = notify_client.get("/notify/channels")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["count"] == 1
    assert body["enabled"] == 1
    channel = body["channels"][0]
    assert channel["channel_id"] == "ops-hook"
    assert channel["kind"] == "webhook"
    if "secret" in channel:
        assert channel["secret"] != "s3cr3t"


def test_event_bus_publish_reaches_subscribers(notify_client):
    """router 里的事件总线：别的模块 publish() 一条事件，订阅者同步收到。"""
    seen: list[NotifyEvent] = []
    unsubscribe = notify_api.subscribe(seen.append)
    try:
        event = NotifyEvent.create(
            NotifyKind.TASK_FINISHED, severity="medium", task_id="T-778",
            payload={"task_name": "例行扫描"},
        )
        deliveries = notify_api.publish(event)
        assert len(deliveries) == 1      # 真的入队（走的是 Notifier.emit）
        assert seen == [event]
    finally:
        unsubscribe()

    again = NotifyEvent.create(
        NotifyKind.TASK_FAILED, severity="high", task_id="T-779",
        payload={"task_name": "例行扫描"},
    )
    notify_api.publish(again)
    assert seen == [event]              # 退订之后不再回调


# =========================================================== 3. selfupdate 接线


class _FakeReleaseFetcher:
    """本地发布源桩：只为 check/update 计划提供版本与清单，绝不真的下载。"""

    def __init__(self, latest: str = "9.9.9", asset: str = "", digest: str = "") -> None:
        self.latest = latest
        self.asset = asset
        self.digest = digest
        self.fetched: list[str] = []

    def latest_version(self) -> str:
        return self.latest

    def asset_names(self) -> list[str]:
        return [self.asset]

    def asset_url(self, name: str) -> str:
        return f"http://release.invalid/{name}"

    def sums_url(self) -> str:
        return "http://release.invalid/SHA256SUMS"

    def fetch_text(self, url: str) -> str:
        return f"{self.digest}  {self.asset}\n"

    def fetch(self, url: str, dest: str | Path) -> Path:
        raise AssertionError(f"dry_run 不许下载：{url}")


@pytest.fixture()
def update_env(tmp_path):
    """一个已存在的当前件 + 版本文件 + 发布源桩（全在 tmp 里，不碰真实安装）。"""
    current = tmp_path / "aias-current.bin"
    current.write_bytes(b"current-binary-v1")
    version_file = tmp_path / "VERSION"
    version_file.write_text("1.0.0\n", encoding="utf-8")
    asset = asset_name("aias", "9.9.9", "linux-amd64")
    fetcher = _FakeReleaseFetcher(asset=asset, digest="a" * 64)
    service = SelfUpdateService(
        current,
        fetcher=fetcher,
        version_file=version_file,
        target="linux-amd64",
    )
    update_api.configure(service=service)
    try:
        yield SimpleNamespace(
            client=_client(update_api), service=service, current=current,
            fetcher=fetcher, asset=asset, tmp=tmp_path,
        )
    finally:
        update_api.reset_service()


def test_update_check_reports_current_and_latest(update_env, monkeypatch):
    monkeypatch.delenv("AIAS_VERSION", raising=False)
    res = update_env.client.get("/update/check")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["action"] == "check"
    assert body["current"] == "1.0.0"
    assert body["latest"] == "9.9.9"
    assert body["needs_update"] is True
    assert body["result"]["asset"] == update_env.asset
    assert body["result"]["target"] == "linux-amd64"


def test_update_defaults_to_dry_run_and_leaves_file_untouched(update_env, monkeypatch):
    monkeypatch.delenv("AIAS_VERSION", raising=False)
    current = update_env.current
    before_bytes = current.read_bytes()
    before_mtime = current.stat().st_mtime_ns

    res = update_env.client.post("/update", json={})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["dry_run"] is True
    assert body["updated"] is False
    assert body["from"] == "1.0.0" and body["to"] == "9.9.9"
    assert "dry_run" in body["reason"]
    assert body["result"]["plan"]["expected_sha256"] == "a" * 64
    assert body["result"]["plan"]["steps"][0] == "download"

    # 目标文件一字节未变（mtime 也不许被"顺手 touch"改掉）
    assert current.read_bytes() == before_bytes
    assert current.stat().st_mtime_ns == before_mtime
    assert update_env.fetcher.fetched == []
    assert not (update_env.tmp / "staging").exists()


def test_update_explicit_dry_run_true_is_same_as_default(update_env, monkeypatch):
    monkeypatch.delenv("AIAS_VERSION", raising=False)
    before = update_env.current.stat().st_mtime_ns
    res = update_env.client.post("/update", json={"dry_run": True})
    assert res.status_code == 200, res.text
    assert res.json()["dry_run"] is True
    assert res.json()["updated"] is False
    assert update_env.current.stat().st_mtime_ns == before


def test_rollback_without_backup_is_explicit_409(update_env):
    res = update_env.client.post("/update/rollback")
    assert res.status_code == 409, res.text
    detail = res.json()["detail"]
    assert "没有可回滚的备份" in detail
    assert str(update_env.current) in detail


def test_rollback_with_backup_restores_old_file(update_env):
    current = update_env.current
    backup = Path(str(current) + ".old")
    backup.write_bytes(b"current-binary-v0")
    current.write_bytes(b"current-binary-broken")

    res = update_env.client.post("/update/rollback")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["ok"] is True
    assert body["restored_from"] == str(backup)
    assert current.read_bytes() == b"current-binary-v0"


def test_update_check_without_fetcher_is_503(tmp_path):
    """没有发布源：503 + 明确原因，而不是 500 或"成功地什么都没做"。"""
    current = tmp_path / "aias-current.bin"
    current.write_bytes(b"x")
    update_api.configure(
        service=SelfUpdateService(current, fetcher=None, version_file=None)
    )
    try:
        res = _client(update_api).get("/update/check")
    finally:
        update_api.reset_service()
    assert res.status_code == 503, res.text
    assert "发布源" in res.json()["detail"]


# ========================================================= 4. sidequestion 接线


class _MainContext:
    """假主任务上下文：有 messages 与 token_count，能被切片与指纹。"""

    def __init__(self) -> None:
        self.summary = "例行扫描 intranet.example.com"
        self.messages = [
            {"role": "user", "content": "扫一下 intranet.example.com"},
            {"role": "assistant", "content": "已发现 /admin 未授权访问"},
        ]
        self.token_count = 128


@pytest.fixture()
def sidequestion_client():
    ctx = _MainContext()
    prompts: list[str] = []

    def answer_fn(prompt: str) -> tuple[str, int]:
        prompts.append(prompt)
        return "受影响的版本是 1.2.0 - 1.4.2", 37

    sidequestion_api.configure(
        answer_fn=answer_fn,
        context_provider=lambda task_id: ctx,
        per_task_quota=4,
        max_concurrency=2,
    )
    try:
        yield SimpleNamespace(client=_client(sidequestion_api), ctx=ctx,
                              prompts=prompts)
    finally:
        sidequestion_api.reset()


def test_ask_then_list_returns_same_question_and_answer(sidequestion_client):
    client = sidequestion_client.client
    asked = client.post(
        "/tasks/T-42/side-questions",
        json={"question": "这个 CVE 影响哪些版本？", "asker": "alice"},
    )
    assert asked.status_code == 200, asked.text
    record = asked.json()["question"]
    assert record["state"] == "answered"
    assert record["asker"] == "alice"
    assert record["question"] == "这个 CVE 影响哪些版本？"
    assert record["answer"] == "受影响的版本是 1.2.0 - 1.4.2"
    assert record["tokens"] == 37
    assert record["task_id"] == "T-42"
    assert record["prompt_digest"]

    # answer_fn 真的被调用了，而且提示词里带上了主任务切片
    assert len(sidequestion_client.prompts) == 1
    assert "这个 CVE 影响哪些版本？" in sidequestion_client.prompts[0]
    assert "intranet.example.com" in sidequestion_client.prompts[0]

    listed = client.get("/tasks/T-42/side-questions", params={"asker": "alice"})
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert body["count"] == 1
    assert body["questions"][0]["id"] == record["id"]
    assert body["questions"][0]["answer"] == record["answer"]
    assert body["stats"]["answered"] == 1
    assert body["stats"]["main_tokens_charged"] == 0

    # 按 asker 隔离：bob 看不到 alice 的提问
    other = client.get("/tasks/T-42/side-questions", params={"asker": "bob"})
    assert other.status_code == 200
    assert other.json()["count"] == 0


def test_delete_clears_history_and_main_context_untouched(sidequestion_client):
    client = sidequestion_client.client
    ctx = sidequestion_client.ctx
    manager: SideQuestionManager = sidequestion_api.get_manager("T-42")

    # 绑定时记的是基线指纹（不持有 ctx 引用）
    assert manager.baseline is not None
    assert manager.baseline["count"] == 2
    assert manager.baseline["tokens"] == 128

    asked = client.post(
        "/tasks/T-42/side-questions",
        json={"question": "要不要复测一遍？", "asker": "alice"},
    )
    assert asked.status_code == 200, asked.text
    assert len(manager) == 1

    # 主任务上下文逐位未变：消息序列、token 记账、对象 id 全都一样
    assert ctx.messages == [
        {"role": "user", "content": "扫一下 intranet.example.com"},
        {"role": "assistant", "content": "已发现 /admin 未授权访问"},
    ]
    assert ctx.token_count == 128
    assert manager.main_context_untouched(ctx) is True
    assert manager.main_tokens_charged == 0

    deleted = client.delete("/tasks/T-42/side-questions", params={"asker": "alice"})
    assert deleted.status_code == 200, deleted.text
    body = deleted.json()
    assert body["removed"] == 1
    assert body["remaining"] == 0
    assert len(manager) == 0

    listed = client.get("/tasks/T-42/side-questions", params={"asker": "alice"})
    assert listed.status_code == 200
    assert listed.json()["count"] == 0

    # 删旁路历史不碰主任务上下文
    assert manager.main_context_untouched(ctx) is True


def test_unconfigured_answer_fn_returns_stub_not_error():
    """生产缺省回答器：返回"未配置回答器"，不抛异常（接口仍是 200）。"""
    sidequestion_api.reset()
    sidequestion_api.configure(
        answer_fn=sidequestion_api.default_answer_fn,
        context_provider=sidequestion_api.default_context_provider,
    )
    try:
        client = _client(sidequestion_api)
        res = client.post(
            "/tasks/T-default/side-questions",
            json={"question": "现在有模型吗？", "asker": "bob"},
        )
        assert res.status_code == 200, res.text
        record = res.json()["question"]
        assert record["state"] == "answered"
        assert record["answer"] == sidequestion_api.UNCONFIGURED_ANSWER
        assert record["tokens"] == 0
    finally:
        sidequestion_api.reset()


def test_quota_rejection_is_a_record_not_a_crash():
    """配额用尽：返回 rejected 记录（200 + 原因），而不是 500。"""
    sidequestion_api.configure(
        answer_fn=lambda prompt: ("ok", 1),
        context_provider=sidequestion_api.default_context_provider,
        per_task_quota=1,
    )
    try:
        client = _client(sidequestion_api)
        first = client.post("/tasks/T-quota/side-questions",
                           json={"question": "第一个问题", "asker": "alice"})
        assert first.status_code == 200, first.text
        assert first.json()["question"]["state"] == "answered"

        second = client.post("/tasks/T-quota/side-questions",
                             json={"question": "第二个问题", "asker": "alice"})
        assert second.status_code == 200, second.text
        record = second.json()["question"]
        assert record["state"] == "rejected"
        assert "quota_exceeded" in record["reason"]
    finally:
        sidequestion_api.reset()


def test_sidequestion_routes_are_under_tasks_prefix():
    """前缀写在装饰器里：路由表里能查到三条 /tasks/{task_id}/side-questions。"""
    paths = {(route.path, tuple(sorted(route.methods or ())))
             for route in sidequestion_api.router.routes}
    assert ("/tasks/{task_id}/side-questions", ("POST",)) in paths
    assert ("/tasks/{task_id}/side-questions", ("GET",)) in paths
    assert ("/tasks/{task_id}/side-questions", ("DELETE",)) in paths
