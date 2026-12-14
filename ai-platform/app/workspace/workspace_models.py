"""工区（workspace）的数据模型与路径净化。

ARTEX 的工区是一个**全局共享目录**（``s.m.dir``），所有 agent 往同一个坑里写文件，
浏览/读/写/删全部靠 ``wsResolve`` 的 ``filepath.Clean("/"+rel)`` 把 ``..`` 折平来兜住
越界（server/workspace.go:29-38）。AIAS 这边多一条硬要求：**按 task 隔离**。
一个任务既不该看见、也不该写坏另一个任务的产物，否则「A 任务删了 B 任务的证据」
在报告阶段是完全不可解释的事故。

于是这里的净化分三层，任何一层单独都不够：

1. ``normalize_relpath``——只看字符串。拒绝 ``..``、绝对路径、驱动器号、UNC、
   控制字符、Windows 保留名（``CON``/``NUL``/``COM1``）、结尾点与空格。
   这一层是纯函数，可以脱离磁盘单测，也保证「非法路径」在碰文件系统之前就报错。
2. ``resolve_inside``——看磁盘。``Path.resolve()`` 之后必须仍在任务根目录之内，
   这样「根目录里被塞了一个指向 ``C:\\Windows`` 的符号链接」也过不去。
   Go 的 ``strings.HasPrefix`` 前缀比较在 Windows 上对大小写/短名不敏感，
   Python 这边用 ``Path.parents`` 做的是**解析后**的结构比较，不靠字符串前缀。
3. ``assert_task_scope``——看语义。请求里的 task_id 必须等于调用方声明的 task_id，
   这是「跨任务访问必须拒绝」的最后一句话，写在模型层而不是路由层，
   免得将来多一个调用方就漏一次。

难度在于第 1 层不能太宽也不能太严：太宽会放过 ``%2e%2e``（双重编码）与
``CON.txt``（Windows 设备名带扩展名仍然解析成设备）；太严会把中文文件名、
带空格的产物名全部拒掉，而报告里的附件名恰恰经常是中文。这里的取舍是
**黑名单拒绝 + 白名单校验**：ASCII 危险字符一个不放，非 ASCII 一律按合法处理
（只额外挡掉 Cf/Co/Cs 与控制字符），这样 ``漏洞证据-01.txt`` 能用，
``..\\x`` 与 ``CON`` 不行。
"""

from __future__ import annotations

import hashlib
import os
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping

# ---------------------------------------------------------------- 常量与异常


#: 相对路径总长度上限。ARTEX 的 skillRelPath 用 512，这里对齐同一个数量级：
#: 更长的路径在 Windows 上会先撞 MAX_PATH，报错信息反而更难懂。
MAX_PATH_LEN = 512

#: 单段（文件名/目录名）长度上限，NTFS 的限制是 255 个 UTF-16 单元。
MAX_SEGMENT_LEN = 255

#: 不允许出现在路径里的 ASCII 字符。
#: ``\`` 是 Windows 分隔符（留着会绕过 ``/`` 的段切分），``%`` 会养活双重编码
#: （``%252e%252e`` 在解码一次后仍是 ``%2e%2e``），``#``/``?`` 会在 URL 回程时截断路径，
#: 其余是 Windows 文件系统的保留字符。
BLOCKED_CHARS = '\\%#?*:"<>|'

#: Windows 设备名。带扩展名（``CON.txt``）仍然按设备解析，所以要按「主名」比较。
RESERVED_NAMES = frozenset(
    {"con", "prn", "aux", "nul"}
    | {f"com{i}" for i in range(1, 10)}
    | {f"lpt{i}" for i in range(1, 10)}
    | {"conin$", "conout$"}
)

#: 允许的 task_id 字符集：uuid hex / 数字 id / 带横线的短名都覆盖到。
_TASK_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")

#: 驱动器号前缀（``C:`` / ``c:``）——即使后面接的是相对路径也必须拒，
#: 因为 ``C:foo`` 在 Windows 上是「C 盘当前目录下的 foo」，语义完全不可控。
_DRIVE_RE = re.compile(r"^[A-Za-z]:")


