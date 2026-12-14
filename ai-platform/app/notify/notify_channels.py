"""渠道实现：Webhook / 邮件 / 企业微信 / 钉钉 / 飞书。

五个渠道共用一条流水线（``Channel.send``），差异被压到三个钩子上::

    validate(cfg)                      配置静态校验（永久失败在这里就抛）
    render(delivery, cfg) -> payload   模板渲染 → 平台报文
    dispatch(payload, cfg) -> (status, body)   真正发出去
    parse(status, body) -> (ok, retryable, error)   平台语义 → 我们的三分类

为什么要有 ``parse``：钉钉、企微、飞书**都把业务错误塞在 HTTP 200 的 body 里**
（errcode / code 非 0）。只判状态码会把「key 失效」记成「投递成功」，
通知就此静默丢失——这是通知系统最典型的假绿。

三类结果的定义（与 store 的状态机对齐）：
  · ok            → sent
  · 可重试        → failed（退避后再来）：网络错、超时、429、5xx、平台限流
  · 不可重试      → dead_letter：4xx、配置错、模板错、签名/key 错、关键词不匹配

``dry_run`` 是一等公民：配置了 ``dry_run=True`` 的渠道会把渲染出来的报文
落成证据（邮件写 .eml，其余写进 ChannelResult.preview），一个字节都不上网。
运维因此可以先接一条 dry-run 渠道把模板调到满意，再打开开关。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import smtplib
import socket
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from typing import Any, Callable, ClassVar, Mapping

from app.notify.notify_models import (
    ConfigError,
    ChannelConfig,
    ChannelKind,
    Delivery,
    NotifyError,
)
from app.notify.notify_templates import (
    TemplateError,
    default_body_template,
    default_subject_template,
    render,
    title_for,
    truncate_bytes,
    truncate_chars,
)

#: 出网请求的 UA。写清楚自己是谁，免得被对端当成扫描器拦掉。
USER_AGENT = "AIAS-Notify/1.0 (+https://aias.local/notify)"

#: 企业微信群机器人 markdown 正文的**字节**上限。超了整条被拒（不是截断），
#: 所以必须客户端截断——见 notify_templates.truncate_bytes 的注释。
WECOM_MARKDOWN_LIMIT = 4096

#: 钉钉 markdown 没有明确上限，但证据字段异常膨胀时仍要保护。
DINGTALK_MARKDOWN_LIMIT = 20000

#: webhook 正文上限：1MB。超过说明 payload 里混进了整份扫描报告，
#: 该走报告链接而不是塞通知。
WEBHOOK_BODY_LIMIT = 1024 * 1024


# --------------------------------------------------------------------- 结果对象


@dataclass
class ChannelResult:
    """一次渠道投递的结论。字段即审计列，避免审计时再翻译一遍。"""

    ok: bool
    retryable: bool = False
    status: str = ""
    latency_ms: float = 0.0
    error: str = ""
    response: str = ""
    dry_run: bool = False
    preview: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def sent(cls, status: str = "ok", latency_ms: float = 0.0, response: str = "") -> "ChannelResult":
        return cls(ok=True, retryable=False, status=str(status), latency_ms=float(latency_ms),
                   response=_snippet(response))

    @classmethod
    def failed(cls, error: str, *, retryable: bool, status: str = "error",
               latency_ms: float = 0.0, response: str = "") -> "ChannelResult":
        return cls(ok=False, retryable=bool(retryable), status=str(status),
                   latency_ms=float(latency_ms), error=str(error), response=_snippet(response))

    @classmethod
    def dry(cls, preview: Mapping[str, Any] | None = None, status: str = "dry_run") -> "ChannelResult":
        return cls(ok=True, retryable=False, status=status, latency_ms=0.0, dry_run=True,
                   preview=dict(preview or {}))

    def to_audit(self) -> dict[str, Any]:
        """审计用视图：不含 preview 正文（可能是敏感证据）。"""
        return {
            "ok": self.ok,
            "retryable": self.retryable,
            "status": self.status,
            "latency_ms": self.latency_ms,
            "error": self.error,
            "dry_run": self.dry_run,
        }


def _snippet(raw: bytes | str, limit: int = 400) -> str:
    """平台响应留样：只留前 400 字符，够定位问题且不会把日志撑爆。"""
    if isinstance(raw, bytes):
        text = raw.decode("utf-8", errors="replace")
    else:
        text = str(raw or "")
    text = text.strip()
    return text if len(text) <= limit else text[:limit] + "…"


# ------------------------------------------------------------------- 传输层


class TransportError(NotifyError):
    """网络层失败。默认**可重试**：连不上/超时通常是瞬时的。"""

    def __init__(self, message: str, *, retryable: bool = True) -> None:
        super().__init__(message)
        self.retryable = bool(retryable)


def encode_json(payload: Mapping[str, Any]) -> bytes:
    """紧凑 UTF-8 JSON。``ensure_ascii=False`` 让中文在抓包里可读。"""
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def check_url(url: str, *, field_name: str = "target") -> str:
    """只放行 http/https。file:// / gopher:// 之类的 scheme 在这里就该死。"""
    text = (url or "").strip()
    if not text:
        raise ConfigError(f"{field_name} 为空")
    parts = urllib.parse.urlsplit(text)
    if parts.scheme not in ("http", "https"):
        raise ConfigError(f"{field_name} 必须是 http/https：{text[:64]!r}")
    if not parts.netloc:
        raise ConfigError(f"{field_name} 缺少主机名：{text[:64]!r}")
    return text


