"""范围规则解析 —— ARTEX ``db/company_scope.go`` 的 Python 端同语义实现。

**为什么要单独一层**：企业范围是「一批文本 → 结构化规则」的编译器。写进
``company_scope`` 的每一行都必须**恰好**填一个载荷列（DDL 里有五选一 ``CHECK``），
而「这行到底是域名、单 IP、网段、ICP 还是关键词」完全靠文本启发式。放进 store 会
被 SQL 淹没，放进 router 又没法单测打靶，所以独立成模块：

* :func:`classify_input` —— 只看语法形状，给裸值一个 kind；
* :func:`parse_scope_line` —— 严格解析（``kind:value`` 前缀或裸值，必须是
  domain/ip/cidr，不接受关键词）；
* :func:`parse_auto_scope_line` —— 单文本域的入口，能自动判 icp / keyword。

**非法值返回 ``ParsedScope(ok=False, error=...)`` 而不是抛异常**：一批 20 条里错 3
条，剩下 17 条必须照常入库、3 条原样报回去（``ScopeResult.invalid/errors``）。
只有「整批拒绝」的情形才抛 :class:`ScopeError`——条数超限、单值超长、标签超长，
这三类继续往下写没有意义，只会把一次请求变成半成功的脏状态。

**与 Go 版的有意差异（不是漏写）**：

1. 不引第三方依赖。没有 ``x/net/publicsuffix`` 和 ``x/net/idna``，「拒绝裸 TLD」就
   只剩「域名至少两个标签」这一条护栏，IDN 也不做 punycode 转换。要收紧就接
   ``publicsuffix2``，但那是新依赖，B1 不引——宁可少一条护栏，也不为了它就多一个
   CVE 面。
2. 单次条数 ≤200。Go 明说「企业范围不限制条数」（逐个 IP/域名录入动辄上千条），
   但 B1 的 HTTP 面必须先挡一层：一次请求把上万条规则塞进 sqlite 事务会长时间持写
   锁（``BEGIN IMMEDIATE``），同进程的资产写入会被拖住。上限放在 API 入口前置，
   而不是 store 里"顺手"截断——截断是静默丢数据，比报错糟得多。
3. 单值 ≤253 字符、标签 ≤63 字符（DNS 的硬上限）。超了直接拒绝并说清是哪一条，
   因为超长域名写进库以后永远匹配不上任何资产，是条死规则。
"""

from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass
from typing import Any, Iterable
from urllib.parse import urlsplit

from app.company.models import ScopeInput

__all__ = [
    "AUTO_KINDS",
    "KINDS",
    "MAX_INPUTS_PER_CALL",
    "MAX_LABEL_LEN",
    "MAX_VALUE_LEN",
    "MIN_IPV4_PREFIX",
    "MIN_IPV6_PREFIX",
    "ParsedScope",
    "ScopeError",
    "classify_input",
    "looks_like_ip",
    "normalize_icp",
    "normalize_keyword",
    "parse_auto_scope_line",
    "parse_scope_input",
    "parse_scope_line",
    "scope_hostname",
    "validate_input_bounds",
]

#: 落库允许的五种 kind（与 ``schema_b1.sql`` 的 CHECK 一一对应）。
KINDS = ("domain", "ip", "cidr", "icp", "keyword")

#: 自动判定能给出的 kind —— 不含 ``icp``：ICP 是"语义形状"（``京ICP备…``），
#: 不看上下文猜不出来，只在 :func:`parse_auto_scope_line` 里按字样/前缀认。
AUTO_KINDS = ("domain", "ip", "cidr", "keyword")

MAX_INPUTS_PER_CALL = 200
MAX_VALUE_LEN = 253
MAX_LABEL_LEN = 63

#: 网段过宽的护栏（ARTEX 同值）：一条 /8 规则能把半个互联网认成同一家公司。
MIN_IPV4_PREFIX = 16
MIN_IPV6_PREFIX = 32

_SPACE_RE = re.compile(r"\s+")
_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$")
#: 「纯数字点分」——用来把 ``999.1.1.1`` 认成"无效 IP"而不是"关键词"。见 looks_like_ip。
_DOTTED_RE = re.compile(r"^[0-9]+(?:\.[0-9]+){2,}$")
_HEX_GROUP_RE = re.compile(r"^[0-9a-f]{1,4}$")


