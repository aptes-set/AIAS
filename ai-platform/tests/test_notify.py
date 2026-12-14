"""S8-01 通知中心验收测试：渠道真实投递 / 租约 / 退避 / 静默 / 审计 / 双 store 一致。

测试原则（这几条决定了这些用例值不值得信）：

1. **真的发 HTTP**：webhook / 企微 / 钉钉 / 飞书的用例都在 127.0.0.1 上起一个
   ``http.server``，断言对端**真的收到了**请求体与签名头，而不是断言「我们调用了
   某个 mock」。通知系统的假绿（测试绿、人收不到）就是被 mock 喂出来的。
2. **不打外网**：所有目标都是临时端口的环回地址，机器断网也能跑。
3. **不等真实时间**：退避与租约全部用可注入时钟（``FakeClock``），
   ``sleep`` 在这个文件里一次都不出现——否则「退避 1s/2s/耗尽进死信」这条用例
   要跑 3 秒，而慢测试最终会被人 skip 掉。
4. **两个 store 跑同一套断言**：``store`` fixture 参数化 memory / sqlite，
   行为分叉会立刻红，而不是等到上线换存储的那天才发现。
"""

from __future__ import annotations

import base64
import email
import hashlib
import hmac
import json
import sys
import threading
import time
import urllib.parse
from email import policy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.notify import (  # noqa: E402
    ALLOWED_VARS,
    ChannelConfig,
    ChannelKind,
    ChannelResult,
    DeliveryState,
    DingtalkChannel,
    EmailChannel,
    FeishuChannel,
    MemoryDeliveryStore,
    NotifyEvent,
    NotifyKind,
    Notifier,
    RetryPolicy,
    Severity,
    SQLiteDeliveryStore,
    TemplateError,
    WECOM_MARKDOWN_LIMIT,
    WebhookChannel,
    WecomChannel,
    build_context,
    check_url,
    classify_http,
    dingtalk_signed_url,
    feishu_sign,
    render,
    safe_filename,
    title_for,
    truncate_bytes,
    vars_in,
    webhook_signature,
)


# =========================================================== 桩：时钟与渠道


class FakeClock:
    """可注入时钟。只在 ``advance()`` 时前进，绝不跟着真实时间走。"""

    def __init__(self, start: float = 1_000_000.0) -> None:
        self.t = float(start)

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> float:
        self.t += float(seconds)
        return self.t


class ScriptedChannel:
    """按脚本返回结果的假渠道：``ok`` / ``retry`` / ``dead`` / ``raise``。

    刻意**继承 Channel 但覆盖 send**：真实渠道的四个钩子已被各自的
    真实 HTTP 用例覆盖，这里要验的是编排器（退避/死信/审计）而不是协议。
    """

    kind = ChannelKind.WEBHOOK
    display = "脚本渠道"

    def __init__(self, script=None) -> None:
        self.script = list(script or [])
        self.calls: list[str] = []

    def send(self, delivery, cfg):
        self.calls.append(delivery.delivery_id)
        action = self.script.pop(0) if self.script else "ok"
        if action == "raise":
            raise RuntimeError("渠道实现炸了")
        if action == "retry":
            return ChannelResult.failed("HTTP 503（服务端错误，可重试）", retryable=True,
                                        status="503", latency_ms=3.5)
        if action == "dead":
            return ChannelResult.failed("HTTP 400（请求被拒）", retryable=False,
                                        status="400", latency_ms=2.0)
        return ChannelResult.sent(status="200", latency_ms=1.5)


# ===================================================== 夹具：本地 webhook 服务


class _HookHandler(BaseHTTPRequestHandler):
    """记录收到的每一个 POST，并按 ``server.responder`` 决定回什么。"""

    server_version = "FakeHook/1.0"

    def do_POST(self):  # noqa: N802 - BaseHTTPRequestHandler 的命名约定
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length)
        record = {
            "path": self.path,
            "query": dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(self.path).query)),
            "headers": {key.lower(): value for key, value in self.headers.items()},
            "raw": raw,
        }
        try:
            record["json"] = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            record["json"] = None
        self.server.records.append(record)

        code, body = self.server.responder(record)
        payload = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
        self.send_response(int(code))
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, fmt, *args):  # noqa: A003 - 静音，别污染测试输出
        return