def http_post_bytes(
    url: str,
    body: bytes,
    headers: Mapping[str, str],
    timeout: float,
) -> tuple[int, bytes]:
    """POST 一个字节体，返回 ``(status, body)``。

    **HTTP 错误码不抛异常**（4xx/5xx 是正常业务结果，要按可重试性分类），
    只有真正的传输层失败（连接被拒、超时、DNS）才抛 TransportError。
    这条边界很重要：把 500 当异常抛，调用方就没法区分「重试有用」和「重试没用」。
    """
    request = urllib.request.Request(url, data=body, method="POST", headers=dict(headers))
    try:
        with urllib.request.urlopen(request, timeout=float(timeout)) as response:
            return int(getattr(response, "status", 200)), response.read()
    except urllib.error.HTTPError as exc:  # 4xx/5xx：正常返回，交给 classify 判
        try:
            raw = exc.read()
        except Exception:  # noqa: BLE001 - 读不到 body 不影响状态码
            raw = b""
        return int(exc.code), raw
    except urllib.error.URLError as exc:
        raise TransportError(f"连接失败: {exc.reason}") from exc
    except (socket.timeout, TimeoutError) as exc:
        raise TransportError("请求超时") from exc
    except OSError as exc:
        raise TransportError(f"传输失败: {exc}") from exc


def classify_http(status: int) -> tuple[bool, bool, str]:
    """HTTP 状态码 → ``(ok, retryable, error)``。

    408/425/429 与全部 5xx 可重试；其余 4xx 是「你发的东西不对」，重试无意义。
    """
    code = int(status)
    if 200 <= code < 300:
        return True, False, ""
    if code in (408, 425, 429):
        return False, True, f"HTTP {code}（限流/超时，可重试）"
    if 500 <= code < 600:
        return False, True, f"HTTP {code}（服务端错误，可重试）"
    return False, False, f"HTTP {code}（请求被拒）"


# ------------------------------------------------------------------ 渠道抽象


