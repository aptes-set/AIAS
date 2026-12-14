"""S5.5-02 · DNS 补全（enrich · DNS 层）：A / AAAA / CNAME / TXT / MX 落成资产。

对齐 ARTEX ``enrich/`` 的 DNS 段：一个主机名解析出的每条记录都写进资产的
``record_value``（分型落行，见 ``enrich_asset``），让"这个域名解析到哪里"成为图里的
事实，而不是扫描时临时查一次。

两条不变量：

1. **失败归类不抛给上层**：``resolve()`` 只返回 ``DnsResolution(status=...)``。
   ``nxdomain``（名字真不存在）/ ``timeout``（暂时查不到）/ ``error``（其它）在补全
   编排里是三种不同处置——前者别浪费时间，中者可以重试，后者要记进 ``enrich_error``；
   把它们混成一个异常，上层就只能一律"跳过"，资产图会静默缺数据。
2. **C 段只生成候选、不扫描**：``c_segment_peers()`` 默认关闭且只产出同 /24 的样本
   地址，真正的探测由调用方显式决定。补全不该有"顺手扫了别人网段"的副作用。

测试全部注入假 resolver（成功 / 超时 / nxdomain 三分支）+ 127.0.0.1，零外网。
"""
from __future__ import annotations

import ipaddress
import time
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Protocol, Sequence

import dns.exception
import dns.resolver

__all__ = [
    "RECORD_TYPES", "DEFAULT_TIMEOUT", "STATUSES", "STATUS_OK", "STATUS_TIMEOUT",
    "STATUS_NXDOMAIN", "STATUS_ERROR", "STATUS_EMPTY", "STATUS_SKIPPED",
    "C_SEGMENT_ENABLED_DEFAULT", "C_SEGMENT_DEFAULT_LIMIT", "C_SEGMENT_SCAN_ENABLED",
    "ResolverLike", "DnsResolution", "DnsResolver", "resolve", "c_segment_peers",
    "dns_summary", "is_ip_literal",
]

# 需要落库的记录类型（顺序即落库顺序，保证同一输入产出同一行序）。
RECORD_TYPES: tuple[str, ...] = ("A", "AAAA", "CNAME", "TXT", "MX")
DEFAULT_TIMEOUT = 3.0

STATUS_OK = "ok"                # 至少拿到一条记录
STATUS_EMPTY = "empty"          # 名字存在但查询类型全空
STATUS_TIMEOUT = "timeout"      # 超时：可重试
STATUS_NXDOMAIN = "nxdomain"    # 名字不存在：不值得重试
STATUS_ERROR = "error"          # 其它（无可用 nameserver / 解析器内部错）
STATUS_SKIPPED = "skipped"      # IP 字面量，没有 A 记录可查
STATUSES: tuple[str, ...] = (STATUS_OK, STATUS_EMPTY, STATUS_TIMEOUT, STATUS_NXDOMAIN,
                             STATUS_ERROR, STATUS_SKIPPED)

# C 段扩展开关默认关；开着也只生成样本，不发起任何连接。
C_SEGMENT_ENABLED_DEFAULT = False
C_SEGMENT_SCAN_ENABLED = False
C_SEGMENT_DEFAULT_LIMIT = 8


class ResolverLike(Protocol):
    """解析器协议：测试注入的假 resolver 只要实现 ``resolve`` 就能替掉 dnspython。"""

    def resolve(self, host: str, record_type: str,
                timeout: float | None = None) -> Any:  # pragma: no cover - 协议声明
        ...


def is_ip_literal(value: str) -> bool:
    """是否 IPv4/IPv6 字面量（是则没有 A 记录可查，别去问 DNS）。"""
    try:
        ipaddress.ip_address(str(value or "").strip())
    except ValueError:
        return False
    return bool(str(value or "").strip())


def _normalize_host(host: str) -> str:
    return str(host or "").strip().lower().rstrip(".")


def _rdata_to_text(item: Any) -> str:
    """rdata → 文本：TXT 去引号（``"a" "b"`` 粘成 ``ab``），统一去尾部根点。"""
    text = item if isinstance(item, str) else str(item)
    text = text.strip()
    if len(text) >= 2 and text.startswith('"') and text.endswith('"'):
        text = text[1:-1].replace('" "', "")
    return text.rstrip(".").strip()


