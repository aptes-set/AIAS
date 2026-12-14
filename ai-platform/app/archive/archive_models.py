"""任务归档的纯数据层：清单、条目、状态机、错误码、路径与 ID 归一化。

为什么单独一层「纯数据」
----------------------
归档这个功能的失败模式几乎全部集中在**边界**上，而不是在主流程里：

  · 解包时一条 ``../x`` 条目就能把文件写到受管目录之外（Go 版为此在
    ``extractTaskArchivePackage`` 里逐条校验 ``filepath.Clean`` + ``filepath.Rel``，
    且对 ``TypeSymlink`` 直接跳过）；
  · Windows 上 ``CON`` / ``aux.txt`` / 结尾带点的目录名不能作为普通文件名落盘，
    写下去会得到一个「看不见也删不掉」的残缺目录；
  · 同一个包在两个大小写不敏感的路径之间产生 ``Task.json`` 与 ``task.json``
    两个条目时，解包结果取决于文件系统的写入顺序——这类 bug 只在生产机的
    NTFS 上复现，单测的 ext4 永远看不到。

这些规则一旦散落到 service / package / store 里，就会出现「导出侧拦住了、导入侧
漏了」的偏差。所以本模块只做三件事，且**全部是纯函数或纯数据**：

  1. 路径净化 ``sanitize_relative_path``：拒绝绝对路径 / 驱动器号 / ``..`` /
     保留名 / 大小写冲突，只放行 POSIX 风格相对路径；
  2. ID 归一化 ``normalize_task_id`` / ``normalize_archive_id``：这些 ID 会拼进
     文件名（``task-{archive_id}.zip``），所以它们和路径一样危险；
  3. 清单结构 ``ArchiveEntry`` / ``ArchiveManifest``：包内每个文件的 sha256 与
     字节数，是「导出→删除→导入零丢失」唯一可验证的凭据。

``ArchiveError`` 带**错误码字符串**（不是异常类层次）。原因：错误码要穿过 HTTP
（``archive_api`` 映射状态码）、穿过 CLI、穿过告警文案，字符串最稳；异常子类在
跨进程边界时会退化成 ``Exception``，信息全丢。
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Iterable, Mapping

# --------------------------------------------------------------------- 格式常量

#: 当前包格式版本。升版本必须同时改 ``archive_package`` 的读取分支，
#: 否则「旧包能读、新包写坏」这种半升级状态会让恢复永久失败。
FORMAT_VERSION = 1

#: 能读的版本集合。空集合意味着所有包都被拒绝，所以它必须显式列出。
SUPPORTED_FORMAT_VERSIONS = (1,)

#: 包内固定成员名（POSIX 分隔符，zip 内部一律用 ``/``）。
MANIFEST_FILE = "manifest.json"
TASK_FILE = "task.json"
EVENTS_FILE = "events.jsonl"
TREE_FILE = "tree.json"
LOG_DIR = "logs"
LOG_SUFFIX = ".log"

#: 必需成员：少任何一个都不是本系统的包，直接拒绝而不是「尽力恢复」。
REQUIRED_MEMBERS = (MANIFEST_FILE, TASK_FILE, EVENTS_FILE, TREE_FILE)

PRODUCER = "aias-archive"

# --------------------------------------------------------------------- 错误码

# 归档错误码一律“人可读且可 grep”。前缀统一 archive_，便于日志过滤。
ERR_NOT_FOUND = "archive_not_found"
ERR_TASK_NOT_FOUND = "archive_task_not_found"
ERR_EXISTS = "archive_exists"
ERR_INVALID_ID = "archive_invalid_id"
ERR_PATH_UNSAFE = "archive_path_unsafe"
ERR_RESERVED_NAME = "archive_reserved_name"
ERR_CASE_CONFLICT = "archive_case_conflict"
ERR_DUPLICATE_PATH = "archive_duplicate_path"
ERR_BAD_PACKAGE = "archive_bad_package"
ERR_MISSING_MANIFEST = "archive_missing_manifest"
ERR_CHECKSUM = "archive_checksum_mismatch"
ERR_FORMAT = "archive_format_unsupported"
ERR_ZIP_CORRUPT = "archive_zip_corrupt"
ERR_TOO_LARGE = "archive_too_large"
ERR_QUOTA = "archive_quota_exceeded"
ERR_CONFLICT = "archive_conflict"
ERR_STATE = "archive_state_invalid"
ERR_DEPENDENCY = "archive_dependency"
ERR_IO = "archive_io_error"
ERR_BAD_REQUEST = "archive_bad_request"

#: 错误码 → HTTP 状态。放这里而不是 router 里，是为了让 CLI / worker 复用同一张表；
#: 也避免「router 认得、worker 不认得」导致同一个错误在两个入口给出不同结论。
ERROR_HTTP_STATUS: Mapping[str, int] = {
    ERR_NOT_FOUND: 404,
    ERR_TASK_NOT_FOUND: 404,
    ERR_EXISTS: 409,
    ERR_CONFLICT: 409,
    ERR_CASE_CONFLICT: 409,
    ERR_DUPLICATE_PATH: 409,
    ERR_STATE: 409,
    ERR_DEPENDENCY: 409,
    ERR_INVALID_ID: 422,
    ERR_PATH_UNSAFE: 422,
    ERR_RESERVED_NAME: 422,
    ERR_BAD_PACKAGE: 422,
    ERR_MISSING_MANIFEST: 422,
    ERR_CHECKSUM: 422,
    ERR_FORMAT: 422,
    ERR_ZIP_CORRUPT: 422,
    ERR_TOO_LARGE: 413,
    ERR_QUOTA: 413,
    ERR_BAD_REQUEST: 400,
    ERR_IO: 500,
}


class ArchiveError(Exception):
    """带错误码的归档异常。

    ``code`` 是稳定契约（前端/告警按它分流），``str(exc)`` 是给人看的中文说明。
    ``detail`` 放机器可用的附加信息（哪个路径、期望/实际 sha），它**不进**
    ``__str__``，避免把长哈希塞进告警标题。
    """

    def __init__(self, code: str, message: str, *,
                 detail: Mapping[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = str(code)
        self.message = str(message)
        self.detail = dict(detail or {})

    @property
    def http_status(self) -> int:
        """该错误在 HTTP 入口应映射成的状态码（未知码按 500 处理）。"""
        return int(ERROR_HTTP_STATUS.get(self.code, 500))

    def to_dict(self) -> dict[str, Any]:
        """给 API 用的结构化错误体（``code`` + ``message`` + ``detail``）。"""
        return {"code": self.code, "message": self.message, "detail": dict(self.detail)}

    def __repr__(self) -> str:  # pragma: no cover - 仅调试可读性
        return f"ArchiveError(code={self.code!r}, message={self.message!r})"


# --------------------------------------------------------------------- 状态机


class ArchiveState(str, Enum):
    """归档条目状态。

    状态机的形状来自「一个包要么完整可用、要么明确失败」这条硬要求，因此：

    ``QUEUED → ARCHIVING → READY``
        导出。只有 ``READY`` 才允许 restore / delete；``ARCHIVING`` 时包可能只有
        半个（本系统用 ``.partial`` 临时文件 + 原子 rename 规避，但索引行仍可能
        在 rename 之前就写了 ``ARCHIVING``，进程崩溃后要靠它判断「这个包不可信」）。

    ``READY → RESTORING → RESTORED``
        导入。``RESTORED`` 不是终态：同一个包还可以再恢复一次（换 ``rename`` 策略）。

    ``READY → DELETE_QUEUED → DELETING → DELETED``
        删除。包文件先改名成 ``.deleting-{id}`` 再删索引行，崩溃后靠残留文件续删。

    ``FAILED`` / ``DELETE_FAILED``
        保留现场。失败行**不删**，否则「为什么这个任务恢复不了」永远无解。
    """

    QUEUED = "queued"
    ARCHIVING = "archiving"
    READY = "ready"
    FAILED = "failed"
    RESTORING = "restoring"
    RESTORED = "restored"
    DELETE_QUEUED = "delete_queued"
    DELETING = "deleting"
    DELETED = "deleted"
    DELETE_FAILED = "delete_failed"

    @classmethod
    def coerce(cls, value: "ArchiveState | str | None") -> "ArchiveState | None":
        """把 ``str`` / ``None`` / 枚举统一成枚举；未知值抛 ``ERR_STATE``。

        与 ``notify_models.DeliveryState.coerce`` 同样的取舍：**未知状态不静默降级**。
        静默降级会造出「取值看着对、语义已丢」的行，比直接报错难查得多。
        """
        if value is None:
            return None
        if isinstance(value, cls):
            return value
        text = str(value).strip().lower()
        for item in cls:
            if item.value == text:
                return item
        raise ArchiveError(ERR_STATE, f"未知归档状态：{value!r}",
                           detail={"state": str(value)})

    @property
    def is_terminal(self) -> bool:
        """终态：不再有后台 worker 会推进它。"""
        return self in _TERMINAL_STATES

    @property
    def is_deletable(self) -> bool:
        """只有「包已经完整」的状态才允许删除。"""
        return self in (ArchiveState.READY, ArchiveState.RESTORED,
                        ArchiveState.FAILED, ArchiveState.DELETE_FAILED)

    @property
    def is_restorable(self) -> bool:
        """只有 ``READY`` / ``RESTORED`` 的包能恢复（后者的包仍在，可重复恢复）。"""
        return self in (ArchiveState.READY, ArchiveState.RESTORED)


_TERMINAL_STATES = frozenset({
    ArchiveState.READY, ArchiveState.FAILED, ArchiveState.RESTORED,
    ArchiveState.DELETED, ArchiveState.DELETE_FAILED,
})


def now_or(now: float | None) -> float:
    """统一时钟入口：``None`` 取墙钟。

    归档的所有写方法都接受 ``now``。单测要断言「同一毫秒内导出两个包，id 不冲突」
    以及「包创建时间来自注入时钟」，都不允许依赖真实时间的分辨率。
    """
    return float(time.time() if now is None else now)


def iso(ts: float) -> str:
    """时间戳 → 可读的 UTC ISO8601（日志回放的时间线用，不做本地时区换算）。"""
    try:
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(float(ts)))
    except (TypeError, ValueError, OverflowError):  # pragma: no cover - 畸形时间戳
        return ""


# --------------------------------------------------------------------- 路径净化

#: POSIX 绝对路径起始（归一化成 ``/`` 之后仍然以 ``/`` 开头）
_ABS_PREFIX = ("/",)
#: Windows 驱动器号：``C:`` / ``c:/x`` / ``C:..\x``
_DRIVE_RE = re.compile(r"^[A-Za-z]:")
#: 控制字符（含 NUL）：直接落盘会在 NTFS 上截断文件名，造成覆盖写
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
#: Windows 文件名非法字符。``:`` 也是驱动器/ADS 的分隔符，一并拒。
_WIN_ILLEGAL = set('<>:"|?*')

#: Windows 设备保留名（不带扩展名比较，``con.txt`` 同样不可用）
_WIN_RESERVED = frozenset(
    ["con", "prn", "aux", "nul"]
    + [f"com{i}" for i in range(1, 10)]
    + [f"lpt{i}" for i in range(1, 10)]
)

#: 单段最长 128：给 ``task-{archive_id}.zip`` 这类外层文件名留余量，
#: 也让「一层目录名过长」在 NTFS 的 255 上限之前就被拦住（中文按 UTF-8 占 3 字节）。
MAX_SEGMENT_CHARS = 128
#: 整条相对路径上限。包内路径会拼到解包根目录后面，必须留出根前缀的空间。
MAX_RELATIVE_CHARS = 400


def _reject(code: str, message: str, raw: Any) -> "ArchiveError":
    """构造带原始输入的拒绝异常（日志里要能看到攻击者到底写了什么）。"""
    return ArchiveError(code, message, detail={"input": str(raw)[:200]})


def is_reserved_name(segment: str) -> bool:
    """这一段是否是 Windows 保留设备名（比较时忽略扩展名与结尾空格）。"""
    stem = segment.split(".")[0].strip().lower()
    return stem in _WIN_RESERVED


def sanitize_relative_path(raw: str, *, field_name: str = "path") -> str:
    """把一条包内路径净化为 POSIX 相对路径；不安全就抛 ``ArchiveError``。

    这是**唯一**的路径准入点：导出时校验要写进去的成员名，导入时校验包里的每条
    条目名。两处用同一个函数，才不会出现「我们能写出去、但我们不敢读回来」。

    净化规则（顺序有讲究，先拒后规范化）：

      1. 空串 / 纯空白 / 非字符串 → ``ERR_PATH_UNSAFE``；
      2. 含控制字符 → 拒（NUL 会让 ``open`` 截断文件名，后面的校验全部落空）；
      3. ``\\`` 统一成 ``/``（zip 条目规范是 ``/``，但 Windows 手工造的包会是 ``\\``）；
      4. 绝对路径（``/x``、``//server/share``、``C:/x``、``C:x``）→ 拒；
      5. 任何一段是 ``..`` → 拒。注意在**规范化之前**判断，所以
         ``a/../../b`` 与 ``..`` 一样被拒，不会被 ``Clean`` 洗成 ``b``；
      6. 每段不能是保留名、不能以点或空格结尾、不能含 ``<>:"|?*``；
      7. 累加长度上限。``.`` 与空段被静默折叠（``a//./b`` → ``a/b``），
         因为它们不改变目标位置，拒掉只会让合法的 ``./a`` 也用不了。

    返回值的分隔符恒为 ``/``，且不含首尾斜杠。
    """
    if not isinstance(raw, str):
        raise _reject(ERR_PATH_UNSAFE, f"{field_name} 必须是字符串", raw)
    text = raw.strip()
    if not text:
        raise _reject(ERR_PATH_UNSAFE, f"{field_name} 为空", raw)
    if _CONTROL_RE.search(text):
        raise _reject(ERR_PATH_UNSAFE, f"{field_name} 含控制字符", raw)

    text = text.replace("\\", "/")
    if text.startswith(_ABS_PREFIX):
        raise _reject(ERR_PATH_UNSAFE, f"{field_name} 是绝对路径", raw)
    if _DRIVE_RE.match(text):
        raise _reject(ERR_PATH_UNSAFE, f"{field_name} 含驱动器号", raw)

    raw_segments = [seg for seg in text.split("/") if seg not in ("", ".")]
    if not raw_segments:
        raise _reject(ERR_PATH_UNSAFE, f"{field_name} 归一化后为空", raw)

    cleaned: list[str] = []
    for segment in raw_segments:
        if segment == "..":
            # 先把每段单独拒掉，而不是先 join 再 Clean：``a/../..`` 的中间态
            # 也能逃出根目录，靠 Clean 兜底属于「碰巧对」，换个实现就漏。
            raise _reject(ERR_PATH_UNSAFE, f"{field_name} 含上级目录 '..'", raw)
        if len(segment) > MAX_SEGMENT_CHARS:
            raise _reject(ERR_PATH_UNSAFE,
                          f"{field_name} 单段超过 {MAX_SEGMENT_CHARS} 字符", raw)
        if is_reserved_name(segment):
            raise _reject(ERR_RESERVED_NAME, f"{field_name} 命中保留名 {segment!r}", raw)
        if segment.endswith(" ") or segment.endswith("."):
            # NTFS 会静默去掉结尾空格/点，于是 ``a`` 与 ``a.`` 变成同一个文件：
            # 包内两条不同条目会互相覆盖，解包结果不可复现。
            raise _reject(ERR_RESERVED_NAME,
                          f"{field_name} 以空格或点结尾 {segment!r}", raw)
        if _WIN_ILLEGAL & set(segment):
            raise _reject(ERR_RESERVED_NAME,
                          f"{field_name} 段内含 Windows 非法字符 {segment!r}", raw)
        cleaned.append(segment)

    result = "/".join(cleaned)
    if len(result) > MAX_RELATIVE_CHARS:
        raise _reject(ERR_PATH_UNSAFE,
                      f"{field_name} 超过 {MAX_RELATIVE_CHARS} 字符", raw)
    return result


def _normalize_identifier(raw: Any, *, kind: str, max_len: int) -> str:
    """ID 归一化的公共实现（task_id / archive_id 共用）。

    ID 会拼进文件名，所以规则和路径一样严，但更保守：只放行
    ``[A-Za-z0-9][A-Za-z0-9._-]*``，且 ``.`` / ``..`` 永远不合法。
    """
    if raw is None:
        raise ArchiveError(ERR_INVALID_ID, f"{kind} 不能为空")
    if isinstance(raw, bool):  # bool 是 int 的子类，先挡掉
        raise ArchiveError(ERR_INVALID_ID, f"{kind} 不能是布尔值")
    if isinstance(raw, int):
        text = str(raw)
    elif isinstance(raw, str):
        text = raw.strip()
    else:
        raise ArchiveError(ERR_INVALID_ID,
                           f"{kind} 必须是字符串或整数，收到 {type(raw).__name__}")
    if not text:
        raise ArchiveError(ERR_INVALID_ID, f"{kind} 为空")
    if len(text) > int(max_len):
        raise ArchiveError(ERR_INVALID_ID,
                           f"{kind} 超过 {max_len} 字符",
                           detail={"input": text[:80]})
    if text in (".", ".."):
        raise ArchiveError(ERR_INVALID_ID, f"{kind} 不能是 '.' 或 '..'",
                           detail={"input": text})
    if "/" in text or "\\" in text or ":" in text:
        raise ArchiveError(ERR_INVALID_ID, f"{kind} 不能含路径分隔符",
                           detail={"input": text[:80]})
    if _CONTROL_RE.search(text):
        raise ArchiveError(ERR_INVALID_ID, f"{kind} 含控制字符",
                           detail={"input": text[:80]})
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", text):
        raise ArchiveError(ERR_INVALID_ID,
                           f"{kind} 只允许字母数字与 . _ -（且不能以 . _ - 开头）",
                           detail={"input": text[:80]})
    if is_reserved_name(text):
        raise ArchiveError(ERR_INVALID_ID, f"{kind} 命中保留名", detail={"input": text})
    return text


def normalize_task_id(raw: Any) -> str:
    """任务 ID 归一化。任务 ID 出现在文件名与包内清单里，必须绝对安全。"""
    return _normalize_identifier(raw, kind="task_id", max_len=64)


def normalize_archive_id(raw: Any) -> str:
    """归档 ID 归一化。上限放到 96：``{task_id}-{13 位毫秒}`` 会超过 64。"""
    return _normalize_identifier(raw, kind="archive_id", max_len=96)


def ensure_unique_paths(paths: Iterable[str]) -> list[str]:
    """校验一组成员路径「精确唯一且大小写不冲突」，返回保持原顺序的列表。

    为什么大小写也要比：Windows / macOS 默认大小写不敏感。包里有 ``Task.json``
    与 ``task.json`` 时，在 Linux 上解包出两个文件，在 Windows 上后写的那个
    直接覆盖前一个——而 zip 的读者只看到「两条条目」，hash 校验全过，数据却是错的。
    这种包必须在**导入侧**拒绝，而不是等它在生产机上覆盖掉别人的任务。
    """
    out: list[str] = []
    exact: set[str] = set()
    folded: dict[str, str] = {}
    for item in paths:
        path = sanitize_relative_path(item, field_name="member")
        if path in exact:
            raise ArchiveError(ERR_DUPLICATE_PATH, f"包内存在重复条目：{path}",
                               detail={"path": path})
        low = path.lower()
        if low in folded and folded[low] != path:
            raise ArchiveError(
                ERR_CASE_CONFLICT,
                f"包内条目大小写冲突：{folded[low]!r} 与 {path!r}",
                detail={"a": folded[low], "b": path},
            )
        exact.add(path)
        folded[low] = path
        out.append(path)
    return out


# --------------------------------------------------------------------- 哈希工具


def sha256_bytes(data: bytes) -> str:
    """字节串 sha256（小写十六进制）。包内条目的 ``sha256`` 一律用这个。"""
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Any, *, chunk: int = 1 << 20) -> str:
    """流式算文件 sha256。整包校验用：包可能很大，不能一次读进内存。"""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            block = handle.read(chunk)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def dumps_canonical(obj: Any) -> bytes:
    """规范化 JSON 字节。

    ``sort_keys`` + 固定分隔符 + ``ensure_ascii=False``：同样的对象永远得到同样的
    字节，于是「导出→导入→再导出」两次的 sha256 相等。没有这条，
    ``零丢失`` 就只能靠逐字段断言，无法用整体哈希兜住遗漏字段。
    """
    return json.dumps(obj, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def loads_json(data: bytes | str, *, what: str) -> Any:
    """解析 JSON，失败统一转成 ``ERR_BAD_PACKAGE``。"""
    try:
        if isinstance(data, bytes):
            data = data.decode("utf-8")
        return json.loads(data)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ArchiveError(ERR_BAD_PACKAGE, f"{what} 不是合法 JSON：{exc}") from exc


# --------------------------------------------------------------------- 清单条目


@dataclass(frozen=True)
class ArchiveEntry:
    """包内一个成员文件的元数据。

    ``size`` 与 ``sha256`` 都是**解压后**的：zip 自带 CRC32，但 CRC32 是
    32 位、可碰撞，且挡不住「压缩流被替换成另一份合法压缩流」。我们要的是
    「这个成员就是导出那一刻的那份字节」，所以用 sha256。
    """

    path: str
    size: int
    sha256: str
    kind: str = "file"

    def to_dict(self) -> dict[str, Any]:
        return {"path": self.path, "size": int(self.size),
                "sha256": self.sha256, "kind": self.kind}

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "ArchiveEntry":
        """从清单行还原；缺字段即坏包（宁可拒绝，也不要补默认值）。"""
        if not isinstance(raw, Mapping):
            raise ArchiveError(ERR_BAD_PACKAGE, "清单条目不是对象")
        try:
            path = sanitize_relative_path(str(raw["path"]), field_name="entry.path")
            size = int(raw["size"])
        except KeyError as exc:
            raise ArchiveError(ERR_BAD_PACKAGE, f"清单条目缺字段 {exc}") from exc
        except (TypeError, ValueError) as exc:
            raise ArchiveError(ERR_BAD_PACKAGE, f"清单条目 size 非法：{exc}") from exc
        digest = str(raw.get("sha256") or "").strip().lower()
        if len(digest) != 64 or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ArchiveError(ERR_CHECKSUM, f"清单条目 sha256 非法：{path}",
                               detail={"path": path, "sha256": digest})
        if size < 0:
            raise ArchiveError(ERR_BAD_PACKAGE, f"清单条目 size 为负：{path}")
        return cls(path=path, size=size, sha256=digest,
                   kind=str(raw.get("kind") or "file"))

    def matches(self, data: bytes) -> bool:
        """内容是否与该条目登记的一致（长度先比，避免大文件白算哈希）。"""
        return len(data) == int(self.size) and sha256_bytes(data) == self.sha256


@dataclass
class ArchiveManifest:
    """归档包的清单（``manifest.json``）。

    清单是包的「目录页」：它描述包内有什么、每个成员多大、哈希是多少、这个包
    属于哪个任务、依赖哪些任务。它**不**记录自身的哈希（自指），也不记录整包
    哈希——整包 sha256 落在索引行上（``archive_store``），因为整包哈希要等
    ``manifest.json`` 写完之后才能算出来。
    """

    task_id: str
    archive_id: str
    created_at: float = 0.0
    format_version: int = FORMAT_VERSION
    entries: list[ArchiveEntry] = field(default_factory=list)
    event_count: int = 0
    tree_nodes: int = 0
    source_task_ids: list[str] = field(default_factory=list)
    label: str = ""
    producer: str = PRODUCER
    total_bytes: int = 0
    warnings: list[str] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)

    # ---------------------------------------------------------------- 构造

    def add_bytes(self, path: str, data: bytes, *, kind: str = "file") -> ArchiveEntry:
        """登记一个成员：先净化路径，再算 size/sha256。

        导出侧只走这一个入口，保证「写进去的成员」与「清单里登记的成员」永远同源。
        """
        clean = sanitize_relative_path(path, field_name="member")
        for existing in self.entries:
            if existing.path.lower() == clean.lower():
                raise ArchiveError(ERR_CASE_CONFLICT,
                                   f"成员路径冲突：{existing.path!r} 与 {clean!r}",
                                   detail={"a": existing.path, "b": clean})
        entry = ArchiveEntry(path=clean, size=len(data),
                             sha256=sha256_bytes(data), kind=kind)
        self.entries.append(entry)
        self.total_bytes += entry.size
        return entry

    # ---------------------------------------------------------------- 查询

    def entry_for(self, path: str) -> ArchiveEntry | None:
        """按路径取条目（不做大小写折叠：清单内部的路径是精确的）。"""
        for entry in self.entries:
            if entry.path == path:
                return entry
        return None

    def paths(self) -> list[str]:
        return [entry.path for entry in self.entries]

    def sorted_entries(self) -> list[ArchiveEntry]:
        """按路径排序的条目。

        写入顺序必须确定：zip 的中央目录顺序会改变整包 sha256，排序后
        「同一份任务导两次」才得到同一个哈希（幂等导出的前提）。
        """
        return sorted(self.entries, key=lambda entry: entry.path)

    def summary(self) -> dict[str, Any]:
        """给 API/列表用的摘要（不含逐条 entry，避免列表响应过大）。"""
        return {
            "task_id": self.task_id,
            "archive_id": self.archive_id,
            "created_at": float(self.created_at),
            "format_version": int(self.format_version),
            "entry_count": len(self.entries),
            "event_count": int(self.event_count),
            "tree_nodes": int(self.tree_nodes),
            "total_bytes": int(self.total_bytes),
            "source_task_ids": list(self.source_task_ids),
            "label": self.label,
            "warnings": list(self.warnings),
        }

    # ---------------------------------------------------------------- 序列化

    def to_dict(self) -> dict[str, Any]:
        """稳定序列化（字段顺序固定，方便人读与 diff）。"""
        payload: dict[str, Any] = {
            "producer": self.producer,
            "format_version": int(self.format_version),
            "archive_id": self.archive_id,
            "task_id": self.task_id,
            "created_at": float(self.created_at),
            "event_count": int(self.event_count),
            "tree_nodes": int(self.tree_nodes),
            "source_task_ids": list(self.source_task_ids),
            "label": self.label,
            "total_bytes": int(self.total_bytes),
            "entries": [entry.to_dict() for entry in self.sorted_entries()],
            "warnings": list(self.warnings),
        }
        if self.extra:
            payload["extra"] = dict(self.extra)
        return payload

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "ArchiveManifest":
        """从 ``manifest.json`` 还原并校验。

        校验失败一律抛 ``ArchiveError``：导入侧不允许「尽力而为」地修包，
        因为修出来的任务会带着错误的字段悄悄回到生产库。
        """
        if not isinstance(raw, Mapping):
            raise ArchiveError(ERR_MISSING_MANIFEST, "manifest.json 不是对象")
        version = int(raw.get("format_version") or 0)
        if version not in SUPPORTED_FORMAT_VERSIONS:
            raise ArchiveError(
                ERR_FORMAT,
                f"不支持的归档格式版本 {version}（支持 {list(SUPPORTED_FORMAT_VERSIONS)}）",
                detail={"format_version": version},
            )
        try:
            task_id = normalize_task_id(raw["task_id"])
            archive_id = normalize_archive_id(raw["archive_id"])
        except KeyError as exc:
            raise ArchiveError(ERR_BAD_PACKAGE, f"清单缺字段 {exc}") from exc

        raw_entries = raw.get("entries")
        if not isinstance(raw_entries, list) or not raw_entries:
            raise ArchiveError(ERR_BAD_PACKAGE, "清单 entries 为空")
        entries = [ArchiveEntry.from_dict(item) for item in raw_entries]
        ensure_unique_paths(entry.path for entry in entries)

        sources: list[str] = []
        for item in raw.get("source_task_ids") or []:
            try:
                sources.append(normalize_task_id(item))
            except ArchiveError as exc:  # 依赖 ID 坏掉不该让整个包不可读
                raise ArchiveError(ERR_DEPENDENCY,
                                   f"清单里的依赖任务 ID 非法：{item!r}") from exc

        manifest = cls(
            task_id=task_id,
            archive_id=archive_id,
            created_at=float(raw.get("created_at") or 0.0),
            format_version=version,
            entries=entries,
            event_count=int(raw.get("event_count") or 0),
            tree_nodes=int(raw.get("tree_nodes") or 0),
            source_task_ids=sources,
            label=str(raw.get("label") or ""),
            producer=str(raw.get("producer") or PRODUCER),
            total_bytes=int(raw.get("total_bytes") or 0),
            warnings=[str(item) for item in (raw.get("warnings") or [])],
            extra=dict(raw.get("extra") or {}),
        )
        expected = sum(entry.size for entry in entries)
        if manifest.total_bytes and manifest.total_bytes != expected:
            # 只记警告不拒绝：total_bytes 是缓存值，条目里的 size 才是权威。
            # 但差异必须留痕，否则「包大小对不上」会被当成 IO 问题排查半天。
            manifest.warnings.append(
                f"清单 total_bytes={manifest.total_bytes} 与条目合计 {expected} 不一致"
            )
        manifest.total_bytes = expected
        return manifest


def merge_warnings(*groups: Iterable[str]) -> list[str]:
    """合并去重的告警文案（保序）。告警要能原样回显给用户，所以不排序。"""
    out: list[str] = []
    seen: set[str] = set()
    for group in groups:
        for item in group:
            text = str(item).strip()
            if text and text not in seen:
                seen.add(text)
                out.append(text)
    return out


__all__ = [
    "FORMAT_VERSION",
    "SUPPORTED_FORMAT_VERSIONS",
    "MANIFEST_FILE",
    "TASK_FILE",
    "EVENTS_FILE",
    "TREE_FILE",
    "LOG_DIR",
    "LOG_SUFFIX",
    "REQUIRED_MEMBERS",
    "PRODUCER",
    "ERROR_HTTP_STATUS",
    "ArchiveError",
    "ArchiveState",
    "ArchiveEntry",
    "ArchiveManifest",
    "ERR_NOT_FOUND",
    "ERR_TASK_NOT_FOUND",
    "ERR_EXISTS",
    "ERR_INVALID_ID",
    "ERR_PATH_UNSAFE",
    "ERR_RESERVED_NAME",
    "ERR_CASE_CONFLICT",
    "ERR_DUPLICATE_PATH",
    "ERR_BAD_PACKAGE",
    "ERR_MISSING_MANIFEST",
    "ERR_CHECKSUM",
    "ERR_FORMAT",
    "ERR_ZIP_CORRUPT",
    "ERR_TOO_LARGE",
    "ERR_QUOTA",
    "ERR_CONFLICT",
    "ERR_STATE",
    "ERR_DEPENDENCY",
    "ERR_IO",
    "ERR_BAD_REQUEST",
    "is_reserved_name",
    "sanitize_relative_path",
    "normalize_task_id",
    "normalize_archive_id",
    "ensure_unique_paths",
    "sha256_bytes",
    "sha256_file",
    "dumps_canonical",
    "loads_json",
    "now_or",
    "iso",
    "merge_warnings",
]