class Channel(ABC):
    """渠道基类：固定流水线，子类只实现四个钩子。"""

    kind: ClassVar[ChannelKind]
    display: ClassVar[str] = "渠道"

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], float] = time.time,
        poster: Callable[..., tuple[int, bytes]] | None = None,
    ) -> None:
        # latency 用单调钟（墙钟可能被 NTP 拨回去，会出现负耗时）
        self._clock = clock
        self._now = now
        self._poster = poster or http_post_bytes

    # ------------------------------------------------------------ 子类钩子

    def validate(self, cfg: ChannelConfig) -> None:
        """默认只校验 URL；有额外必填项的子类覆盖。"""
        check_url(cfg.target)

    @abstractmethod
    def render(self, delivery: Delivery, cfg: ChannelConfig) -> dict[str, Any]:
        """把投递（含冻结的模板上下文）渲染成平台报文，返回可 JSON 化的 dict。"""

    @abstractmethod
    def dispatch(self, payload: dict[str, Any], cfg: ChannelConfig) -> tuple[int, bytes]:
        """真正把报文发出去，返回 ``(status, body)``。"""

    def parse(self, status: int, body: bytes) -> tuple[bool, bool, str]:
        """平台语义解析。默认走纯 HTTP 状态码分类。"""
        return classify_http(status)

    # ------------------------------------------------------------ 统一流程

    def body_template(self, cfg: ChannelConfig) -> str:
        return cfg.template or default_body_template(self.kind)

    def send(self, delivery: Delivery, cfg: ChannelConfig) -> ChannelResult:
        """投递一次。**永不抛异常**——所有失败都变成 ChannelResult。

        为什么不抛：投递循环一次处理 N 条，一条配置错（比如收件人为空）
        不该把后面 99 条一起带崩；失败要按条计入 attempts/audit。
        """
        started = self._clock()
        try:
            self.validate(cfg)
            payload = self.render(delivery, cfg)
        except ConfigError as exc:
            return ChannelResult.failed(str(exc), retryable=False, status="config_error",
                                       latency_ms=self._elapsed(started))
        except TemplateError as exc:
            return ChannelResult.failed(str(exc), retryable=False, status="template_error",
                                       latency_ms=self._elapsed(started))
        except NotifyError as exc:  # 其余领域错误一律不可重试
            return ChannelResult.failed(str(exc), retryable=False, status="error",
                                       latency_ms=self._elapsed(started))

        if cfg.dry_run:
            return self.dry_run_result(delivery, cfg, payload)

        try:
            status, body = self.dispatch(payload, cfg)
        except TransportError as exc:
            return ChannelResult.failed(str(exc), retryable=exc.retryable, status="transport",
                                       latency_ms=self._elapsed(started))
        except OSError as exc:  # smtplib 之类可能直接抛 OSError
            return ChannelResult.failed(f"传输失败: {exc}", retryable=True, status="transport",
                                       latency_ms=self._elapsed(started))
        except NotifyError as exc:
            return ChannelResult.failed(str(exc), retryable=False, status="error",
                                       latency_ms=self._elapsed(started))

        ok, retryable, error = self.parse(status, body)
        elapsed = self._elapsed(started)
        if ok:
            return ChannelResult.sent(status=str(status), latency_ms=elapsed, response=_snippet(body))
        return ChannelResult.failed(error or f"HTTP {status}", retryable=retryable,
                                   status=str(status), latency_ms=elapsed, response=_snippet(body))

    def dry_run_result(self, delivery: Delivery, cfg: ChannelConfig,
                       payload: dict[str, Any]) -> ChannelResult:
        """dry-run 默认行为：不发，只把报文留在结果里当证据。"""
        return ChannelResult.dry({"channel": cfg.channel_id, "payload": payload})

    def _elapsed(self, started: float) -> float:
        return max(0.0, (self._clock() - started) * 1000.0)


def safe_filename(text: str, *, default: str = "delivery") -> str:
    """把任意 id 变成跨平台安全的文件名片段。

    ``delivery_id`` 形如 ``<event_id>:<channel_id>``，里面的冒号在 Windows 上是
    **NTFS 备用数据流分隔符**：直接拿去 open() 不会报错，而是生成一个 0 字节的
    文件 + 一个隐藏流，``glob("*.eml")`` 什么也找不到。一个只在 Windows 上
    静默丢证据的 bug，靠这里换成下划线根治。
    """
    cleaned = "".join(ch if (ch.isalnum() or ch in "-_.") else "_" for ch in str(text or ""))
    cleaned = cleaned.strip("._")
    return cleaned or default


# -------------------------------------------------------------------- Webhook


def webhook_signature(secret: str, timestamp: str, body: bytes) -> str:
    """webhook 签名：``HMAC-SHA256(key=secret, msg=f"{timestamp}." + body)``。

    带上 timestamp 参与签名，是为了让接收方可以拒收重放：
    验签通过 + timestamp 在 ±5 分钟内，才认这条通知。
    """
    message = f"{timestamp}.".encode("utf-8") + body
    return hmac.new((secret or "").encode("utf-8"), message, hashlib.sha256).hexdigest()


