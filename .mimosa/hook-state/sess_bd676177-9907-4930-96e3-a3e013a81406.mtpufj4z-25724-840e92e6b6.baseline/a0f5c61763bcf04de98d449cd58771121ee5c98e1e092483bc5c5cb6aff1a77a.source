"""用户案例自动脱敏模块（模块五）。

对用户提交的安全案例执行强制脱敏后才能入库：
- 移除真实 URL 域名 → 占位符（example-target.com / <TARGET>）
- 移除真实用户名、手机号、邮箱、身份证、银行卡 → 掩码
- 移除 IP 地址与地理位置线索
- 保留漏洞类型、参数名、攻击模式、响应差异模式

设计约束：脱敏必须幂等（对已脱敏文本再次脱敏不产生二次变化），
并且不改变文本的结构特征（长度级差异可忽略）。
"""
from __future__ import annotations

import re

# 域名占位：保留协议与路径结构，仅替换 host
_URL_RE = re.compile(
    r"(?P<scheme>https?://)(?P<host>(?:[a-zA-Z0-9](?:[a-zA-Z0-9-]*[a-zA-Z0-9])?\.)+[a-zA-Z]{2,}(?::\d{1,5})?)"
)
_BARE_HOST_RE = re.compile(
    r"(?<![\w./@-])(?P<host>(?:[a-zA-Z0-9](?:[a-zA-Z0-9-]*[a-zA-Z0-9])?\.)+(?:com|cn|net|org|io|cc|top|xyz|dev|app|vip|shop|site|online|tech|club|store)\b)"
)
_EMAIL_RE = re.compile(r"\b[\w.+-]+@(?P<host>[\w-]+(?:\.[\w-]+)+)\b")
_PHONE_RE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
_LANDLINE_RE = re.compile(r"(?<!\d)0\d{2,3}-?\d{7,8}(?!\d)")
_IDCARD_RE = re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")
_BANKCARD_RE = re.compile(r"(?<!\d)\d{16,19}(?!\d)")
_IP_RE = re.compile(r"(?<!\d)(?P<ip>(?:\d{1,3}\.){3}\d{1,3})(?!\d)")
# 内网/地理位置线索
_PRIVATE_IP_RE = re.compile(r"(?:10|127|192\.168|172\.(?:1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}")
# 常见真实用户名/账号上下文：username=xxx / 用户名：xxx / 登录账号 xxx
_USERNAME_RE = re.compile(
    r"(?i)(?:username|user_name|login_name|account|账号|用户名|登录名)\s*[=:：]\s*['\"]?([\w.\-@]{2,64})['\"]?"
)
# 排除列表：已经是占位符的内容（幂等）
_PLACEHOLDER_TOKENS = {"example-target.com", "TARGET", "<TARGET>", "USER", "EMAIL", "PHONE", "IDCARD", "BANKCARD", "IP", "1.2.3.4", "10.0.0.1"}

# 攻击模式保留词：脱敏不允许破坏这些结构关键词
PRESERVE_HINTS = ("idor", "越权", "token", "authorization", "session", "cookie", "order", "user", "admin")


def anonymize_text(text: str) -> str:
    """对任意文本执行全量脱敏（幂等）。"""
    if not text:
        return text or ""

    def _sub_url(m: re.Match) -> str:
        return f"{m.group('scheme')}example-target.com"

    out = _URL_RE.sub(_sub_url, text)
    # 邮箱：先于裸域名（避免域名替换破坏邮箱判断），保留 @<EMAIL> 结构
    out = _EMAIL_RE.sub("<EMAIL>", out)
    # 手机号 / 身份证 / 固话（先身份证后银行卡，身份证模式更严格优先消费）
    out = _IDCARD_RE.sub("<IDCARD>", out)
    out = _PHONE_RE.sub("<PHONE>", out)
    out = _LANDLINE_RE.sub("<PHONE>", out)
    # IP（先内网特征提示后通用替换）
    out = _IP_RE.sub("1.2.3.4", out)
    # 裸域名（URL 已处理，这里兜底正文中的域名提及）
    out = _BARE_HOST_RE.sub("example-target.com", out)
    # 用户名上下文
    out = _USERNAME_RE.sub(lambda m: m.group(0).replace(m.group(1), "USER", 1), out)
    # 长数字串兜底（银行卡/流水号）：仅处理仍残留的 16~19 位纯数字
    out = _BANKCARD_RE.sub("<BANKCARD>", out)
    return out


def anonymize_url(url: str) -> str:
    """仅脱敏单个 URL：host → example-target.com，路径/查询结构保留。"""
    return anonymize_text(url)


def anonymize_record(record: dict) -> dict:
    """对案例记录（expert analysis / contribution）执行深度脱敏。

    保留：漏洞类型、参数名、参数类型、攻击步骤结构、响应差异模式；
    脱敏：URL/域名、用户名、手机号、邮箱、身份证、IP、长数字流水。
    """
    if not isinstance(record, dict):
        return record

    def _deep(value):
        if isinstance(value, str):
            return anonymize_text(value)
        if isinstance(value, dict):
            return {k: _deep(v) for k, v in value.items()}
        if isinstance(value, list):
            return [_deep(v) for v in value]
        return value

    return _deep(record)


def check_residual_sensitivity(text: str) -> list[str]:
    """复检残留敏感信息，返回命中的敏感类型列表（入库前最后防线）。"""
    hits: list[str] = []
    if _PHONE_RE.search(text):
        hits.append("phone")
    if _IDCARD_RE.search(text):
        hits.append("idcard")
    if _EMAIL_RE.search(text):
        hits.append("email")
    if _PRIVATE_IP_RE.search(text):
        hits.append("private_ip")
    if _USERNAME_RE.search(text):
        # username=USER 已脱敏的情况不视为残留
        for m in _USERNAME_RE.finditer(text):
            if m.group(1).upper() not in ("USER",):
                hits.append("username")
                break
    # 非占位域名的裸域名残留
    for m in _BARE_HOST_RE.finditer(text):
        if m.group("host") != "example-target.com":
            hits.append("domain")
            break
    if _IP_RE.search(text) and "1.2.3.4" not in text:
        hits.append("ip")
    return sorted(set(hits))


def quality_gate(record: dict) -> tuple[bool, str]:
    """案例入库质量门：脱敏复检通过且基础字段完整。"""
    if not isinstance(record, dict):
        return False, "记录必须为 JSON 对象"
    if not record.get("vuln_type"):
        return False, "缺少 vuln_type"
    chain = record.get("attack_chain")
    if not isinstance(chain, list) or not chain:
        return False, "attack_chain 不能为空"
    residual = check_residual_sensitivity(str(record))
    if residual:
        return False, f"检测到未脱敏的敏感信息：{','.join(residual)}"
    return True, "ok"
