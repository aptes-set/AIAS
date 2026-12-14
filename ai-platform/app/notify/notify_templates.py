"""极简模板引擎 + 每渠道默认模板（中文）。

为什么不用 jinja2：S8-01 的模板只有一种语法 ``{{var}}``，三种能力
（变量替换 / 缺变量报错 / 变量白名单）。为这点需求引第三方模板库，
等于把「用户可配置的字符串」交给一个能跑表达式、能读属性的引擎——
通知模板是**配置面**，不是代码面，它不该有能力做别的事。

语法与契约（三条，全部有测试）::

    1. ``{{var}}``          → 从 context 取值替换；两侧空格可有可无
    2. ``{{unknown}}``      → 抛 TemplateError（带 missing 列表），绝不静默留空
    3. 不在 ALLOWED_VARS 的  → 即使 context 里有也不给用，白名单优先

第 2 条是刻意的取舍：静默留空会让「通知里目标那一栏是空白」这种事故
一直活到人看见它为止；显式报错会在写配置的那一刻就把配置打回。
"""

from __future__ import annotations

import re
import time
from typing import Any, Iterable, Mapping

from app.notify.notify_models import ChannelKind, NotifyError, NotifyEvent, Severity

# --------------------------------------------------------------------- 异常


class TemplateError(NotifyError):
    """模板语法/变量错误。``missing`` 里是全部缺失（或越权）的变量名。

    一次性把所有问题都报出来，而不是遇到第一个就抛——配错模板的人
    应该一轮就改完，而不是改一个跑一遍。
    """

    def __init__(self, message: str, missing: Iterable[str] | None = None) -> None:
        self.missing: list[str] = sorted(set(missing or ()))
        if self.missing:
            message = f"{message}（缺失变量：{', '.join(self.missing)}）"
        super().__init__(message)


# --------------------------------------------------------------------- 白名单

#: 模板可用的变量（§8.5 指定的六个 + 事件类型/时间戳）。
#: 顺序即「默认模板里的推荐顺序」，也是文档表格的顺序。
ALLOWED_VARS: tuple[str, ...] = (
    "task_name",
    "target",
    "link",
    "finding_title",
    "severity",
    "actor",
    "ts",
    "event_kind",
)

#: 变量缺失时的兜底文案。注意：这只作用于**值缺失**（context 里没有键），
#: 不作用于模板里写了不存在的变量名——后者一律报错。
EMPTY_VALUE = "-"

_VAR_PATTERN = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")


def vars_in(template: str) -> list[str]:
    """模板里出现的变量名（去重、保持出现顺序）。"""
    seen: list[str] = []
    for match in _VAR_PATTERN.finditer(template or ""):
        name = match.group(1)
        if name not in seen:
            seen.append(name)
    return seen


def render(
    template: str,
    context: Mapping[str, Any],
    *,
    allowed: Iterable[str] | None = ALLOWED_VARS,
    empty: str = EMPTY_VALUE,
) -> str:
    """渲染 ``{{var}}`` 模板。

    参数：
      ``context``  变量表；值为 None/空字符串时按 ``empty`` 兜底
      ``allowed``  白名单；传 None 表示不限制（内部调试用）
      ``empty``    空值兜底文案

    失败：变量名不在白名单、或白名单允许但 context 里压根没有该键 → TemplateError。
    为什么要区分：白名单内的键由 ``build_context`` 保证总存在，所以
    「缺失」实际只可能是模板写了不存在的变量——正是要报错的那一类。
    """
    if template is None:
        raise TemplateError("模板为 None")
    text = str(template)
    if not text:
        return ""

    matches = list(_VAR_PATTERN.finditer(text))
    # 落单的 {{ / }} 说明模板写坏了（例如 {{task_name} 少一个括号）。在**模板**上
    # 检查而不是在渲染结果上检查：变量值里出现的 "{{" 不是模板语法错误。
    if text.count("{{") != len(matches) or text.count("}}") != len(matches):
        raise TemplateError("模板存在未闭合的 {{ }} 占位符")

    names: list[str] = []
    for match in matches:
        name = match.group(1)
        if name not in names:
            names.append(name)
    allowed_set = set(allowed) if allowed is not None else set(names)
    bad = [name for name in names if name not in allowed_set]
    if bad:
        raise TemplateError(
            f"模板引用了白名单外的变量（允许：{', '.join(ALLOWED_VARS)}）", bad
        )

    missing = [name for name in names if name not in context]
    if missing:
        raise TemplateError("模板变量在上下文中不存在", missing)

    def _sub(match: re.Match[str]) -> str:
        value = context[match.group(1)]
        if value is None:
            return empty
        rendered = str(value)
        return rendered if rendered != "" else empty

    out = _VAR_PATTERN.sub(_sub, text)
    return out