class WebhookChannel(Channel):
    """通用 webhook：JSON POST + HMAC-SHA256 签名头。

    签名头用 ``X-AIAS-Signature: sha256=<hex>``（GitHub 风格），
    接收方照 ``webhook_signature()`` 复算即可，不必读我们的代码。
    重放窗口用 ``X-AIAS-Timestamp``（秒）；幂等用 ``X-AIAS-Delivery``。
    """

    kind = ChannelKind.WEBHOOK
    display = "Webhook"

    def validate(self, cfg: ChannelConfig) -> None:
        check_url(cfg.target)

    def render(self, delivery: Delivery, cfg: ChannelConfig) -> dict[str, Any]:
        context = delivery.context or {}
        text = render(self.body_template(cfg), context)
        payload = {
            "event_id": delivery.event_id,
            "delivery_id": delivery.delivery_id,
            "kind": delivery.event_kind.value,
            "kind_title": delivery.event_kind.title,
            "severity": delivery.severity.value,
            "task_id": delivery.task_id,
            "finding_id": delivery.finding_id,
            "attempt": delivery.attempts,
            "text": truncate_chars(text, WEBHOOK_BODY_LIMIT),
            "context": dict(context),
        }
        return payload

    def headers_for(self, payload: dict[str, Any], cfg: ChannelConfig,
                    body: bytes) -> dict[str, str]:
        """构造请求头。单独抽出来是为了让接收方/测试能独立复算签名。"""
        timestamp = str(int(self._now()))
        return {
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": USER_AGENT,
            "X-AIAS-Event": str(payload.get("kind", "")),
            "X-AIAS-Delivery": str(payload.get("delivery_id", "")),
            "X-AIAS-Timestamp": timestamp,
            "X-AIAS-Signature": f"sha256={webhook_signature(cfg.secret, timestamp, body)}",
        }

    def dispatch(self, payload: dict[str, Any], cfg: ChannelConfig) -> tuple[int, bytes]:
        body = encode_json(payload)
        headers = self.headers_for(payload, cfg, body)
        return self._poster(cfg.target, body, headers, cfg.timeout)

    def dry_run_result(self, delivery: Delivery, cfg: ChannelConfig,
                       payload: dict[str, Any]) -> ChannelResult:
        body = encode_json(payload)
        headers = self.headers_for(payload, cfg, body)
        return ChannelResult.dry({
            "channel": cfg.channel_id,
            "url": cfg.target,
            "headers": headers,
            "body": body.decode("utf-8"),
        })


# ---------------------------------------------------------------------- 邮件