def _answer_values(answer: Any) -> list[str]:
    """把 dnspython 的 Answer / rrset / 列表 / 字符串统一折成去重后的文本列表。"""
    if answer is None:
        return []
    items: list[Any]
    if isinstance(answer, str):
        items = [answer]
    elif isinstance(answer, Mapping):
        items = list(answer.get("values") or answer.get("records") or [])
    else:
        rrset = getattr(answer, "rrset", None)
        response = getattr(answer, "response", None)
        if rrset is not None:
            items = list(rrset)
        elif response is not None:
            items = [rdata for rrsets in (response.answer or ()) for rdata in rrsets]
        elif isinstance(answer, Iterable) and not isinstance(answer, (bytes, bytearray)):
            items = list(answer)
        else:
            items = [answer]
    out: list[str] = []
    for item in items:
        text = _rdata_to_text(item)
        if text and text not in out:
            out.append(text)
    return out


@dataclass
class DnsResolution:
    """一次解析的结果：记录按类型分组，状态与错误分开记（不抛异常）。"""

    host: str = ""
    records: dict[str, list[str]] = field(default_factory=dict)
    status: str = STATUS_EMPTY
    errors: dict[str, str] = field(default_factory=dict)
    elapsed: float = 0.0

    def add(self, record_type: str, values: Sequence[str]) -> bool:
        """并入某类型的记录值（去重保序），返回是否真有新增。"""
        key = str(record_type or "").strip().upper()
        bucket = self.records.setdefault(key, [])
        before = len(bucket)
        for value in values or ():
            text = str(value or "").strip()
            if text and text not in bucket:
                bucket.append(text)
        return len(bucket) > before

    @property
    def ok(self) -> bool:
        """拿到记录即 ok；nxdomain / timeout 都不算异常，只是没数据。"""
        return self.status == STATUS_OK and bool(self.records)

    @property
    def has_records(self) -> bool:
        return any(self.records.get(rt) for rt in self.records)

    def values(self, record_type: str | None = None) -> list[str]:
        """全部记录值（或某一类型），顺序按 ``RECORD_TYPES`` 再补未列类型。"""
        if record_type:
            return list(self.records.get(str(record_type).upper()) or [])
        ordered = [*RECORD_TYPES, *(rt for rt in self.records if rt not in RECORD_TYPES)]
        out: list[str] = []
        for rt in ordered:
            for value in self.records.get(rt) or []:
                if value not in out:
                    out.append(value)
        return out

    def first(self, record_type: str) -> str:
        values = self.values(record_type)
        return values[0] if values else ""

    def addresses(self) -> list[str]:
        """A + AAAA 的地址列表（写回 ``Asset.ip`` / 建 ip 资产用）。"""
        return [v for rt in ("A", "AAAA") for v in self.values(rt)]

    def as_dict(self) -> dict[str, Any]:
        return {"host": self.host, "status": self.status,
                "records": {k: list(v) for k, v in self.records.items()},
                "errors": dict(self.errors), "elapsed": round(self.elapsed, 4)}


def _call_resolver(resolver: ResolverLike, host: str, record_type: str,
                   timeout: float | None) -> Any:
    """调注入的 resolver；不认 ``timeout`` 关键字的实现退化成两参调用。"""
    try:
        return resolver.resolve(host, record_type, timeout=timeout)
    except TypeError:
        return resolver.resolve(host, record_type)


class DnsResolver:
    """dnspython 解析器薄封装：只管超时与「把 Answer 交回去」，分类由 ``resolve()`` 做。"""

    def __init__(self, *, timeout: float = DEFAULT_TIMEOUT,
                 nameservers: Sequence[str] | None = None,
                 configure: bool = True) -> None:
        self.timeout = float(timeout)
        self.resolver = dns.resolver.Resolver(configure=configure)
        if nameservers:
            self.resolver.nameservers = [str(ns) for ns in nameservers]
        self.resolver.lifetime = self.timeout

    def resolve(self, host: str, record_type: str, timeout: float | None = None) -> Any:
        """问一种记录：``NoAnswer`` 返回空 Answer（由上层判空），超时照常抛给上层归类。"""
        return self.resolver.resolve(host, str(record_type).upper(),
                                     lifetime=float(timeout or self.timeout),
                                     raise_on_no_answer=False)


