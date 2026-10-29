"""CPE 2.3 解析与版本区间匹配（CP-7.2 地基）。

设计要点：
- 纯标准库，无第三方依赖，可在 ai-platform / engine 两侧复用逻辑（各自拷贝不值当，
  engine 侧只需要 CPE 字符串的简单解析时可直接 import 该模块的纯函数）。
- CPE 2.3 字段按规范用 ``:`` 分隔，允许 ``\\`` 转义；这里做最小可用解析。
- 版本比较（``compare_versions``）为确定性实现：数字段按数值比较，字母段按字典序，
  数字段优先于字母段；缺失段按 0 补齐。这是"够用且可测"的口径，不追求 vendor 特定的
  复杂版本语义（如 Debian epoch）。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable, Optional

CPE_PREFIX = "cpe:2.3:"

# NVD 中表示"任意版本"的占位符
WILDCARD_VERSIONS = frozenset({"*", "-", ""})

_TOKEN_RE = re.compile(r"\d+|[A-Za-z]+")


def unescape(value: str) -> str:
    """还原 CPE 字段里的转义字符（\\: \\! \\* 等）。"""
    if not value:
        return value
    out = []
    i = 0
    while i < len(value):
        ch = value[i]
        if ch == "\\" and i + 1 < len(value):
            out.append(value[i + 1])
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def escape(value: str) -> str:
    """转义 CPE 字段（用于拼接 CPE 字符串，测试/展示用）。"""
    if value is None:
        return "*"
    return (
        value.replace("\\", "\\\\")
        .replace(":", "\\:")
        .replace("!", "\\!")
        .replace("*", "\\*")
        .replace("?", "\\?")
    )


@dataclass(frozen=True)
class Cpe:
    """CPE 2.3 的结构化表示。"""

    part: str
    vendor: str
    product: str
    version: str
    update: str = "*"
    edition: str = "*"
    language: str = "*"
    sw_edition: str = "*"
    target_sw: str = "*"
    target_hw: str = "*"
    other: str = "*"

    @property
    def is_wildcard_version(self) -> bool:
        return self.version in WILDCARD_VERSIONS

    def to_uri(self) -> str:
        def fmt(value: str) -> str:
            # CPE 里 "*" / "-" 是通配/未指定，不能转义成字面量
            if value in ("*", "-", ""):
                return value or "*"
            return escape(value)

        parts = [
            self.part,
            self.vendor,
            self.product,
            self.version,
            self.update,
            self.edition,
            self.language,
            self.sw_edition,
            self.target_sw,
            self.target_hw,
            self.other,
        ]
        return CPE_PREFIX + ":".join(fmt(p) for p in parts)

    def to_dict(self) -> dict:
        return {
            "part": self.part,
            "vendor": self.vendor,
            "product": self.product,
            "version": self.version,
        }


def _split_cpe_fields(uri: str) -> list[str]:
    """按未转义的冒号切分 CPE 字段。"""
    body = uri[len(CPE_PREFIX):] if uri.startswith(CPE_PREFIX) else uri
    fields: list[str] = []
    buf: list[str] = []
    i = 0
    while i < len(body):
        ch = body[i]
        if ch == "\\" and i + 1 < len(body):
            buf.append(ch)
            buf.append(body[i + 1])
            i += 2
            continue
        if ch == ":":
            fields.append("".join(buf))
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    fields.append("".join(buf))
    return fields


def parse_cpe(uri: str) -> Optional[Cpe]:
    """解析 CPE 2.3 字符串；非法输入返回 None（不抛异常，便于批处理）。"""
    if not uri or not isinstance(uri, str):
        return None
    text = uri.strip()
    if not text.startswith(CPE_PREFIX):
        # 兼容 cpe:/a:vendor:product:version 这种 2.2 URI
        if text.startswith("cpe:/"):
            body = text[len("cpe:/"):]
            fields = body.split(":")
            fields = [f or "*" for f in fields]
            while len(fields) < 11:
                fields.append("*")
            return _build(fields)
        return None
    fields = _split_cpe_fields(text)
    if len(fields) < 4:
        return None
    while len(fields) < 11:
        fields.append("*")
    return _build([unescape(f) for f in fields[:11]])


def _build(fields: list[str]) -> Cpe:
    return Cpe(
        part=fields[0].lower() or "*",
        vendor=fields[1].lower(),
        product=fields[2].lower(),
        version=fields[3],
        update=fields[4],
        edition=fields[5],
        language=fields[6],
        sw_edition=fields[7],
        target_sw=fields[8],
        target_hw=fields[9],
        other=fields[10],
    )


def normalize_name(value: str) -> str:
    """vendor/product 规范化：小写、去空白、空格转下划线。"""
    if not value:
        return ""
    return re.sub(r"\s+", "_", value.strip().lower())


def _tokens(version: str) -> list[str]:
    return _TOKEN_RE.findall(version.lower())


def compare_versions(a: str, b: str) -> int:
    """比较两个版本号，返回 -1/0/1。

    规则（确定性、可测）：
    - 按 数字/字母 切分为 token；
    - 双方同为数字按整数比较，同为字母按字典序；
    - 数字 token 视为大于字母 token（1.0.1 > 1.0.a）；
    - 短的一方以 "0" 补齐（1.0 == 1.0.0）。
    """
    ta, tb = _tokens(a or ""), _tokens(b or "")
    n = max(len(ta), len(tb))
    for i in range(n):
        x = ta[i] if i < len(ta) else "0"
        y = tb[i] if i < len(tb) else "0"
        if x == y:
            continue
        xd, yd = x.isdigit(), y.isdigit()
        if xd and yd:
            xi, yi = int(x), int(y)
            if xi != yi:
                return -1 if xi < yi else 1
            continue
        if xd != yd:
            # 数字优先于字母
            return 1 if xd else -1
        if x != y:
            return -1 if x < y else 1
    return 0


def version_in_range(
    target: str,
    start_including: str | None = None,
    start_excluding: str | None = None,
    end_including: str | None = None,
    end_excluding: str | None = None,
) -> bool:
    """判断 target 是否落在 NVD cpeMatch 给出的版本区间内。"""
    if target is None or target in WILDCARD_VERSIONS:
        # 没有具体版本时无法否定区间；交给上层按 confidence 处理
        return True
    if start_including:
        if compare_versions(target, start_including) < 0:
            return False
    if start_excluding:
        if compare_versions(target, start_excluding) <= 0:
            return False
    if end_including:
        if compare_versions(target, end_including) > 0:
            return False
    if end_excluding:
        if compare_versions(target, end_excluding) >= 0:
            return False
    return True


def match_version(
    cpe_version: str,
    target_version: str,
    *,
    start_including: str | None = None,
    start_excluding: str | None = None,
    end_including: str | None = None,
    end_excluding: str | None = None,
) -> tuple[bool, str]:
    """返回 (是否匹配, 置信度标签)。

    置信度：
    - ``exact``：CPE 里写死了版本且与目标一致
    - ``range``：CPE 版本为通配，但目标落在区间内
    - ``wildcard``：CPE 版本为通配且无区间（最弱，通常需要人工确认）
    """
    has_range = any(
        x
        for x in (
            start_including,
            start_excluding,
            end_including,
            end_excluding,
        )
    )
    if cpe_version not in WILDCARD_VERSIONS:
        return compare_versions(cpe_version, target_version or "") == 0, "exact"
    if target_version in WILDCARD_VERSIONS:
        return True, "wildcard"
    if has_range:
        ok = version_in_range(
            target_version,
            start_including,
            start_excluding,
            end_including,
            end_excluding,
        )
        return ok, "range" if ok else "range"
    return True, "wildcard"


def iter_cpe_strings(values: Iterable[str]) -> Iterable[Cpe]:
    for v in values:
        c = parse_cpe(v)
        if c is not None:
            yield c