class EmailChannel(Channel):
    """SMTP 邮件渠道。

    ``dry_run=True`` 时把完整 MIME 写成 ``<outbox>/<delivery_id>.eml`` 不发：
    邮件是这个系统里唯一「发出去就收不回」的渠道，先用 .eml 核对主题/正文
    比对着配置猜要靠谱得多，也便于把 .eml 直接拖进邮件客户端验证。
    """

    kind = ChannelKind.EMAIL
    display = "邮件"

    #: SMTP 临时性状态码：4xx 是「稍后再试」，5xx 是「别再试了」。
    RETRYABLE_SMTP = frozenset({421, 450, 451, 452, 455})

    def validate(self, cfg: ChannelConfig) -> None:
        if cfg.dry_run:
            if not cfg.recipients():
                raise ConfigError("邮件渠道缺少收件人（dry-run 也要知道写给谁）")
            return
        host = str(cfg.extra.get("smtp_host") or "")
        if not host:
            raise ConfigError("邮件渠道缺少 smtp_host")
        if not cfg.recipients():
            raise ConfigError("邮件渠道缺少收件人")

    def render(self, delivery: Delivery, cfg: ChannelConfig) -> dict[str, Any]:
        context = delivery.context or {}
        subject_template = (cfg.extra.get("subject_template")
                            or default_subject_template(self.kind)
                            or "[AIAS] {{event_kind}}")
        subject = render(str(subject_template), context)
        body = render(self.body_template(cfg), context)
        return {
            "subject": truncate_chars(subject.replace("\n", " ").replace("\r", " "), 200),
            "body": body,
            "to": cfg.recipients(),
            "from": str(cfg.extra.get("from_addr") or cfg.extra.get("smtp_user") or "aias@localhost"),
            "cc": list(cfg.extra.get("cc") or []),
        }

    def build_message(self, payload: dict[str, Any]) -> EmailMessage:
        """构造完整的 MIME 报文（dispatch 与 dry-run 共用，保证两者一致）。"""
        message = EmailMessage()
        message["Subject"] = payload["subject"]
        message["From"] = payload["from"]
        message["To"] = ", ".join(payload["to"])
        message["Date"] = formatdate(localtime=True)
        message["Message-ID"] = make_msgid(domain="aias.local")
        message["X-AIAS-Notify"] = "1"
        if payload.get("cc"):
            message["Cc"] = ", ".join(payload["cc"])
        message.set_content(payload["body"], subtype="plain", charset="utf-8")
        return message

    def dispatch(self, payload: dict[str, Any], cfg: ChannelConfig) -> tuple[int, bytes]:
        message = self.build_message(payload)
        host = str(cfg.extra.get("smtp_host") or "")
        port = int(cfg.extra.get("smtp_port") or 25)
        use_tls = bool(cfg.extra.get("smtp_starttls", False))
        user = str(cfg.extra.get("smtp_user") or "")
        password = cfg.secret or str(cfg.extra.get("smtp_password") or "")

        try:
            with smtplib.SMTP(host, port, timeout=cfg.timeout) as server:
                server.ehlo()
                if use_tls:
                    server.starttls()
                    server.ehlo()
                if user:
                    server.login(user, password)
                refused = server.send_message(message, to_addrs=payload["to"])
        except smtplib.SMTPRecipientsRefused as exc:
            # 所有收件人都被拒 → 地址错，重试无用
            return 550, f"收件人全部被拒: {exc.recipients}".encode("utf-8")
        except smtplib.SMTPResponseException as exc:
            return int(exc.smtp_code), str(exc.smtp_error).encode("utf-8", "replace")
        except smtplib.SMTPServerDisconnected as exc:
            raise TransportError(f"SMTP 连接中断: {exc}") from exc
        except smtplib.SMTPException as exc:
            raise TransportError(f"SMTP 失败: {exc}") from exc

        if refused:
            # 部分收件人失败：整体算成功但把失败者写进响应，便于排查
            return 250, f"部分收件人被拒: {sorted(refused)}".encode("utf-8")
        return 250, b"250 message accepted"

    def parse(self, status: int, body: bytes) -> tuple[bool, bool, str]:
        code = int(status)
        if 200 <= code < 300:
            return True, False, ""
        if code in self.RETRYABLE_SMTP:
            return False, True, f"SMTP {code}（临时失败，可重试）"
        return False, False, f"SMTP {code}（永久失败）"

    def dry_run_result(self, delivery: Delivery, cfg: ChannelConfig,
                       payload: dict[str, Any]) -> ChannelResult:
        message = self.build_message(payload)
        outbox = str(cfg.extra.get("outbox_dir") or tempfile.gettempdir())
        try:
            os.makedirs(outbox, exist_ok=True)
            path = os.path.join(outbox, f"{safe_filename(delivery.delivery_id)}.eml")
            with open(path, "wb") as handle:
                handle.write(bytes(message))
        except OSError as exc:
            return ChannelResult.failed(f"写 .eml 失败: {exc}", retryable=False, status="dry_run")
        return ChannelResult.dry({
            "channel": cfg.channel_id,
            "eml_path": path,
            "subject": payload["subject"],
            "to": payload["to"],
        }, status="dry_run")


# --------------------------------------------------------------- 企业微信群机器人