class WorkspaceError(ValueError):
    """工区操作的基类异常。路由层据此回 4xx，不必区分内部细节。"""

    status_code = 400


class PathRejected(WorkspaceError):
    """路径非法（越界、绝对、保留名、超长、符号链接逃逸……）。"""

    status_code = 400


class QuotaExceeded(WorkspaceError):
    """超过配额（文件数 / 总字节 / 单文件字节）。"""

    status_code = 413


class TaskIsolationError(WorkspaceError):
    """跨任务访问：请求的 task_id 与声明的 task_id 不一致。"""

    status_code = 403


class WorkspaceFileMissing(WorkspaceError):
    """目标文件不存在（而不是路径非法）。"""

    status_code = 404


# ---------------------------------------------------------------- 路径净化


def _reject(reason: str, rel: str) -> "PathRejected":
    return PathRejected(f"非法路径 {rel!r}：{reason}")


def _check_rune(ch: str, rel: str) -> None:
    """单个字符的合法性检查。

    顺序有意如此：先挡 ASCII 危险字符，再挡控制/格式字符，最后才看空白。
    这样 ``\\u202e``（RLO，可让文件名视觉反转）与 ``\\ufeff`` 都会被挡，
    而全角/中文正常放过。
    """
    code = ord(ch)
    if code < 0x20 or code == 0x7F:
        raise _reject("包含控制字符", rel)
    if ch in BLOCKED_CHARS:
        raise _reject(f"包含禁用字符 {ch!r}", rel)
    category = unicodedata.category(ch)
    if category in ("Cf", "Co", "Cs"):
        # Cf: 零宽连接符/双向覆盖；Co: 私用区；Cs: 代理项（半个 emoji）。
        raise _reject(f"包含不可见字符 U+{code:04X}", rel)
    if ch != " " and ch.isspace():
        # NBSP / 全角空格：看起来是空格，其实是另一个字符，同名文件会打架。
        raise _reject(f"包含非常规空白 U+{code:04X}", rel)


def _check_segment(segment: str, rel: str) -> None:
    """单段（目录名或文件名）的检查：长度、保留名、结尾点/空格。"""
    if not segment:
        raise _reject("存在空路径段", rel)
    if segment in (".", ".."):
        raise _reject("存在 . 或 .. 路径段", rel)
    if len(segment) > MAX_SEGMENT_LEN:
        raise _reject(f"单段超过 {MAX_SEGMENT_LEN} 字符", rel)
    # Windows 会把 "x." / "x " 自动裁成 "x"，于是 "a.txt." 与 "a.txt" 落到同一个文件；
    # 拒掉结尾的点/空格，等于拒掉这条「同名不同串」的碰撞路径。
    if segment[-1] in (".", " "):
        raise _reject("路径段以点或空格结尾", rel)
    stem = segment.split(".", 1)[0].strip().lower()
    if stem in RESERVED_NAMES:
        raise _reject(f"{stem!r} 是 Windows 保留设备名", rel)


def normalize_relpath(rel: str) -> str:
    """把用户给的相对路径规范化成 ``a/b/c`` 形式；非法就抛 ``PathRejected``。

    纯字符串函数，不碰磁盘（因此可以在任何平台上单测 Windows 语义）。
    返回的路径**一定**是相对、无 ``..``、无空段、带 ``/`` 分隔的。
    """
    if not isinstance(rel, str):
        raise PathRejected(f"路径必须是字符串，收到 {type(rel).__name__}")
    raw = rel
    if rel == "":
        raise _reject("路径为空", raw)
    if len(rel) > MAX_PATH_LEN:
        raise _reject(f"长度超过 {MAX_PATH_LEN}", raw)
    if "\x00" in rel:
        raise _reject("包含 NUL 字节", raw)

    # 反斜杠是 Windows 分隔符：统一成 "/" 之前必须先看它是不是 UNC 前缀。
    if rel.startswith("\\\\") or rel.startswith("//"):
        raise _reject("UNC 路径不被接受", raw)
    if _DRIVE_RE.match(rel):
        raise _reject("不接受驱动器号", raw)
    unified = rel.replace("\\", "/")
    if unified.startswith("/"):
        raise _reject("不接受绝对路径", raw)

    for ch in unified:
        _check_rune(ch, raw)

    segments = unified.split("/")
    # 首尾的空段也算非法：`a//b` 在多数 API 上等价 `a/b`，但两边语义不一致时
    # 就是绕过点（有的层先 Clean、有的层不 Clean），干脆一律拒。
    for segment in segments:
        _check_segment(segment, raw)
    return "/".join(segments)