def safe_render(template: str, context: Mapping[str, Any], *, allowed: Iterable[str] | None = ALLOWED_VARS) -> str:
    """渲染失败时降级成「错误占位」，只给**展示**用，绝不用于真实投递正文。

    真实投递走 ``render``（会抛）；这个函数存在的唯一理由是：审计列表里
    想展示「这条模板渲染出来长什么样」时，不该因为模板坏了就整页 500。
    """
    try:
        return render(template, context, allowed=allowed)
    except TemplateError as exc:
        return f"[模板错误] {exc}"


# --------------------------------------------------------------- 上下文构造


def build_context(
    event: NotifyEvent,
    *,
    task_name: str = "",
    target: str = "",
    link: str = "",
    finding_title: str = "",
    actor: str = "",
    ts: float | None = None,
    extra: Mapping[str, Any] | None = None,
) -> dict[str, str]:
    """从事件构造模板上下文，并把白名单里的每个键都**填满**。

    显式参数优先于 ``event.payload`` 里的同名字段（调用方更懂上下文），
    payload 优先于兜底。``ts`` 默认取事件时间而不是 now()，这样重投的
    通知里时间不会漂——「通知说 12:00 开始」必须和审计里的 12:00 一致。

    返回 dict[str, str]：模板只做字符串替换，不参与逻辑，故全部字符串化。
    """
    payload = dict(event.payload or {})
    merged_extra = dict(extra or {})

    def pick(key: str, fallback: str = "") -> str:
        for source in (merged_extra, payload):
            if key in source and source[key] not in (None, ""):
                return str(source[key])
        return fallback

    def pick_explicit(value: str, key: str) -> str:
        if value not in (None, ""):
            return str(value)
        return pick(key)

    stamp = float(ts if ts is not None else (event.created_at or time.time()))
    context: dict[str, str] = {
        "task_name": pick_explicit(task_name, "task_name") or (event.task_id or "-"),
        "target": pick_explicit(target, "target"),
        "link": pick_explicit(link, "link") or pick("url"),
        "finding_title": pick_explicit(finding_title, "finding_title") or pick("title"),
        "severity": event.severity.label,
        "actor": pick_explicit(actor, "actor"),
        "ts": format_ts(stamp),
        "event_kind": event.kind.title,
    }
    # 白名单之外的键一律丢弃：模板引擎不认识它们，留着只会让人误以为能用。
    return {name: context.get(name, "") for name in ALLOWED_VARS}


def format_ts(stamp: float) -> str:
    """时间戳 → ``YYYY-MM-DD HH:MM:SS``（本地时区）。

    不用 ISO8601 的 T/Z：收通知的是人，IM 里 ``2026-12-14 12:43:25``
    比 ``2026-12-14T04:43:25Z`` 少一次心算。
    """
    try:
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(float(stamp)))
    except (OSError, ValueError, OverflowError):
        return "-"


# ----------------------------------------------------------------- 默认模板

#: 通用 webhook 的正文（纯文本）。webhook 是对机器说话，故用最朴素的键值行。
WEBHOOK_TEMPLATE = """\
[{{severity}}] {{event_kind}} · {{task_name}}
目标：{{target}}
发现：{{finding_title}}
链接：{{link}}
操作人：{{actor}}
时间：{{ts}}"""

#: 邮件主题（单行，不能有换行——头部注入的经典入口）。
EMAIL_SUBJECT_TEMPLATE = "[AIAS][{{severity}}] {{task_name}} · {{event_kind}}"

#: 邮件正文（纯文本；比 IM 版多留一行给「链接」，方便复制）。
EMAIL_TEMPLATE = """\
{{event_kind}}：{{task_name}}
严重级别：{{severity}}
目标：{{target}}
发现：{{finding_title}}
详情链接：{{link}}
操作人：{{actor}}
时间：{{ts}}

—— 本邮件由 AIAS 通知中心自动发送，请勿直接回复。"""

#: 企微群机器人 markdown。企微 markdown 支持 ### 标题、> 引用、[文字](链接)，
#: 且**正文上限 4096 字节**（不是字符），中文按 3 字节算，正文实际只有 ~1300 字。
WECOM_TEMPLATE = """\
### {{event_kind}} · {{task_name}}
> 级别：<font color="warning">{{severity}}</font>
> 目标：{{target}}
> 发现：{{finding_title}}
> 操作人：{{actor}}
> 时间：{{ts}}

[查看详情]({{link}})"""