class WecomChannel(Channel):
    """企业微信群机器人。

    平台特性（决定了实现取舍）：
      · 鉴权只有 URL 上的 key，不支持加签——地址本身就是全部凭据，故必须掩码。
      · markdown content 上限 4096 **字节**，超长整条被拒（不是截断）。
      · 限流 20 条/分钟（errcode 45009），客户端要自己限流，退避只是兜底。
      · 错误码在 200 的 body 里：93000 是 key 无效（永久），45009 是限流（可重试）。
    """

    kind = ChannelKind.WECOM
    display = "企业微信"

    def validate(self, cfg: ChannelConfig) -> None:
        check_url(cfg.target)

    def render(self, delivery: Delivery, cfg: ChannelConfig) -> dict[str, Any]:
        context = delivery.context or {}
        body = render(self.body_template(cfg), context)
        # 顺序很重要：先截断正文，再拼提醒。反过来的话，一次超长正文会把
        # <@userid> 一起截掉——「@到了但内容没了」和「内容在但没人被 @」都算事故。
        mentions = self._mentions(cfg)
        suffix_parts: list[str] = []
        if mentions:
            suffix_parts.append(" ".join(f"<@{uid}>" for uid in mentions))
        if cfg.extra.get("at_all"):
            suffix_parts.append("<@all>")
        suffix = ("\n\n" + "\n\n".join(suffix_parts)) if suffix_parts else ""
        budget = max(0, WECOM_MARKDOWN_LIMIT - len(suffix.encode("utf-8")))
        content, truncated = truncate_bytes(body, budget)
        content += suffix
        payload = {
            "msgtype": "markdown",
            "markdown": {"content": content},
        }
        payload["_meta"] = {"truncated": truncated, "mentions": mentions}
        return payload

    def _mentions(self, cfg: ChannelConfig) -> list[str]:
        raw = cfg.extra.get("at_userids") or []
        if isinstance(raw, str):
            raw = [part.strip() for part in raw.split(",")]
        return [str(item).strip() for item in raw if str(item).strip()]

    def dispatch(self, payload: dict[str, Any], cfg: ChannelConfig) -> tuple[int, bytes]:
        body = encode_json({k: v for k, v in payload.items() if not k.startswith("_")})
        headers = {
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": USER_AGENT,
        }
        return self._poster(cfg.target, body, headers, cfg.timeout)

    def parse(self, status: int, body: bytes) -> tuple[bool, bool, str]:
        ok, retryable, error = classify_http(status)
        if not ok and not retryable:
            return ok, retryable, error
        errcode, errmsg = _errcode_of(body)
        if errcode is None:
            # 2xx 但不是企微的 JSON 结构：可能被网关换了页面，当失败处理
            return (True, False, "") if ok else (False, retryable, error)
        if errcode == 0:
            return True, False, ""
        if errcode == 45009:
            return False, True, f"企业微信限流 45009: {errmsg}"
        return False, False, f"企业微信错误 {errcode}: {errmsg}"


# --------------------------------------------------------------------- 钉钉


def dingtalk_signed_url(webhook: str, secret: str, timestamp: float) -> str:
    """钉钉加签：``sign = base64(HMAC-SHA256(secret, f"{ts}\\n{secret}"))``，URL 编码。

    算法细节容易踩：**key 是 secret，消息是 "ts\\nsecret"**，然后 base64（不是 hex）。
    飞书刚好反过来（key 是 "ts\\nsecret"，消息为空），两家照抄必有一家签名失败。
    """
    if not secret:
        return webhook
    ts = str(int(timestamp * 1000))  # 钉钉要毫秒
    string_to_sign = f"{ts}\n{secret}"
    digest = hmac.new(secret.encode("utf-8"), string_to_sign.encode("utf-8"),
                      hashlib.sha256).digest()
    sign = urllib.parse.quote_plus(base64.b64encode(digest).decode("utf-8"))
    joiner = "&" if urllib.parse.urlsplit(webhook).query else "?"
    return f"{webhook}{joiner}timestamp={ts}&sign={sign}"


