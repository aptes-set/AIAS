"""S8-02 自更新 · 清单与校验：``SHA256SUMS`` 解析、流式校验、平台选包。

对齐参考：``ARTEX-main/selfupdate/stage.go`` 的 ``parseSums`` / ``download`` / ``AssetName``。

一条铁律：**没有 ``SHA256SUMS`` 就不装**。这不是洁癖——自更新的输入是网络上一坨
字节，唯一能证明"这坨字节就是 CI 造的那份"的东西只有摘要；缺了它，换装逻辑等于
把机器交给上游的 TLS 和 DNS。
"""

from __future__ import annotations

import hashlib
import platform
import re
from pathlib import Path
from typing import Iterable

__all__ = [
    "CHUNK_SIZE",
    "MissingAsset",
    "ChecksumMismatch",
    "InvalidChecksumFormat",
    "ManifestError",
    "SUMS_FILENAME",
    "asset_candidates",
    "asset_name",
    "detect_target",
    "file_sha256",
    "is_hex_sha256",
    "parse_sums",
    "pick_asset",
    "platform_tag",
    "read_sums",
    "require_digest",
    "sha256_matches",
    "verify_sha256",
]

#: release.yml 产出的校验和清单文件名（大小写敏感，与 CI 一致）。
SUMS_FILENAME = "SHA256SUMS"

#: 流式读块大小。1 MiB 是 sha256 吞吐与内存占用的常见折中：几十 MB 的包
#: 峰值内存只有 1 MiB，而系统调用次数已经摊到很少。
CHUNK_SIZE = 1 << 20

_HEX64 = re.compile(r"^[0-9a-fA-F]{64}$")

_SYSTEM_ALIASES = {
    "win32": "win",
    "windows": "win",
    "cygwin": "win",
    "msys": "win",
    "linux": "linux",
    "linux2": "linux",
    "darwin": "darwin",
    "macos": "darwin",
}

_MACHINE_ALIASES = {
    "amd64": "amd64",
    "x86_64": "amd64",
    "x64": "amd64",
    "em64t": "amd64",
    "arm64": "arm64",
    "aarch64": "arm64",
    "armv8": "arm64",
    "i386": "386",
    "i686": "386",
    "x86": "386",
    "386": "386",
}


class ManifestError(RuntimeError):
    """清单/校验相关错误的基类。"""


class InvalidChecksumFormat(ManifestError):
    """期望的摘要不是 64 位十六进制（清单写坏了，或调用方传了垃圾）。"""


class ChecksumMismatch(ManifestError):
    """实际摘要与期望摘要不符 —— 下载损坏或被篡改，**必须**终止换装。"""

    def __init__(self, path: "str | Path", expected: str, actual: str) -> None:
        self.path = Path(path)
        self.expected = expected.lower()
        self.actual = actual.lower()
        super().__init__(
            f"SHA256 不匹配：{self.path.name} 期望 {self.expected[:12]}… "
            f"实际 {self.actual[:12]}…（下载损坏或被篡改，拒绝换装）"
        )


class MissingAsset(ManifestError):
    """``SHA256SUMS`` 里没有收录这个文件 —— 拒绝安装未经校验的二进制。"""

    def __init__(self, name: str, known: Iterable[str] = ()) -> None:
        self.name = name
        self.known = sorted(known)
        super().__init__(
            f"{SUMS_FILENAME} 未收录 {name}，拒绝安装未经校验的文件"
            f"（清单里有 {len(self.known)} 项）"
        )


# ------------------------------------------------------------------ 清单解析
def is_hex_sha256(value: str) -> bool:
    """严格的 64 位十六进制判断（不接受空白、前缀、大写以外的花活）。"""
    return bool(_HEX64.match(value))


def parse_sums(text: str) -> dict[str, str]:
    """解析 ``sha256sum`` 风格清单，返回 ``文件名 -> 摘要``。

    只收录"恰好两个字段且第一个是 64 位十六进制"的行。按行数/字段数宽松匹配是
    不够的：一句两单词的说明文字会被当成合法条目，把垃圾摘要塞进表里，真正的资产
    反而可能匹配到错误摘要。``shasum`` 二进制模式会在文件名前加 ``*``，一并剥掉。

    注释行（``#`` 开头）与空行直接跳过——release 说明常常夹在清单末尾。
    """
    out: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        fields = line.split()
        if len(fields) != 2 or not is_hex_sha256(fields[0]):
            continue
        name = fields[1].lstrip("*").strip()
        if not name:
            continue
        out[name] = fields[0].lower()
    return out


def read_sums(path: "str | Path") -> dict[str, str]:
    """从磁盘读并解析清单；空清单视为错误（不能当成"没有约束"放行）。"""
    sums = parse_sums(Path(path).read_text(encoding="utf-8", errors="replace"))
    if not sums:
        raise ManifestError(f"{path} 内容为空或格式无法识别，不能用于校验")
    return sums