#: 钉钉 markdown（正文上限远宽，但同样走 markdownBody 截断保护）。
DINGTALK_TEMPLATE = """\
### {{event_kind}} · {{task_name}}
- **级别**：{{severity}}
- **目标**：{{target}}
- **发现**：{{finding_title}}
- **操作人**：{{actor}}
- **时间**：{{ts}}

[查看详情]({{link}})"""

#: 飞书交互卡片正文（lark_md）。
FEISHU_TEMPLATE = """\
**级别**：{{severity}}
**目标**：{{target}}
**发现**：{{finding_title}}
**操作人**：{{actor}}
**时间**：{{ts}}

[查看详情]({{link}})"""

#: 渠道 → (正文模板, 主题模板)。主题只有邮件用得上，其余为 None。
DEFAULT_TEMPLATES: dict[ChannelKind, tuple[str, str | None]] = {
    ChannelKind.WEBHOOK: (WEBHOOK_TEMPLATE, None),
    ChannelKind.EMAIL: (EMAIL_TEMPLATE, EMAIL_SUBJECT_TEMPLATE),
    ChannelKind.WECOM: (WECOM_TEMPLATE, None),
    ChannelKind.DINGTALK: (DINGTALK_TEMPLATE, None),
    ChannelKind.FEISHU: (FEISHU_TEMPLATE, None),
}

#: 卡片标题模板（飞书/钉钉的 header、邮件的可见标题）。
TITLE_TEMPLATE = "{{event_kind}} · {{task_name}}"


def default_body_template(kind: ChannelKind | str) -> str:
    """取渠道默认正文模板；未知渠道退回 webhook 的纯文本版而不是报错。"""
    try:
        return DEFAULT_TEMPLATES[ChannelKind.coerce(kind)][0]
    except (KeyError, NotifyError):
        return WEBHOOK_TEMPLATE


def default_subject_template(kind: ChannelKind | str) -> str | None:
    try:
        return DEFAULT_TEMPLATES[ChannelKind.coerce(kind)][1]
    except (KeyError, NotifyError):
        return None


def title_for(context: Mapping[str, Any], template: str = TITLE_TEMPLATE) -> str:
    """渲染标题；失败退化成「事件类型 · 任务名」的朴素拼装。"""
    try:
        return render(template, context)
    except TemplateError:
        return f"{context.get('event_kind') or '通知'} · {context.get('task_name') or '-'}"


# ------------------------------------------------------------------- 截断工具


def truncate_bytes(text: str, limit: int, *, ellipsis: str = "…") -> tuple[str, bool]:
    """按 **UTF-8 字节** 截断，返回 ``(结果, 是否截断)``。

    为什么不用 ``text[:limit]``：企微的 4096 是字节上限，中文一字 3 字节，
    按字符截会把「看着只有 3000 字」的正文发成 9000 字节并被平台整条拒收。
    截断点必须落在字符边界，否则会出现半个汉字。
    """
    raw = (text or "").encode("utf-8")
    if len(raw) <= limit:
        return text, False
    budget = max(0, int(limit) - len(ellipsis.encode("utf-8")))
    cut = raw[:budget]
    # 逐字节回退到合法 UTF-8 边界（最多回退 3 字节）
    while cut and (cut[-1] & 0xC0) == 0x80:
        cut = cut[:-1]
    try:
        return cut.decode("utf-8") + ellipsis, True
    except UnicodeDecodeError:  # pragma: no cover - 理论上到不了
        return (text or "")[: max(0, limit // 3)], True


def truncate_chars(text: str, limit: int, *, ellipsis: str = "…") -> str:
    """按字符截断（用于字段级保护，如标题）。"""
    value = text or ""
    if len(value) <= limit:
        return value
    return value[: max(0, limit - len(ellipsis))] + ellipsis


def severity_hint(severity: Severity | str) -> str:
    """级别 → 一行中文提示语，用于卡片副标题（IM 里一眼看出要不要现在看）。"""
    level = Severity.coerce(severity)
    return {
        Severity.CRITICAL: "需立即处置",
        Severity.HIGH: "尽快确认",
        Severity.MEDIUM: "排期跟进",
        Severity.LOW: "知会即可",
        Severity.INFO: "留档备查",
    }[level]


def bullet_lines(items: Iterable[str], *, prefix: str = "- ") -> str:
    """把若干行拼成 markdown 列表（跳过空行）。"""
    return "\n".join(f"{prefix}{line}" for line in items if line)