class ScopeError(Exception):
    """整批输入越界（条数/长度/标签）。整批拒绝，不做部分写入。"""


@dataclass
class ParsedScope:
    """一条解析后的范围规则。``ok=False`` 时 ``error`` 说明原因，``raw`` 保留原值。

    字段对应 ``company_scope`` 的三个载荷列：

    * ``kind="domain"`` → ``domain``（可注册域名，已小写去尾点）；
    * ``kind in {"ip","cidr"}`` → ``net``（永远是 CIDR 文本，单 IP 补 ``/32``、
      ``/128``，这样"包含判断"只有一条代码路径）；
    * ``kind in {"icp","keyword"}`` → ``value``（归一化后的比较值）。
    """

    kind: str = ""
    domain: str = ""
    net: str = ""
    value: str = ""
    raw: str = ""
    ok: bool = True
    error: str = ""

    def payload(self) -> tuple[str, str]:
        """返回 ``(列名, 值)``：这条规则该写哪一列。未知 kind 返回 ``("", "")``。"""
        if self.kind == "domain":
            return "domain", self.domain
        if self.kind in ("ip", "cidr"):
            return "net", self.net
        if self.kind in ("icp", "keyword"):
            return "value", self.value
        return "", ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "domain": self.domain,
            "net": self.net,
            "value": self.value,
            "raw": self.raw,
            "ok": bool(self.ok),
            "error": self.error,
        }


def _fail(raw: str, kind: str, error: str) -> ParsedScope:
    """构造一个"解析失败"的结果（调用方聚合，不抛）。"""
    return ParsedScope(kind=kind, raw=raw, ok=False, error=error)


# --------------------------------------------------------------------- 归一化


def normalize_icp(value: str) -> str:
    """ICP 备案号归一：**只**折叠大小写 + 去掉所有空白，不动任何前后缀。

    保守的理由：备案号是人手抄的，数字串就是身份。一旦"聪明"地剥掉「京ICP备」
    或「-1」这类噪声，``京ICP备1234号-1`` 与 ``粤ICP备1234号-1`` 会撞成同一个键，
    两家公司当场串成一家（而且事后无法从库里区分回来）。ARTEX ``NormalizeICP``
    同样只做 TrimSpace + 去全部 Unicode 空白 + ToLower，这里保持一致。
    """
    return _SPACE_RE.sub("", str(value or "")).lower()


def normalize_keyword(value: str) -> str:
    """关键词归一：小写 + 空白折叠成单个空格 + 去首尾。

    与 ICP 分开：关键词是"给人搜的名字片段"，内部空格有语义（``Acme 科技``）；
    ICP 是"给机器比的编号"，空格一律是噪声。
    """
    return _SPACE_RE.sub(" ", str(value or "")).strip().lower()


# --------------------------------------------------------------------- 形状判定


def _looks_like_broken_ip(text: str) -> bool:
    """「长得像 IP 但解析不了」的宽松判定，只为把错误说清楚。

    两个分支：
    * 纯数字点分（``999.1.1.1``、``1.2.3``）—— 用户显然想写地址；
    * IPv6 形状（≥2 个冒号、段内只含 ``0-9a-f``、段长 ≤4）—— 抓
      ``2001:db8::zz`` 这类手误，同时不把 ``a.com:443`` 这种"主机:端口"当成地址。
    """
    value = str(text or "").strip()
    if not value:
        return False
    if _DOTTED_RE.match(value):
        return True
    if value.count(":") >= 2:
        # 逐段看，**凑够两个合法十六进制段就判 True**（与 ARTEX 的循环同构）：
        # 这样 ``2001:db8::zz`` 会被认成"坏地址"而不是"关键词"——后半段错不该
        # 让前半段明显的地址形状被忽视。
        seen = 0
        for segment in value.split(":"):
            if segment == "":
                continue
            if len(segment) > 4 or not _HEX_GROUP_RE.match(segment.lower()):
                return False
            seen += 1
            if seen >= 2:
                return True
        return False
    return False


