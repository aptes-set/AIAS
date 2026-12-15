"""S5-01 · 资产图核心（asset graph core）：七层视图 / 归并 / 程序化关系。

移植 ARTEX ``db/assets.go``(1536) 与 ``db/asset_dsl.go``(637) 的资产层语义，落成纯内存
结构：零网络、零数据库。观测经 upsert 进同一张图，同自然键只合并不新增，关系由
``build_relations()`` 现算。

七层 ↔ 七种类型：host → root_domain / subdomain / ip；service → http_service /
other_service；app → app；actor → 服务与接口上的 auth；endpoint → endpoint；object →
params 指向的数据对象；boundary → company / icp / c_segment。actor / object / boundary
不设独立类型，分别由 auth、params、company 归属推导。每条观测带 ``src`` provenance
（工具 / 尝试 / task / 节点），多次观测追加进 ``src["history"]`` 而不覆盖。

归并（标量 COALESCE / 数组并集 / params 按 location+name / auth 按凭证键 / task 并集）、
公司归并（显式 > 域名 > IP/CIDR > 同 ICP 备案号 > 同 C 段，不同主体绝不合并）与删任务
（独占即删、共享摘链）的细则见各方法 docstring。
"""
from __future__ import annotations

import copy
import ipaddress
import json
import logging
import re
import time
from dataclasses import dataclass, field, fields
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Callable, Iterable, Iterator, Mapping, Sequence
from urllib.parse import urlsplit, urlunsplit

logger = logging.getLogger(__name__)

__all__ = [
    "AssetType", "AuthItem", "ParamItem", "Asset", "Company", "Relation", "AssetGraph",
    "AssetGraphError", "AssetValidationError", "AssetIPInvalid", "LAYERS", "LAYER_ORDER",
    "ASSET_TYPE_TO_LAYER", "ATTRIBUTION_PRECEDENCE", "normalize_icp", "domain_key",
    "root_domain_of", "calc_c_segment", "is_ip", "validate_ip", "normalize_url",
    "parse_url_parts",
]

LAYER_ORDER: tuple[str, ...] = ("host", "service", "app", "actor", "endpoint", "object", "boundary")

LAYERS: dict[str, dict[str, Any]] = {
    "host": {"label": "host 层 · 主机", "question": "挂在哪些主机上？",
             "asset_types": ("root_domain", "subdomain", "ip"),
             "anchors": ("domain", "root_domain", "ip", "bound_domains")},
    "service": {"label": "service 层 · 端口与服务", "question": "开了什么服务、什么技术栈？",
                "asset_types": ("http_service", "other_service"),
                "anchors": ("url", "port", "open_ports", "service_name", "technologies")},
    "app": {"label": "app 层 · 应用/移动端", "question": "背后是哪个应用、哪个主体？",
            "asset_types": ("app",), "anchors": ("bundle_id", "app_name", "category", "app_icp")},
    "actor": {"label": "actor 层 · 人/凭证/角色", "question": "谁在访问、用什么凭证？",
              "asset_types": ("http_service", "other_service", "endpoint"),
              "anchors": ("auth", "scope_hint")},
    "endpoint": {"label": "endpoint 层 · 接口/路径", "question": "收哪些参数、哪些进 sink？",
                 "asset_types": ("endpoint",), "anchors": ("url", "method", "params")},
    "object": {"label": "object 层 · 数据对象", "question": "动的是哪个对象、什么前置？",
               "asset_types": ("endpoint",), "anchors": ("params", "sink", "precondition_ref")},
    "boundary": {"label": "boundary 层 · 信任边界", "question": "哪些资产在同一边界内？",
                 "asset_types": ("root_domain", "ip", "subdomain", "app", "http_service",
                                 "other_service", "endpoint"),
                 "anchors": ("company_id", "icp", "c_segment")},
}

# 资产类型 → 所属层（boundary 是横切视图，由 company_id 派生，不抢类型归属）
ASSET_TYPE_TO_LAYER: dict[str, str] = {
    "root_domain": "host", "subdomain": "host", "ip": "host",
    "http_service": "service", "other_service": "service", "app": "app", "endpoint": "endpoint",
}

# 归属来源优先级：大的压小的。显式永远赢；ICP 精确匹配弱于网络；C 段只兜底。
ATTRIBUTION_PRECEDENCE = {"explicit": 5, "domain": 4, "network": 3, "icp": 2, "c_segment": 1,
                          "none": 0}
# 多段公共后缀（离线内置，不依赖 publicsuffix 库，保证确定性）
_MULTI_LABEL_SUFFIXES = frozenset({
    "com.cn", "net.cn", "org.cn", "gov.cn", "edu.cn", "ac.cn", "co.uk", "org.uk", "ac.uk",
    "gov.uk", "co.jp", "ne.jp", "or.jp", "com.au", "net.au", "org.au", "co.kr", "or.kr",
    "com.hk", "com.tw", "com.sg", "com.br", "com.mx", "co.in", "co.nz", "co.za", "com.ru",
    "com.tr", "github.io", "gitlab.io", "herokuapp.com"})
_DEFAULT_PORTS = {"http": 80, "https": 443, "ws": 80, "wss": 443, "ftp": 21, "ssh": 22,
                  "telnet": 23, "smtp": 25, "dns": 53, "http-alt": 8080}

class AssetGraphError(Exception):
    """资产图基础异常。"""

class AssetValidationError(AssetGraphError):
    """观测入参不合法（缺必填 / 端口越界 / 空主机名等）。"""

class AssetIPInvalid(AssetValidationError):
    """``ip`` 字段不是 IPv4/IPv6 地址。"""

def normalize_icp(value: str) -> str:
    """ICP 归一：去所有空白 + 折叠大小写，不做模糊与标点归一（对齐 ARTEX）。"""
    return re.sub(r"\s+", "", str(value or "")).strip().lower()

def domain_key(fqdn: str) -> str:
    """域名自然键：trim + lower + 去尾部点。"""
    return str(fqdn or "").strip().lower().rstrip(".")

def is_ip(value: str) -> bool:
    """是否 IPv4/IPv6 字面量。"""
    text = str(value or "").strip()
    try:
        ipaddress.ip_address(text)
    except ValueError:
        return False
    return bool(text)

def validate_ip(value: str) -> None:
    """把主机名挡在 ``Asset.ip`` 外；消息给出修法而不只是报错。空值合法。"""
    if not value or is_ip(value):
        return
    raise AssetIPInvalid(
        f"ip 必须是 IPv4/IPv6 地址，收到 {value!r}。若这是主机名，请改用 type=subdomain 并填 "
        f"domain 字段；若确实要登记地址，请先解析出 A/AAAA 记录再用解析地址填 ip")

def calc_c_segment(ip_str: str) -> str:
    """算 /24（IPv4）或 /48（IPv6）的 C 段。"""
    try:
        addr = ipaddress.ip_address(str(ip_str or "").strip())
    except ValueError:
        return ""
    return str(ipaddress.ip_network(f"{addr}/{24 if addr.version == 4 else 48}", strict=False))

def cidr_contains(cidr: str, ip_str: str) -> bool:
    """``ip_str`` 是否落在 ``cidr``；任一不可解析即 False（不抛）。"""
    try:
        net = ipaddress.ip_network(str(cidr or "").strip(), strict=False)
        return ipaddress.ip_address(str(ip_str or "").strip()) in net
    except ValueError:
        return False

def root_domain_of(host: str) -> str:
    """eTLD+1；IP / 单标签 / 无法分类时原样返回（best-effort，不猜）。"""
    h = domain_key(host)
    labels = h.split(".") if h and not is_ip(h) else []
    if len(labels) <= 2:
        return h
    for size in (3, 2):
        if len(labels) > size and ".".join(labels[-size:]) in _MULTI_LABEL_SUFFIXES:
            return ".".join(labels[-(size + 1):])
    return ".".join(labels[-2:])

def default_port(scheme: str, port: str | int | None) -> int | None:
    """端口缺省按 scheme 补默认值。"""
    if port not in (None, ""):
        try:
            return int(port)
        except (TypeError, ValueError):
            return None
    return _DEFAULT_PORTS.get((scheme or "").lower())

def normalize_url(raw: str) -> str:
    """URL 归一：scheme/host 小写，裸根去尾部斜杠；无法解析时原样返回。"""
    raw = (raw or "").strip()
    parts = urlsplit(raw) if raw else None
    if parts is None or (not parts.netloc and not parts.scheme):
        return raw
    out = urlunsplit(((parts.scheme or "").lower(), (parts.netloc or "").lower(),
                      parts.path, parts.query, parts.fragment))
    return out[:-1] if parts.path == "/" and not parts.query and out.endswith("/") else out

