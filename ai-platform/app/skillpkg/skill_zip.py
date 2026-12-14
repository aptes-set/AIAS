"""skill 包（zip）解析与安全校验。

ARTEX 的 ``fsUploadSkill``（server/server_mgmt.go:1286-1442）把上传流程做对了，
但它依赖 Go 生态的三个便利：``archive/zip`` 自带方法识别、``simplifiedchinese``
包兜 GBK 文件名、``zstd`` 库补解压器。Python 这边换成 ``zipfile``，语义要一条条
对齐，并且**额外**把「方法白名单」落地——这是本工单比 ARTEX 多做的一层。

上传一个 zip 到服务端，等于让远端替我们解压并落盘，攻击面有三类，各自的对策：

1. **写到哪里（zip slip）**：条目名里 ``../``、绝对路径、驱动器号、UNC。
   ARTEX 用 ``skillRelPath`` 逐条校验（字符白名单 → 显式拒 ``..`` → 拒绝对路径
   → ``Clean`` 之后再查一次），这里原样移植，连校验顺序都不改：
   **先查字符，再规范化**——反过来 ``%2e%2e`` 之类会在 ``Clean`` 之后变成合法的
   ``..``，而我们已经没有机会知道它原本是什么了。
2. **写多少（压缩炸弹）**：三个上限（单文件 20MB / 总量 100MB / 条目 4000）
   是 ARTEX 的现值，另加**压缩比**上限。只有字节上限不够：100MB 的 deflate
   炸弹可以压到 100KB，上传很快、解压把磁盘写满；压缩比判据能在解压前就拒掉它。
   注意 ``ZipInfo.file_size`` 是**攻击者可写**的，所以真正读取时还要用
   ``read(limit+1)`` 再核一次长度。
3. **解出来的东西能干什么（能力白名单）**：``SKILL.md`` 的 ``permissions`` 声明
   这个 skill 需要哪些能力，运行期每次方法调用都过 ``assert_method_allowed``。
   这一条 ARTEX 没有（它靠 MCP 的可见性间接控制），而 AIAS 的 skill 是可执行
   过程，没有白名单等于「装进来就能跑任意方法」。

manifest（``SKILL.md`` 的 YAML frontmatter）字段：
``name`` / ``version`` / ``entry`` / ``permissions`` / ``description`` / ``license``。
解析器是**刻意做小**的 YAML 子集：只认 ``key: value``、``key: [a, b]``、
``key:`` 后接 ``- item`` 列表。理由与「不想引依赖」无关——上传来路不明的 YAML
交给完整解析器，锚点/别名/多文档够写出一堆解析器差异，而我们只需要六个字段。
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import unicodedata
import zipfile
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

# ---------------------------------------------------------------- 上限

#: 上传 zip 本体上限（ARTEX maxSkillZipBytes）。
MAX_ZIP_BYTES = 20 << 20
#: 解压后总字节上限（ARTEX maxSkillTotalBytes）。
MAX_TOTAL_BYTES = 100 << 20
#: 单个解压文件上限（ARTEX maxSkillFileBytes）。
MAX_FILE_BYTES = 20 << 20
#: 条目数上限（ARTEX maxSkillEntries）。
MAX_ENTRIES = 4000
#: 整包压缩比上限：>200:1 的包八成是炸弹（正常 skill 是文本，10:1 都算高）。
MAX_COMPRESSION_RATIO = 200
#: 单条目压缩比上限。
MAX_ENTRY_RATIO = 500

#: skill 根标记文件。
SKILL_MD = "SKILL.md"

#: 允许的压缩方法。Store/Deflate 是 zipfile 内置；bzip2/LZMA 也内置。
#: 其余（Deflate64/zstd/XZ/PPMd/AES 加密）在解压前就给出中文错误，
#: 而不是把 ``NotImplementedError`` 原样甩给用户。
SUPPORTED_METHODS = {0, 8, 12, 14}
ZIP_METHOD_NAMES = {
    0: "Store",
    8: "Deflate",
    9: "Deflate64",
    12: "bzip2",
    14: "LZMA",
    20: "Zstandard",
    93: "Zstandard",
    95: "XZ",
    96: "JPEG",
    97: "WavPack",
    98: "PPMd",
    99: "AES 加密",
}

#: 路径里禁用的 ASCII 字符：反斜杠（Windows 分隔符）、``%``（双重编码）、
#: ``#``/``?``（URL 回程截断）、其余 Windows 保留字符。
BLOCKED_PATH_CHARS = '\\%#?*:"<>|'

#: 单条路径长度上限（ARTEX maxSkillPathLen）。
MAX_REL_PATH_LEN = 512

#: 打包残留：macOS 的 ``__MACOSX`` 与 ``.DS_Store`` 不是 skill 内容。
JUNK_PREFIXES = ("__MACOSX/",)
JUNK_NAMES = {".DS_Store", "Thumbs.db", "desktop.ini"}

#: 权限 → 允许调用的方法集合。**这是白名单的唯一真源**：
#: 运行期 ``assert_method_allowed`` 与安装期校验都读它。
PERMISSION_METHODS: dict[str, frozenset[str]] = {
    "fs:read": frozenset({"read_file", "list_dir", "stat_file", "read_skill_file"}),
    "fs:write": frozenset({"write_file", "append_file", "mkdir", "delete_file"}),
    "net:http": frozenset({"http_get", "http_post", "http_request"}),
    "net:dns": frozenset({"dns_lookup", "resolve_host"}),
    "exec": frozenset({"run_command", "exec", "spawn_process"}),
    "report:write": frozenset({"write_finding", "create_report", "append_report"}),
    "skill:call": frozenset({"call_skill", "list_skills"}),
}

#: 一个 skill 至少要有一项权限？不——纯文档型 skill（只读 SKILL.md 里的步骤）
#: 是完全合法的，所以允许空权限，此时任何方法调用都会被拒。
EMPTY_PERMISSIONS_ALLOWED = True


class SkillPackageError(ValueError):
    """skill 包不合法（不是 zip、缺 SKILL.md、路径越界、超限、名字非法……）。"""

    status_code = 400


class SkillExistsError(SkillPackageError):
    """同名 skill 已安装且没有显式要求覆盖。"""

    status_code = 409


class SkillNotFoundError(SkillPackageError):
    """skill 不存在。"""

    status_code = 404


class MethodNotAllowedError(SkillPackageError):
    """方法不在 skill 声明的能力白名单里。"""

    status_code = 403


# ---------------------------------------------------------------- 名字校验


def valid_skill_name(name: str) -> bool:
    """按 agentskills.io 的名字约束校验，并放宽到允许中文。

    规则（与 ARTEX ``validSkillName`` 对齐）：1~64 字符、以字母开头、
    只允许小写字母/数字/连字符，非 ASCII 字母与数字按字母处理，
    不能以连字符结尾、不能出现连续连字符。名字会当目录名用，
    所以分隔符、点、空格、控制字符一律不接受。
    """
    if not isinstance(name, str) or not name:
        return False
    if len(name) > 64:
        return False
    if not name[0].isalpha():
        return False
    if name.endswith("-"):
        return False
    for ch in name:
        if ch.isascii():
            if not (ch.islower() or ch.isdigit() or ch == "-"):
                return False
        elif not (ch.isalpha() or ch.isdigit()):
            return False
    return "--" not in name


def assert_skill_name(name: str) -> str:
    """校验不通过就抛中文错误（说明到底哪条规则没满足）。"""
    if valid_skill_name(name):
        return name
    raise SkillPackageError(
        f"skill 名称无效 {name!r}：≤64 字符、字母开头、只用小写字母/数字/连字符"
        "（或中文等非 ASCII 字母），不能有空格、点、路径分隔符、连续或结尾连字符"
    )


# ---------------------------------------------------------------- 路径校验


def _path_rune_ok(ch: str) -> bool:
    """单个字符是否可以出现在 skill 相对路径里。

    黑名单式：挡掉控制/格式字符、私用区、非常规空白与 Windows 保留字符，
    但放行中文（skill 里的 ``参考/清单.md`` 是正常需求）。
    """
    code = ord(ch)
    if code < 0x20 or code == 0x7F:
        return False
    if ch in BLOCKED_PATH_CHARS:
        return False
    if unicodedata.category(ch) in ("Cf", "Co", "Cs"):
        return False
    if ch != " " and ch.isspace():
        return False
    return True


def skill_rel_path(rel: str) -> str:
    """校验并规范化一条 skill 内的相对路径（zip slip 的唯一闸门）。

    校验顺序刻意与 ARTEX 一致：字符 → ``..`` → 绝对/空段 → 规范化后复查。
    先做字符检查的意义是：编码绕过（``%2e%2e``）在这一步就被 ``%`` 挡住，
    等不到规范化之后才被发现。
    """
    if not isinstance(rel, str) or not rel:
        raise SkillPackageError("skill 内路径不能为空")
    if len(rel) > MAX_REL_PATH_LEN:
        raise SkillPackageError(f"skill 内路径过长（上限 {MAX_REL_PATH_LEN}）：{rel[:80]}…")
    if "\x00" in rel:
        raise SkillPackageError(f"skill 内路径含 NUL 字节：{rel!r}")
    # 字符检查必须在规范化**之前**：``\`` 是 Windows 分隔符，先 replace 成 ``/``
    # 就等于放行了「用反斜杠写路径」的条目（ARTEX 的 skillRelPath 也是先查字符）。
    for ch in rel:
        if not _path_rune_ok(ch):
            raise SkillPackageError(f"skill 内路径含非法字符 U+{ord(ch):04X}：{rel!r}")
    normalized = rel.replace("\\", "/")
    if ".." in normalized:
        raise SkillPackageError(f"skill 内路径不允许 '..'：{rel!r}")
    if normalized.startswith("/") or "//" in normalized:
        raise SkillPackageError(f"skill 内路径必须是相对路径且无空段：{rel!r}")
    if re.match(r"^[A-Za-z]:", normalized):
        raise SkillPackageError(f"skill 内路径不允许驱动器号：{rel!r}")
    segments = [seg for seg in normalized.split("/") if seg not in ("", ".")]
    if not segments:
        raise SkillPackageError(f"skill 内路径规范化为空：{rel!r}")
    for segment in segments:
        if segment[-1] in (".", " "):
            raise SkillPackageError(f"skill 内路径段以点或空格结尾：{rel!r}")
    return "/".join(segments)


def is_junk_entry(name: str) -> bool:
    """打包残留（macOS/Windows 的元数据文件）不算 skill 内容。"""
    normalized = name.replace("\\", "/")
    if any(normalized.startswith(prefix) for prefix in JUNK_PREFIXES):
        return True
    if "/__MACOSX/" in normalized:
        return True
    return normalized.rsplit("/", 1)[-1] in JUNK_NAMES


# ---------------------------------------------------------------- frontmatter


def split_frontmatter(text: str) -> tuple[str, str]:
    """把 ``---`` 包围的 frontmatter 与正文分开，返回 ``(front, body)``。

    没有 frontmatter 时返回 ``("", text)``——ARTEX 的 ``rewriteSkillFrontmatter``
    直接报错，但读取路径上前者更宽容：老 skill 可能只有正文。
    """
    lines = str(text or "").splitlines()
    if not lines or lines[0].strip() != "---":
        return "", text
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            return "\n".join(lines[1:index]), "\n".join(lines[index + 1:])
    raise SkillPackageError("SKILL.md 的 frontmatter 没有闭合（缺第二个 ---）")


def _parse_value(raw: str) -> Any:
    """解析一个 YAML 标量：去引号、``[a, b]`` 列表。

    数字也保持字符串是故意的：``version: 1.10`` 若被转成 float 会变成 1.1，
    版本号序列化出去就错了。
    """
    text = raw.strip()
    if not text:
        return ""
    if text.startswith("[") and text.endswith("]"):
        inner = text[1:-1].strip()
        if not inner:
            return []
        return [_parse_value(part) for part in inner.split(",") if part.strip()]
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        return text[1:-1]
    return text


def parse_frontmatter(text: str) -> dict[str, Any]:
    """解析 frontmatter 的 YAML 子集。

    支持：``key: value``、``key: "quoted"``、``key: [a, b]``、
    ``key:`` 换行后接若干 ``- item``。其余（嵌套 map、锚点、多行块）当作
    普通字符串吃掉——宁可解析得少，也不要解析出「看起来对但语义不同」的结构。
    """
    front, _body = split_frontmatter(text)
    data: dict[str, Any] = {}
    current_key: str | None = None
    for line in front.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        stripped = line.strip()
        if stripped.startswith("- ") and current_key is not None:
            bucket = data.get(current_key)
            if not isinstance(bucket, list):
                bucket = []
                data[current_key] = bucket
            bucket.append(_parse_value(stripped[2:]))
            continue
        if ":" not in stripped:
            continue
        key, _, raw = stripped.partition(":")
        key = key.strip().lower()
        if not key:
            continue
        current_key = key
        data[key] = _parse_value(raw)
    return data


# ---------------------------------------------------------------- manifest


@dataclass
class SkillManifest:
    """skill 包的自描述清单（来自 SKILL.md frontmatter）。

    ``permissions`` 是能力白名单的来源；``entry`` 是主文件（默认 SKILL.md），
    安装后会校验它**真的存在于包内**——否则装完一个 skill 永远调用不到东西。
    """

    name: str
    version: str = "0.0.0"
    entry: str = SKILL_MD
    permissions: tuple[str, ...] = ()
    description: str = ""
    license: str = ""
    mcps: tuple[str, ...] = ()
    raw: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_frontmatter(cls, text: str) -> "SkillManifest":
        data = parse_frontmatter(text)
        permissions = data.get("permissions") or data.get("requires") or ()
        if isinstance(permissions, str):
            permissions = [part.strip() for part in permissions.split(",") if part.strip()]
        mcps = data.get("mcps") or ()
        if isinstance(mcps, str):
            mcps = [part.strip() for part in mcps.split(",") if part.strip()]
        return cls(
            name=str(data.get("name") or "").strip(),
            version=str(data.get("version") or "0.0.0").strip() or "0.0.0",
            entry=str(data.get("entry") or SKILL_MD).strip() or SKILL_MD,
            permissions=tuple(str(item).strip() for item in permissions if str(item).strip()),
            description=str(data.get("description") or "").strip(),
            license=str(data.get("license") or "").strip(),
            mcps=tuple(str(item).strip() for item in mcps if str(item).strip()),
            raw=data,
        )

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "SkillManifest":
        """从 ``.skill-manifest.json`` 还原（安装时写下的清单副本）。"""
        permissions = data.get("permissions") or ()
        if isinstance(permissions, str):
            permissions = [permissions]
        mcps = data.get("mcps") or ()
        if isinstance(mcps, str):
            mcps = [mcps]
        return cls(
            name=str(data.get("name") or "").strip(),
            version=str(data.get("version") or "0.0.0").strip() or "0.0.0",
            entry=str(data.get("entry") or SKILL_MD).strip() or SKILL_MD,
            permissions=tuple(str(item) for item in permissions),
            description=str(data.get("description") or ""),
            license=str(data.get("license") or ""),
            mcps=tuple(str(item) for item in mcps),
            raw=dict(data),
        )

    def validate(self) -> "SkillManifest":
        """校验清单：名字、版本、entry、权限声明。"""
        assert_skill_name(self.name)
        if not self.version or len(self.version) > 40:
            raise SkillPackageError(f"version 非法：{self.version!r}")
        entry = skill_rel_path(self.entry)
        if not entry.endswith((".md", ".markdown")):
            raise SkillPackageError(
                f"entry 必须指向一个 Markdown 文件（当前 {self.entry!r}）"
            )
        unknown = [item for item in self.permissions if item not in PERMISSION_METHODS]
        if unknown:
            raise SkillPackageError(
                f"permissions 里出现未知能力 {unknown}：只允许 "
                + ", ".join(sorted(PERMISSION_METHODS))
            )
        return self

    def allowed_methods(self) -> frozenset[str]:
        """所有声明的权限能解锁的方法并集。"""
        methods: set[str] = set()
        for permission in self.permissions:
            methods |= set(PERMISSION_METHODS.get(permission, frozenset()))
        return frozenset(methods)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "version": self.version,
            "entry": self.entry,
            "permissions": list(self.permissions),
            "description": self.description,
            "license": self.license,
            "mcps": list(self.mcps),
        }


def method_allowed(manifest: SkillManifest, method: str) -> bool:
    """方法是否在该 skill 的白名单里。"""
    return str(method or "").strip() in manifest.allowed_methods()


def assert_method_allowed(manifest: SkillManifest, method: str) -> None:
    """运行期闸门：没声明就不许调。"""
    name = str(method or "").strip()
    if not name:
        raise MethodNotAllowedError("方法名为空")
    if method_allowed(manifest, name):
        return
    declared = ", ".join(manifest.permissions) or "（未声明任何权限）"
    raise MethodNotAllowedError(
        f"skill {manifest.name} 未声明能力调用 {name}：已声明 {declared}；"
        "需要在 SKILL.md 的 permissions 里显式声明对应能力"
    )


# ---------------------------------------------------------------- 包解析


def _entry_name(info: zipfile.ZipInfo) -> str:
    """条目名转 UTF-8。

    Python 的 ``zipfile`` 在没有 UTF-8 标志位时按 cp437 解码文件名，
    Windows 上 7-Zip/WinRAR 写的中文名于是变成乱码。这里用
    ``flag_bits & 0x800`` 判断原始编码，再尝试 GBK 还原——与 ARTEX 的
    ``zipEntryName`` 同一个思路，只是 Python 侧要自己判标志位。
    """
    name = info.filename
    if info.flag_bits & 0x800:
        return name
    try:
        raw = name.encode("cp437")
    except UnicodeEncodeError:
        return name
    for encoding in ("utf-8", "gbk"):
        try:
            decoded = raw.decode(encoding)
        except UnicodeDecodeError:
            continue
        if decoded:
            return decoded
    return name


def check_zip_methods(infos: Iterable[zipfile.ZipInfo]) -> None:
    """解压前拒掉不支持/加密的条目，并给出中文提示。"""
    for info in infos:
        name = _entry_name(info)
        if info.flag_bits & 0x1:
            raise SkillPackageError(f"压缩包已加密（{name}），请上传未加密的 zip")
        if info.compress_type not in SUPPORTED_METHODS:
            method = ZIP_METHOD_NAMES.get(info.compress_type,
                                          f"未知({info.compress_type})")
            raise SkillPackageError(
                f"压缩包使用了不支持的压缩方式 {method}（{name}）。"
                "请用「存储」或「Deflate」重新打包（7-Zip/WinRAR 的压缩方式选 Deflate，"
                "或用系统自带的「压缩到 zip」）"
            )


def _read_entry(zf: zipfile.ZipFile, info: zipfile.ZipInfo) -> bytes:
    """读一个条目，并在读取时**再次**核对长度（头部声明的 size 可以被伪造）。"""
    with zf.open(info) as handle:
        data = handle.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        raise SkillPackageError(
            f"条目 {_entry_name(info)!r} 解压后超过单文件上限 "
            f"{MAX_FILE_BYTES // (1 << 20)}MB"
        )
    return data


@dataclass
class SkillPackage:
    """解析完成的 skill 包（还没落盘）。"""

    name: str
    manifest: SkillManifest
    files: dict[str, bytes]
    root: str = ""
    compressed_size: int = 0

    @property
    def total_bytes(self) -> int:
        return sum(len(data) for data in self.files.values())

    @property
    def checksum(self) -> str:
        """整包摘要（按路径排序后哈希，稳定且不读内容两次）。"""
        digest = hashlib.sha256()
        for path in sorted(self.files):
            digest.update(path.encode("utf-8"))
            digest.update(b"\0")
            digest.update(hashlib.sha256(self.files[path]).digest())
        return digest.hexdigest()

    def file_list(self) -> list[str]:
        return sorted(self.files)

    def read_text(self, rel: str = SKILL_MD) -> str:
        """读包内一个文本文件（默认 SKILL.md）。"""
        key = skill_rel_path(rel)
        if key not in self.files:
            raise SkillPackageError(f"包内没有文件 {rel!r}")
        return self.files[key].decode("utf-8", errors="replace")

    def to_dict(self, *, include_files: bool = True) -> dict[str, Any]:
        out = {
            "name": self.name,
            "manifest": self.manifest.to_dict(),
            "root": self.root,
            "total_bytes": self.total_bytes,
            "compressed_size": int(self.compressed_size),
            "checksum": self.checksum,
        }
        if include_files:
            out["files"] = self.file_list()
        return out


def open_skill_zip(data: bytes) -> tuple[zipfile.ZipFile, list[zipfile.ZipInfo]]:
    """打开 zip 并做「不涉及解压」的初筛：大小、条目数、压缩方法、压缩比。

    返回 ``(zf, 有效条目列表)``；调用方负责 ``zf.close()``。
    这里先做能做的检查，是为了让「炸弹」在解压前就被拒——
    ``ZipFile.read`` 一旦开始写盘，磁盘就已经被占用了。
    """
    if not data:
        raise SkillPackageError("上传内容为空")
    if len(data) > MAX_ZIP_BYTES:
        raise SkillPackageError(
            f"压缩包过大（{len(data)} 字节，上限 {MAX_ZIP_BYTES // (1 << 20)}MB）"
        )
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise SkillPackageError(f"无法解析压缩包（需为 zip 格式）：{exc}") from exc
    infos = [info for info in zf.infolist() if not info.is_dir()]
    if not infos:
        zf.close()
        raise SkillPackageError("压缩包里没有任何文件")
    if len(infos) > MAX_ENTRIES:
        zf.close()
        raise SkillPackageError(
            f"压缩包文件过多（{len(infos)} 个，上限 {MAX_ENTRIES}）"
        )
    total_uncompressed = sum(int(info.file_size) for info in infos)
    total_compressed = max(1, sum(int(info.compress_size) for info in infos))
    if total_uncompressed > MAX_TOTAL_BYTES:
        zf.close()
        raise SkillPackageError(
            f"压缩包解压后过大（{total_uncompressed} 字节，"
            f"上限 {MAX_TOTAL_BYTES // (1 << 20)}MB）"
        )
    if total_uncompressed > MAX_COMPRESSION_RATIO * total_compressed:
        zf.close()
        raise SkillPackageError(
            f"压缩比异常（{total_uncompressed / total_compressed:.0f}:1，"
            f"上限 {MAX_COMPRESSION_RATIO}:1），疑似压缩炸弹"
        )
    for info in infos:
        if int(info.file_size) > MAX_FILE_BYTES:
            zf.close()
            raise SkillPackageError(
                f"条目 {_entry_name(info)!r} 过大（{info.file_size} 字节，"
                f"上限 {MAX_FILE_BYTES // (1 << 20)}MB）"
            )
        if info.file_size > MAX_ENTRY_RATIO * max(1, int(info.compress_size)):
            zf.close()
            raise SkillPackageError(
                f"条目 {_entry_name(info)!r} 压缩比异常，疑似压缩炸弹"
            )
    check_zip_methods(infos)
    return zf, infos


def parse_skill_zip(data: bytes, *, filename: str = "") -> SkillPackage:
    """把一个 zip 解析成 ``SkillPackage``（纯内存，不写盘）。

    步骤与 ARTEX ``fsUploadSkill`` 一一对应：定位**最浅**的 SKILL.md → 它的目录
    就是包内根 → 只取根之下的条目 → 逐条校验路径与体积 → 校验清单与 entry。
    """
    zf, infos = open_skill_zip(data)
    try:
        named: list[tuple[str, zipfile.ZipInfo]] = []
        for info in infos:
            name = _entry_name(info).replace("\\", "/")
            if is_junk_entry(name):
                continue
            named.append((name, info))
        if not named:
            raise SkillPackageError("压缩包里没有有效文件（只有打包残留？）")
        skill_md = None
        for name, info in named:
            if name.rsplit("/", 1)[-1] != SKILL_MD:
                continue
            if skill_md is None or name.count("/") < skill_md[0].count("/"):
                skill_md = (name, info)
        if skill_md is None:
            raise SkillPackageError(
                "压缩包内未找到 SKILL.md（可放在根目录，或单一顶层目录下）"
            )
        root = skill_md[0].rsplit("/", 1)[0] if "/" in skill_md[0] else ""
        prefix = f"{root}/" if root else ""
        manifest_text = _read_entry(zf, skill_md[1]).decode("utf-8", errors="replace")
        manifest = SkillManifest.from_frontmatter(manifest_text)
        files: dict[str, bytes] = {}
        for name, info in named:
            if prefix and not name.startswith(prefix):
                # 根之外的条目（同级第二个 skill、或根目录里的散文件）一律忽略：
                # 「只装一个 skill」是上传接口的契约。
                continue
            rel = name[len(prefix):]
            if not rel:
                continue
            clean = skill_rel_path(rel)
            if clean in files:
                raise SkillPackageError(f"压缩包内有重复路径：{clean!r}")
            files[clean] = _read_entry(zf, info)
        if SKILL_MD not in files:
            raise SkillPackageError("解压后缺少 SKILL.md")
        if not manifest.name:
            # 名字从包结构兜底推导：顶层目录名 → 文件名主干。
            stem = filename.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
            manifest.name = (root.rsplit("/", 1)[-1] if root
                             else (stem.rsplit(".", 1)[0] if stem else ""))
        manifest.validate()
        if manifest.entry not in files:
            raise SkillPackageError(
                f"清单里的 entry {manifest.entry!r} 不在包内（现有：{sorted(files)[:8]}）"
            )
        return SkillPackage(
            name=manifest.name,
            manifest=manifest,
            files=files,
            root=root,
            compressed_size=len(data),
        )
    finally:
        zf.close()


def build_skill_zip(files: Mapping[str, bytes | str],
                    *, root: str = "") -> bytes:
    """把 ``{相对路径: 内容}`` 打成 zip 字节流（测试与「导出 skill」都用它）。

    放在生产模块里而不是测试里：导出功能将来要用同一份实现，
    免得「导出的包装不回去」这种只有测试才 cover 的错。
    """
    buffer = io.BytesIO()
    prefix = f"{skill_rel_path(root)}/" if root else ""
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel, data in files.items():
            clean = skill_rel_path(rel)
            payload = data.encode("utf-8") if isinstance(data, str) else bytes(data)
            zf.writestr(prefix + clean, payload)
    return buffer.getvalue()


def manifest_json(manifest: SkillManifest) -> str:
    """清单的规范化 JSON（落盘成 ``.skill-manifest.json``）。"""
    return json.dumps(manifest.to_dict(), ensure_ascii=False, sort_keys=True, indent=2)


__all__ = [
    "BLOCKED_PATH_CHARS",
    "EMPTY_PERMISSIONS_ALLOWED",
    "MAX_COMPRESSION_RATIO",
    "MAX_ENTRIES",
    "MAX_ENTRY_RATIO",
    "MAX_FILE_BYTES",
    "MAX_REL_PATH_LEN",
    "MAX_TOTAL_BYTES",
    "MAX_ZIP_BYTES",
    "MethodNotAllowedError",
    "PERMISSION_METHODS",
    "SKILL_MD",
    "SUPPORTED_METHODS",
    "SkillExistsError",
    "SkillManifest",
    "SkillNotFoundError",
    "SkillPackage",
    "SkillPackageError",
    "ZIP_METHOD_NAMES",
    "assert_method_allowed",
    "assert_skill_name",
    "build_skill_zip",
    "check_zip_methods",
    "is_junk_entry",
    "manifest_json",
    "method_allowed",
    "open_skill_zip",
    "parse_frontmatter",
    "parse_skill_zip",
    "skill_rel_path",
    "split_frontmatter",
    "valid_skill_name",
]
