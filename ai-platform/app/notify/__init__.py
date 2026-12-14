"""S8-01 通知中心（notify）：渠道 + 租约投递 + 退避重试 + 静默 + 审计。

对外只暴露「一事件进、一条投递出、失败可自愈」这一层语义，
五个模块的分工：

    notify_models     事件/渠道配置/投递状态机/重试策略（纯数据）
    notify_templates  {{var}} 模板引擎 + 每渠道中文默认模板 + 变量白名单
    notify_channels   Webhook / 邮件 / 企微 / 钉钉 / 飞书（真实协议报文）
    notify_store      Memory / SQLite 两种 store，共享 claim→lease→requeue 语义
    notifier          编排：emit → 静默 → 入队 → claim → send → 退避/死信 → 审计

最短用法::

    from app.notify import (
        ChannelConfig, ChannelKind, NotifyEvent, NotifyKind,
        SQLiteDeliveryStore, Notifier,
    )

    store = SQLiteDeliveryStore("data/notify.db")
    notifier = Notifier(store, [
        ChannelConfig("ops-webhook", ChannelKind.WEBHOOK,
                      target="https://hooks.example.com/aias",
                      secret="s3cr3t"),
        ChannelConfig("soc-wecom", ChannelKind.WECOM,
                      target="https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=KEY",
                      extra={"at_userids": ["zhangsan"]}),
    ])
    notifier.emit(NotifyEvent.create(
        NotifyKind.FINDING_CREATED, severity="high", task_id="T-1", finding_id="F-9",
        payload={"target": "https://app.example.com", "link": "https://aias/findings/F-9",
                 "finding_title": "未授权访问 /admin", "task_name": "例行扫描"},
    ))
    notifier.deliver_once(owner="worker-1")     # 出队即加租约
    print(notifier.stats(), notifier.audit_log(5))
"""

from app.notify.notifier import (
    DEFAULT_DEDUPE_WINDOW,
    DEFAULT_LEASE_SECONDS,
    DeliveryReport,
    Notifier,
    SilenceWindow,
    build_notifier,
)
from app.notify.notify_channels import (
    CHANNEL_REGISTRY,
    DINGTALK_MARKDOWN_LIMIT,
    USER_AGENT,
    WECOM_MARKDOWN_LIMIT,
    Channel,
    ChannelRegistry,
    ChannelResult,
    DingtalkChannel,
    EmailChannel,
    FeishuChannel,
    TransportError,
    WebhookChannel,
    WecomChannel,
    channel_for,
    check_url,
    classify_http,
    create_channel,
    dingtalk_signed_url,
    encode_json,
    feishu_sign,
    http_post_bytes,
    safe_filename,
    webhook_signature,
)
from app.notify.notify_models import (
    ALL_STATES,
    CHANNEL_RATE_PER_MIN,
    CHANNEL_SECRET_FIELDS,
    CLAIMABLE_STATES,
    DEFAULT_RETRY_POLICY,
    KIND_TITLES,
    TERMINAL_STATES,
    ChannelConfig,
    ChannelKind,
    ConfigError,
    Delivery,
    DeliveryAttempt,
    DeliveryState,
    NotifyError,
    NotifyEvent,
    NotifyKind,
    RetryPolicy,
    Severity,
)
from app.notify.notify_store import (
    DeliveryStore,
    MemoryDeliveryStore,
    SQLiteDeliveryStore,
    audit_entry,
    now_or,
    open_store,
    plan_failure,
)
from app.notify.notify_templates import (
    ALLOWED_VARS,
    DEFAULT_TEMPLATES,
    DINGTALK_TEMPLATE,
    EMAIL_SUBJECT_TEMPLATE,
    EMAIL_TEMPLATE,
    FEISHU_TEMPLATE,
    TITLE_TEMPLATE,
    WECOM_TEMPLATE,
    WEBHOOK_TEMPLATE,
    TemplateError,
    build_context,
    default_body_template,
    default_subject_template,
    format_ts,
    render,
    safe_render,
    severity_hint,
    title_for,
    truncate_bytes,
    truncate_chars,
    vars_in,
)

__all__ = [
    # 编排
    "Notifier",
    "DeliveryReport",
    "SilenceWindow",
    "build_notifier",
    "DEFAULT_DEDUPE_WINDOW",
    "DEFAULT_LEASE_SECONDS",
    # 模型
    "ALL_STATES",
    "CHANNEL_RATE_PER_MIN",
    "CHANNEL_SECRET_FIELDS",
    "CLAIMABLE_STATES",
    "DEFAULT_RETRY_POLICY",
    "KIND_TITLES",
    "TERMINAL_STATES",
    "ChannelConfig",
    "ChannelKind",
    "ConfigError",
    "Delivery",
    "DeliveryAttempt",
    "DeliveryState",
    "NotifyError",
    "NotifyEvent",
    "NotifyKind",
    "RetryPolicy",
    "Severity",
    # 渠道
    "CHANNEL_REGISTRY",
    "DINGTALK_MARKDOWN_LIMIT",
    "USER_AGENT",
    "WECOM_MARKDOWN_LIMIT",
    "Channel",
    "ChannelRegistry",
    "ChannelResult",
    "DingtalkChannel",
    "EmailChannel",
    "FeishuChannel",
    "TransportError",
    "WebhookChannel",
    "WecomChannel",
    "channel_for",
    "check_url",
    "classify_http",
    "create_channel",
    "dingtalk_signed_url",
    "encode_json",
    "feishu_sign",
    "http_post_bytes",
    "safe_filename",
    "webhook_signature",
    # 存储
    "DeliveryStore",
    "MemoryDeliveryStore",
    "SQLiteDeliveryStore",
    "audit_entry",
    "now_or",
    "open_store",
    "plan_failure",
    # 模板
    "ALLOWED_VARS",
    "DEFAULT_TEMPLATES",
    "DINGTALK_TEMPLATE",
    "EMAIL_SUBJECT_TEMPLATE",
    "EMAIL_TEMPLATE",
    "FEISHU_TEMPLATE",
    "TITLE_TEMPLATE",
    "WECOM_TEMPLATE",
    "WEBHOOK_TEMPLATE",
    "TemplateError",
    "build_context",
    "default_body_template",
    "default_subject_template",
    "format_ts",
    "render",
    "safe_render",
    "severity_hint",
    "title_for",
    "truncate_bytes",
    "truncate_chars",
    "vars_in",
]