def require_digest(sums: dict[str, str], name: str) -> str:
    """取某个文件的期望摘要；大小写不一致时兜底匹配一次。"""
    if name in sums:
        return sums[name]
    lowered = {key.lower(): value for key, value in sums.items()}
    if name.lower() in lowered:
        return lowered[name.lower()]
    raise MissingAsset(name, sums)


# ------------------------------------------------------------------ 摘要计算
def file_sha256(path: "str | Path", chunk_size: int = CHUNK_SIZE) -> str:
    """流式分块算 SHA256，返回小写十六进制。

    分块而不是 ``read_bytes()``：发布包动辄几十上百 MB，整块读进来会在内存紧张的
    机器上直接把换装搞成 OOM，而 OOM 发生在换装前一刻是最难解释的故障。顺带
    让"大文件校验进度"有地方挂。
    """
    if chunk_size <= 0:
        raise ValueError("chunk_size 必须为正")
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            block = handle.read(chunk_size)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def verify_sha256(path: "str | Path", expected: str, chunk_size: int = CHUNK_SIZE) -> str:
    """校验文件摘要，返回实际值；不符抛 ``ChecksumMismatch``。

    这里**不做**任何"自动重试下载"或"宽松放行"：摘要不符只有两种原因——传输损坏
    或被篡改，两种都不该让换装继续。调用方收到异常后必须保证当前二进制一字节未动。
    """
    expected = (expected or "").strip().lower()
    if not is_hex_sha256(expected):
        raise InvalidChecksumFormat(f"期望摘要是 {len(expected)} 字符，不是合法的 SHA256")
    actual = file_sha256(path, chunk_size=chunk_size)
    if actual != expected:
        raise ChecksumMismatch(path, expected, actual)
    return actual


def sha256_matches(path: "str | Path", expected: str, chunk_size: int = CHUNK_SIZE) -> bool:
    """布尔版校验，供"显示回滚按钮"这类不需要抛异常的场合使用。"""
    try:
        verify_sha256(path, expected, chunk_size=chunk_size)
    except ManifestError:
        return False
    return True


# ------------------------------------------------------------------ 平台选包
def platform_tag(system: "str | None" = None, machine: "str | None" = None) -> str:
    """把 ``sys.platform`` / ``platform.machine()`` 归一成 ``win-amd64`` 形式。

    归一表而不是直接用原值：``x86_64`` / ``AMD64`` / ``x64`` 在三种 Python 发行版
    上都可能出现，直接把原值拼进文件名，CI 造包时叫 ``amd64``、运行时算出
    ``x86_64``，自更新就会稳定地"找不到本平台包"。

    参数留空即取当前解释器所在平台，因此 ``platform_tag() == detect_target()``。
    """
    system_key = (system if system is not None else platform.system()).lower()
    machine_key = (machine if machine is not None else platform.machine()).lower()
    os_part = _SYSTEM_ALIASES.get(system_key, system_key or "unknown")
    arch_part = _MACHINE_ALIASES.get(machine_key, machine_key or "unknown")
    return f"{os_part}-{arch_part}"


def detect_target() -> str:
    """当前运行平台的目标标签，例如 Windows x64 上是 ``win-amd64``。"""
    return platform_tag(platform.system(), platform.machine())


def asset_name(stem: str, version: str, target: "str | None" = None, suffix: str = "") -> str:
    """按 ``<stem>-<version>-<os>-<arch><suffix>`` 约定拼发布包名。

    版本号里的前导 ``v`` 会被剥掉：tag 叫 ``v1.4.2``，包名里写 ``1.4.2``，
    这是 release 资产的既有命名，两边都留着才拼得对。
    """
    clean = version.strip().lstrip("vV") or "0.0.0"
    label = target or detect_target()
    return f"{stem}-{clean}-{label}{suffix}"


def asset_candidates(stem: str, version: str, targets: Iterable[str],
                     suffixes: Iterable[str] = ("", ".py", ".zip", ".exe")) -> list[str]:
    """生成候选包名，顺序即优先级（裸文件 > 脚本 > 压缩包）。"""
    out: list[str] = []
    for target in targets:
        for suffix in suffixes:
            name = asset_name(stem, version, target, suffix)
            if name not in out:
                out.append(name)
    return out


def pick_asset(names: Iterable[str], target: str) -> "str | None":
    """从清单文件名里挑出属于 ``target`` 的那个发布包。

    优先级：名字里带 target 且最短的（最短通常就是 ``aias-1.4.2-win-amd64.zip``
    这种正牌货）> 其余带 target 的。清单自身与 ``.sha256`` 旁挂文件永远排除——
    它们也带平台名，但装上去必崩。
    """
    names = list(names)
    lowered = {name: name.lower() for name in names}
    picked: list[str] = []
    for name in names:
        low = lowered[name]
        if low == SUMS_FILENAME.lower() or low.endswith(".sha256") or low.endswith(".sha256sums"):
            continue
        if target.lower() not in low:
            continue
        picked.append(name)
    if not picked:
        return None
    picked.sort(key=lambda item: (len(item), item))
    return picked[0]