def parse_url_parts(raw: str) -> tuple[str, int | None, str]:
    """从 URL 抽 (domain, port, service_name)；裸 ``host:port`` 按 http 处理。"""
    raw = (raw or "").strip()
    if not raw:
        return "", None, ""
    parts = urlsplit(raw)
    scheme, host = (parts.scheme or "").lower(), (parts.hostname or "").lower()
    if not host and not scheme:
        bare = raw.split("/", 1)[0]
        head, sep, port_text = bare.partition(":")
        if sep:
            return head.lower(), default_port("http", port_text), "HTTP"
        return bare.lower(), default_port("http", None), "HTTP"
    try:
        port = parts.port
    except ValueError:
        port = None
    return host, default_port(scheme, port), scheme.upper() if scheme else ""

def _dedupe_keep_order(items: Iterable[Any], key: Callable[[Any], Any] | None = None) -> list:
    """并集去重且保持首次出现顺序（对应 ARTEX ``SELECT DISTINCT unnest``）。"""
    out: list[Any] = []
    seen: set[Any] = set()
    for item in items:
        marker = key(item) if key else item
        if marker not in seen:
            seen.add(marker)
            out.append(item)
    return out

def _canonical(value: Any) -> str:
    """稳定 JSON 串，用于给无自然键的 dict 列表判等。"""
    return json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)

