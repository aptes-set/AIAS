"""S8-02 自更新 · 版本语义：semver 解析、``git describe`` 后缀、比较与当前版本推导。

对齐参考：``ARTEX-main/selfupdate/selfupdate.go`` 的 ``CompareVersions`` / ``parseVersion``。
差异只有一处，但很关键：ARTEX 把 ``1.4.2-3-gabc1234`` 判成"不可比较"（Go 单二进制用
"能不能一键更新"就够表达这件事），而 AIAS 是 Python 多文件部署，开发机构建版本必须
能排序——否则"我比最新版新还是旧"在非 tag 构建上永远答不出来，"检查更新"按钮会
直接哑掉。

因此本模块把三类版本都建模成同一个不可变对象：

* 正式版      ``1.4.2`` / ``v1.4.2``
* 预发布版    ``1.4.2-rc.1`` / ``1.4.2-alpha2``（低于同核心的正式版）
* describe 版 ``v1.4.2-3-gabc1234[-dirty]``
  —— 语义是"在 tag v1.4.2 之后再走了 3 个提交"，因此**高于** ``v1.4.2``、
  低于 ``v1.4.3``；``-dirty`` 表示工作区有未提交改动，只在完全相同时用作兜底降级
  比较（脏构建不覆盖干净构建）。

排序键一次算清（``Version.key``），比较、排序、去重都走它，避免出现两套逻辑。
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from functools import total_ordering
from pathlib import Path
from typing import Iterable

__all__ = [
    "ENV_VERSION",
    "InvalidVersion",
    "UNKNOWN_VERSION",
    "Version",
    "compare",
    "current_version",
    "is_newer",
    "is_older",
    "parse",
    "pick_latest",
    "read_version_file",
    "sort_versions",
]

#: 版本号环境变量：容器/CI 里由构建脚本注入，优先级高于 VERSION 文件。
ENV_VERSION = "AIAS_VERSION"

#: 什么都读不到时的占位版本。它排在所有真实版本之下，因此"未知 → 一律可升级"。
UNKNOWN_VERSION = "0.0.0+unknown"

_CORE_RE = re.compile(r"^(?P<major>\d+)\.(?P<minor>\d+)\.(?P<patch>\d+)$")
#: git describe 后缀：``<距 tag 的提交数>-g<sha>[-dirty]``。
_DESCRIBE_RE = re.compile(r"^(?P<distance>\d+)-g(?P<sha>[0-9a-fA-F]{4,40})(?P<dirty>-dirty)?$")
_VERSION_RE = re.compile(
    r"^v?(?P<core>\d+\.\d+\.\d+)"
    r"(?:-(?P<pre>[0-9A-Za-z][0-9A-Za-z.\-]*))?"
    r"(?:[-+](?P<build>[0-9A-Za-z][0-9A-Za-z.+\-]*))?$"
)
_UNKNOWN_MARKERS = ("unknown", "dev", "snapshot")


class InvalidVersion(ValueError):
    """无法解析成可比较版本的字符串。

    单独一个异常类型而不是 ``ValueError`` 裸抛，是为了让调用方能区分
    "上游给了个垃圾版本号"（拒绝更新）与"我自己的 I/O 炸了"（照常报错）。
    """


@total_ordering
@dataclass(frozen=True)
class Version:
    """一个可比较的版本号。

    字段名刻意和语义对齐：``git_distance`` 是 describe 后缀里的提交数，
    ``dirty`` 是 ``-dirty`` 标记，两者合起来才能判断"这是不是一个开发机构建"。
    """

    raw: str
    major: int
    minor: int
    patch: int
    prerelease: tuple[str, ...] = ()
    build: str = ""
    git_distance: int = 0
    git_sha: str = ""
    dirty: bool = False
    unknown: bool = False

    # ---------------------------------------------------------------- 构造
    @classmethod
    def parse(cls, value: "str | Version") -> "Version":
        """解析版本字符串；已经是 ``Version`` 的直接返回（幂等）。"""
        if isinstance(value, Version):
            return value
        if not isinstance(value, str):
            raise InvalidVersion(f"版本号必须是字符串，收到 {type(value).__name__}")
        text = value.strip()
        if not text:
            raise InvalidVersion("版本号为空")
        match = _VERSION_RE.match(text)
        if not match:
            raise InvalidVersion(f"无法解析的版本号：{value!r}")
        core = _CORE_RE.match(match.group("core"))
        assert core is not None  # 正则已保证三段式
        pre_raw = match.group("pre") or ""
        build = match.group("build") or ""
        distance = 0
        sha = ""
        dirty = False
        prerelease: tuple[str, ...] = ()
        if pre_raw:
            described = _DESCRIBE_RE.match(pre_raw)
            if described:
                distance = int(described.group("distance"))
                sha = described.group("sha").lower()
                dirty = bool(described.group("dirty"))
            else:
                prerelease = tuple(pre_raw.split("."))
                if prerelease and prerelease[-1].lower() == "dirty":
                    dirty = True
                    prerelease = prerelease[:-1]
        unknown = any(marker in build.lower() for marker in _UNKNOWN_MARKERS)
        return cls(
            raw=text,
            major=int(core.group("major")),
            minor=int(core.group("minor")),
            patch=int(core.group("patch")),
            prerelease=prerelease,
            build=build,
            git_distance=distance,
            git_sha=sha,
            dirty=dirty,
            unknown=unknown,
        )

    # ---------------------------------------------------------------- 属性
    @property
    def core(self) -> tuple[int, int, int]:
        return (self.major, self.minor, self.patch)

    @property
    def is_prerelease(self) -> bool:
        return bool(self.prerelease)

    @property
    def is_dev_build(self) -> bool:
        """describe 之后还有提交，或工作区脏 —— 都不是"纯 tag 构建"。"""
        return self.git_distance > 0 or self.dirty

    @property
    def is_unknown(self) -> bool:
        return self.unknown

    @property
    def _prerelease_key(self) -> tuple:
        """semver §11：数字段按数值比，字母段按字典序，数字段恒低于字母段。"""
        return tuple(
            (0, int(part)) if part.isdigit() else (1, part.lower())
            for part in self.prerelease
        )

    @property
    def key(self) -> tuple:
        """一次算清的排序键。``kind`` 让 未知 < 预发布 < 正式。"""
        kind = -1 if self.unknown else (0 if self.prerelease else 1)
        return (
            self.major,
            self.minor,
            self.patch,
            kind,
            self._prerelease_key,
            self.git_distance,
            0 if self.dirty else 1,
        )

    # ---------------------------------------------------------------- 比较
    def __eq__(self, other: object) -> bool:
        if isinstance(other, Version):
            return self.key == other.key
        if isinstance(other, str):
            try:
                return self.key == Version.parse(other).key
            except InvalidVersion:
                return NotImplemented
        return NotImplemented

    def __lt__(self, other: "Version | str") -> bool:
        other_version = Version.parse(other)  # type: ignore[arg-type]
        return self.key < other_version.key

    def __hash__(self) -> int:
        return hash(self.key)

    def __str__(self) -> str:
        return self.raw


# -------------------------------------------------------------------- 函数层
def parse(value: "str | Version") -> Version:
    """便捷入口，等价于 ``Version.parse``。"""
    return Version.parse(value)


def compare(left: "str | Version", right: "str | Version") -> int:
    """返回 -1 / 0 / 1（left 更旧 / 相同 / 更新）。"""
    lv, rv = Version.parse(left), Version.parse(right)
    if lv.key == rv.key:
        return 0
    return -1 if lv.key < rv.key else 1


def is_newer(current: "str | Version", latest: "str | Version") -> bool:
    """``latest`` 是否严格新于 ``current``。

    参数顺序是语义化的：左边是"我现在的"，右边是"上游的"。写成
    ``is_newer(current, latest)`` 读起来就是"有新版吗"，调用处不必再记方向。
    """
    return compare(current, latest) < 0


def is_older(current: "str | Version", latest: "str | Version") -> bool:
    """``latest`` 是否严格旧于 ``current``（上游回退了版本，别降级）。"""
    return compare(current, latest) > 0


def sort_versions(values: Iterable[str]) -> list[str]:
    """按版本升序排序原始字符串；无法解析的排到最后（而不是丢掉）。"""
    good: list[tuple[tuple, str]] = []
    bad: list[str] = []
    for value in values:
        try:
            good.append((Version.parse(value).key, value))
        except InvalidVersion:
            bad.append(value)
    good.sort(key=lambda item: item[0])
    return [value for _, value in good] + sorted(bad)


def pick_latest(values: Iterable[str]) -> "str | None":
    """取集合里最高的版本（原始字符串形态）；空集合返回 ``None``。"""
    best: tuple[tuple, str] | None = None
    for value in values:
        try:
            key = Version.parse(value).key
        except InvalidVersion:
            continue
        if best is None or key > best[0]:
            best = (key, value)
    return None if best is None else best[1]


def read_version_file(path: "str | Path") -> str:
    """读版本文件的第一行有效内容；空文件/读不到都抛 ``InvalidVersion``。"""
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            return line
    raise InvalidVersion(f"{path} 里没有有效版本号")


def _candidate_version_files(explicit: "str | Path | None") -> list[Path]:
    if explicit is not None:
        return [Path(explicit)]
    here = Path(__file__).resolve()
    roots = [here.parents[2], here.parents[1], Path.cwd()]
    candidates: list[Path] = []
    for root in roots:
        for name in ("VERSION", "version.txt", ".version"):
            candidate = root / name
            if candidate not in candidates:
                candidates.append(candidate)
    return candidates


def current_version(version_file: "str | Path | None" = None) -> str:
    """当前版本：环境变量 > 版本文件 > ``0.0.0+unknown``。

    环境变量优先是有意的——容器里 VERSION 文件随镜像走，"这份镜像是哪次构建"
    只有 ``AIAS_VERSION`` 知道；而版本文件是宿主机部署的主路径。
    任何一步读不到就回退占位版本，绝不抛异常：版本号缺失不该让服务起不来。
    """
    env_value = os.environ.get(ENV_VERSION, "").strip()
    if env_value:
        try:
            return Version.parse(env_value).raw
        except InvalidVersion:
            pass  # 环境变量是垃圾值时继续走文件，而不是让整个自更新塌掉
    for candidate in _candidate_version_files(version_file):
        try:
            if candidate.is_file():
                return Version.parse(read_version_file(candidate)).raw
        except (OSError, InvalidVersion):
            continue
    return UNKNOWN_VERSION