def looks_like_ip(value: str) -> bool:
    """值是否"像"IP/CIDR（严格能解析，或形似但越界）。

    ``ipaddress`` 负责严格判定（IPv4/IPv6/CIDR 都算），宽松分支见
    :func:`_looks_like_broken_ip`。**宽松分支存在的理由**：
    :func:`parse_auto_scope_line` 必须把 ``999.1.1.1`` 判成**错误**，而不是当成
    「企业关键词」——否则一条永远匹配不上任何资产的死规则会被静默存下来
    （ARTEX ``company_scope.go:146`` 的 ``looksLikeIPAddress`` 同语义）。

    不含 ``://``、且不含空白：``http://1.2.3.4`` 是 URL 不是地址。
    """
    text = str(value or "").strip()
    if not text or "://" in text or _SPACE_RE.search(text):
        return False
    try:
        ipaddress.ip_address(text)
        return True
    except ValueError:
        pass
    try:
        ipaddress.ip_network(text, strict=False)
        return True
    except ValueError:
        pass
    return _looks_like_broken_ip(text)


def classify_input(value: str) -> str:
    """裸值自动判 kind：``cidr`` → ``ip`` → ``domain`` → ``keyword``。

    启发式（与 ARTEX ``ParseAutoScopeLine`` 同序，可单测）：

    1. 含 ``/`` 且能当网段解析 → ``cidr``；``/`` 后像地址但解析不了也给 ``cidr``，
       让下游 :func:`parse_scope_line` 报「无效 CIDR」而不是降级成关键词；
    2. 能当单个地址解析 → ``ip``；形似地址但越界 → ``ip``（同上，宁可报错）；
    3. 含 ``://``，或含点且无空白 → ``domain``；
    4. 其余 → ``keyword``。

    **不返回 icp**：``京ICP备123号`` 没有点也没有斜杠，光看形状与 ``acme`` 无法区分，
    ICP 判定需要"字样/前缀"这种语义信息，只在 :func:`parse_auto_scope_line` 里做。
    """
    text = str(value or "").strip()
    if not text:
        return "keyword"
    if "/" in text:
        try:
            ipaddress.ip_network(text, strict=False)
            return "cidr"
        except ValueError:
            if _looks_like_broken_ip(text.split("/", 1)[0].strip()):
                return "cidr"
    try:
        ipaddress.ip_address(text)
        return "ip"
    except ValueError:
        pass
    if _looks_like_broken_ip(text):
        return "ip"
    if "://" in text or ("." in text and not _SPACE_RE.search(text)):
        return "domain"
    return "keyword"


def scope_hostname(raw: str) -> str:
    """把「用户实际会贴进来的东西」收敛成纯主机名；解析不出返回 ``""``。

    支持 ``*.a.com``（通配前缀直接丢：范围规则本身就是后缀包含，``*.a.com`` 与
    ``a.com`` 等价）、``a.com:443``、``https://a.com/x?y=1``、``[::1]``、
    末尾带点的 FQDN。返回值一律小写、去尾点。

    坑：不能直接 ``urlsplit(raw)``——``a.com:443`` 会被当成 scheme ``a.com``
    而 host 为空，所以先补 ``http://``；``[::1]`` 的方括号解析失败会抛
    ``ValueError``，也在这里吞掉（交给调用方按"无法识别"报）。
    """
    candidate = str(raw or "").strip()
    while candidate.startswith("*."):
        candidate = candidate[2:].strip()
    if not candidate:
        return ""
    if candidate.startswith("//"):
        candidate = "http:" + candidate
    elif "://" not in candidate:
        candidate = "http://" + candidate
    try:
        parts = urlsplit(candidate)
    except ValueError:
        return ""
    host = (parts.hostname or "").strip().rstrip(".")
    return host.lower()


def _host_net(addr: ipaddress.IPv4Address | ipaddress.IPv6Address) -> str:
    """单个地址 → CIDR 文本（``/32`` 或 ``/128``），让包含判断只有一条路径。"""
    return f"{addr}/{32 if addr.version == 4 else 128}"


# --------------------------------------------------------------------- 解析