def validate_task_id(task_id: str) -> str:
    """校验一个 task_id 是否可以当目录名用。

    task_id 会成为工区里的子目录名，所以它本身也必须过路径检查：
    只允许 ``[A-Za-z0-9._-]``，长度 ≤64，且不能是 ``..``。
    """
    if not isinstance(task_id, str):
        raise TaskIsolationError(f"task_id 必须是字符串，收到 {type(task_id).__name__}")
    value = task_id.strip()
    if not value:
        raise TaskIsolationError("task_id 不能为空")
    if ".." in value or not _TASK_ID_RE.match(value):
        raise TaskIsolationError(
            f"task_id {task_id!r} 非法：只允许字母/数字/._-，1~64 字符，且不能含 '..'"
        )
    return value


def assert_task_scope(task_id: str, requested_task_id: str) -> str:
    """确认「调用方声明的任务」与「请求里的任务」是同一个。

    这是跨任务隔离的语义闸门：先在语义层拒绝，再谈磁盘层。
    """
    declared = validate_task_id(task_id)
    requested = validate_task_id(requested_task_id)
    if declared != requested:
        raise TaskIsolationError(
            f"拒绝跨任务访问：当前任务 {declared} 不能操作任务 {requested} 的工区"
        )
    return declared


def resolve_inside(root: str | os.PathLike[str], rel: str) -> Path:
    """把相对路径解析成「确定在 root 之内」的绝对路径。

    先跑 ``normalize_relpath``（字符串层），再 ``resolve()``（磁盘层）后比较结构。
    两者都过才返回——只做其中一个的实现都会被某一类输入打穿：

    * 只做字符串：根目录里放一个指向外面的符号链接就逃逸了；
    * 只做 resolve：``C:foo`` 这类带驱动器号的相对路径会被当成合法相对路径。
    """
    clean = normalize_relpath(rel)
    root_path = Path(root)
    try:
        root_resolved = root_path.resolve(strict=False)
    except OSError as exc:  # pragma: no cover - 极端文件系统错误
        raise PathRejected(f"工区根目录不可解析：{exc}") from exc
    candidate = root_resolved / clean
    try:
        resolved = candidate.resolve(strict=False)
    except OSError as exc:  # pragma: no cover
        raise PathRejected(f"路径不可解析：{exc}") from exc
    if resolved != root_resolved and root_resolved not in resolved.parents:
        raise PathRejected(
            f"非法路径 {rel!r}：解析后落在工区之外（{resolved}）"
        )
    return resolved


def relpath_of(root: str | os.PathLike[str], target: str | os.PathLike[str]) -> str:
    """把绝对路径还原成工区相对路径（``/`` 分隔）；不在工区内则抛异常。"""
    root_resolved = Path(root).resolve(strict=False)
    target_resolved = Path(target).resolve(strict=False)
    if target_resolved == root_resolved:
        return ""
    if root_resolved not in target_resolved.parents:
        raise PathRejected(f"{target} 不在工区 {root} 之内")
    return target_resolved.relative_to(root_resolved).as_posix()


# ---------------------------------------------------------------- 内容判定


def looks_binary(data: bytes) -> bool:
    """二进制判定：ARTEX 用「有 NUL 或不是合法 UTF-8」（workspace.go:129）。

    照抄这个判据的好处是行为可预期：一份 GBK 编码的中文文本会被判成二进制，
    但我们不做转码猜测——猜错会把用户的证据文件改写坏。
    """
    if not data:
        return False
    if b"\x00" in data:
        return True
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return True
    return False


def sha256_of(data: bytes) -> str:
    """内容摘要（去重与「这一步产物和上一步一样」的判定都用它）。"""
    return hashlib.sha256(data).hexdigest()