@pytest.fixture
def hook():
    """127.0.0.1 上的一次性 webhook 接收端（临时端口，不碰外网）。"""
    server = ThreadingHTTPServer(("127.0.0.1", 0), _HookHandler)
    server.records = []  # type: ignore[attr-defined]
    server.responder = lambda rec: (200, {"errcode": 0, "errmsg": "ok", "code": 0})  # type: ignore[attr-defined]
    thread = threading.Thread(target=server.serve_forever,
                              kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    holder = SimpleNamespace(
        url=f"http://127.0.0.1:{server.server_address[1]}/hook",
        records=server.records,
        server=server,
        respond=lambda fn: setattr(server, "responder", fn),
    )
    try:
        yield holder
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.fixture(params=["memory", "sqlite"])
def store(request, tmp_path):
    """两个 store 跑同一套断言：行为分叉必须立刻红。"""
    if request.param == "memory":
        instance = MemoryDeliveryStore()
    else:
        instance = SQLiteDeliveryStore(str(tmp_path / "notify.db"))
    try:
        yield instance
    finally:
        instance.close()


def make_event(kind=NotifyKind.FINDING_CREATED, *, severity=Severity.HIGH, task_id="T-1",
               finding_id="F-1", payload=None, created_at=None, event_id=""):
    base = {
        "task_name": "例行外网扫描",
        "target": "https://app.example.com",
        "link": "https://aias.local/findings/F-1",
        "finding_title": "未授权访问 /admin",
        "actor": "alice",
    }
    base.update(payload or {})
    kwargs = {"created_at": created_at} if created_at is not None else {}
    if event_id:
        kwargs["event_id"] = event_id
    return NotifyEvent.create(kind, severity=severity, task_id=task_id,
                              finding_id=finding_id, payload=base, **kwargs)


def make_delivery(store, config, event=None, *, now=1_000_000.0):
    """入队并 claim，返回 (delivery, 已被租用一次的 store 行)。"""
    event = event or make_event()
    created = store.enqueue(event, config, now=now)
    claimed = store.claim_realtime_deliveries("owner-1", 60.0, 10, now=now)
    assert len(claimed) == 1
    return created, claimed[0]


# =============================================================== 模板引擎


def test_render_replaces_only_whitelisted_vars():
    context = build_context(make_event())
    out = render("{{event_kind}}|{{task_name}}|{{target}}|{{severity}}", context)
    assert out == "新增发现|例行外网扫描|https://app.example.com|高"


def test_render_missing_var_raises_with_list():
    context = build_context(make_event())
    with pytest.raises(TemplateError) as exc:
        render("任务：{{task_name}} / 未知：{{nope}}", context)
    assert exc.value.missing == ["nope"]
    assert "nope" in str(exc.value)


def test_render_rejects_non_whitelisted_var():
    # context 里塞了白名单外的键，模板也不许用：白名单优先于上下文
    context = dict(build_context(make_event()), internal_token="SECRET")
    with pytest.raises(TemplateError) as exc:
        render("{{internal_token}}", context)
    assert exc.value.missing == ["internal_token"]


def test_render_unbalanced_braces_raises():
    context = build_context(make_event())
    with pytest.raises(TemplateError):
        render("{{task_name}", context)
    with pytest.raises(TemplateError):
        render("task_name}}", context)


def test_vars_in_preserves_order_and_dedupes():
    assert vars_in("{{b}} {{a}} {{b}}") == ["b", "a"]


def test_every_channel_default_template_renders_clean():
    """五家默认模板都能用白名单变量渲染出人话（不留 {{}}、不留空值）。"""
    context = build_context(make_event())
    for kind in ChannelKind:
        config = ChannelConfig(f"c-{kind.value}", kind, target="http://127.0.0.1:1/x")
        channel = {
            ChannelKind.WEBHOOK: WebhookChannel,
            ChannelKind.EMAIL: EmailChannel,
            ChannelKind.WECOM: WecomChannel,
            ChannelKind.DINGTALK: DingtalkChannel,
            ChannelKind.FEISHU: FeishuChannel,
        }[kind]()
        template = channel.body_template(config)
        rendered = render(template, context)
        assert "{{" not in rendered and "}}" not in rendered
        assert "未授权访问 /admin" in rendered
        assert "https://app.example.com" in rendered
        # 任务名至少出现在正文或标题里（飞书正文只放关键字段，任务名在卡片标题）
        assert "例行外网扫描" in (rendered + title_for(context))


def test_build_context_prefers_explicit_then_payload_then_fallback():
    event = make_event(payload={"target": "https://from-payload.example.com"})
    context = build_context(event, target="https://explicit.example.com")
    assert context["target"] == "https://explicit.example.com"
    assert build_context(event)["target"] == "https://from-payload.example.com"
    # ts 取事件时间而非 now：重投时时间不该漂
    assert context["ts"] == time.strftime("%Y-%m-%d %H:%M:%S",
                                          time.localtime(event.created_at))
    assert set(context) == set(ALLOWED_VARS)


def test_build_context_falls_back_to_task_id_for_task_name():
    event = NotifyEvent.create(NotifyKind.TASK_STARTED, task_id="T-42")
    assert build_context(event)["task_name"] == "T-42"


def test_truncate_bytes_never_splits_utf8_and_respects_limit():
    text = "漏洞" * 3000  # 每字 3 字节 → 18000 字节，远超企微 4096
    out, truncated = truncate_bytes(text, WECOM_MARKDOWN_LIMIT)
    assert truncated is True
    assert len(out.encode("utf-8")) <= WECOM_MARKDOWN_LIMIT
    out.encode("utf-8").decode("utf-8")  # 不抛 = 没有半个汉字
    assert truncate_bytes("短", WECOM_MARKDOWN_LIMIT) == ("短", False)


def test_title_for_falls_back_when_template_broken():
    context = build_context(make_event())
    assert "例行外网扫描" in title_for(context)
    assert title_for(context, "{{broken_var}}") == "新增发现 · 例行外网扫描"


def test_classify_http_three_way():
    assert classify_http(200) == (True, False, "")
    assert classify_http(429)[1] is True
    assert classify_http(503)[1] is True
    assert classify_http(404) == (False, False, "HTTP 404（请求被拒）")


def test_check_url_rejects_non_http_scheme():
    assert check_url("http://127.0.0.1:9/hook").startswith("http://")
    with pytest.raises(Exception):
        check_url("file:///etc/passwd")
    with pytest.raises(Exception):
        check_url("")


# ============================================ Webhook：真实 HTTP + 签名


def test_webhook_really_delivers_payload_and_valid_signature(hook, store):
    """核心用例：对端真的收到 POST，签名能独立复算通过。"""
    secret = "top-secret"
    config = ChannelConfig("ops-hook", ChannelKind.WEBHOOK, target=hook.url, secret=secret,
                           timeout=5.0)
    _, delivery = make_delivery(store, config)

    result = WebhookChannel().send(delivery, config)
    assert result.ok is True, result.error
    assert result.status == "200"
    assert result.latency_ms >= 0.0

    assert len(hook.records) == 1
    record = hook.records[0]
    payload = record["json"]
    assert payload["event_id"] == delivery.event_id
    assert payload["kind"] == "finding_created"
    assert payload["severity"] == "high"
    assert payload["task_id"] == "T-1"
    assert "例行外网扫描" in payload["text"]
    assert "https://app.example.com" in payload["text"]

    timestamp = record["headers"]["x-aias-timestamp"]
    expected = "sha256=" + webhook_signature(secret, timestamp, record["raw"])
    assert record["headers"]["x-aias-signature"] == expected
    assert record["headers"]["x-aias-delivery"] == delivery.delivery_id
    assert record["headers"]["x-aias-event"] == "finding_created"


def test_webhook_5xx_is_retryable(hook):
    hook.respond(lambda rec: (503, {"error": "gateway down"}))
    config = ChannelConfig("hook", ChannelKind.WEBHOOK, target=hook.url, secret="k", timeout=5.0)
    delivery = _bare_delivery(config)
    result = WebhookChannel().send(delivery, config)
    assert result.ok is False
    assert result.retryable is True
    assert "503" in result.status


def test_webhook_4xx_is_permanent(hook):
    hook.respond(lambda rec: (400, {"error": "bad request"}))
    config = ChannelConfig("hook", ChannelKind.WEBHOOK, target=hook.url, secret="k", timeout=5.0)
    result = WebhookChannel().send(_bare_delivery(config), config)
    assert result.ok is False
    assert result.retryable is False


def test_webhook_signature_mismatch_is_rejected_and_not_retried(hook):
    """接收方按自己的密钥验签：密钥不一致 → 401，这条不该被重试。"""

    def strict_receiver(record):
        expected = "sha256=" + webhook_signature("receiver-secret",
                                                 record["headers"]["x-aias-timestamp"],
                                                 record["raw"])
        if record["headers"].get("x-aias-signature") != expected:
            return 401, {"error": "bad signature"}
        return 200, {"ok": True}

    hook.respond(strict_receiver)
    config = ChannelConfig("hook", ChannelKind.WEBHOOK, target=hook.url,
                           secret="sender-wrong-secret", timeout=5.0)
    result = WebhookChannel().send(_bare_delivery(config), config)
    assert result.ok is False
    assert result.retryable is False
    assert result.status == "401"


def test_webhook_dry_run_touches_no_network(hook):
    config = ChannelConfig("hook", ChannelKind.WEBHOOK, target=hook.url, secret="k",
                           dry_run=True, timeout=5.0)
    result = WebhookChannel().send(_bare_delivery(config), config)
    assert result.ok is True and result.dry_run is True
    assert result.status == "dry_run"
    assert hook.records == []
    preview = result.preview
    assert preview["body"]
    assert preview["headers"]["X-AIAS-Signature"].startswith("sha256=")


def _bare_delivery(config, event=None):
    """直接造一条已租用的投递，用于只测渠道、不测队列的用例。"""
    temp = MemoryDeliveryStore()
    _, delivery = make_delivery(temp, config, event)
    return delivery


# ===================================================== 企微 / 钉钉 / 飞书


def test_wecom_markdown_truncated_to_byte_limit_and_mentions():
    config = ChannelConfig("wecom", ChannelKind.WECOM, target="http://127.0.0.1:1/send?key=K",
                           extra={"at_userids": ["zhangsan"]})
    event = make_event(payload={"finding_title": "越权" * 2000})
    delivery = _bare_delivery(config, event)
    payload = WecomChannel().render(delivery, config)
    content = payload["markdown"]["content"]
    assert payload["msgtype"] == "markdown"
    assert len(content.encode("utf-8")) <= WECOM_MARKDOWN_LIMIT
    assert "<@zhangsan>" in content


def test_wecom_errcode_45009_retryable_and_93000_permanent(hook):
    config = ChannelConfig("wecom", ChannelKind.WECOM, target=hook.url)
    delivery = _bare_delivery(config)

    hook.respond(lambda rec: (200, {"errcode": 45009, "errmsg": "api freq out of limit"}))
    retry = WecomChannel().send(delivery, config)
    assert retry.ok is False and retry.retryable is True

    hook.respond(lambda rec: (200, {"errcode": 93000, "errmsg": "invalid webhook url"}))
    dead = WecomChannel().send(delivery, config)
    assert dead.ok is False and dead.retryable is False
    assert "93000" in dead.error


def test_dingtalk_signs_url_and_sends_action_card(hook):
    secret = "ding-secret"
    config = ChannelConfig("ding", ChannelKind.DINGTALK, target=hook.url, secret=secret,
                           extra={"at_mobiles": ["13800000000"]})
    delivery = _bare_delivery(config)
    result = DingtalkChannel().send(delivery, config)
    assert result.ok is True, result.error

    record = hook.records[-1]
    query = record["query"]
    # 按钉钉官方算法独立复算：base64(HMAC-SHA256(secret, "ts\nsecret"))
    ts = query["timestamp"]
    digest = hmac.new(secret.encode(), f"{ts}\n{secret}".encode(), hashlib.sha256).digest()
    assert query["sign"] == base64.b64encode(digest).decode()
    assert 12 <= len(ts) <= 14  # 毫秒时间戳的形态

    body = record["json"]
    assert body["msgtype"] == "actionCard"
    assert body["actionCard"]["singleURL"] == "https://aias.local/findings/F-1"
    assert body["at"]["atMobiles"] == ["13800000000"]


def test_dingtalk_errcode_sign_failure_is_permanent(hook):
    hook.respond(lambda rec: (200, {"errcode": 310000, "errmsg": "sign not match"}))
    config = ChannelConfig("ding", ChannelKind.DINGTALK, target=hook.url, secret="s")
    result = DingtalkChannel().send(_bare_delivery(config), config)
    assert result.ok is False and result.retryable is False


def test_feishu_card_colors_by_severity_and_signs(hook):
    secret = "feishu-secret"
    config = ChannelConfig("fs", ChannelKind.FEISHU, target=hook.url, secret=secret)
    event = make_event(severity=Severity.CRITICAL)
    delivery = _bare_delivery(config, event)
    result = FeishuChannel().send(delivery, config)
    assert result.ok is True, result.error

    body = hook.records[-1]["json"]
    assert body["msg_type"] == "interactive"
    assert body["card"]["header"]["template"] == "red"  # critical → red
    assert body["sign"] == feishu_sign(body["timestamp"], secret)
    buttons = [el for el in body["card"]["elements"] if el["tag"] == "action"]
    assert buttons and buttons[0]["actions"][0]["url"] == "https://aias.local/findings/F-1"


def test_feishu_sign_differs_from_dingtalk_algorithm():
    """两家算法刚好相反：飞书 key="ts\\nsecret"+空消息，钉钉 key=secret+消息。

    这条用例存在的意义：照抄另一家的实现是最高频的踩坑，
    所以把「两个签名必然不同」钉成断言，防止有人「顺手统一」。
    """
    secret, stamp = "same-secret", 1_700_000_000.0
    ding_url = dingtalk_signed_url("http://127.0.0.1:1/hook", secret, stamp)
    ding_sign = dict(urllib.parse.parse_qsl(
        urllib.parse.urlsplit(ding_url).query))["sign"]
    assert feishu_sign(str(int(stamp * 1000)), secret) != ding_sign


def test_feishu_rate_limit_code_is_retryable(hook):
    hook.respond(lambda rec: (200, {"code": 11232, "msg": "frequency limited"}))
    config = ChannelConfig("fs", ChannelKind.FEISHU, target=hook.url)
    result = FeishuChannel().send(_bare_delivery(config), config)
    assert result.ok is False and result.retryable is True


def test_email_dry_run_writes_eml_and_sends_nothing(tmp_path):
    outbox = tmp_path / "outbox"
    config = ChannelConfig("mail", ChannelKind.EMAIL, target="ops@example.com,ciso@example.com",
                           dry_run=True, extra={"outbox_dir": str(outbox)})
    delivery = _bare_delivery(config)
    result = EmailChannel().send(delivery, config)
    assert result.ok is True and result.dry_run is True
    path = Path(result.preview["eml_path"])
    assert path.exists() and path.suffix == ".eml"
    # delivery_id 里带冒号，在 Windows 上会被当 NTFS 数据流分隔符 →
    # 文件名必须先净化，否则 .eml 证据会静默变成 0 字节文件。
    assert ":" not in path.name
    assert safe_filename(delivery.delivery_id) in path.name
    assert [p.name for p in outbox.glob("*.eml")] == [path.name]

    message = email.message_from_bytes(path.read_bytes(), policy=policy.default)
    assert "例行外网扫描" in message["Subject"]
    assert "新增发现" in message["Subject"]
    assert set(message["To"].split(", ")) == {"ops@example.com", "ciso@example.com"}
    body = message.get_content()
    assert "https://app.example.com" in body
    assert "https://aias.local/findings/F-1" in body


def test_email_without_smtp_host_is_config_error():
    config = ChannelConfig("mail", ChannelKind.EMAIL, target="ops@example.com")
    result = EmailChannel().send(_bare_delivery(config), config)
    assert result.ok is False and result.retryable is False
    assert result.status == "config_error"
    assert "smtp_host" in result.error


# ==================================================== 存储：租约 / 退避 / 死信


def test_enqueue_then_claim_sets_lease(store):
    config = ChannelConfig("hook", ChannelKind.WEBHOOK, target="http://127.0.0.1:1/h")
    event = make_event()
    store.save_event(event)
    created = store.enqueue(event, config, now=500.0)
    assert created.state is DeliveryState.QUEUED
    assert created.attempts == 0

    claimed = store.claim_realtime_deliveries("owner-a", 30.0, 10, now=500.0)
    assert [d.delivery_id for d in claimed] == [created.delivery_id]
    got = claimed[0]
    assert got.state is DeliveryState.LEASED
    assert got.lease_owner == "owner-a"
    assert got.lease_until == pytest.approx(530.0)
    assert got.attempts == 1
    assert store.attempts(got.delivery_id)[-1].note == "leased"

    # 租约有效期内，别的 owner 拿不到同一条
    assert store.claim_realtime_deliveries("owner-b", 30.0, 10, now=500.0) == []


def test_two_owners_concurrent_claim_only_one_wins(store):
    """并发 claim 同一批：每条只能被一个 owner 拿到（不重的全部保证）。"""
    config = ChannelConfig("hook", ChannelKind.WEBHOOK, target="http://127.0.0.1:1/h")
    ids = set()
    for index in range(20):
        event = make_event(finding_id=f"F-{index}")
        ids.add(store.enqueue(event, config, now=100.0).delivery_id)

    winners: dict[str, list[str]] = {"a": [], "b": []}
    barrier = threading.Barrier(2)

    def worker(owner: str) -> None:
        barrier.wait(timeout=10)
        for _ in range(4):
            for delivery in store.claim_realtime_deliveries(owner, 60.0, 5, now=100.0):
                winners[owner].append(delivery.delivery_id)

    threads = [threading.Thread(target=worker, args=(name,)) for name in ("a", "b")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)

    got = winners["a"] + winners["b"]
    assert len(got) == len(set(got)) == 20, "同一条被两个 owner 各拿一次 = 重复投递"
    assert set(got) == ids


def test_expired_lease_requeues_and_other_owner_delivers(store):
    """进程崩在 send 中途：租约过期后另一个 owner 抢到并补投，一条不少。"""
    config = ChannelConfig("hook", ChannelKind.WEBHOOK, target="http://127.0.0.1:1/h")
    event = make_event()
    created = store.enqueue(event, config, now=1_000.0)
    first = store.claim_realtime_deliveries("crashed-worker", 30.0, 10, now=1_000.0)
    assert len(first) == 1

    # 租约还没过期：不该被回收
    assert store.requeue_expired(now=1_010.0) == 0
    # 过期后：回收 + 另一个 owner 能拿到
    assert store.requeue_expired(now=1_031.0, max_attempts=3) == 1
    assert store.get(created.delivery_id).state is DeliveryState.QUEUED
    second = store.claim_realtime_deliveries("healthy-worker", 30.0, 10, now=1_031.0)
    assert len(second) == 1
    assert second[0].lease_owner == "healthy-worker"
    assert second[0].attempts == 2  # 崩溃那次也算一次尝试，毒消息不会无限重投

    sent = store.mark_sent(created.delivery_id, latency_ms=12.0, now=1_032.0)
    assert sent.state is DeliveryState.SENT
    assert sent.latency_ms == pytest.approx(12.0)
    assert store.stats()["sent"] == 1


def test_requeue_expired_limits_are_respected(store):
    config = ChannelConfig("hook", ChannelKind.WEBHOOK, target="http://127.0.0.1:1/h")
    created = store.enqueue(make_event(), config, now=10.0)
    store.claim_realtime_deliveries("w", 5.0, 10, now=10.0)
    # max_attempts=1：这次尝试已经用光，过期后直接死信而不是无限重投
    assert store.requeue_expired(now=100.0, max_attempts=1) == 1
    row = store.get(created.delivery_id)
    assert row.state is DeliveryState.DEAD_LETTER
    assert "耗尽" in row.last_error


def test_mark_failed_schedules_exponential_backoff(store):
    config = ChannelConfig("hook", ChannelKind.WEBHOOK, target="http://127.0.0.1:1/h")
    policy = RetryPolicy(max_attempts=3, base_delay=1.0, multiplier=2.0)
    created = store.enqueue(make_event(), config, now=2_000.0)
    store.claim_realtime_deliveries("w", 60.0, 10, now=2_000.0)

    failed = store.mark_failed(created.delivery_id, "HTTP 503", retryable=True,
                               policy=policy, now=2_000.0, status="503")
    assert failed.state is DeliveryState.FAILED
    assert failed.next_attempt_at == pytest.approx(2_001.0)  # 第 1 次失败 → 等 1s

    # 退避没到点：claim 捞不到
    assert store.claim_realtime_deliveries("w", 60.0, 10, now=2_000.5) == []
    # 到点后可以再试
    again = store.claim_realtime_deliveries("w", 60.0, 10, now=2_001.0)
    assert len(again) == 1 and again[0].attempts == 2
    failed2 = store.mark_failed(created.delivery_id, "HTTP 503", retryable=True,
                                policy=policy, now=2_001.0, status="503")
    assert failed2.next_attempt_at == pytest.approx(2_003.0)  # 第 2 次 → 等 2s


def test_retry_exhaustion_lands_in_dead_letter(store):
    """三次失败 → 死信，且每一次的间隔符合 1s/2s 退避（用时钟推进，不 sleep）。"""
    config = ChannelConfig("hook", ChannelKind.WEBHOOK, target="http://127.0.0.1:1/h")
    policy = RetryPolicy(max_attempts=3, base_delay=1.0, multiplier=2.0)
    clock = FakeClock(5_000.0)
    created = store.enqueue(make_event(), config, now=clock())

    schedule = []
    for _ in range(3):
        claimed = store.claim_realtime_deliveries("w", 60.0, 10, now=clock())
        assert len(claimed) == 1
        row = store.mark_failed(created.delivery_id, "HTTP 502", retryable=True,
                                policy=policy, now=clock(), status="502")
        schedule.append(row.state)
        if row.state is DeliveryState.FAILED:
            clock.t = row.next_attempt_at

    assert schedule == [DeliveryState.FAILED, DeliveryState.FAILED, DeliveryState.DEAD_LETTER]
    final = store.get(created.delivery_id)
    assert final.attempts == 3
    assert final.state is DeliveryState.DEAD_LETTER
    assert "转死信" in final.last_error
    notes = [attempt.note for attempt in store.attempts(created.delivery_id)]
    assert notes.count("dead_letter") == 1
    assert notes.count("leased") == 3


def test_non_retryable_failure_goes_straight_to_dead_letter(store):
    config = ChannelConfig("hook", ChannelKind.WEBHOOK, target="http://127.0.0.1:1/h")
    created = store.enqueue(make_event(), config, now=10.0)
    store.claim_realtime_deliveries("w", 60.0, 10, now=10.0)
    row = store.mark_failed(created.delivery_id, "HTTP 401", retryable=False, now=10.0)
    assert row.state is DeliveryState.DEAD_LETTER
    assert "不可重试" in row.last_error
    # 死信不再参与 claim
    assert store.claim_realtime_deliveries("w", 60.0, 10, now=10_000.0) == []


def test_recover_crash_releases_owner_leases(store):
    config = ChannelConfig("hook", ChannelKind.WEBHOOK, target="http://127.0.0.1:1/h")
    created = store.enqueue(make_event(), config, now=1.0)
    store.claim_realtime_deliveries("worker-crashed", 3_600.0, 10, now=1.0)
    # 租约还很久才过期，但重启后的进程知道自己崩过 → 主动释放
    assert store.recover_crash("worker-crashed", now=2.0) == 1
    row = store.get(created.delivery_id)
    assert row.state is DeliveryState.QUEUED
    assert row.lease_owner == ""
    assert store.claim_realtime_deliveries("worker-new", 60.0, 10, now=2.0)[0].attempts == 2


def test_enqueue_is_idempotent_for_same_event_and_channel(store):
    config = ChannelConfig("hook", ChannelKind.WEBHOOK, target="http://127.0.0.1:1/h")
    event = make_event(event_id="fixed-event")
    first = store.enqueue(event, config, now=1.0)
    second = store.enqueue(event, config, now=1.0)
    assert first.delivery_id == second.delivery_id
    assert store.stats()["total"] == 1


def test_store_stats_and_audit(store):
    config = ChannelConfig("hook", ChannelKind.WEBHOOK, target="http://127.0.0.1:1/h")
    event = make_event()
    store.save_event(event)
    created = store.enqueue(event, config, now=1.0)
    store.claim_realtime_deliveries("w", 60.0, 10, now=1.0)
    store.mark_sent(created.delivery_id, latency_ms=8.0, now=2.0)
    store.record_audit({"at": 2.0, "action": "sent", "result": "ok",
                        "channel_id": "hook", "channel_kind": "webhook",
                        "event_kind": "finding_created", "latency_ms": 8.0, "attempt": 1})

    stats = store.stats()
    assert stats["sent"] == 1 and stats["total"] == 1 and stats["events"] == 1
    assert stats["audit"] == 1 and stats["attempts"] >= 2

    log = store.audit_log(10)
    assert log[0]["channel_id"] == "hook"
    assert log[0]["event_kind"] == "finding_created"
    assert log[0]["result"] == "ok"
    assert log[0]["latency_ms"] == pytest.approx(8.0)


def test_missing_delivery_returns_none(store):
    assert store.get("nope") is None
    assert store.mark_sent("nope") is None
    assert store.mark_failed("nope", "x") is None
    assert store.mark_dead_letter("nope", "x") is None
    assert store.attempts("nope") == []


# ==================================================== 编排器：扇出 / 静默 / 审计


def test_emit_fans_out_only_to_enabled_channels(store):
    enabled = ChannelConfig("webhook-on", ChannelKind.WEBHOOK, target="http://127.0.0.1:1/h")
    disabled = ChannelConfig("webhook-off", ChannelKind.WEBHOOK, target="http://127.0.0.1:1/x",
                             enabled=False)
    wecom = ChannelConfig("wecom-on", ChannelKind.WECOM, target="http://127.0.0.1:1/w")
    notifier = Notifier(store, [enabled, disabled, wecom], clock=FakeClock(1_000.0))
    deliveries = notifier.emit(make_event())
    assert sorted(d.channel_id for d in deliveries) == ["webhook-on", "wecom-on"]
    assert store.stats()["queued"] == 2


def test_emit_without_any_channel_is_audited(store):
    notifier = Notifier(store, [], clock=FakeClock(1_000.0))
    assert notifier.emit(make_event()) == []
    assert notifier.audit_log(5)[0]["result"] == "no_channel"


def test_dedupe_window_collapses_finding_burst(store):
    """100 条同 finding 的 finding_created 在窗口内只投 1 条；窗口过后再投。"""
    clock = FakeClock(1_000.0)
    config = ChannelConfig("hook", ChannelKind.WEBHOOK, target="http://127.0.0.1:1/h")
    notifier = Notifier(store, [config], clock=clock, dedupe_window_seconds=60.0)

    first = notifier.emit(make_event())
    assert len(first) == 1
    for _ in range(99):
        assert notifier.emit(make_event()) == []

    assert store.stats()["total"] == 1
    assert notifier.stats()["silenced_events"] == 99
    assert any(row["action"] == "suppressed" for row in notifier.audit_log(200))

    clock.advance(61.0)  # 窗口过去 → 新的通知
    assert len(notifier.emit(make_event())) == 1
    assert store.stats()["total"] == 2


def test_dedupe_ignores_different_findings(store):
    clock = FakeClock(1_000.0)
    config = ChannelConfig("hook", ChannelKind.WEBHOOK, target="http://127.0.0.1:1/h")
    notifier = Notifier(store, [config], clock=clock, dedupe_window_seconds=60.0)
    for index in range(5):
        assert len(notifier.emit(make_event(finding_id=f"F-{index}"))) == 1
    assert store.stats()["total"] == 5


def test_zero_window_disables_silencing(store):
    clock = FakeClock(1_000.0)
    config = ChannelConfig("hook", ChannelKind.WEBHOOK, target="http://127.0.0.1:1/h")
    notifier = Notifier(store, [config], clock=clock,
                        dedupe_windows={NotifyKind.FINDING_CREATED: 0})
    for _ in range(3):
        assert len(notifier.emit(make_event())) == 1
    assert store.stats()["total"] == 3


def test_deliver_once_sends_and_audits_latency(store):
    clock = FakeClock(1_000.0)
    config = ChannelConfig("hook", ChannelKind.WEBHOOK, target="http://127.0.0.1:1/h")
    channel = ScriptedChannel()
    notifier = Notifier(store, [config], clock=clock,
                        channel_impls={"webhook": channel})
    notifier.emit(make_event(severity=Severity.CRITICAL))

    report = notifier.deliver_once("worker-1")
    assert (report.claimed, report.sent, report.retried, report.dead) == (1, 1, 0, 0)
    assert channel.calls and store.stats()["sent"] == 1

    entry = notifier.audit_log(10)[0]
    assert entry["action"] == "sent"
    assert entry["channel_id"] == "hook"
    assert entry["channel_kind"] == "webhook"
    assert entry["event_kind"] == "finding_created"
    assert entry["latency_ms"] == pytest.approx(1.5)
    assert entry["attempt"] == 1
    assert "owner=worker-1" in entry["detail"]


def test_retry_uses_backoff_then_succeeds(store):
    """可重试两次后成功：全流程用注入时钟，零 sleep。"""
    clock = FakeClock(1_000.0)
    config = ChannelConfig("hook", ChannelKind.WEBHOOK, target="http://127.0.0.1:1/h",
                           retry_policy=RetryPolicy(max_attempts=3, base_delay=1.0,
                                                    multiplier=2.0))
    channel = ScriptedChannel(["retry", "retry", "ok"])
    notifier = Notifier(store, [config], clock=clock, channel_impls={"webhook": channel})
    delivery = notifier.emit(make_event())[0]

    assert notifier.deliver_once("w").retried == 1
    row = store.get(delivery.delivery_id)
    assert row.state is DeliveryState.FAILED
    assert row.next_attempt_at == pytest.approx(1_001.0)

    # 退避未到：这一轮什么也拿不到（说明重试真的被时间约束住了）
    assert notifier.deliver_once("w").claimed == 0
    clock.advance(1.0)
    assert notifier.deliver_once("w").retried == 1
    row = store.get(delivery.delivery_id)
    assert row.next_attempt_at == pytest.approx(1_003.0)  # 1001 + 2

    clock.advance(2.0)
    report = notifier.deliver_once("w")
    assert report.sent == 1
    assert store.get(delivery.delivery_id).state is DeliveryState.SENT
    assert len(channel.calls) == 3


def test_three_failures_end_in_dead_letter(store):
    clock = FakeClock(2_000.0)
    config = ChannelConfig("hook", ChannelKind.WEBHOOK, target="http://127.0.0.1:1/h",
                           retry_policy=RetryPolicy(max_attempts=3, base_delay=1.0,
                                                    multiplier=2.0))
    channel = ScriptedChannel(["retry", "retry", "retry"])
    notifier = Notifier(store, [config], clock=clock, channel_impls={"webhook": channel})
    delivery = notifier.emit(make_event())[0]

    report = notifier.deliver_once("w")
    for _ in range(2):
        clock.t = store.get(delivery.delivery_id).next_attempt_at
        report.merge(notifier.deliver_once("w"))

    assert (report.claimed, report.retried, report.dead) == (3, 2, 1)
    final = store.get(delivery.delivery_id)
    assert final.state is DeliveryState.DEAD_LETTER
    assert final.attempts == 3
    assert notifier.stats()["dead_letter"] == 1


def test_non_retryable_result_dead_letters_immediately(store):
    clock = FakeClock(3_000.0)
    config = ChannelConfig("hook", ChannelKind.WEBHOOK, target="http://127.0.0.1:1/h")
    channel = ScriptedChannel(["dead"])
    notifier = Notifier(store, [config], clock=clock, channel_impls={"webhook": channel})
    delivery = notifier.emit(make_event())[0]
    report = notifier.deliver_once("w")
    assert report.dead == 1
    assert store.get(delivery.delivery_id).state is DeliveryState.DEAD_LETTER
    assert notifier.audit_log(1)[0]["action"] == "dead_letter"


def test_channel_exception_is_retryable_not_fatal(store):
    """渠道实现抛异常：记可重试失败，投递循环继续跑下一条。"""
    clock = FakeClock(4_000.0)
    config = ChannelConfig("hook", ChannelKind.WEBHOOK, target="http://127.0.0.1:1/h")
    channel = ScriptedChannel(["raise", "ok", "ok"])
    notifier = Notifier(store, [config], clock=clock, channel_impls={"webhook": channel})
    delivery = notifier.emit(make_event())[0]

    report = notifier.deliver_once("w")
    assert report.retried == 1 and report.dead == 0
    assert "渠道实现炸了" in store.get(delivery.delivery_id).last_error
    clock.t = store.get(delivery.delivery_id).next_attempt_at
    assert notifier.deliver_once("w").sent == 1


def test_deleted_channel_config_dead_letters(store):
    clock = FakeClock(5_000.0)
    config = ChannelConfig("hook", ChannelKind.WEBHOOK, target="http://127.0.0.1:1/h")
    notifier = Notifier(store, [config], clock=clock,
                        channel_impls={"webhook": ScriptedChannel()})
    delivery = notifier.emit(make_event())[0]
    notifier._configs.clear()  # 模拟线上删渠道
    report = notifier.deliver_once("w")
    assert report.dead == 1
    assert store.get(delivery.delivery_id).state is DeliveryState.DEAD_LETTER


def test_recover_after_crash_resends(store):
    """整条自愈链：崩溃→租约→自愈重投→送达。"""
    clock = FakeClock(6_000.0)
    config = ChannelConfig("hook", ChannelKind.WEBHOOK, target="http://127.0.0.1:1/h")
    channel = ScriptedChannel()
    notifier = Notifier(store, [config], clock=clock, lease_seconds=30.0,
                        channel_impls={"webhook": channel})
    delivery = notifier.emit(make_event())[0]

    # 模拟「worker 拿到租约后崩在 send 之前」：直接 claim 不投递
    claimed = store.claim_realtime_deliveries("crashed", 30.0, 10, now=clock())
    assert len(claimed) == 1
    assert store.get(delivery.delivery_id).state is DeliveryState.LEASED

    clock.advance(31.0)
    report = notifier.deliver_once("healthy")
    assert report.requeued == 1
    assert report.claimed == 1 and report.sent == 1
    assert store.get(delivery.delivery_id).state is DeliveryState.SENT
    assert len(channel.calls) == 1


def test_notifier_recover_releases_own_leases(store):
    clock = FakeClock(7_000.0)
    config = ChannelConfig("hook", ChannelKind.WEBHOOK, target="http://127.0.0.1:1/h")
    notifier = Notifier(store, [config], clock=clock,
                        channel_impls={"webhook": ScriptedChannel()})
    notifier.emit(make_event())
    store.claim_realtime_deliveries("worker-1", 3_600.0, 10, now=clock())
    assert notifier.recover("worker-1") == 1
    assert notifier.stats()["queued"] == 1


def test_drain_stops_when_queue_is_empty(store):
    clock = FakeClock(8_000.0)
    config = ChannelConfig("hook", ChannelKind.WEBHOOK, target="http://127.0.0.1:1/h")
    notifier = Notifier(store, [config], clock=clock,
                        channel_impls={"webhook": ScriptedChannel()})
    for index in range(3):
        notifier.emit(make_event(finding_id=f"F-{index}"))
    report = notifier.drain("w", rounds=10)
    assert report.sent == 3
    assert notifier.pending() == []


# ================================================= 端到端：真实 webhook + SQLite


def test_end_to_end_two_events_reach_receiver(tmp_path, hook):
    """完整链路：SQLite 队列 → claim → 真实 HTTP → 对端收到两条 → 审计两条 sent。"""
    clock = FakeClock(9_000.0)
    store = SQLiteDeliveryStore(str(tmp_path / "notify.db"))
    try:
        config = ChannelConfig("ops-hook", ChannelKind.WEBHOOK, target=hook.url,
                               secret="e2e-secret", timeout=5.0)
        notifier = Notifier(store, [config], clock=clock,
                            dedupe_windows={NotifyKind.TASK_STARTED: 0,
                                            NotifyKind.TASK_FINISHED: 0})
        notifier.emit(make_event(NotifyKind.TASK_STARTED, severity=Severity.INFO,
                                 finding_id="", payload={"finding_title": ""}))
        notifier.emit(make_event(NotifyKind.TASK_FINISHED, severity=Severity.INFO,
                                 finding_id="", payload={"finding_title": ""}))

        report = notifier.deliver_once("worker-e2e")
        assert report.claimed == 2 and report.sent == 2
        assert len(hook.records) == 2

        kinds = [record["json"]["kind"] for record in hook.records]
        assert sorted(kinds) == ["task_finished", "task_started"]
        for record in hook.records:
            timestamp = record["headers"]["x-aias-timestamp"]
            assert record["headers"]["x-aias-signature"] == (
                "sha256=" + webhook_signature("e2e-secret", timestamp, record["raw"])
            )

        stats = notifier.stats()
        assert stats["sent"] == 2 and stats["pending"] == 0
        sent_audits = [row for row in notifier.audit_log(50) if row["action"] == "sent"]
        assert len(sent_audits) == 2
        assert all(row["latency_ms"] >= 0.0 for row in sent_audits)
    finally:
        store.close()


def test_end_to_end_retry_after_5xx_then_success(tmp_path, hook):
    """接收端先 503 再 200：第一次进退避，时钟推进后补投成功。"""
    clock = FakeClock(10_000.0)
    attempts = {"n": 0}

    def flaky(record):
        attempts["n"] += 1
        return (503, {"error": "down"}) if attempts["n"] == 1 else (200, {"ok": True})

    hook.respond(flaky)
    store = SQLiteDeliveryStore(str(tmp_path / "notify.db"))
    try:
        config = ChannelConfig("ops-hook", ChannelKind.WEBHOOK, target=hook.url,
                               secret="s", timeout=5.0,
                               retry_policy=RetryPolicy(max_attempts=3, base_delay=2.0))
        notifier = Notifier(store, [config], clock=clock)
        delivery = notifier.emit(make_event())[0]

        first = notifier.deliver_once("w")
        assert first.retried == 1
        row = store.get(delivery.delivery_id)
        assert row.state is DeliveryState.FAILED
        assert row.next_attempt_at == pytest.approx(10_002.0)

        clock.advance(2.5)
        second = notifier.deliver_once("w")
        assert second.sent == 1
        assert store.get(delivery.delivery_id).state is DeliveryState.SENT
        assert len(hook.records) == 2
    finally:
        store.close()


def test_silence_snapshot_and_prune(store):
    clock = FakeClock(11_000.0)
    config = ChannelConfig("hook", ChannelKind.WEBHOOK, target="http://127.0.0.1:1/h")
    notifier = Notifier(store, [config], clock=clock, dedupe_window_seconds=10.0,
                        channel_impls={"webhook": ScriptedChannel()})
    notifier.emit(make_event(finding_id="F-a"))
    notifier.emit(make_event(finding_id="F-a"))
    snapshot = notifier.silence_snapshot()
    assert len(snapshot) == 1
    entry = next(iter(snapshot.values()))
    assert entry["allowed"] == 1 and entry["suppressed"] == 1

    clock.advance(11.0)
    assert notifier.prune_silence() == 1
    assert notifier.silence_snapshot() == {}