def parse_scope_input(item: ScopeInput) -> ParsedScope:
    """解析一条结构化输入。``kind`` 为空走自动判定（对应 ARTEX ``ParseScopeInput``）。

    显式给了 ``domain``/``ip``/``cidr`` 时要求**解析结果与声明一致**：
    写 ``ip: a.com`` 是用户意图与事实冲突，猜哪边都可能错，直接报错最省事。
    """
    kind = str(getattr(item, "kind", "") or "").strip().lower()
    raw = str(getattr(item, "value", "") or "").strip()
    if not kind:
        return parse_auto_scope_line(raw)
    if kind in ("domain", "ip", "cidr"):
        rule = parse_scope_line(raw)
        if not rule.ok:
            return rule
        if rule.kind != kind:
            return _fail(raw, kind, f"{raw!r} 不是有效的 {kind} 范围")
        return rule
    if kind == "icp":
        value = normalize_icp(raw)
        if not value:
            return _fail(raw, kind, "ICP 不能为空")
        return ParsedScope(kind=kind, value=value, raw=raw)
    if kind == "keyword":
        value = normalize_keyword(raw)
        if not value:
            return _fail(raw, kind, "企业关键词不能为空")
        return ParsedScope(kind=kind, value=value, raw=raw)
    return _fail(raw, kind, f"不支持的范围类型: {kind}")


def parse_scope_line(line: str) -> ParsedScope:
    """解析一条**严格**范围：``kind:value`` 前缀，或裸的 domain/IP/CIDR。

    严格的意思是"不接受关键词"：这个入口给显式声明 kind 的调用方用，静默把
    ``acme`` 存成域名会让范围看起来生效其实永远不命中。

    ``:`` 的歧义坑：IPv6 字面量 ``2001:db8::1`` 本身带冒号。这里只在冒号**前面**
    那段恰好是合法 kind（``domain``/``ip``/``cidr``/``icp``/``keyword``）时才当
    前缀切分，所以 ``2001:db8::1`` 会整串进严格解析分支。
    """
    raw = str(line or "").strip()
    if not raw:
        return _fail(raw, "", "空行")
    head, sep, rest = raw.partition(":")
    if sep and head.strip().lower() in KINDS:
        return parse_scope_input(ScopeInput(kind=head.strip().lower(), value=rest))
    return _parse_strict(raw)


def _parse_strict(raw: str) -> ParsedScope:
    """裸值的严格解析：CIDR → 单 IP → 域名（顺序与 ARTEX ``ParseScopeLine`` 一致）。"""
    # CIDR 必须先判：URL 解析会把 /24 当成路径，"1.2.3.0/24" 就会被读成主机 1.2.3.0。
    if "/" in raw:
        try:
            net = ipaddress.ip_network(raw, strict=False)
        except ValueError:
            if _looks_like_broken_ip(raw.split("/", 1)[0].strip()):
                return _fail(raw, "cidr", f"无效 CIDR: {raw}")
        else:
            if net.version == 4 and net.prefixlen < MIN_IPV4_PREFIX:
                return _fail(raw, "cidr",
                             f"网段过宽(IPv4 需 >= /{MIN_IPV4_PREFIX}): {raw}")
            if net.version == 6 and net.prefixlen < MIN_IPV6_PREFIX:
                return _fail(raw, "cidr",
                             f"网段过宽(IPv6 需 >= /{MIN_IPV6_PREFIX}): {raw}")
            return ParsedScope(kind="cidr", net=str(net), raw=raw)
    try:
        addr = ipaddress.ip_address(raw)
    except ValueError:
        pass
    else:
        return ParsedScope(kind="ip", net=_host_net(addr), raw=raw)

    host = scope_hostname(raw)
    if not host:
        return _fail(raw, "", f"无法识别为有效域名/IP/CIDR: {raw}")
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        return ParsedScope(kind="ip", net=_host_net(addr), raw=raw)
    if _looks_like_broken_ip(host):
        return _fail(raw, "ip", f"无效 IP: {raw}")
    if "-" in raw and raw.count(".") >= 6:
        return _fail(raw, "ip", f"IP 段请用 CIDR 表示(如 1.2.3.0/24): {raw}")

    domain = host.rstrip(".")
    labels = domain.split(".")
    if len(labels) < 2:
        # 唯一能挡住裸 TLD 的护栏（没有 publicsuffix 依赖，见模块头注释）。
        return _fail(raw, "domain", f"域名至少需要两个标签: {raw}")
    if len(domain) > MAX_VALUE_LEN:
        return _fail(raw, "domain", f"域名超过 {MAX_VALUE_LEN} 个字符: {raw}")
    for label in labels:
        if not label or len(label) > MAX_LABEL_LEN or not _LABEL_RE.match(label):
            return _fail(raw, "domain", f"域名标签无效: {raw}")
    return ParsedScope(kind="domain", domain=domain, raw=raw)