def human_bytes(size: int) -> str:
    """人类可读的字节数，只用于报错信息。"""
    value = float(max(0, int(size)))
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f}{unit}" if unit == "B" else f"{value:.1f}{unit}"
        value /= 1024.0
    return f"{value:.1f}TB"  # pragma: no cover - 到不了


# ---------------------------------------------------------------- 数据模型


@dataclass
class WorkspaceFile:
    """一个工区文件的元信息（+ 可选内容）。

    刻意不存绝对路径：绝对路径属于存储实现的内部细节，泄漏到 API 层就会变成
    「不同部署下同一个任务返回不同字段」的不稳定契约。
    """

    path: str                  # 工区相对路径，"/" 分隔
    name: str = ""
    size: int = 0
    mtime: float = 0.0
    sha256: str = ""
    is_binary: bool = False
    content: str | None = None
    truncated: bool = False
    extra: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.name:
            self.name = self.path.rsplit("/", 1)[-1]

    def to_dict(self, *, include_content: bool = False) -> dict[str, Any]:
        """序列化。``content`` 默认不返回：列表接口不需要正文，别把磁盘读穿。"""
        out: dict[str, Any] = {
            "path": self.path,
            "name": self.name,
            "size": int(self.size),
            "mtime": float(self.mtime),
            "sha256": self.sha256,
            "is_binary": bool(self.is_binary),
            "truncated": bool(self.truncated),
        }
        if include_content:
            out["content"] = self.content
        if self.extra:
            out["extra"] = dict(self.extra)
        return out

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "WorkspaceFile":
        return cls(
            path=str(data.get("path") or ""),
            name=str(data.get("name") or ""),
            size=int(data.get("size") or 0),
            mtime=float(data.get("mtime") or 0.0),
            sha256=str(data.get("sha256") or ""),
            is_binary=bool(data.get("is_binary")),
            content=data.get("content"),
            truncated=bool(data.get("truncated")),
            extra=dict(data.get("extra") or {}),
        )