class DingtalkChannel(Channel):
    """钉钉自定义机器人（只支持「加签」这一种安全设置，关键词/IP 白名单不实现）。

    有详情链接且是单条时用 ActionCard（带按钮），否则用 markdown。
    业务错误同样藏在 200 里：errcode != 0 才算失败。
    """

    kind = ChannelKind.DINGTALK
    display = "钉钉"

    RETRYABLE_ERRCODES = frozenset({-1, 130101, 88})  # 系统繁忙 / 发送太快

    def validate(self, cfg: ChannelConfig) -> None:
        check_url(cfg.target)

    def render(self, delivery: Delivery, cfg: ChannelConfig) -> dict[str, Any]:
        context = delivery.context or {}
        title = title_for(context)
        text = truncate_bytes(render(self.body_template(cfg), context),
                              DINGTALK_MARKDOWN_LIMIT)[0]
        link = context.get("link") or ""
        at = self._at_block(cfg)
        if link:
            payload: dict[str, Any] = {
                "msgtype": "actionCard",
                "actionCard": {
                    "title": title,
                    "text": text,
                    "btnOrientation": "0",
                    "singleTitle": "查看详情",
                    "singleURL": link,
                },
            }
        else:
            payload = {
                "msgtype": "markdown",
                "markdown": {"title": title, "text": text},
            }
        if at:
            payload["at"] = at
        return payload

    def _at_block(self, cfg: ChannelConfig) -> dict[str, Any]:
        mobiles = cfg.extra.get("at_mobiles") or []
        if isinstance(mobiles, str):
            mobiles = [part.strip() for part in mobiles.split(",")]
        mobiles = [str(m).strip() for m in mobiles if str(m).strip()]
        block: dict[str, Any] = {}
        if mobiles:
            block["atMobiles"] = mobiles
            block["isAtAll"] = False
        elif cfg.extra.get("at_all"):
            block["isAtAll"] = True
        return block

    def dispatch(self, payload: dict[str, Any], cfg: ChannelConfig) -> tuple[int, bytes]:
        url = dingtalk_signed_url(cfg.target, cfg.secret, self._now())
        headers = {
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": USER_AGENT,
        }
        return self._poster(url, encode_json(payload), headers, cfg.timeout)

    def parse(self, status: int, body: bytes) -> tuple[bool, bool, str]:
        ok, retryable, error = classify_http(status)
        if not ok and not retryable:
            return ok, retryable, error
        errcode, errmsg = _errcode_of(body)
        if errcode is None:
            return (True, False, "") if ok else (False, retryable, error)
        if errcode == 0:
            return True, False, ""
        if errcode in self.RETRYABLE_ERRCODES:
            return False, True, f"钉钉错误 {errcode}: {errmsg}（可重试）"
        return False, False, f"钉钉错误 {errcode}: {errmsg}"


# --------------------------------------------------------------------- 飞书


def feishu_sign(timestamp: str, secret: str) -> str:
    """飞书加签：``base64(HMAC-SHA256(key=f"{ts}\\n{secret}", msg=b""))``。

    注意这与钉钉**刚好反过来**（官方样例是
    ``hmac.new(string_to_sign.encode(), digestmod=sha256)`` 且不传 message）。
    照钉钉的写法实现，飞书返回 19021 签名校验失败——这是最高频的踩坑点。
    """
    key = f"{timestamp}\n{secret}".encode("utf-8")
    digest = hmac.new(key, b"", hashlib.sha256).digest()
    return base64.b64encode(digest).decode("utf-8")