def resolve(host: str, record_types: Sequence[str] = RECORD_TYPES,
            resolver: ResolverLike | None = None,
            timeout: float = DEFAULT_TIMEOUT) -> DnsResolution:
    """解析一个主机名的多种记录，**任何失败都折成状态返回，不向上抛**。"""
    name = _normalize_host(host)
    started = time.monotonic()
    if not name:
        return DnsResolution(host="", status=STATUS_ERROR,
                             errors={"host": "empty host"}, elapsed=0.0)
    if is_ip_literal(name):
        return DnsResolution(host=name, status=STATUS_SKIPPED,
                             errors={"host": "ip literal, no A record to look up"},
                             elapsed=0.0)
    active = resolver if resolver is not None else DnsResolver(timeout=timeout)
    result = DnsResolution(host=name)
    for record_type in record_types or ():
        rt = str(record_type or "").strip().upper()
        if not rt:
            continue
        try:
            answer = _call_resolver(active, name, rt, timeout)
        except dns.resolver.NXDOMAIN:
            result.status = STATUS_NXDOMAIN
            result.errors[rt] = "nxdomain"
            break
        except dns.exception.Timeout:
            result.status = STATUS_TIMEOUT
            result.errors[rt] = "timeout"
            break
        except dns.resolver.NoAnswer:
            continue
        except dns.resolver.NoNameservers as exc:
            result.status = STATUS_ERROR
            result.errors["nameservers"] = f"no nameservers: {exc}"
            break
        except Exception as exc:  # 解析器内部错也要落成状态，不能掀翻补全
            result.errors[rt] = f"{type(exc).__name__}: {exc}"
            continue
        values = _answer_values(answer)
        if values:
            result.add(rt, values)
    result.elapsed = time.monotonic() - started
    if result.status in (STATUS_NXDOMAIN, STATUS_TIMEOUT, STATUS_ERROR):
        return result
    if result.has_records:
        result.status = STATUS_OK
    elif result.errors:
        result.status = STATUS_ERROR
    else:
        result.status = STATUS_EMPTY
    return result


def c_segment_peers(ip: str, limit: int = C_SEGMENT_DEFAULT_LIMIT, *,
                    include_self: bool = False) -> list[str]:
    """同 C 段（IPv4 /24）候选样本，**只生成不扫描**。

    取址顺序先邻位（同机房/同集群最常见）再由低到高补齐，保证同一输入产出同一列表，
    测试与报告可复现。IPv6 / 非法地址返回空列表——不猜，也不做 /48 猜测。
    """
    try:
        addr = ipaddress.ip_address(str(ip or "").strip())
    except ValueError:
        return []
    if addr.version != 4:
        return []
    try:
        cap = int(limit)
    except (TypeError, ValueError):
        return []
    cap = max(0, min(254, cap))
    if cap == 0:
        return []
    prefix = ".".join(str(addr).split(".")[:3])
    octet = int(str(addr).split(".")[3])
    candidates: list[str] = []
    for delta in (1, -1, 2, -2, 3, -3, 4, -4, 5, -5, 6, -6, 7, -7, 8, -8):
        neighbour = octet + delta
        if 1 <= neighbour <= 254:
            candidates.append(f"{prefix}.{neighbour}")
    candidates.extend(f"{prefix}.{n}" for n in range(1, 255))
    out: list[str] = []
    for candidate in candidates:
        if candidate == str(addr) and not include_self:
            continue
        if candidate not in out:
            out.append(candidate)
        if len(out) >= cap:
            break
    return out


def dns_summary(resolution: DnsResolution) -> str:
    """一行摘要（写进 ``src["summary"]`` / ``enrich_error``，方便事后复盘）。"""
    if resolution is None:
        return "dns: none"
    counts = ",".join(f"{rt}={len(values)}" for rt, values in resolution.records.items() if values)
    detail = counts or "-"
    err = ";".join(f"{k}:{v}" for k, v in resolution.errors.items())
    return f"dns:{resolution.host}:{resolution.status}:{detail}" + (f":{err}" if err else "")