@dataclass
class QuotaPolicy:
    """单个任务的工区配额。

    三个上限各自挡一类事故：
    * ``max_file_bytes``：一次写入就把磁盘写满（工具返回了整段 HAR）；
    * ``max_files``：目录里堆十万个碎片文件（每个 step 存一个快照）；
    * ``max_bytes``：文件都不大，但累计起来把工区卷吃光。

    ``max_read_bytes`` 单独存在：读取超限不该报错，而该返回 ``truncated=True``
    的元信息（ARTEX 的 ``too_large`` 语义），否则前端永远看不到「为什么读不到」。
    """

    max_files: int = 2000
    max_bytes: int = 64 * 1024 * 1024
    max_file_bytes: int = 8 * 1024 * 1024
    max_read_bytes: int = 2 * 1024 * 1024

    def __post_init__(self) -> None:
        for name in ("max_files", "max_bytes", "max_file_bytes", "max_read_bytes"):
            value = int(getattr(self, name))
            if value <= 0:
                raise WorkspaceError(f"配额 {name} 必须为正数，收到 {value}")
            setattr(self, name, value)

    def as_dict(self) -> dict[str, int]:
        return {
            "max_files": self.max_files,
            "max_bytes": self.max_bytes,
            "max_file_bytes": self.max_file_bytes,
            "max_read_bytes": self.max_read_bytes,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> "QuotaPolicy":
        if not data:
            return cls()
        return cls(
            max_files=int(data.get("max_files") or 2000),
            max_bytes=int(data.get("max_bytes") or 64 * 1024 * 1024),
            max_file_bytes=int(data.get("max_file_bytes") or 8 * 1024 * 1024),
            max_read_bytes=int(data.get("max_read_bytes") or 2 * 1024 * 1024),
        )

    def check_file_size(self, size: int, *, path: str = "") -> None:
        """单文件字节上限。"""
        if size > self.max_file_bytes:
            raise QuotaExceeded(
                f"文件 {path or '<unnamed>'} 超过单文件上限 "
                f"{human_bytes(self.max_file_bytes)}（实际 {human_bytes(size)}）"
            )

    def check_totals(self, *, file_count: int, used_bytes: int,
                     path: str = "") -> None:
        """文件数与总字节上限（调用方已把「本次写入」算进去）。"""
        if file_count > self.max_files:
            raise QuotaExceeded(
                f"工区文件数超过上限 {self.max_files}"
                + (f"（写入 {path} 时触发）" if path else "")
            )
        if used_bytes > self.max_bytes:
            raise QuotaExceeded(
                f"工区占用超过上限 {human_bytes(self.max_bytes)}"
                + (f"（写入 {path} 时触发，实际 {human_bytes(used_bytes)}）" if path else "")
            )

    def remaining_bytes(self, used_bytes: int) -> int:
        """剩余可用字节（可能为 0，不会负数）。"""
        return max(0, self.max_bytes - int(used_bytes))


@dataclass
class WorkspaceUsage:
    """一个任务当前的工区用量快照（配额判定与列表接口共用）。"""

    task_id: str
    file_count: int = 0
    used_bytes: int = 0
    quota: QuotaPolicy = field(default_factory=QuotaPolicy)

    def to_dict(self) -> dict[str, Any]:
        quota = self.quota
        return {
            "task_id": self.task_id,
            "file_count": int(self.file_count),
            "used_bytes": int(self.used_bytes),
            "quota": quota.as_dict(),
            "free_bytes": quota.remaining_bytes(self.used_bytes),
            "file_pct": round(100.0 * self.file_count / quota.max_files, 2)
            if quota.max_files else 100.0,
            "byte_pct": round(100.0 * self.used_bytes / quota.max_bytes, 2)
            if quota.max_bytes else 100.0,
        }


def sort_entries(entries: Iterable[WorkspaceFile]) -> list[WorkspaceFile]:
    """目录在前、同类按名字（大小写不敏感）排序——与 ARTEX wsList 一致。

    工区里同时有 ``evidence/`` 目录和 ``report.md``，按字符串直接排会得到
    ``evidence/a.json`` 排在 ``report.md`` 前面的结果，人在 UI 上要滚很久。
    """
    def _key(item: WorkspaceFile) -> tuple[int, str]:
        is_dir = bool(item.extra.get("dir"))
        return (0 if is_dir else 1, item.path.lower())

    return sorted(entries, key=_key)


def quota_for(policy: QuotaPolicy | None, *, file_count: int,
              used_bytes: int) -> QuotaPolicy:
    """按当前用量返回「仍然可用」的配额视图（仅用于展示，不做拒绝判定）。

    存在的理由：前端想知道「还能写多少」，而 ``QuotaPolicy`` 表达的是绝对值。
    把减法集中在这里，避免每个调用方各写一遍 ``max_bytes - used`` 而算错负数。
    """
    base = policy or QuotaPolicy()
    return QuotaPolicy(
        max_files=max(1, base.max_files),
        max_bytes=max(1, base.max_bytes),
        max_file_bytes=max(1, min(base.max_file_bytes, base.remaining_bytes(used_bytes) or 1)),
        max_read_bytes=base.max_read_bytes,
    )


def estimate_transfer_bytes(data: str | bytes | bytearray | memoryview) -> int:
    """写入前的字节估算（str 按 UTF-8 算，别用 len）。"""
    if isinstance(data, str):
        return len(data.encode("utf-8"))
    if isinstance(data, (bytes, bytearray, memoryview)):
        return len(bytes(data))
    raise WorkspaceError(f"不支持的内容类型：{type(data).__name__}")


__all__ = [
    "BLOCKED_CHARS",
    "MAX_PATH_LEN",
    "MAX_SEGMENT_LEN",
    "PathRejected",
    "QuotaExceeded",
    "QuotaPolicy",
    "RESERVED_NAMES",
    "TaskIsolationError",
    "WorkspaceError",
    "WorkspaceFile",
    "WorkspaceFileMissing",
    "WorkspaceUsage",
    "assert_task_scope",
    "estimate_transfer_bytes",
    "human_bytes",
    "looks_binary",
    "normalize_relpath",
    "quota_for",
    "relpath_of",
    "resolve_inside",
    "sha256_of",
    "sort_entries",
    "validate_task_id",
]