def parse_auto_scope_line(line: str) -> ParsedScope:
    """单文本域的一行：自动判定 kind（domain/ip/cidr/icp/keyword）。

    判定顺序（顺序本身就是规格，改动前先看这里的理由）：

    1. ``icp:`` 前缀 → ICP（显式意图最强）；
    2. 能严格解析成 CIDR / 单 IP → 走严格解析（含过宽网段护栏）；
    3. 形似地址但解析失败 → **报错**，不降级成关键词；
    4. 含 ``://`` 或"含点且无空白" → 按域名严格解析；
    5. 不含点且字样里有 ``icp``/``备案`` → ICP。

    第 5 条为什么要求"不含点"：备案号本身不带点（``京ICP备12345678号-1``）。
    带点的文本多半掺了域名或版本号（``icp.v1.2``），按 ICP 存下去只会得到一条
    永远匹配不上任何资产的死规则——ICP 归属是**精确相等**比较，死规则最难发现。
    """
    raw = str(line or "").strip()
    if not raw:
        return _fail(raw, "", "空行")
    head, sep, rest = raw.partition(":")
    if sep and head.strip().lower() == "icp":
        return parse_scope_input(ScopeInput(kind="icp", value=rest))

    if "/" in raw:
        try:
            ipaddress.ip_network(raw, strict=False)
        except ValueError:
            if _looks_like_broken_ip(raw.split("/", 1)[0].strip()):
                return _fail(raw, "cidr", f"无效 CIDR: {raw}")
        else:
            return _parse_strict(raw)
    try:
        ipaddress.ip_address(raw)
    except ValueError:
        pass
    else:
        return _parse_strict(raw)
    if _looks_like_broken_ip(raw):
        return _fail(raw, "ip", f"无效 IP: {raw}")
    if "://" in raw or ("." in raw and not _SPACE_RE.search(raw)):
        return _parse_strict(raw)

    lower = raw.lower()
    if not any(mark in raw for mark in ".．。") and ("icp" in lower or "备案" in raw):
        return parse_scope_input(ScopeInput(kind="icp", value=raw))
    return parse_scope_input(ScopeInput(kind="keyword", value=raw))


# --------------------------------------------------------------------- 批量护栏


def validate_input_bounds(inputs: Iterable[ScopeInput]) -> None:
    """整批护栏：单次 ≤200 条、单值 ≤253 字符、域名标签 ≤63 字符；越界抛 ``ScopeError``。

    为什么在**解析之前**就拒：这三种越界继续往下走只有两种结局——要么落库成死规则
    （超长域名永远匹配不上），要么把写锁持得太久。都不如一句话说清「第几条超了什么」。

    注意这里看的是 ``value`` 的**原始长度**：归一化可能缩短它（去空白），但用户能
    控制的正是原始输入，闸门要卡在用户能控制的那一侧。
    """
    items = list(inputs or ())
    if len(items) > MAX_INPUTS_PER_CALL:
        raise ScopeError(
            f"单次最多 {MAX_INPUTS_PER_CALL} 条范围规则，收到 {len(items)} 条；"
            f"请分批提交")
    for index, item in enumerate(items, start=1):
        value = str(getattr(item, "value", "") or "").strip()
        if len(value) > MAX_VALUE_LEN:
            raise ScopeError(
                f"企业范围第 {index} 条过长: 单值最多 {MAX_VALUE_LEN} 个字符")
        if "." not in value or _SPACE_RE.search(value) or "/" in value:
            continue
        for label in scope_hostname(value).split("."):
            if len(label) > MAX_LABEL_LEN:
                raise ScopeError(
                    f"企业范围第 {index} 条的域名标签超过 {MAX_LABEL_LEN} 个字符")