def _to_int(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        raise AssetValidationError(f"需要整数值，收到 {value!r}")

def _as_list(value: Any) -> list:
    """None / 标量 / 可迭代 → list。"""
    if value is None:
        return []
    return list(value) if isinstance(value, (list, tuple, set, frozenset)) else [value]

@dataclass
class AuthItem:
    """一条凭证事实。``expires_at`` 让"还能用多久"可判，``scope_hint`` 记录生效范围
    （如 ``"仅 /api/v1 前缀"``、``"cookie: JSESSIONID"``），避免把一次登录成功当成全站可用。"""

    type: str = ""
    username: str = ""
    password: str = ""
    token: str = ""
    description: str = ""
    expires_at: float | None = None
    scope_hint: str = ""

    def key(self) -> tuple:
        """去重键：同类型同主体同凭据同范围视为同一条。"""
        return ((self.type or "").strip().lower(), (self.username or "").strip(),
                (self.password or "").strip(), (self.token or "").strip(),
                (self.scope_hint or "").strip())

    def merge_from(self, other: "AuthItem") -> list[str]:
        """同 key 合并：description 取更长的，expires_at 取更晚的。"""
        changed: list[str] = []
        if other.description and len(other.description) > len(self.description):
            self.description = other.description
            changed.append("description")
        if other.expires_at is not None and (
            self.expires_at is None or float(other.expires_at) > float(self.expires_at)
        ):
            self.expires_at = float(other.expires_at)
            changed.append("expires_at")
        return changed

    def as_dict(self) -> dict[str, Any]:
        return {f.name: getattr(self, f.name) for f in fields(self)}

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "AuthItem":
        expires = raw.get("expires_at")
        return cls(type=str(raw.get("type") or ""), username=str(raw.get("username") or ""),
                   password=str(raw.get("password") or ""), token=str(raw.get("token") or ""),
                   description=str(raw.get("description") or ""),
                   expires_at=None if expires in (None, "") else float(expires),
                   scope_hint=str(raw.get("scope_hint") or ""))

    @classmethod
    def coerce(cls, raw: Any) -> "AuthItem":
        if isinstance(raw, cls):
            return raw
        if isinstance(raw, Mapping):
            return cls.from_dict(raw)
        raise AssetValidationError(f"无法把 {type(raw).__name__} 当成 AuthItem")

@dataclass
class ParamItem:
    """接口参数事实。``sink`` 记录它进过哪类危险汇聚点（sqli / xss / ssrf / cmd / upload），
    ``precondition_ref`` 记录"要触发它得先满足什么"（如 ``"auth:admin"``、
    ``"state:cart.owner_id"``）——object 层因此从真实参数长出来，而不是凭空发明对象。"""

    location: str = ""
    name: str = ""
    value: str = ""
    sink: str = ""
    precondition_ref: str = ""

    def key(self) -> tuple:
        """去重键：同位置同参数名即同一参数（value 由后到观测更新）。"""
        return ((self.location or "").strip().lower(), (self.name or "").strip())

    def merge_from(self, other: "ParamItem") -> list[str]:
        """合并：value 后到覆盖；sink / precondition_ref 只补不清。"""
        changed: list[str] = []
        for attr in ("value", "sink", "precondition_ref"):
            new_value = getattr(other, attr)
            if new_value and new_value != getattr(self, attr):
                setattr(self, attr, new_value)
                changed.append(attr)
        return changed

    def as_dict(self) -> dict[str, Any]:
        return {f.name: getattr(self, f.name) for f in fields(self)}

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "ParamItem":
        return cls(location=str(raw.get("location") or ""), name=str(raw.get("name") or ""),
                   value=str(raw.get("value") or ""), sink=str(raw.get("sink") or ""),
                   precondition_ref=str(raw.get("precondition_ref") or ""))

    @classmethod
    def coerce(cls, raw: Any) -> "ParamItem":
        if isinstance(raw, cls):
            return raw
        if isinstance(raw, Mapping):
            return cls.from_dict(raw)
        raise AssetValidationError(f"无法把 {type(raw).__name__} 当成 ParamItem")

class AssetType(str, Enum):
    """七种真实资产类型，与 ``LAYERS`` 的七层视图对应（见 ``ASSET_TYPE_TO_LAYER``）；
    actor / object / boundary 不设类型，分别由 auth、params、company_id 推导。"""

    ROOT_DOMAIN = "root_domain"
    IP = "ip"
    SUBDOMAIN = "subdomain"
    APP = "app"
    HTTP_SERVICE = "http_service"
    OTHER_SERVICE = "other_service"
    ENDPOINT = "endpoint"

    def __str__(self) -> str:  # pragma: no cover - 仅便于日志
        return self.value

# 类型别名（接受 ARTEX 风格的 "service/http" 写法）
_TYPE_ALIASES = {
    "root": "root_domain", "rootdomain": "root_domain", "address": "ip", "host": "ip",
    "sub": "subdomain", "dns": "subdomain", "application": "app", "http": "http_service",
    "service": "http_service", "service/http": "http_service", "other": "other_service",
    "service/other": "other_service", "api": "endpoint",
}

def coerce_asset_type(value: Any) -> str:
    """任意写法 → 七种类型之一；不认识就报错而不是猜。"""
    if isinstance(value, AssetType):
        return value.value
    raw = str(value or "").strip().lower()
    if raw in {t.value for t in AssetType}:
        return raw
    if raw in _TYPE_ALIASES:
        return _TYPE_ALIASES[raw]
    raise AssetValidationError(f"未知资产类型 {value!r}，合法值：{sorted(t.value for t in AssetType)}")

@dataclass
class Asset:
    """统一资产行（对应 ARTEX ``Asset``，字段一一对齐后补 AIAS 的 5 个）。

    ``src`` 是 provenance，不是备注：``{"tool": "httpx", "attempt": 2, "task": 7,
    "node_id": 3, "summary": "...", "at": "...", "history": [...]}``——说清这条资产是哪条
    工具、第几次尝试、哪个 task/节点观测出来的；合并时只追加不覆盖。
    """

    id: int = 0
    type: str = ""
    company_id: int | None = None
    task_ids: list[int] = field(default_factory=list)
    c_segment: str = ""
    domain: str = ""
    root_domain: str = ""
    ip: str = ""
    bound_domains: list[str] = field(default_factory=list)
    port: int | None = None
    open_ports: list[dict[str, Any]] = field(default_factory=list)
    service_type: str = ""
    service_name: str = ""
    record_type: str = ""
    record_value: list[str] = field(default_factory=list)
    url: str = ""
    status_code: int | None = None
    content_length: int | None = None
    page_title: str = ""
    technologies: list[str] = field(default_factory=list)
    favicon_mmh3: str = ""
    bundle_id: str = ""
    app_name: str = ""
    category: str = ""
    app_description: str = ""
    app_icp: str = ""
    icp: str = ""
    method: str = ""
    params: list[ParamItem] = field(default_factory=list)
    auth: list[AuthItem] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)
    last_seen: str = ""
    task_source: str = ""
    task_source_summary: str = ""
    task_source_node_id: int | None = None
    matrix_cell_ids: list[int] = field(default_factory=list)
    evidence_ids: list[int] = field(default_factory=list)
    injection_points: list[dict[str, Any]] = field(default_factory=list)
    first_seen_ts: float = 0.0
    src: dict[str, Any] = field(default_factory=dict)

    def layer(self) -> str:
        """这条资产属于哪一层（boundary 是横切视图，不在类型映射里）。"""
        return ASSET_TYPE_TO_LAYER.get(self.type, "boundary")

    def natural_key(self) -> tuple:
        """自然键：同键 upsert 只合并不新增。"""
        t = self.type
        if t == AssetType.ROOT_DOMAIN.value:
            return (t, self.domain)
        if t == AssetType.IP.value:
            return (t, self.ip)
        if t == AssetType.SUBDOMAIN.value:
            return (t, self.domain, (self.record_type or "").upper())
        if t == AssetType.APP.value:
            return (t, "bundle", self.bundle_id) if self.bundle_id else (t, "name", self.app_name)
        if t == AssetType.HTTP_SERVICE.value:
            return (t, self.url)
        if t == AssetType.OTHER_SERVICE.value:
            return (t, self.domain, self.ip, self.port or 0, (self.service_name or "").lower())
        if t == AssetType.ENDPOINT.value:
            return (t, self.url, (self.method or "").upper())
        return (t, self.id)

    def ref(self) -> str:
        """人类可读引用（关系边、报告、日志共用一种写法）。"""
        if self.type == AssetType.ROOT_DOMAIN.value:
            return f"root_domain:{self.domain}"
        if self.type == AssetType.SUBDOMAIN.value:
            return f"subdomain:{self.domain}" + (f"/{self.record_type}" if self.record_type else "")
        if self.type == AssetType.IP.value:
            return f"ip:{self.ip}"
        if self.type == AssetType.HTTP_SERVICE.value:
            return f"http_service:{self.url}"
        if self.type == AssetType.OTHER_SERVICE.value:
            return f"other_service:{self.domain or self.ip}:{self.port}/{self.service_name}"
        if self.type == AssetType.APP.value:
            return f"app:{self.bundle_id or self.app_name}"
        if self.type == AssetType.ENDPOINT.value:
            return f"endpoint:{(self.method or '').upper()} {self.url}"
        return f"{self.type or 'asset'}:{self.id}"

    def host(self) -> str:
        """这条资产的主机名（host 层视角）。"""
        return self.domain or self.ip or (parse_url_parts(self.url)[0] if self.url else "")

    _SCALAR_FIELDS = (
        "domain", "root_domain", "ip", "c_segment", "service_type", "service_name",
        "record_type", "url", "page_title", "favicon_mmh3", "bundle_id", "app_name",
        "category", "app_description", "app_icp", "icp", "method", "task_source",
        "task_source_summary",
    )
    _NULLABLE_FIELDS = ("port", "status_code", "content_length", "task_source_node_id")

    def merge_from(self, other: "Asset") -> list[str]:
        """把 ``other`` 的观测并进自己，返回真变化的字段名。不是"覆盖"：标量按
        ``COALESCE``（新值非空才赢），数组做并集，params/auth 按自然键合并。"""
        changed: list[str] = []
        for name in self._SCALAR_FIELDS:
            new_value, old_value = getattr(other, name), getattr(self, name)
            if new_value and new_value != old_value:
                setattr(self, name, new_value)
                changed.append(name)
        for name in self._NULLABLE_FIELDS:
            new_value = getattr(other, name)
            if new_value is not None and new_value != getattr(self, name):
                setattr(self, name, new_value)
                changed.append(name)
        for name, key_fn in (("bound_domains", lambda d: domain_key(str(d))),
                             ("record_value", None),
                             ("technologies", lambda t: str(t).strip().lower()),
                             ("injection_points", _canonical)):
            merged = _dedupe_keep_order([*getattr(self, name), *getattr(other, name)], key_fn)
            if merged != getattr(self, name):
                setattr(self, name, merged)
                changed.append(name)
        merged_ports = self._merge_open_ports(self.open_ports, other.open_ports)
        if merged_ports != self.open_ports:
            self.open_ports = merged_ports
            changed.append("open_ports")
        for name in ("task_ids", "matrix_cell_ids", "evidence_ids"):
            merged_ids = sorted({*getattr(self, name), *getattr(other, name)})
            if merged_ids != getattr(self, name):
                setattr(self, name, merged_ids)
                changed.append(name)
        if self._merge_by_key(self.params, other.params):
            changed.append("params")
        if self._merge_by_key(self.auth, other.auth):
            changed.append("auth")
        if self._merge_extra(other.extra):
            changed.append("extra")
        if other.first_seen_ts and (
            not self.first_seen_ts or other.first_seen_ts < self.first_seen_ts
        ):
            self.first_seen_ts = float(other.first_seen_ts)
            changed.append("first_seen_ts")
        return changed

    @staticmethod
    def _merge_open_ports(old_ports: Sequence[Mapping[str, Any]],
                          new_ports: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
        """按 port 去重；同 port 保留 service 非空的那条（ARTEX DISTINCT ON 语义）。"""
        merged: dict[int, dict[str, Any]] = {}
        for entry in [*old_ports, *new_ports]:
            port = int(entry.get("port") or 0)
            if port <= 0:
                continue
            service_name = str(entry.get("service") or "")
            if port not in merged:
                merged[port] = {"port": port, "service": service_name}
            elif service_name and not merged[port]["service"]:
                merged[port]["service"] = service_name
        return [merged[p] for p in sorted(merged)]

    @staticmethod
    def _merge_by_key(current: list, incoming: Sequence[Any]) -> bool:
        """params / auth 通用合并：按 ``key()`` 去重，同键调 ``merge_from``。"""
        index = {item.key(): item for item in current}
        changed = False
        for item in incoming:
            existing = index.get(item.key())
            if existing is None:
                current.append(item)
                index[item.key()] = item
                changed = True
            elif existing.merge_from(item):
                changed = True
        return changed

    def _merge_extra(self, incoming: Mapping[str, Any]) -> bool:
        """extra 合并：``server_hosts`` 走并集，其余键直接覆盖。"""
        changed = False
        for key, value in dict(incoming or {}).items():
            if key == "server_hosts":
                merged = _dedupe_keep_order([*_as_list(self.extra.get(key)), *_as_list(value)],
                                            key=lambda h: domain_key(str(h)))
                if merged != _as_list(self.extra.get(key)):
                    self.extra[key] = merged
                    changed = True
            elif self.extra.get(key) != value:
                self.extra[key] = value
                changed = True
        return changed

    def as_dict(self) -> dict[str, Any]:
        """全字段导出（params/auth 展开成 dict，列表与 dict 深拷贝防外部改写）。"""
        out: dict[str, Any] = {}
        for f in fields(self):
            value = getattr(self, f.name)
            if f.name == "params":
                out[f.name] = [p.as_dict() for p in self.params]
            elif f.name == "auth":
                out[f.name] = [a.as_dict() for a in self.auth]
            else:
                out[f.name] = copy.deepcopy(value) if isinstance(value, (list, dict)) else value
        return out

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "Asset":
        """``as_dict`` 的逆操作；缺失字段走默认值，不抛。"""
        asset = cls()
        for f in fields(cls):
            if f.name not in raw:
                continue
            value = raw[f.name]
            if f.name == "params":
                value = [ParamItem.coerce(p) for p in _as_list(value)]
            elif f.name == "auth":
                value = [AuthItem.coerce(a) for a in _as_list(value)]
            elif f.name == "open_ports":
                value = _normalize_ports(_as_list(value))
            elif f.name in ("task_ids", "matrix_cell_ids", "evidence_ids"):
                value = [v for v in (_to_int(x) for x in _as_list(value)) if v is not None]
            elif f.name in ("port", "status_code", "content_length", "task_source_node_id",
                            "company_id"):
                value = _to_int(value)
            elif f.name == "first_seen_ts":
                value = float(value or 0.0)
            elif f.name in ("bound_domains", "record_value", "technologies"):
                value = [str(v) for v in _as_list(value)]
            elif f.name == "injection_points":
                value = [dict(p) for p in _as_list(value) if isinstance(p, Mapping)]
            elif f.name in ("extra", "src"):
                value = copy.deepcopy(dict(value or {}))
            setattr(asset, f.name, value)
        return asset

@dataclass
class Company:
    """归并后的公司（备案主体）。任意一个身份键相同即同一主体——这就是"按 ICP 或 C 段
    归并"的落地方式；不同主体之间没有键相交，因此不会串。"""

    id: int = 0
    name: str = ""
    icps: list[str] = field(default_factory=list)
    c_segments: list[str] = field(default_factory=list)
    domains: list[str] = field(default_factory=list)
    cidrs: list[str] = field(default_factory=list)
    task_ids: list[int] = field(default_factory=list)
    asset_ids: list[int] = field(default_factory=list)

    def name_key(self) -> str:
        """公司名归一（空白折叠 + 小写），用于"同名即同主体"的兜底匹配。"""
        return re.sub(r"\s+", " ", (self.name or "").strip()).lower()

    def merge_from(self, other: Mapping[str, Any]) -> list[str]:
        """并集合并，返回变化字段。"""
        changed: list[str] = []
        normalizers: dict[str, Callable[[Any], Any]] = {
            "icps": normalize_icp, "c_segments": str, "domains": domain_key, "cidrs": str}
        for attr in ("icps", "c_segments", "domains", "cidrs", "task_ids", "asset_ids"):
            incoming = _as_list(other.get(attr))
            if not incoming:
                continue
            if attr in normalizers:
                merged = _dedupe_keep_order(
                    [*getattr(self, attr), *(normalizers[attr](v) for v in incoming)])
            else:
                merged = sorted({*getattr(self, attr), *(_to_int(v) for v in incoming)} - {None})
            if merged != getattr(self, attr):
                setattr(self, attr, merged)
                changed.append(attr)
        return changed

    def as_dict(self) -> dict[str, Any]:
        return {f.name: copy.deepcopy(getattr(self, f.name)) for f in fields(self)}

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "Company":
        def ints(value: Any) -> list[int]:
            return [v for v in (_to_int(x) for x in _as_list(value)) if v is not None]

        return cls(id=_to_int(raw.get("id")) or 0, name=str(raw.get("name") or ""),
                   icps=[str(v) for v in _as_list(raw.get("icps"))],
                   c_segments=[str(v) for v in _as_list(raw.get("c_segments"))],
                   domains=[str(v) for v in _as_list(raw.get("domains"))],
                   cidrs=[str(v) for v in _as_list(raw.get("cidrs"))],
                   task_ids=ints(raw.get("task_ids")), asset_ids=ints(raw.get("asset_ids")))

@dataclass(frozen=True)
class Relation:
    """一条算出来的关系边。方向固定为**父 → 子**：root_domain → subdomain → ip →
    service → endpoint；app → server；actor → company；endpoint → object；boundary → asset。
    方向固定，测试才能断言而不是只数条数。"""

    relation: str
    layer: str
    source_ref: str
    target_ref: str
    source_id: int | None = None
    target_id: int | None = None
    evidence_ids: tuple[int, ...] = ()
    reason: str = ""

def _edge(relation: str, layer: str, source_ref: str, target_ref: str, reason: str,
          *, source_id: int | None = None, target_id: int | None = None,
          evidence: Iterable[int] = ()) -> Relation:
    """构造一条关系边（evidence 去重排序，保证同输入同输出）。"""
    return Relation(relation=relation, layer=layer, source_ref=source_ref,
                    target_ref=target_ref, source_id=source_id, target_id=target_id,
                    evidence_ids=tuple(sorted({int(e) for e in evidence})), reason=reason)

def _normalize_ports(raw_ports: Iterable[Any]) -> list[dict[str, Any]]:
    """端口观测统一成 ``{"port": int, "service": str}``；接受 ``22`` / ``(22, "ssh")`` /
    ``{"port": 22, "service": "ssh"}``（也认 ``protocol``），非法条目丢弃。"""
    out: list[dict[str, Any]] = []
    for entry in _as_list(raw_ports):
        if isinstance(entry, Mapping):
            port = _to_int(entry.get("port"))
            service_name = str(entry.get("service") or entry.get("protocol") or "")
        elif isinstance(entry, (tuple, list)) and entry:
            port = _to_int(entry[0])
            service_name = str(entry[1]) if len(entry) > 1 else ""
        else:
            port, service_name = _to_int(entry), ""
        if port is not None and 0 < int(port) <= 65535:
            out.append({"port": int(port), "service": service_name})
    return Asset._merge_open_ports([], out)

_UPSERT_KEYS: dict[str, tuple[str, ...]] = {
    "root_domain": ("domain", "icp", "task_id", "src", "company_id"),
    "ip": ("ip", "bound_domains", "open_ports", "task_id", "src", "company_id"),
    "subdomain": ("domain", "record_type", "record_value", "icp", "task_id", "src", "company_id"),
    "app": ("name", "bundle_id", "category", "description", "icp", "company_id", "task_id",
            "src", "server_hosts"),
    "http_service": ("url", "technologies", "status_code", "content_length", "page_title",
                     "favicon_mmh3", "auth", "ip", "task_id", "src", "company_id"),
    "other_service": ("domain", "ip", "port", "service_name", "auth", "icp", "task_id", "src",
                      "company_id"),
    "endpoint": ("url", "method", "params", "ip", "task_id", "src", "company_id"),
}
_UPSERT_METHODS = {
    "root_domain": "upsert_root_domain", "ip": "upsert_ip", "subdomain": "upsert_subdomain",
    "app": "upsert_app", "http_service": "upsert_http_service",
    "other_service": "upsert_other_service", "endpoint": "upsert_endpoint",
}

class AssetGraph:
    """纯内存资产图：真存储、真合并、真关系（零网络、零数据库）。

    不变量：``len(self) == len(self._assets) == len(self._by_key)``；同自然键第二次 upsert
    不新增资产只合并；已归属资产必有 ``src["company"]``（source + value）可审；关系现算
    不缓存——删资产不留悬空边，改归属立刻反映到下一次 ``build_relations``。
    """

    def __init__(self, *, clock: Callable[[], float] | None = None) -> None:
        self._assets: dict[int, Asset] = {}
        self._by_key: dict[tuple, int] = {}
        self._companies: dict[int, Company] = {}
        self._company_idx: dict[tuple[str, str], int] = {}
        self._next_asset_id = 1
        self._next_company_id = 1
        self._mutations = 0
        self._clock = clock or time.time
        # 可选持久化钩子：只在图真的变更后调用，回调失败不反向破坏写操作。
        self._on_change: Callable[["AssetGraph"], None] | None = None

    def set_on_change(self, callback: Callable[["AssetGraph"], None] | None) -> None:
        self._on_change = callback

    def _touch(self, delta: int = 1) -> None:
        delta = int(delta)
        if delta <= 0:
            return
        self._mutations += delta
        callback = self._on_change
        if callback is None:
            return
        try:
            callback(self)
        except Exception:  # noqa: BLE001 - 持久化旁路不能拖垮资产写
            logger.exception("asset graph change callback failed")

    def __len__(self) -> int:
        return len(self._assets)

    def __iter__(self) -> Iterator[Asset]:
        return (self._assets[aid] for aid in sorted(self._assets))

    def _now(self) -> float:
        return float(self._clock())

    def _stamp(self, now: float | None = None) -> str:
        """UTC、秒精度、带 Z 的时间戳，跨平台可比。"""
        ts = self._now() if now is None else now
        return (datetime.fromtimestamp(ts, tz=timezone.utc).replace(microsecond=0)
                .isoformat().replace("+00:00", "Z"))

    def _new_asset_id(self) -> int:
        self._next_asset_id += 1
        return self._next_asset_id - 1

    def _new_company_id(self) -> int:
        self._next_company_id += 1
        return self._next_company_id - 1

    def upsert_company(self, name: str, *, icp: str = "", c_segment: str = "",
                       domains: Sequence[str] = (), cidrs: Sequence[str] = (),
                       task_id: int | None = None) -> int:
        """登记/归并公司：任一身份键命中已有公司即并入，否则新建。

        身份键 = ICP（归一后精确）/ C 段 / 域名范围 / CIDR / 公司名——这就是"按 ICP 备案
        号或 C 段归并"：同一主体的多条观测不会分裂成多家公司。
        """
        norm_name = re.sub(r"\s+", " ", str(name or "").strip())
        payload = {
            "icps": [normalize_icp(v) for v in _as_list(icp) if normalize_icp(v)],
            "c_segments": [str(v).strip() for v in _as_list(c_segment) if str(v).strip()],
            "domains": [domain_key(v) for v in _as_list(domains) if domain_key(v)],
            "cidrs": [str(v).strip() for v in _as_list(cidrs) if str(v).strip()],
            "task_ids": [task_id] if task_id is not None else [],
        }
        keys = [("icp", v) for v in payload["icps"]]
        keys += [("cseg", v) for v in payload["c_segments"]]
        keys += [("domain", v) for v in payload["domains"]]
        keys += [("cidr", v) for v in payload["cidrs"]]
        if norm_name:
            keys.append(("name", norm_name.lower()))
        target = next((self._company_idx[k] for k in keys if k in self._company_idx), None)
        if target is None:
            target = self._new_company_id()
            self._companies[target] = Company(id=target, name=norm_name or f"company-{target}")
        company = self._companies[target]
        company.name = company.name or norm_name
        company.merge_from(payload)
        self._reindex_company(company)
        self._touch()
        return target

    def _reindex_company(self, company: Company) -> None:
        for kind, values in (("icp", company.icps), ("cseg", company.c_segments),
                             ("domain", company.domains), ("cidr", company.cidrs)):
            for value in values:
                self._company_idx[(kind, value)] = company.id
        if company.name:
            self._company_idx[("name", company.name_key())] = company.id

    def _company_by_domain(self, root_domain: str) -> int | None:
        """域名范围匹配：从最具体后缀往上走，命中即返回（最长匹配优先）。"""
        labels = domain_key(root_domain).split(".") if domain_key(root_domain) else []
        for i in range(len(labels)):
            cid = self._company_idx.get(("domain", ".".join(labels[i:])))
            if cid is not None:
                return cid
        return None

    def _company_by_ip(self, ip_str: str) -> tuple[int | None, str]:
        """网络归属：先最长掩码 CIDR，再退到同 C 段；返回 (company_id, 来源)。"""
        if not ip_str or not is_ip(ip_str):
            return None, ""
        best: tuple[int, int] | None = None
        for company in self._companies.values():
            for cidr in company.cidrs:
                if not cidr_contains(cidr, ip_str):
                    continue
                try:
                    masklen = ipaddress.ip_network(cidr, strict=False).prefixlen
                except ValueError:
                    continue
                if best is None or masklen > best[0]:
                    best = (masklen, company.id)
        if best is not None:
            return best[1], "network"
        cseg = calc_c_segment(ip_str)
        cid = self._company_idx.get(("cseg", cseg)) if cseg else None
        return (cid, "c_segment") if cid is not None else (None, "")

    def _explain(self, root_domain: str, ip: str, icp: str,
                 explicit_id: int | None = None) -> dict[str, Any]:
        """归属解析：返回 company_id + 依据（显式 > 域名 > 网络 > ICP > C 段）。"""
        if explicit_id is not None and explicit_id in self._companies:
            return {"company_id": explicit_id, "source": "explicit", "value": str(explicit_id)}
        cid = self._company_by_domain(root_domain) if root_domain else None
        if cid is not None:
            return {"company_id": cid, "source": "domain", "value": domain_key(root_domain)}
        if ip:
            cid, source = self._company_by_ip(ip)
            if cid is not None:
                return {"company_id": cid, "source": source, "value": str(ip).strip()}
        norm = normalize_icp(icp)
        cid = self._company_idx.get(("icp", norm)) if norm else None
        if cid is not None:
            return {"company_id": cid, "source": "icp", "value": norm}
        cseg = calc_c_segment(ip) if ip else ""
        cid = self._company_idx.get(("cseg", cseg)) if cseg else None
        if cid is not None:
            return {"company_id": cid, "source": "c_segment", "value": cseg}
        return {"company_id": None, "source": "none", "value": ""}

    def resolve_company(self, root_domain: str = "", ip: str = "", icp: str = "",
                        *, explicit_id: int | None = None) -> int | None:
        """解析公司归属（纯查询，不写图）；``None`` 表示"确实不知道"，绝不猜。"""
        return self._explain(root_domain, ip, icp, explicit_id)["company_id"]

    def _apply_attribution(self, asset: Asset, *, icp: str = "",
                           explicit: int | None = None) -> int | None:
        """把归属写进资产并把依据记到 ``src["company"]``；只在依据更强时才改写。"""
        info = self._explain(asset.root_domain or asset.domain, asset.ip,
                             icp or asset.icp or asset.app_icp, explicit)
        target, source = info["company_id"], info["source"]
        if target is None or source == "none":
            return asset.company_id
        current = str((asset.src.get("company") or {}).get("source") or "none")
        if asset.company_id is not None and (
            ATTRIBUTION_PRECEDENCE.get(source, 0) <= ATTRIBUTION_PRECEDENCE.get(current, 0)
        ):
            return asset.company_id
        previous, asset.company_id = asset.company_id, int(target)
        asset.src["company"] = {"source": source, "value": info["value"], "company_id": int(target)}
        if int(target) not in self._companies:  # 显式指定但未登记：补壳，保证边界边不悬空
            self._companies[int(target)] = Company(id=int(target), name=f"company-{int(target)}")
            self._next_company_id = max(self._next_company_id, int(target) + 1)
        if previous is not None and previous != asset.company_id:
            old = self._companies.get(previous)
            if old is not None:
                old.asset_ids = [i for i in old.asset_ids if i != asset.id]
        company = self._companies[asset.company_id]
        company.asset_ids = sorted({*company.asset_ids, asset.id})
        return asset.company_id

    def _apply_src(self, asset: Asset, src: Mapping[str, Any] | None,
                   task_id: int | None) -> None:
        """写 provenance：最近观测进平铺字段，全部观测追加进 history（上限 50）。"""
        payload = {k: v for k, v in dict(src or {}).items() if k != "history"}
        if task_id is not None:
            payload.setdefault("task", int(task_id))
        if not payload:
            return
        history = list(asset.src.get("history") or [])
        history.append({"at": self._stamp(), **payload})
        asset.src.update(payload)
        asset.src["history"] = history[-50:]
        tool = payload.get("tool") or payload.get("source") or ""
        if tool:
            asset.task_source = str(tool)
            asset.task_source_summary = str(payload.get("summary") or (
                f"{tool}@attempt{payload.get('attempt', '-')}#task{payload.get('task', '-')}"))
        node = payload.get("node_id", payload.get("node"))
        if node is not None:
            asset.task_source_node_id = _to_int(node)

    def _attach_task(self, asset: Asset, task_id: int | None) -> None:
        if task_id is not None and int(task_id) not in asset.task_ids:
            asset.task_ids = sorted({*asset.task_ids, int(task_id)})

    def _register(self, asset: Asset, *, task_id: int | None = None,
                  src: Mapping[str, Any] | None = None, icp: str = "",
                  company_id: int | None = None) -> int:
        """把一条观测并入图：同自然键合并不新增，新键分配 id 并落库。"""
        asset.type = coerce_asset_type(asset.type)
        now = self._now()
        asset.first_seen_ts = asset.first_seen_ts or now
        asset.last_seen = self._stamp(now)
        self._apply_src(asset, src, task_id)
        self._attach_task(asset, task_id)
        existing_id = self._by_key.get(asset.natural_key())
        if existing_id is None:
            asset.id = self._new_asset_id()
            self._assets[asset.id] = asset
            self._by_key[asset.natural_key()] = asset.id
            self._apply_attribution(asset, icp=icp, explicit=company_id)
            self._touch()
            return asset.id
        existing = self._assets[existing_id]
        src_snapshot, first_seen = copy.deepcopy(existing.src), existing.first_seen_ts
        existing.merge_from(asset)  # 只合并业务字段：id/src/last_seen/first_seen 由本层裁决
        existing.src = src_snapshot
        existing.first_seen_ts = min(first_seen or asset.first_seen_ts, asset.first_seen_ts)
        existing.last_seen = self._stamp(now)
        self._apply_src(existing, src, task_id)
        self._attach_task(existing, task_id)
        self._apply_attribution(existing, icp=icp, explicit=company_id)
        self._touch()
        return existing_id

    def upsert_root_domain(self, domain: str, *, icp: str = "", task_id: int | None = None,
                           src: Mapping[str, Any] | None = None,
                           company_id: int | None = None) -> int:
        """root_domain 资产：host 层顶点，公司归属的第一锚点。"""
        key = domain_key(domain)
        if not key:
            raise AssetValidationError("domain is required")
        asset = Asset(type=AssetType.ROOT_DOMAIN.value, domain=key, root_domain=key,
                      icp=str(icp or ""))
        return self._register(asset, task_id=task_id, src=src, icp=icp, company_id=company_id)

    def upsert_ip(self, ip: str, *, bound_domains: Sequence[str] = (),
                  open_ports: Iterable[Any] = (), task_id: int | None = None,
                  src: Mapping[str, Any] | None = None,
                  company_id: int | None = None) -> int:
        """ip 资产：地址 + C 段 + 开放端口 + 反绑域名（host 层的物理落点）。"""
        if not ip:
            raise AssetValidationError("ip is required")
        validate_ip(ip)
        ip_str = str(ip).strip()
        domains = _dedupe_keep_order([domain_key(d) for d in _as_list(bound_domains) if d])
        asset = Asset(type=AssetType.IP.value, ip=ip_str, c_segment=calc_c_segment(ip_str),
                      bound_domains=domains,
                      open_ports=_normalize_ports(open_ports))
        return self._register(asset, task_id=task_id, src=src, company_id=company_id)

    def upsert_subdomain(self, domain: str, *, record_type: str = "",
                         record_value: Sequence[str] = (), icp: str = "",
                         task_id: int | None = None, src: Mapping[str, Any] | None = None,
                         company_id: int | None = None) -> int:
        """subdomain 资产：DNS 记录；A/AAAA 回填 ip 并连带建 IP 资产与反绑。"""
        key = domain_key(domain)
        if not key:
            raise AssetValidationError("domain is required")
        root = root_domain_of(key) or key
        rt = str(record_type or "").strip().upper()
        values = [str(v).strip() for v in _as_list(record_value) if str(v).strip()]
        self.upsert_root_domain(root, task_id=task_id, src=src)
        ip_str = ""
        if rt in ("A", "AAAA"):
            candidates = [p.strip() for v in values for p in str(v).split(",")]
            for candidate in _dedupe_keep_order([c for c in candidates if c and is_ip(c)]):
                ip_str = ip_str or candidate
                self.upsert_ip(candidate, bound_domains=[key], task_id=task_id, src=src)
        asset = Asset(type=AssetType.SUBDOMAIN.value, domain=key, root_domain=root,
                      record_type=rt, record_value=values, ip=ip_str,
                      c_segment=calc_c_segment(ip_str), icp=str(icp or ""))
        return self._register(asset, task_id=task_id, src=src, icp=icp, company_id=company_id)

    def upsert_app(self, name: str, *, bundle_id: str = "", category: str = "",
                   description: str = "", icp: str = "", company_id: int | None = None,
                   task_id: int | None = None, src: Mapping[str, Any] | None = None,
                   server_hosts: Sequence[str] = ()) -> int:
        """app 资产：有 bundle_id 按 bundle_id 去重，否则按 app_name。"""
        app_name = str(name or "").strip()
        if not app_name:
            raise AssetValidationError("app name is required")
        hosts = [domain_key(h) for h in _as_list(server_hosts) if domain_key(h)]
        asset = Asset(type=AssetType.APP.value, app_name=app_name, bundle_id=str(bundle_id or ""),
                      category=str(category or ""), app_description=str(description or ""),
                      app_icp=str(icp or ""), icp=str(icp or ""),
                      extra={"server_hosts": _dedupe_keep_order(hosts)} if hosts else {})
        return self._register(asset, task_id=task_id, src=src, icp=icp, company_id=company_id)

    def upsert_http_service(self, url: str, *, technologies: Sequence[str] = (),
                            status_code: int | None = None, content_length: int | None = None,
                            page_title: str = "", favicon_mmh3: str = "",
                            auth: Sequence[Any] = (), ip: str = "", task_id: int | None = None,
                            src: Mapping[str, Any] | None = None,
                            company_id: int | None = None) -> int:
        """http_service 资产：URL 即身份，host/port/service_name 全从 URL 抽出。"""
        if not str(url or "").strip():
            raise AssetValidationError("url is required")
        validate_ip(ip)
        norm = normalize_url(url)
        domain, port, service_name = parse_url_parts(norm)
        root = root_domain_of(domain) if domain and not is_ip(domain) else domain
        ip_str = str(ip or "").strip()
        asset = Asset(type=AssetType.HTTP_SERVICE.value, url=norm, service_type="http",
                      service_name=service_name, domain=domain, root_domain=root or domain,
                      port=port, ip=ip_str, c_segment=calc_c_segment(ip_str),
                      status_code=_to_int(status_code), content_length=_to_int(content_length),
                      page_title=str(page_title or ""), favicon_mmh3=str(favicon_mmh3 or ""),
                      technologies=[str(t) for t in _as_list(technologies) if str(t).strip()],
                      auth=[AuthItem.coerce(a) for a in _as_list(auth)])
        aid = self._register(asset, task_id=task_id, src=src, company_id=company_id)
        self._link_host_assets(domain, root, task_id=task_id, src=src)
        if ip_str:
            self.upsert_ip(ip_str, bound_domains=[domain] if domain else [],
                           open_ports=[{"port": port, "service": service_name}] if port else [],
                           task_id=task_id, src=src)
        return aid

    def upsert_other_service(self, *, domain: str = "", ip: str = "", port: int | None = None,
                             service_name: str = "", auth: Sequence[Any] = (), icp: str = "",
                             task_id: int | None = None, src: Mapping[str, Any] | None = None,
                             company_id: int | None = None) -> int:
        """other_service 资产：非 HTTP 服务。service_name 归一成小写，否则 "SSH" 与 "ssh"
        会被去重键拆成两条，同一台机器的同一个服务变成两次"新发现"。"""
        dom, ip_str = domain_key(domain), str(ip or "").strip()
        if not dom and not ip_str:
            raise AssetValidationError("domain or ip is required")
        validate_ip(ip_str)
        if port in (None, "", 0):
            raise AssetValidationError("port is required")
        port_int = int(port)
        if not 0 < port_int <= 65535:
            raise AssetValidationError(f"port 越界：{port_int}")
        name = str(service_name or "").strip().lower()
        if not name:
            raise AssetValidationError("service_name is required")
        root = root_domain_of(dom) if dom else ""
        asset = Asset(type=AssetType.OTHER_SERVICE.value, service_type="other",
                      service_name=name, domain=dom, root_domain=root, ip=ip_str,
                      port=port_int, c_segment=calc_c_segment(ip_str), icp=str(icp or ""),
                      auth=[AuthItem.coerce(a) for a in _as_list(auth)])
        aid = self._register(asset, task_id=task_id, src=src, icp=icp, company_id=company_id)
        if ip_str:
            self.upsert_ip(ip_str, bound_domains=[dom] if dom else [],
                           open_ports=[{"port": port_int, "service": name}],
                           task_id=task_id, src=src)
        self._link_host_assets(dom, root, task_id=task_id, src=src)
        return aid

    def upsert_endpoint(self, url: str, method: str, *, params: Sequence[Any] = (),
                        ip: str = "", task_id: int | None = None,
                        src: Mapping[str, Any] | None = None,
                        company_id: int | None = None) -> int:
        """endpoint 资产：(url, method) 即身份，params 挂 sink 与前置条件引用。"""
        if not str(url or "").strip():
            raise AssetValidationError("url is required")
        verb = str(method or "").strip().upper()
        if not verb:
            raise AssetValidationError("method is required")
        validate_ip(ip)
        norm = normalize_url(url)
        domain, port, _ = parse_url_parts(norm)
        root = root_domain_of(domain) if domain and not is_ip(domain) else domain
        ip_str = str(ip or "").strip()
        asset = Asset(type=AssetType.ENDPOINT.value, url=norm, method=verb, domain=domain,
                      root_domain=root or domain, port=port, ip=ip_str,
                      c_segment=calc_c_segment(ip_str),
                      params=[ParamItem.coerce(p) for p in _as_list(params)])
        aid = self._register(asset, task_id=task_id, src=src, company_id=company_id)
        self._link_host_assets(domain, root, task_id=task_id, src=src)
        if ip_str:
            self.upsert_ip(ip_str, task_id=task_id, src=src)
        return aid

    def _link_host_assets(self, domain: str, root_domain: str, *,
                          task_id: int | None = None,
                          src: Mapping[str, Any] | None = None) -> None:
        """服务的宿主也要成为资产（根域必有、真子域也补一条，已有的不重复建），否则
        root_domain / subdomain 两种类型永远空着，任务范围没有 host 层锚点可挂。"""
        if root_domain:
            self.upsert_root_domain(root_domain, task_id=task_id, src=src)
        known = {a.domain for a in self.by_type(AssetType.SUBDOMAIN)}
        if domain and domain != root_domain and not is_ip(domain) and domain not in known:
            self.upsert_subdomain(domain, task_id=task_id, src=src)

    def upsert_many(self, items: Iterable[Mapping[str, Any]]) -> list[int]:
        """按 ``type`` 分发批量写，返回与入参同序的 asset_id；未在 schema 里的键进
        ``extra``，不静默丢弃——工具多给的字段往往是下一步的线索。"""
        ids: list[int] = []
        for item in items:
            if not isinstance(item, Mapping):
                raise AssetValidationError(
                    f"upsert_many 需要 dict 条目，收到 {type(item).__name__}")
            typ = coerce_asset_type(item.get("type"))
            allowed = _UPSERT_KEYS[typ]
            aid = getattr(self, _UPSERT_METHODS[typ])(**{k: item[k] for k in allowed if k in item})
            leftovers = {k: v for k, v in item.items()
                         if k not in allowed and k not in ("type", "extra")}
            if isinstance(item.get("extra"), Mapping):
                leftovers.update(item["extra"])
            if leftovers:
                asset = self._assets[aid]
                if asset._merge_extra(leftovers):
                    asset.last_seen = self._stamp()
                    self._touch()
            ids.append(aid)
        return ids

    def attach_evidence(self, asset_id: int, *, evidence_ids: Sequence[int] = (),
                        matrix_cell_ids: Sequence[int] = (),
                        injection_points: Sequence[Mapping[str, Any]] = ()) -> int:
        """挂证据 / 矩阵 cell / 注入点，返回当前证据条数。这三组是 AIAS 相对 ARTEX 的增补：
        报告要能说"这条资产由哪条证据支撑、在矩阵哪一格、实测进过哪些注入点"。"""
        asset = self._assets.get(int(asset_id))
        if asset is None:
            raise AssetValidationError(f"asset {asset_id} 不存在")
        asset.evidence_ids = sorted({*asset.evidence_ids, *(int(v) for v in evidence_ids)})
        asset.matrix_cell_ids = sorted({*asset.matrix_cell_ids, *(int(v) for v in matrix_cell_ids)})
        if injection_points:
            asset.injection_points = _dedupe_keep_order(
                [*asset.injection_points, *[dict(p) for p in injection_points]], key=_canonical)
        asset.last_seen = self._stamp()
        self._touch()
        return len(asset.evidence_ids)

    def _drop(self, asset_id: int) -> bool:
        asset = self._assets.pop(int(asset_id), None)
        if asset is None:
            return False
        self._by_key.pop(asset.natural_key(), None)
        company = self._companies.get(asset.company_id) if asset.company_id else None
        if company is not None:
            company.asset_ids = [i for i in company.asset_ids if i != asset.id]
        return True

    def delete_by_task(self, task_id: int) -> int:
        """删任务：独占即删，与他人共享的只摘链；返回被删除的资产数。共享资产只摘
        task_id 不计入删除数——删一个任务不能带走别的任务还在用的资产。"""
        tid, removed = int(task_id), 0
        for aid in list(self._assets):
            asset = self._assets[aid]
            if tid not in asset.task_ids:
                continue
            if len(asset.task_ids) == 1:
                self._drop(aid)
                removed += 1
            else:
                asset.task_ids = [t for t in asset.task_ids if t != tid]
        for company in self._companies.values():
            if tid in company.task_ids:
                company.task_ids = [t for t in company.task_ids if t != tid]
        self._touch(int(bool(removed)))
        return removed

    def delete_by_company(self, company_id: int) -> int:
        """删公司名下所有资产（公司记录本身保留，范围还在）。"""
        cid = int(company_id)
        doomed = [aid for aid, a in self._assets.items() if a.company_id == cid]
        for aid in doomed:
            self._drop(aid)
        company = self._companies.get(cid)
        if company is not None:
            company.asset_ids = []
        self._touch(int(bool(doomed)))
        return len(doomed)

    def delete_by_host(self, host: str) -> dict[str, int]:
        """按主机删：domain / root_domain / ip 精确命中，返回按类型分组的删除数。传根域会连
        它的子域与子域上的服务一起带走（它们带 root_domain）；传子域或 IP 只删自己。"""
        h = domain_key(host)
        if not h:
            raise AssetValidationError("host is required")
        counts: dict[str, int] = {}
        doomed = [aid for aid, a in self._assets.items()
                  if a.domain == h or a.root_domain == h or a.ip == h]
        for aid in doomed:
            typ = self._assets[aid].type
            counts[typ] = counts.get(typ, 0) + 1
            self._drop(aid)
        self._touch(int(bool(doomed)))
        return counts

    def delete_by_ids(self, ids: Sequence[int]) -> int:
        """按 id 硬删，返回真正删掉的条数（不存在的 id 静默跳过）。"""
        removed = sum(1 for aid in _dedupe_keep_order([int(i) for i in _as_list(ids)])
                      if self._drop(aid))
        self._touch(int(bool(removed)))
        return removed

    def build_relations(self) -> list[Relation]:
        """算出全图关系边，方向固定为父 → 子（见 ``Relation``）。链路 root_domain →
        subdomain → ip → service → endpoint；app → server；actor → company；endpoint →
        object；boundary → asset。边永远现算：资产删了、归属改了，下一次就是新的真相。
        """
        subs, endpoints = self.by_type(AssetType.SUBDOMAIN), self.by_type(AssetType.ENDPOINT)
        http_services = self.by_type(AssetType.HTTP_SERVICE)
        services = [*http_services, *self.by_type(AssetType.OTHER_SERVICE)]
        root_by_domain = {a.domain: a for a in self.by_type(AssetType.ROOT_DOMAIN)}
        ip_by_addr = {a.ip: a for a in self.by_type(AssetType.IP)}
        edges: list[Relation] = []

        for sub in subs:  # host 层：root_domain → subdomain
            parent = root_by_domain.get(sub.root_domain)
            if parent is not None:
                edges.append(_edge(
                    "root_domain_subdomain", "host", parent.ref(), sub.ref(),
                    f"{sub.domain} 的注册域是 {sub.root_domain}", source_id=parent.id,
                    target_id=sub.id, evidence=(*parent.evidence_ids, *sub.evidence_ids)))
        for sub in subs:  # host 层：subdomain → ip（记录值 + 回填 ip）
            for value in _dedupe_keep_order([sub.ip, *sub.record_value]):
                target = ip_by_addr.get(str(value).strip())
                if not is_ip(str(value)) or target is None:
                    continue
                edges.append(_edge(
                    "subdomain_ip", "host", sub.ref(), target.ref(),
                    f"{sub.domain} 解析到 {target.ip}", source_id=sub.id, target_id=target.id,
                    evidence=(*sub.evidence_ids, *target.evidence_ids)))
        for svc in services:  # service 层：ip → service
            target = ip_by_addr.get(svc.ip) if svc.ip else None
            if target is not None:
                edges.append(_edge(
                    "ip_service", "service", target.ref(), svc.ref(),
                    f"{svc.service_name or svc.service_type} 跑在 {target.ip}:{svc.port}",
                    source_id=target.id, target_id=svc.id,
                    evidence=(*target.evidence_ids, *svc.evidence_ids)))
        for svc in http_services:  # service 层：http_service → endpoint（同 host 同端口）
            for ep in endpoints:
                if ep.domain == svc.domain and ep.port == svc.port:
                    edges.append(_edge(
                        "service_endpoint", "service", svc.ref(), ep.ref(),
                        f"{(ep.method or '').upper()} {ep.url} 落在 {svc.url}",
                        source_id=svc.id, target_id=ep.id,
                        evidence=(*svc.evidence_ids, *ep.evidence_ids)))
        for app in self.by_type(AssetType.APP):  # app 层：app → server
            for host in _as_list(app.extra.get("server_hosts")):
                h = domain_key(str(host))
                for svc in http_services:
                    if h and h in (svc.domain, svc.root_domain, svc.host()):
                        edges.append(_edge(
                            "app_server", "app", app.ref(), svc.ref(),
                            f"{app.bundle_id or app.app_name} 的服务端包含 {h}",
                            source_id=app.id, target_id=svc.id,
                            evidence=(*app.evidence_ids, *svc.evidence_ids)))
        for asset in self.iter_assets():  # actor 层：actor → company
            if asset.company_id is None:
                continue
            for auth in asset.auth:
                label = auth.username or auth.token or auth.type or "anonymous"
                edges.append(_edge(
                    "actor_company", "actor",
                    f"actor:{asset.host() or asset.ref()}|{auth.type or 'cred'}:{label}",
                    f"company:{asset.company_id}",
                    f"凭证 {auth.type or 'cred'}:{label} 归属于主体 {asset.company_id}",
                    source_id=asset.id, evidence=asset.evidence_ids))
        for ep in endpoints:  # object 层：endpoint → object
            seen: set[str] = set()
            for param in ep.params:
                obj = param.precondition_ref or (
                    f"sink:{param.sink}:{param.name}" if param.sink else "")
                if obj and obj not in seen:
                    seen.add(obj)
                    edges.append(_edge(
                        "endpoint_object", "object", ep.ref(), f"object:{obj}",
                        f"{param.location or 'param'}.{param.name} 进 {param.sink or 'sink'}，"
                        f"前置 {param.precondition_ref or '无'}",
                        source_id=ep.id, evidence=ep.evidence_ids))
        for asset in self.iter_assets():  # boundary 层：company → asset
            if asset.company_id is None:
                continue
            source = str((asset.src.get("company") or {}).get("source") or "unknown")
            edges.append(_edge(
                "boundary_asset", "boundary", f"company:{asset.company_id}", asset.ref(),
                f"{asset.ref()} 由 {source} 归并进 company:{asset.company_id}",
                target_id=asset.id, evidence=asset.evidence_ids))

        unique: dict[tuple, Relation] = {}
        for edge in edges:
            unique.setdefault(
                (edge.relation, edge.source_ref, edge.target_ref, edge.source_id, edge.target_id),
                edge)
        return [unique[k] for k in sorted(unique)]

    def get(self, asset_id: int) -> Asset | None:
        """按 id 取资产（不存在返回 None，不抛）。"""
        return self._assets.get(int(asset_id))

    def iter_assets(self) -> list[Asset]:
        """按 id 升序返回全部资产（稳定顺序，方便 diff 与断言）。"""
        return [self._assets[aid] for aid in sorted(self._assets)]

    def by_type(self, asset_type: Any) -> list[Asset]:
        """按类型取资产（接受 AssetType 或字符串/别名）。"""
        typ = coerce_asset_type(asset_type)
        return [a for a in self.iter_assets() if a.type == typ]

    def to_dict(self) -> dict[str, Any]:
        """整图导出（资产 + 公司 + id 水位），可 JSON 化、可跨进程传。"""
        return {"version": 1, "next_asset_id": self._next_asset_id,
                "next_company_id": self._next_company_id, "mutations": self._mutations,
                "assets": [asset.as_dict() for asset in self.iter_assets()],
                "companies": [c.as_dict() for c in self._companies.values()]}

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "AssetGraph":
        """从 ``to_dict`` 的结果重建整图（含自然键索引与公司索引）。"""
        graph = cls()
        for raw in payload.get("assets") or []:
            asset = Asset.from_dict(raw)
            asset.id = asset.id or graph._new_asset_id()
            graph._assets[asset.id] = asset
            graph._by_key[asset.natural_key()] = asset.id
            graph._next_asset_id = max(graph._next_asset_id, asset.id + 1)
        for raw in payload.get("companies") or []:
            company = Company.from_dict(raw)
            company.id = company.id or graph._new_company_id()
            graph._companies[company.id] = company
            graph._next_company_id = max(graph._next_company_id, company.id + 1)
            graph._reindex_company(company)
        graph._next_asset_id = max(int(payload.get("next_asset_id") or 1), graph._next_asset_id)
        graph._next_company_id = max(int(payload.get("next_company_id") or 1),
                                     graph._next_company_id)
        graph._mutations = int(payload.get("mutations") or 0)
        return graph


# =====================================================================================
# 矩阵账本桥接（S5-02 · 仅追加，不改上文任何语义）
# =====================================================================================
# 矩阵是"账本不是执行器"：资产图回答"有什么"，账本回答"还剩什么没看"。
# 四个 cell 状态与预算上限以字面量写在这里，grep / 评审 / 门禁一次看全：
#   MATRIX_CELL_STATES = ("queued", "done", "blocked", "abandoned")
#   MATRIX_BUDGET_FRACTION = 0.2   # = intent 预算的 20%，见 attack_matrix.matrix_budget
# 判定入口是 attack_matrix.cell_eligible：缺 host/port/param/identity 的资产不生成 cell，
# 所以没有资产就没有 cell，矩阵不盲扫。

from .attack_matrix import (  # noqa: E402 - 放末尾：避免与上文类型定义互相牵扯
    CellState as MatrixCellState, MatrixCell, MatrixLedger, cell_eligible,
    fallback_budget, generate_cells, matrix_budget,
)

MATRIX_CELL_STATES: tuple[str, ...] = ("queued", "done", "blocked", "abandoned")
MATRIX_BUDGET_FRACTION: float = 0.2
MATRIX_CELL_ID_FIELD: str = "matrix_cell_ids"

# 字面量与实现同源：改一边另一边立刻炸，而不是悄悄分叉
assert set(MATRIX_CELL_STATES) == {s.value for s in MatrixCellState}
assert MATRIX_BUDGET_FRACTION == 0.2, "矩阵预算上限是 intent 预算的 20%"
assert hasattr(MatrixLedger, "next_cell") and hasattr(MatrixLedger, "frontier_empty")
assert callable(cell_eligible) and callable(matrix_budget) and callable(fallback_budget)


class MatrixBridge:
    """把 ``AssetGraph`` 的资产喂给 ``MatrixLedger``，并把 cell_id 写回资产。

    只读资产事实（host/port/params/auth…），不生成"以后也许会有"的 cell；预算 =
    ``matrix_budget(intent_budget)``（20%），拿不到就用 ``fallback_budget()`` 兜底；
    cell_id 写回 ``asset.matrix_cell_ids``，跨进程靠 ``AssetGraph.to_dict()`` 带走。
    """

    def __init__(self, graph: "AssetGraph", *, ledger: MatrixLedger | None = None,
                 intent_budget: float | None = None) -> None:
        self.graph = graph
        self.intent_budget = intent_budget
        total = (matrix_budget(intent_budget) if intent_budget is not None
                 else fallback_budget())
        self.ledger = ledger if ledger is not None else MatrixLedger(budget=total)
        self.sync()  # 建桥即喂一遍：cell 立刻生成并写回 matrix_cell_ids（之后只增量）

    @property
    def budget(self) -> float:
        """本桥接实际用的矩阵预算（20% 或兜底，账本里有明文）。"""
        return self.ledger.budget_total

    def sync(self, assets: Sequence[Asset] | None = None) -> list[MatrixCell]:
        """按资产生成新 cell 并写回 ``matrix_cell_ids``；返回本次真正新增的 cell。"""
        pool = list(assets) if assets is not None else self.graph.iter_assets()
        by_ref = {asset.ref(): asset for asset in self.graph.iter_assets()}
        fresh = self.ledger.add_cells(generate_cells(pool, budget=self.ledger.remaining))
        for cell in fresh:
            asset = by_ref.get(cell.asset_ref)
            if asset is not None:
                asset.matrix_cell_ids = sorted({*asset.matrix_cell_ids, cell.cell_id})
        return fresh

    def next_cell(self) -> MatrixCell | None:
        """前沿出队（账本记账，执行在别处）；预算耗尽返回 None，不造一个假 done。"""
        return self.ledger.next_cell()

    def eligible(self, asset: Asset, kind: str) -> tuple[bool, str]:
        """转调 ``cell_eligible``：这条资产够不够养这个族的 cell。"""
        return cell_eligible(asset, kind)

    def state_counts(self) -> dict[str, int]:
        return self.ledger.counts()

    def cells_for(self, asset: Asset) -> list[int]:
        """这条资产名下的 cell_id（与资产上的 ``matrix_cell_ids`` 同源）。"""
        return self.ledger.cell_ids_for(asset.ref())


def assets_to_ledger(graph: "AssetGraph", *, intent_budget: float | None = None,
                     budget: float | None = None) -> MatrixLedger:
    """便捷函数：资产图 → 已登记的矩阵账本（预算 = 20% 或兜底，不越权多花）。"""
    total = budget if budget is not None else fallback_budget(intent_budget)
    ledger = MatrixLedger(budget=total)
    ledger.add_cells(generate_cells(graph, budget=total))
    return ledger