class FeishuChannel(Channel):
    """飞书（含 Lark）自定义机器人，走交互式卡片。

    header 用级别配色，人扫消息列表就能判断要不要现在看。
    业务错误在 200 的 body 里：code / StatusCode 非 0 才算失败。
    """

    kind = ChannelKind.FEISHU
    display = "飞书"

    RETRYABLE_CODES = frozenset({11232, 11233})  # frequency limited 一类

    def validate(self, cfg: ChannelConfig) -> None:
        check_url(cfg.target)

    def render(self, delivery: Delivery, cfg: ChannelConfig) -> dict[str, Any]:
        context = delivery.context or {}
        body = render(self.body_template(cfg), context)
        link = context.get("link") or ""
        card: dict[str, Any] = {
            "config": {"wide_screen_mode": True},
            "header": {
                "template": delivery.severity.color,
                "title": {"tag": "plain_text", "content": title_for(context)},
            },
            "elements": [
                {"tag": "div", "text": {"tag": "lark_md", "content": body}},
            ],
        }
        if link:
            card["elements"].append({
                "tag": "action",
                "actions": [{
                    "tag": "button",
                    "text": {"tag": "plain_text", "content": "查看详情"},
                    "url": link,
                    "type": "primary",
                }],
            })
        payload: dict[str, Any] = {"msg_type": "interactive", "card": card}
        if cfg.secret:
            # 加签参数与消息**同层**，只在配置了 secret 时出现
            timestamp = str(int(self._now()))
            payload["timestamp"] = timestamp
            payload["sign"] = feishu_sign(timestamp, cfg.secret)
        return payload

    def dispatch(self, payload: dict[str, Any], cfg: ChannelConfig) -> tuple[int, bytes]:
        headers = {
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": USER_AGENT,
        }
        return self._poster(cfg.target, encode_json(payload), headers, cfg.timeout)

    def parse(self, status: int, body: bytes) -> tuple[bool, bool, str]:
        ok, retryable, error = classify_http(status)
        if not ok and not retryable:
            return ok, retryable, error
        data = _json_of(body)
        if not isinstance(data, dict):
            return (True, False, "") if ok else (False, retryable, error)
        code = int(data.get("code") or data.get("StatusCode") or 0)
        message = str(data.get("msg") or data.get("StatusMessage") or "")
        if code == 0:
            return True, False, ""
        if code in self.RETRYABLE_CODES:
            return False, True, f"飞书限流 {code}: {message}"
        return False, False, f"飞书错误 {code}: {message}"


# ----------------------------------------------------------------- 响应解析助手


def _json_of(body: bytes | str) -> Any:
    """尽力把响应解析成 JSON；不是 JSON 就返回 None（不抛）。"""
    text = body.decode("utf-8", "replace") if isinstance(body, bytes) else str(body or "")
    text = text.strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return None


def _errcode_of(body: bytes | str) -> tuple[int | None, str]:
    """取 ``errcode``（企微/钉钉共用字段）；结构不对返回 ``(None, 原文片段)``。"""
    data = _json_of(body)
    if not isinstance(data, dict):
        return None, _snippet(body, 200)
    if "errcode" not in data:
        return None, str(data.get("errmsg") or "")
    try:
        return int(data.get("errcode") or 0), str(data.get("errmsg") or "")
    except (TypeError, ValueError):
        return None, str(data.get("errmsg") or "")


# --------------------------------------------------------------------- 注册表

CHANNEL_REGISTRY: dict[ChannelKind, type[Channel]] = {
    ChannelKind.WEBHOOK: WebhookChannel,
    ChannelKind.EMAIL: EmailChannel,
    ChannelKind.WECOM: WecomChannel,
    ChannelKind.DINGTALK: DingtalkChannel,
    ChannelKind.FEISHU: FeishuChannel,
}


def create_channel(kind: ChannelKind | str, **kwargs: Any) -> Channel:
    """按类型实例化渠道（未知类型报 ConfigError，不做静默降级）。"""
    resolved = ChannelKind.coerce(kind)
    try:
        factory = CHANNEL_REGISTRY[resolved]
    except KeyError as exc:  # pragma: no cover - coerce 已经挡住
        raise ConfigError(f"未注册的渠道类型 {resolved}") from exc
    return factory(**kwargs)


def channel_for(cfg: ChannelConfig, **kwargs: Any) -> Channel:
    return create_channel(cfg.kind, **kwargs)


class ChannelRegistry:
    """渠道实例缓存：一个 kind 一个实例，避免每条投递都重建（HTTP 连接复用靠它）。"""

    def __init__(self, **kwargs: Any) -> None:
        self._kwargs = kwargs
        self._cache: dict[ChannelKind, Channel] = {}

    def get(self, kind: ChannelKind | str) -> Channel:
        resolved = ChannelKind.coerce(kind)
        channel = self._cache.get(resolved)
        if channel is None:
            channel = create_channel(resolved, **self._kwargs)
            self._cache[resolved] = channel
        return channel

    def register(self, channel: Channel) -> None:
        """注入自定义渠道实现（测试用的假渠道就走这里）。"""
        self._cache[channel.kind] = channel

    def kinds(self) -> list[str]:
        return [kind.value for kind in self._cache]
