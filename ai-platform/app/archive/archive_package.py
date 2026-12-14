"""归档包（zip）的读写、两阶段换装、中断恢复与日志重放。

为什么是 zip（而 ARTEX 用 tar.zst）
-----------------------------------
语义对齐的是 ARTEX 的 ``task_archive_package.go``：**清单 + 数据成员 + 整包 sha256 +
临时文件原子改名**。容器格式换成 zip 只因为它是 CPython 标准库唯一能「随机访问
单成员、流式写、不引第三方依赖」的格式——归档功能不能因为少装一个 ``zstandard``
就整个不可用。代价是 zip 没有 tar 的「一次顺序写」，所以我们自己在写入前把条目
排序，让同一份任务导两次得到**同一个整包 sha256**（幂等导出）。

包内固定成员（顺序即写入顺序）：:

    manifest.json     清单：每个成员的 size/sha256、事件数、依赖任务、格式版本
    task.json         任务快照（真实存储 data/agent_tasks/{task_id}.json 的原样字节语义）
    events.jsonl      事件流，一行一条 JSON，保留原始顺序
    tree.json         攻击树/决策树快照
    logs/*.log        由事件重放出来的可读时间线（按类别分文件）

难点一：原子性
------------
写包走 ``.partial`` + ``os.replace``：rename 在同一文件系统内是原子的，所以
「读者要么看到旧包，要么看到完整新包」，永远看不到半个 zip。反过来，**换装**
（把包内容装回任务目录）无法用一次 rename 完成——它要覆盖多个文件，中途失败
会留下「一半新一半旧」的任务。这里用 ARTEX 的两阶段换装：

  1. **stage**：新内容先写到 ``.staging/{stage_id}/payload``，被覆盖的原文件先
     **复制**到 ``.staging/{stage_id}/backup``（复制而不是移动：原文件在 apply
     之前一直原封不动，任何时刻崩掉都还有完整原件）；
  2. **apply**：逐条 ``os.replace(staged → target)``，每完成一条就把「已应用」
     记进 journal；
  3. **commit**：写 ``committed`` 标记并删暂存目录；**rollback**：用 backup 覆盖
     回去，并把「本来不存在、现在存在」的目标删掉，于是目录**字节级**复原。

难点二：中断恢复
--------------
进程被强杀时，``.staging`` 下会留下三种残骸，必须能分辨并各自处理：
journal 缺失（还没开始搬，直接删）、全部 move 已生效（装成功了，只需清理）、
部分生效（回滚）。``recover_stages`` 用「目标的 sha256 是否等于 staged 的
sha256」判断每条 move 到底做没做，而不是数计数器——计数器在强杀时可能落后一格。

难点三：日志重放
-------------
事件是**增量**的、可能乱序（多 worker 并发 append）、可能缺 timestamp。
``replay_timeline`` 用 ``_seq``（如存在）优先、``timestamp`` 次之、写入顺序兜底
的三级排序，保证同一条事件流永远还原出同一条时间线；``render_logs`` 再把时间线
按类别切开落成 ``logs/*.log``——包在没有 AIAS 运行的机器上也能被人读懂。
"""

from __future__ import annotations

import io
import json
import os
import shutil
import tarfile
import threading
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping

try:  # A3-01：tar.zst 可选依赖；没装也不影响既有 zip
    import zstandard as zstd
except Exception:  # noqa: BLE001
    zstd = None  # type: ignore[assignment]

from app.common.fs import safe_rmtree
from app.archive.archive_models import (
    ERR_BAD_PACKAGE,
    ERR_CHECKSUM,
    ERR_IO,
    ERR_MISSING_MANIFEST,
    ERR_NOT_FOUND,
    ERR_PATH_UNSAFE,
    ERR_TOO_LARGE,
    ERR_ZIP_CORRUPT,
    EVENTS_FILE,
    LOG_DIR,
    LOG_SUFFIX,
    MANIFEST_FILE,
    REQUIRED_MEMBERS,
    TASK_FILE,
    TREE_FILE,
    ArchiveError,
    ArchiveManifest,
    dumps_canonical,
    ensure_unique_paths,
    iso,
    loads_json,
    normalize_task_id,
    sanitize_relative_path,
    sha256_bytes,
    sha256_file,
)

# --------------------------------------------------------------------- 限制

#: 单包最大字节（压缩后）。超过就不是「归档」而是「搬库」，该走别的流程。
MAX_PACKAGE_BYTES = 256 * 1024 * 1024
#: 解压后总字节上限。防 zip 炸弹：一个 1 MB 的包可以解出 100 GB。
MAX_EXPANDED_BYTES = 512 * 1024 * 1024
#: 成员数量上限。同样防炸弹，同时兜住「一个任务 10 万个事件文件」的畸形包。
MAX_ENTRIES = 20000
#: 单成员解压上限（事件文件本身有 1500 条环形上限，这里给足余量）。
MAX_MEMBER_BYTES = 64 * 1024 * 1024

_ZIP_COMPRESSLEVEL = 6
#: 固定 zip 日期时间：默认会用「当前时间」，那样同一份数据导两次整包 sha 不同，
#: 幂等导出与「哈希即身份」的判断全部失效。1980-01-01 是 zip 能表示的最小时间。
_ZIP_EPOCH = (1980, 1, 1, 0, 0, 0)

_DIR_MODE = 0o700
_FILE_MODE = 0o600

_WRITE_LOCK = threading.RLock()


# --------------------------------------------------------------------- 数据结构


@dataclass
class PackageStats:
    """一次写包的结果。``package_sha256`` 会被写进索引行，导入时按它校验整包。"""

    original_size: int = 0
    compressed_size: int = 0
    package_sha256: str = ""
    entry_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "original_size": int(self.original_size),
            "compressed_size": int(self.compressed_size),
            "package_sha256": self.package_sha256,
            "entry_count": int(self.entry_count),
        }


@dataclass
class PackageContent:
    """读包的结果：校验过的清单 + 解析后的任务/事件/树/日志。"""

    package_path: str
    manifest: ArchiveManifest
    task: dict[str, Any]
    events: list[dict[str, Any]]
    tree: dict[str, Any]
    logs: dict[str, str] = field(default_factory=dict)
    package_sha256: str = ""
    compressed_size: int = 0

    @property
    def task_id(self) -> str:
        return self.manifest.task_id

    @property
    def event_count(self) -> int:
        return len(self.events)

    def summary(self) -> dict[str, Any]:
        return {**self.manifest.summary(), "package_path": self.package_path,
                "package_sha256": self.package_sha256,
                "compressed_size": int(self.compressed_size),
                "logs": sorted(self.logs)}


# --------------------------------------------------------------------- 日志重放


def _event_sort_key(index: int, event: Mapping[str, Any]) -> tuple[int, float, int]:
    """事件排序键：``_seq`` 优先，其次 ``timestamp``，最后写入顺序。

    为什么不能只用 timestamp：``append_event`` 由多个 worker 线程调用，
    同一毫秒内的先后在 ``timestamp`` 上完全看不出来；而 ``_seq`` 是环形缓冲
    里自增的槽位，能区分「同毫秒内的两个事件」。两者都没有时（手工构造的包）
    用原始下标兜底，保证排序是**稳定**的。
    """
    seq = event.get("_seq")
    try:
        seq_key = int(seq) if seq is not None else 1 << 62
    except (TypeError, ValueError):
        seq_key = 1 << 62
    try:
        ts_key = float(event.get("timestamp") or 0.0)
    except (TypeError, ValueError):
        ts_key = 0.0
    return (seq_key, ts_key, index)


def replay_timeline(events: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """把事件流还原成一条确定的时间线。

    返回的每一项只保留「人看时间线需要的」字段：序号、时间、类别、事件类型、
    一句话摘要。原始事件仍原样存在 ``events.jsonl`` 里——重放是**只读派生**，
    不能因为重放逻辑有 bug 就丢掉原始数据。
    """
    items = [dict(event) for event in events if isinstance(event, Mapping)]
    indexed = list(enumerate(items))
    indexed.sort(key=lambda pair: _event_sort_key(pair[0], pair[1]))
    timeline: list[dict[str, Any]] = []
    for seq, (_, event) in enumerate(indexed, start=1):
        kind = str(event.get("type") or "unknown")
        timeline.append({
            "seq": seq,
            "timestamp": float(event.get("timestamp") or 0.0),
            "at": iso(event.get("timestamp") or 0.0),
            "kind": kind,
            "name": str(event.get("name") or ""),
            "summary": _summarize_event(event),
        })
    return timeline


def _summarize_event(event: Mapping[str, Any]) -> str:
    """给一条事件造一句话摘要（截断，绝不把 500 KB 的工具结果塞进日志）。"""
    for key in ("content", "message", "summary", "hint", "error"):
        value = event.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip().replace("\n", " ")[:300]
    result = event.get("result")
    if isinstance(result, Mapping):
        label = result.get("label") or result.get("risk_type") or result.get("status")
        if label:
            return str(label)[:300]
        try:
            return json.dumps(result, ensure_ascii=False, default=str)[:300]
        except (TypeError, ValueError):  # pragma: no cover - 极端畸形对象
            return "<unserializable result>"
    if result is not None and not isinstance(result, (dict, list)):
        return str(result)[:300]
    tree = event.get("tree")
    if isinstance(tree, Mapping):
        return f"tree 更新（{len(tree)} 个顶层键）"
    return ""


def _log_category(event: Mapping[str, Any]) -> str:
    """事件 → 日志文件类别。

    分类刻意粗：类别是给人翻包用的目录，不是查询维度。查询请读 ``events.jsonl``。
    """
    kind = str(event.get("type") or "").lower()
    if kind in ("tree", "tree_update"):
        return "tree"
    if kind in ("tool_call", "tool_result"):
        return "tools"
    if kind in ("error", "failed", "task_failed"):
        return "errors"
    if kind in ("report", "finalize", "task_done"):
        return "report"
    return "agent"


def render_logs(events: Iterable[Mapping[str, Any]]) -> dict[str, str]:
    """重放出 ``logs/<类别>.log`` 的文本内容（``路径 → 文本``）。

    每行格式固定：``<时间>  <序号>  <事件类型>  <摘要>``。序号是**全局**序号
    （时间线序号），所以 ``logs/tools.log`` 里出现 ``0042`` 时，``logs/agent.log``
    里也能找到同一时刻的 ``0042``——跨文件对时间要靠序号，不能靠时间戳。
    """
    buckets: dict[str, list[str]] = {}
    for item in replay_timeline(events):
        category = _log_category({"type": item["kind"]})
        line = "{at}  {seq:04d}  {kind:<12}  {summary}".format(
            at=item["at"] or "?", seq=item["seq"], kind=item["kind"],
            summary=item["summary"],
        )
        buckets.setdefault(category, []).append(line.rstrip())
    out: dict[str, str] = {}
    for category, lines in sorted(buckets.items()):
        header = f"# 类别：{category}（共 {len(lines)} 条，按事件序列重放）\n"
        out[f"{LOG_DIR}/{category}{LOG_SUFFIX}"] = header + "\n".join(lines) + "\n"
    return out


def count_tree_nodes(tree: Any) -> int:
    """数一下树里的节点数（只用于清单里的展示字段，不参与校验）。"""
    if not isinstance(tree, (Mapping, list)):
        return 0
    total = 1
    stack: list[Any] = [tree]
    while stack and total < 100000:
        node = stack.pop()
        if isinstance(node, Mapping):
            for key in ("children", "nodes", "branches", "attempts"):
                child = node.get(key)
                if isinstance(child, list):
                    total += len(child)
                    stack.extend(child[:2000])
        elif isinstance(node, list):
            for child in node[:2000]:
                if isinstance(child, (Mapping, list)):
                    stack.append(child)
    return total


# --------------------------------------------------------------------- 组装


def build_payload(
    task: Mapping[str, Any],
    events: Iterable[Mapping[str, Any]],
    tree: Mapping[str, Any] | None,
    *,
    task_id: str,
    archive_id: str,
    created_at: float,
    source_task_ids: Iterable[str] = (),
    label: str = "",
    extra_logs: Mapping[str, str] | None = None,
) -> tuple[ArchiveManifest, dict[str, bytes]]:
    """把「一个任务的全部状态」摊成 ``(清单, 成员字节)``。

    这一步是纯函数：不碰磁盘、不看时钟（时间由调用方传入）。于是它可以在单测里
    被反复调用断言「同样的输入 → 同样的字节」，而幂等导出的保证就建立在这上面。

    事件流**原样**落地（只去掉内部字段 ``_seq``）：导入时任务字段与事件条数必须
    与导出前逐个相等，任何「顺手规范化」都是数据丢失的开始。
    """
    clean_task_id = normalize_task_id(task_id)
    clean_events = [dict(item) for item in events if isinstance(item, Mapping)]
    for item in clean_events:
        item.pop("_seq", None)  # 内部序号不属于数据，重新导入后由 store 重新分配

    manifest = ArchiveManifest(
        task_id=clean_task_id,
        archive_id=str(archive_id),
        created_at=float(created_at),
        event_count=len(clean_events),
        source_task_ids=[normalize_task_id(item) for item in source_task_ids],
        label=str(label or ""),
    )
    manifest.extra.setdefault("task_state", str(task.get("state") or ""))
    manifest.extra.setdefault("task_url", str(task.get("url") or ""))
    manifest.extra.setdefault("user_id", task.get("user_id"))

    files: dict[str, bytes] = {}

    def _add(path: str, data: bytes, kind: str) -> None:
        files[path] = data
        manifest.add_bytes(path, data, kind=kind)

    _add(TASK_FILE, dumps_canonical(dict(task)), "task")
    _add(EVENTS_FILE, _render_jsonl(clean_events), "events")
    _add(TREE_FILE, dumps_canonical(dict(tree or {})), "tree")
    manifest.tree_nodes = count_tree_nodes(tree)

    logs = render_logs(clean_events)
    for path, text in logs.items():
        _add(path, text.encode("utf-8"), "log")
    for path, text in (extra_logs or {}).items():
        clean = sanitize_relative_path(path, field_name="log")
        _add(clean, str(text).encode("utf-8"), "log")

    ensure_unique_paths(files.keys())
    return manifest, files


def _render_jsonl(events: Iterable[Mapping[str, Any]]) -> bytes:
    """``events.jsonl``：一行一条 JSON，末尾必带换行。

    末尾换行不是洁癖：``wc -l``、``tail -f``、按行流式读取都以换行为界，
    少一个换行会让最后一个事件在某些工具里「不存在」。
    """
    lines = []
    for event in events:
        lines.append(json.dumps(event, ensure_ascii=False, sort_keys=True,
                                default=str, separators=(",", ":")))
    if not lines:
        return b""
    return ("\n".join(lines) + "\n").encode("utf-8")


def _parse_jsonl(data: bytes, *, what: str) -> list[dict[str, Any]]:
    """解析 ``events.jsonl``。空文件是合法的（零事件任务），坏行不合法。"""
    text = data.decode("utf-8", errors="replace")
    out: list[dict[str, Any]] = []
    for number, line in enumerate(text.splitlines(), start=1):
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ArchiveError(ERR_BAD_PACKAGE,
                               f"{what} 第 {number} 行不是合法 JSON：{exc}") from exc
        if not isinstance(item, dict):
            raise ArchiveError(ERR_BAD_PACKAGE, f"{what} 第 {number} 行不是对象")
        out.append(item)
    return out


# --------------------------------------------------------------------- 写包


def write_package(
    package_path: str | os.PathLike[str],
    files: Mapping[str, bytes],
    manifest: ArchiveManifest,
    *,
    overwrite: bool = False,
    archive_format: str = "zip",
) -> PackageStats:
    """把成员写成 zip 或确定性 tar.zst：临时文件 + 原子 rename。

    ``.partial`` 后缀不是装饰：``os.replace`` 之前任何时刻崩掉，目标路径上要么没有
    文件、要么还是旧的完整包。若直接往目标路径写，崩溃会留下一个能被
    ``zipfile`` 打开（中央目录缺失时不能，但成员级截断可以）的半包，
    导入侧会把它当成真包去恢复——那是最坏的一种数据事故。
    """
    target = Path(package_path)
    if target.exists() and not overwrite:
        raise ArchiveError(ERR_BAD_PACKAGE, f"归档包已存在：{target}",
                           detail={"path": str(target)})
    ensure_unique_paths(files.keys())
    # 清单与成员必须一一对应：导出侧只用 build_payload 生成两者，这里是内部断言。
    declared = {entry.path for entry in manifest.entries}
    actual = set(files)
    if declared != actual:
        raise ArchiveError(
            ERR_BAD_PACKAGE,
            f"清单与成员不一致：缺 {sorted(declared - actual)[:5]}，"
            f"多 {sorted(actual - declared)[:5]}",
        )

    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".partial")
    manifest_bytes = dumps_canonical(manifest.to_dict())
    original_size = len(manifest_bytes) + sum(len(data) for data in files.values())

    with _WRITE_LOCK:
        try:
            if temporary.exists():
                temporary.unlink()
            fmt = str(archive_format or "zip").strip().lower()
            if fmt == "zip":
                with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED,
                                     compresslevel=_ZIP_COMPRESSLEVEL,
                                     strict_timestamps=False) as archive:
                    archive.writestr(_zip_info(MANIFEST_FILE, len(manifest_bytes)),
                                     manifest_bytes)
                    for path in sorted(files):
                        data = files[path]
                        if len(data) > MAX_MEMBER_BYTES:
                            raise ArchiveError(
                                ERR_TOO_LARGE,
                                f"单个成员超过 {MAX_MEMBER_BYTES} 字节：{path}",
                                detail={"path": path, "size": len(data)},
                            )
                        archive.writestr(_zip_info(path, len(data)), data)
            elif fmt in ("tar.zst", "tarzst", "zst", "taz"):
                if zstd is None:
                    raise ArchiveError(ERR_BAD_PACKAGE,
                                       "tar.zst requires zstandard (not installed)")
                for path in sorted(files):
                    if len(files[path]) > MAX_MEMBER_BYTES:
                        raise ArchiveError(
                            ERR_TOO_LARGE,
                            f"单个成员超过 {MAX_MEMBER_BYTES} 字节：{path}",
                            detail={"path": path, "size": len(files[path])},
                        )
                with open(temporary, "wb") as raw:
                    cctx = zstd.ZstdCompressor(level=3)
                    with cctx.stream_writer(raw, closefd=False) as writer:
                        with tarfile.open(fileobj=writer, mode="w|") as archive:
                            entries = [(MANIFEST_FILE, manifest_bytes)] + [
                                (path, files[path]) for path in sorted(files)
                            ]
                            for name, data in entries:
                                info = tarfile.TarInfo(name=name)
                                info.size = len(data)
                                info.mtime = 0
                                info.mode = 0o600
                                info.uid = 0
                                info.gid = 0
                                info.uname = ""
                                info.gname = ""
                                archive.addfile(info, io.BytesIO(data))
            else:
                raise ArchiveError(ERR_BAD_PACKAGE,
                                   f"unsupported archive format: {archive_format!r}")
            # 整包 sha256 必须等压缩流结束（zip 中央目录 / zstd frame 写完）之后才能算，
            # 所以这里是「写 → 关 → 再读一遍算哈希 → 改名」。
            digest = sha256_file(temporary)
            compressed = temporary.stat().st_size
            os.replace(temporary, target)
        except BaseException:
            # 任何失败都不留半包：删掉临时文件后原样抛出。
            try:
                if temporary.exists():
                    temporary.unlink()
            except OSError:  # pragma: no cover - 删不掉也只能记着
                pass
            raise

    try:
        os.chmod(target, _FILE_MODE)
    except OSError:  # pragma: no cover - Windows 上 chmod 语义有限
        pass
    return PackageStats(original_size=original_size, compressed_size=compressed,
                        package_sha256=digest, entry_count=len(files) + 1)


def _zip_info(path: str, size: int) -> zipfile.ZipInfo:
    """构造固定时间戳的 ZipInfo，保证同内容 → 同字节 → 同整包哈希。"""
    info = zipfile.ZipInfo(filename=path, date_time=_ZIP_EPOCH)
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = (0o600 & 0xFFFF) << 16
    info.file_size = int(size)
    return info


# --------------------------------------------------------------------- 读包

_ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"


def _is_zstd_magic(path: str | os.PathLike[str]) -> bool:
    """按魔数识别 tar.zst（不依赖扩展名）。"""
    try:
        with open(path, "rb") as handle:
            return handle.read(4) == _ZSTD_MAGIC
    except OSError:
        return False


def _read_tar_zst_members(path: str | os.PathLike[str], *, max_expanded_bytes: int,
                          max_entries: int) -> dict[str, bytes]:
    if zstd is None:
        raise ArchiveError(ERR_BAD_PACKAGE, "tar.zst requires zstandard (not installed)")
    members: dict[str, bytes] = {}
    expanded = 0
    count = 0
    try:
        with open(path, "rb") as raw:
            reader = zstd.ZstdDecompressor().stream_reader(raw)
            try:
                with tarfile.open(fileobj=reader, mode="r|") as archive:
                    for member in archive:
                        if not member.isfile():
                            continue
                        count += 1
                        if count > int(max_entries):
                            raise ArchiveError(
                                ERR_TOO_LARGE,
                                f"归档包成员数 {count} 超过上限 {max_entries}")
                        name = str(member.name)
                        if name in members:
                            raise ArchiveError(ERR_BAD_PACKAGE,
                                               f"归档包成员重名：{name}")
                        size = int(member.size or 0)
                        if size > MAX_MEMBER_BYTES:
                            raise ArchiveError(ERR_TOO_LARGE,
                                               f"成员过大：{name}")
                        expanded += size
                        if expanded > int(max_expanded_bytes):
                            raise ArchiveError(
                                ERR_TOO_LARGE,
                                f"归档包解压后 {expanded} 字节超过上限 {max_expanded_bytes}")
                        handle = archive.extractfile(member)
                        data = handle.read() if handle is not None else b""
                        if len(data) != size:
                            raise ArchiveError(ERR_BAD_PACKAGE,
                                               f"归档包成员长度不符：{name}")
                        members[name] = data
            finally:
                closer = getattr(reader, "close", None)
                if callable(closer):
                    closer()
    except ArchiveError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ArchiveError(ERR_ZIP_CORRUPT, f"归档包 tar.zst 结构损坏：{exc}",
                           detail={"path": str(path)}) from exc
    return members


def _read_tar_zst_content(path: Path, *, digest: str, expected_task_id: str,
                          max_expanded_bytes: int, max_entries: int) -> PackageContent:
    members = _read_tar_zst_members(
        path, max_expanded_bytes=max_expanded_bytes, max_entries=max_entries)
    names = ensure_unique_paths(members.keys())
    if MANIFEST_FILE not in names:
        raise ArchiveError(ERR_MISSING_MANIFEST, f"归档包缺少 {MANIFEST_FILE}",
                           detail={"members": names[:20]})
    for required in REQUIRED_MEMBERS:
        if required not in names:
            raise ArchiveError(ERR_BAD_PACKAGE, f"归档包缺少必需成员 {required}",
                               detail={"members": names[:20]})
    manifest = ArchiveManifest.from_dict(loads_json(members[MANIFEST_FILE],
                                                   what=MANIFEST_FILE))
    if expected_task_id:
        want_task = normalize_task_id(expected_task_id)
        if manifest.task_id != want_task:
            raise ArchiveError(
                ERR_BAD_PACKAGE,
                f"包内任务 {manifest.task_id} 与期望任务 {want_task} 不一致",
                detail={"expected": want_task, "actual": manifest.task_id})
    payload: dict[str, bytes] = {}
    warnings: list[str] = []
    for entry in manifest.sorted_entries():
        if entry.path not in names:
            raise ArchiveError(ERR_BAD_PACKAGE,
                               f"清单登记的成员不在包内：{entry.path}",
                               detail={"path": entry.path})
        data = members[entry.path]
        if not entry.matches(data):
            raise ArchiveError(
                ERR_CHECKSUM,
                f"成员 {entry.path} 校验失败（大小或 sha256 不符）",
                detail={"path": entry.path, "expected": entry.sha256,
                        "actual": sha256_bytes(data), "size": len(data)})
        payload[entry.path] = data
    extra = [name for name in names
             if name != MANIFEST_FILE and manifest.entry_for(name) is None]
    if extra:
        warnings.append(f"包内有清单未登记的成员，已忽略：{extra[:5]}")
    manifest.warnings.extend(warnings)
    task = _require_object(payload[TASK_FILE], TASK_FILE)
    tree = _require_object(payload[TREE_FILE], TREE_FILE)
    events = _parse_jsonl(payload[EVENTS_FILE], what=EVENTS_FILE)
    if manifest.event_count and manifest.event_count != len(events):
        raise ArchiveError(
            ERR_BAD_PACKAGE,
            f"事件条数不符：清单 {manifest.event_count} 条，实际 {len(events)} 条",
            detail={"expected": manifest.event_count, "actual": len(events)})
    logs = {name: payload[name].decode("utf-8", errors="replace")
            for name in payload if name.startswith(f"{LOG_DIR}/")}
    return PackageContent(
        package_path=str(path), manifest=manifest, task=task, events=events,
        tree=tree, logs=logs, package_sha256=digest, compressed_size=path.stat().st_size)


def read_package(
    package_path: str | os.PathLike[str],
    *,
    expected_sha256: str = "",
    expected_task_id: str = "",
    max_bytes: int = MAX_PACKAGE_BYTES,
    max_expanded_bytes: int = MAX_EXPANDED_BYTES,
    max_entries: int = MAX_ENTRIES,
) -> PackageContent:
    """读包并**逐成员**校验，任何不合规都抛带错误码的 ``ArchiveError``。

    校验顺序（先便宜后昂贵）：
      1. 存在性与大小（``stat``，不读内容）；
      2. 整包 sha256（流式读一遍，只算哈希不解压）；
      3. zip 结构（``BadZipFile`` → ``ERR_ZIP_CORRUPT``）；
      4. 成员名净化（``../x``、``C:\\x``、``/abs`` → ``ERR_PATH_UNSAFE``）；
      5. 必需成员存在（缺 ``manifest.json`` → ``ERR_MISSING_MANIFEST``）；
      6. 清单解析与版本（→ ``ERR_FORMAT``）；
      7. 逐成员 size + sha256（→ ``ERR_CHECKSUM``）；
      8. 任务 ID 一致性（包属于别的任务 → ``ERR_BAD_PACKAGE``）。

    第 4 步对**所有**成员都做，包括我们不认识的多余成员：一个带穿越路径的包
    哪怕正文合法，也不该被本系统接受——它一旦被别的工具解开就会写到目录外。
    """
    path = Path(package_path)
    if not path.exists() or not path.is_file():
        raise ArchiveError(ERR_NOT_FOUND, f"归档包不存在：{path}",
                           detail={"path": str(path)})
    size = path.stat().st_size
    if size <= 0:
        raise ArchiveError(ERR_ZIP_CORRUPT, f"归档包为空文件：{path}",
                           detail={"path": str(path)})
    if size > int(max_bytes):
        raise ArchiveError(ERR_TOO_LARGE,
                           f"归档包 {size} 字节超过上限 {max_bytes}",
                           detail={"path": str(path), "size": size})

    digest = sha256_file(path)
    if expected_sha256:
        want = expected_sha256.strip().lower()
        if digest != want:
            raise ArchiveError(
                ERR_CHECKSUM,
                "归档包整体 sha256 不符（包被改动或索引行已过期）",
                detail={"path": str(path), "expected": want, "actual": digest},
            )

    if _is_zstd_magic(path):
        return _read_tar_zst_content(
            path, digest=digest, expected_task_id=expected_task_id,
            max_expanded_bytes=max_expanded_bytes, max_entries=max_entries)

    try:
        with zipfile.ZipFile(path, "r") as archive:
            members = archive.infolist()
            if len(members) > int(max_entries):
                raise ArchiveError(ERR_TOO_LARGE,
                                   f"归档包成员数 {len(members)} 超过上限 {max_entries}")
            names = ensure_unique_paths(info.filename for info in members)
            expanded = sum(int(info.file_size) for info in members)
            if expanded > int(max_expanded_bytes):
                raise ArchiveError(
                    ERR_TOO_LARGE,
                    f"归档包解压后 {expanded} 字节超过上限 {max_expanded_bytes}",
                )
            for info in members:
                if int(info.file_size) > MAX_MEMBER_BYTES:
                    raise ArchiveError(ERR_TOO_LARGE,
                                       f"成员过大：{info.filename}")
            if MANIFEST_FILE not in names:
                raise ArchiveError(ERR_MISSING_MANIFEST,
                                   f"归档包缺少 {MANIFEST_FILE}"
                                   f"（不是本系统的包或已被截断）",
                                   detail={"members": names[:20]})
            for required in REQUIRED_MEMBERS:
                if required not in names:
                    raise ArchiveError(ERR_BAD_PACKAGE,
                                       f"归档包缺少必需成员 {required}",
                                       detail={"members": names[:20]})

            manifest_bytes = archive.read(MANIFEST_FILE)
            manifest = ArchiveManifest.from_dict(loads_json(manifest_bytes,
                                                           what=MANIFEST_FILE))
            if expected_task_id:
                want_task = normalize_task_id(expected_task_id)
                if manifest.task_id != want_task:
                    raise ArchiveError(
                        ERR_BAD_PACKAGE,
                        f"包内任务 {manifest.task_id} 与期望任务 {want_task} 不一致",
                        detail={"expected": want_task, "actual": manifest.task_id},
                    )

            payload: dict[str, bytes] = {}
            warnings: list[str] = []
            for entry in manifest.sorted_entries():
                if entry.path not in names:
                    raise ArchiveError(ERR_BAD_PACKAGE,
                                       f"清单登记的成员不在包内：{entry.path}",
                                       detail={"path": entry.path})
                data = archive.read(entry.path)
                if not entry.matches(data):
                    raise ArchiveError(
                        ERR_CHECKSUM,
                        f"成员 {entry.path} 校验失败（大小或 sha256 不符）",
                        detail={"path": entry.path, "expected": entry.sha256,
                                "actual": sha256_bytes(data), "size": len(data)},
                    )
                payload[entry.path] = data
            extra = [name for name in names
                     if name != MANIFEST_FILE and manifest.entry_for(name) is None]
            if extra:
                warnings.append(f"包内有清单未登记的成员，已忽略：{extra[:5]}")
    except zipfile.BadZipFile as exc:
        raise ArchiveError(ERR_ZIP_CORRUPT, f"归档包 zip 结构损坏：{exc}",
                           detail={"path": str(path)}) from exc
    except OSError as exc:
        raise ArchiveError(ERR_IO, f"读取归档包失败：{exc}",
                           detail={"path": str(path)}) from exc

    manifest.warnings.extend(warnings)
    task = _require_object(payload[TASK_FILE], TASK_FILE)
    tree = _require_object(payload[TREE_FILE], TREE_FILE)
    events = _parse_jsonl(payload[EVENTS_FILE], what=EVENTS_FILE)
    if manifest.event_count and manifest.event_count != len(events):
        # 事件条数是「零丢失」的核心断言之一，清单与实体不符必须拒绝：
        # 这种情况通常意味着导出时环形缓冲正在回绕。
        raise ArchiveError(
            ERR_BAD_PACKAGE,
            f"事件条数不符：清单 {manifest.event_count} 条，实际 {len(events)} 条",
            detail={"expected": manifest.event_count, "actual": len(events)},
        )
    logs = {name: payload[name].decode("utf-8", errors="replace")
            for name in payload if name.startswith(f"{LOG_DIR}/")}
    return PackageContent(
        package_path=str(path),
        manifest=manifest,
        task=task,
        events=events,
        tree=tree,
        logs=logs,
        package_sha256=digest,
        compressed_size=size,
    )


def _require_object(data: bytes, what: str) -> dict[str, Any]:
    """成员必须是 JSON 对象（``task.json`` / ``tree.json``）。"""
    value = loads_json(data, what=what)
    if not isinstance(value, dict):
        raise ArchiveError(ERR_BAD_PACKAGE, f"{what} 不是 JSON 对象")
    return value


def peek_manifest(package_path: str | os.PathLike[str], *,
                  max_bytes: int = MAX_PACKAGE_BYTES) -> ArchiveManifest:
    """只读清单（列表/详情页用）。

    详情页不该为了显示「事件多少条」而把整个包解压一遍：``read_package`` 会逐成员
    校验，几十 MB 的包在列表里点一下就要等两秒。这里只读 ``manifest.json``，
    并且**明确不承诺**内容完整——需要承诺时调 ``read_package``。
    """
    path = Path(package_path)
    if not path.exists():
        raise ArchiveError(ERR_NOT_FOUND, f"归档包不存在：{path}",
                           detail={"path": str(path)})
    if path.stat().st_size > int(max_bytes):
        raise ArchiveError(ERR_TOO_LARGE, "归档包超过读取上限",
                           detail={"path": str(path), "size": path.stat().st_size})
    if _is_zstd_magic(path):
        if zstd is None:
            raise ArchiveError(ERR_BAD_PACKAGE, "tar.zst requires zstandard (not installed)")
        raw = None
        try:
            with open(path, "rb") as handle:
                reader = zstd.ZstdDecompressor().stream_reader(handle)
                try:
                    with tarfile.open(fileobj=reader, mode="r|") as archive:
                        for member in archive:
                            if member.isfile() and str(member.name) == MANIFEST_FILE:
                                extracted = archive.extractfile(member)
                                raw = extracted.read() if extracted is not None else None
                                break
                finally:
                    closer = getattr(reader, "close", None)
                    if callable(closer):
                        closer()
        except Exception as exc:  # noqa: BLE001
            raise ArchiveError(ERR_ZIP_CORRUPT, f"归档包 tar.zst 结构损坏：{exc}",
                               detail={"path": str(path)}) from exc
        if raw is None:
            raise ArchiveError(ERR_MISSING_MANIFEST, f"归档包缺少 {MANIFEST_FILE}")
        return ArchiveManifest.from_dict(loads_json(raw, what=MANIFEST_FILE))
    try:
        with zipfile.ZipFile(path, "r") as archive:
            try:
                raw = archive.read(MANIFEST_FILE)
            except KeyError as exc:
                raise ArchiveError(ERR_MISSING_MANIFEST,
                                   f"归档包缺少 {MANIFEST_FILE}") from exc
    except zipfile.BadZipFile as exc:
        raise ArchiveError(ERR_ZIP_CORRUPT, f"归档包 zip 结构损坏：{exc}") from exc
    return ArchiveManifest.from_dict(loads_json(raw, what=MANIFEST_FILE))


# --------------------------------------------------------------------- 两阶段换装


@dataclass
class StagedFile:
    """一条待换装的 move：目标、暂存副本、原文件备份。"""

    target: str
    staged: str
    backup: str
    existed: bool
    sha256: str

    def to_dict(self) -> dict[str, Any]:
        return {"target": self.target, "staged": self.staged, "backup": self.backup,
                "existed": bool(self.existed), "sha256": self.sha256}

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "StagedFile":
        try:
            return cls(target=str(raw["target"]), staged=str(raw["staged"]),
                       backup=str(raw.get("backup") or ""),
                       existed=bool(raw.get("existed")),
                       sha256=str(raw.get("sha256") or ""))
        except KeyError as exc:
            raise ArchiveError(ERR_BAD_PACKAGE,
                               f"staging journal 缺字段 {exc}") from exc


class PackageStage:
    """一次换装事务（stage → apply → commit / rollback）。

    目录布局::

        .staging/{stage_id}/
            journal.json      计划 + 已完成情况（每 apply 一条就重写）
            payload/<rel>     新内容（准备改名到 target）
            backup/<rel>      被覆盖目标的原始字节副本
            committed         提交完成标记（崩溃后被清理，不回滚）

    为什么 journal 要**在第一次 rename 之前**落盘：没有 journal 就无法回答
    「target 现在的内容是新的是旧的」，恢复只能靠猜。ARTEX 的 stage journal 也是
    同样的顺序（写计划 → 再搬文件），这里照抄。
    """

    def __init__(self, root: str | os.PathLike[str], stage_id: str) -> None:
        self.root = Path(root)
        safe_id = sanitize_relative_path(str(stage_id), field_name="stage_id")
        self.stage_id = safe_id
        self.dir = self.root / safe_id
        self.payload = self.dir / "payload"
        self.backup = self.dir / "backup"
        self.journal_path = self.dir / "journal.json"
        self.committed_marker = self.dir / "committed"
        self.moves: list[StagedFile] = []
        self.meta: dict[str, Any] = {}

    # ---------------------------------------------------------------- 生命周期

    def prepare(self, *, meta: Mapping[str, Any] | None = None) -> "PackageStage":
        """建目录并写空 journal。已存在的 stage 目录会被**沿用**（resume 语义）。"""
        self.payload.mkdir(parents=True, exist_ok=True)
        self.backup.mkdir(parents=True, exist_ok=True)
        if self.journal_path.exists():
            self.load()
            return self
        self.meta = dict(meta or {})
        self.moves = []
        self.write_journal()
        return self

    def load(self) -> "PackageStage":
        """从 journal 恢复计划（用于 resume / rollback）。"""
        try:
            raw = json.loads(self.journal_path.read_text(encoding="utf-8"))
        except OSError as exc:
            raise ArchiveError(ERR_IO, f"读取 staging journal 失败：{exc}",
                               detail={"path": str(self.journal_path)}) from exc
        except json.JSONDecodeError as exc:
            raise ArchiveError(ERR_BAD_PACKAGE,
                               f"staging journal 损坏：{exc}",
                               detail={"path": str(self.journal_path)}) from exc
        self.meta = dict(raw.get("meta") or {})
        self.moves = [StagedFile.from_dict(item) for item in raw.get("moves") or []]
        return self

    def write_journal(self) -> None:
        """原子重写 journal（先写临时文件再 rename，防半截 JSON）。"""
        self.dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "stage_id": self.stage_id,
            "meta": dict(self.meta),
            "moves": [move.to_dict() for move in self.moves],
        }
        temporary = self.journal_path.with_name(self.journal_path.name + ".partial")
        temporary.write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True,
                                        indent=2), encoding="utf-8")
        os.replace(temporary, self.journal_path)

    # ---------------------------------------------------------------- 计划

    def plan(self, target_root: str | os.PathLike[str],
             files: Mapping[str, bytes]) -> list[StagedFile]:
        """为 ``target_root`` 下的每个成员准备 move（含原文件备份）。

        备份用 ``copy2`` 而不是 ``rename``：原文件在 ``apply`` 之前保持原样，
        于是「stage 阶段任何时刻失败」都不需要恢复——根本还没动过。
        """
        root = Path(target_root)
        root.mkdir(parents=True, exist_ok=True)
        planned: list[StagedFile] = []
        for rel, data in sorted(files.items()):
            clean = sanitize_relative_path(rel, field_name="target")
            staged_path = self.payload / clean
            staged_path.parent.mkdir(parents=True, exist_ok=True)
            temporary = staged_path.with_name(staged_path.name + ".partial")
            temporary.write_bytes(data)
            os.replace(temporary, staged_path)

            target = root / Path(clean.replace("/", os.sep))
            backup_path = self.backup / clean
            existed = target.exists()
            if existed:
                backup_path.parent.mkdir(parents=True, exist_ok=True)
                if not backup_path.exists():
                    shutil.copy2(target, backup_path)
            planned.append(StagedFile(
                target=str(target), staged=str(staged_path),
                backup=str(backup_path) if existed else "",
                existed=existed, sha256=sha256_bytes(data),
            ))
        # 计划先落盘，再动目标目录 —— 顺序不能反。
        self.moves = planned
        self.write_journal()
        return planned

    # ---------------------------------------------------------------- 应用

    def apply(self) -> int:
        """逐条把 staged 换到 target；返回**本次**真正执行的条数。

        幂等：已经换好的目标（内容 sha 与 staged 相同）直接跳过，所以中断后
        再调一次 ``apply()`` 就等于「续做」。这正是 Go 版 ``applyMoves`` 里
        ``if destination exists → continue`` 的等价物。
        """
        applied = 0
        for move in self.moves:
            staged = Path(move.staged)
            target = Path(move.target)
            # 只有「普通文件」才谈得上「已生效」：目标是个目录时 sha 无从比较，
            # 交给下面的 os.replace 去抛，别在这里静默跳过。
            if (target.is_file() and move.sha256
                    and sha256_file(target) == move.sha256):
                continue  # 已生效
            if not staged.exists():
                raise ArchiveError(
                    ERR_IO,
                    f"暂存文件丢失，无法换装：{staged}",
                    detail={"staged": str(staged), "target": str(target)},
                )
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(staged, target)
            applied += 1
        return applied

    def commit(self) -> None:
        """标记提交并删暂存目录（先写标记：删到一半崩掉也能被恢复逻辑认出来）。"""
        try:
            self.committed_marker.write_text("1\n", encoding="utf-8")
        except OSError:  # pragma: no cover - 标记写不了不影响功能，只是恢复会走回滚
            pass
        _rm_stage(self.dir, self.root)

    def rollback(self) -> None:
        """把目标目录恢复到 stage 之前的状态（字节级）。

        顺序：先按**倒序**把备份搬回去（倒序是因为多条 move 可能落在同一目录，
        先建后删的顺序反了会把刚恢复的文件又删掉），再删掉「原来不存在、现在有」
        的目标，最后删暂存目录。
        """
        errors: list[str] = []
        for move in reversed(self.moves):
            target = Path(move.target)
            backup = Path(move.backup) if move.backup else None
            try:
                if move.existed and backup is not None and backup.exists():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    os.replace(backup, target)
                elif not move.existed and target.exists():
                    target.unlink()
            except OSError as exc:
                errors.append(f"{target}: {exc}")
        _rm_stage(self.dir, self.root)
        if errors:
            raise ArchiveError(ERR_IO, "换装回滚未完全成功：" + "; ".join(errors[:5]),
                               detail={"errors": errors[:20]})

    # ---------------------------------------------------------------- 诊断

    def describe(self) -> dict[str, Any]:
        """给恢复流程用的状态摘要。"""
        applied = 0
        for move in self.moves:
            target = Path(move.target)
            if target.is_file() and move.sha256 and sha256_file(target) == move.sha256:
                applied += 1
        return {
            "stage_id": self.stage_id,
            "dir": str(self.dir),
            "moves": len(self.moves),
            "applied": applied,
            "committed": self.committed_marker.exists(),
            "meta": dict(self.meta),
        }


# --------------------------------------------------------------------- 恢复


def _stage_state(info: Mapping[str, Any]) -> str:
    """把一个 stage 的进度归成四种状态（恢复策略直接按它分支）。

    ``completed`` 与 ``partial`` 的区别是恢复流程里最关键的一次判断：
    全都装上了 = 装成功（清理即可），只装了一部分 = 半成品（必须回滚）。
    """
    if info.get("committed"):
        return "committed"
    moves = int(info.get("moves") or 0)
    applied = int(info.get("applied") or 0)
    if moves and applied >= moves:
        return "completed"
    if applied:
        return "partial"
    return "staged"


def _rm_stage(path: str | os.PathLike[str] | Path, root: str | os.PathLike[str] | Path) -> bool:
    """删一个 staging 目录：**必须在 staging 根之下**，且是真实目录。

    这里原来是裸 `shutil.rmtree`，危险点是 `info["dir"]` 来自磁盘枚举、
    `self.dir` 来自 `self.root / safe_id`——`root` 被配成空串时
    `Path("")` 就是 `Path(".")`，删的是进程 CWD。守卫实现见 `app.common.fs`。
    """
    return safe_rmtree(path, must_be_under=(Path(root),), min_components=3)


def list_stages(root: str | os.PathLike[str]) -> list[dict[str, Any]]:
    """列出 staging 根下的所有残骸（含没有 journal 的裸目录）。"""
    base = Path(root)
    if not base.exists():
        return []
    out: list[dict[str, Any]] = []
    for child in sorted(base.iterdir()):
        if not child.is_dir():
            continue
        journal = child / "journal.json"
        if not journal.exists():
            out.append({"stage_id": child.name, "dir": str(child), "state": "no_journal",
                        "moves": 0, "applied": 0, "committed": False})
            continue
        try:
            stage = PackageStage(base, child.name).load()
        except ArchiveError as exc:
            out.append({"stage_id": child.name, "dir": str(child), "state": "broken",
                        "moves": 0, "applied": 0, "committed": False,
                        "error": exc.code})
            continue
        info = stage.describe()
        info["state"] = _stage_state(info)
        out.append(info)
    return out


def resume_stage(root: str | os.PathLike[str], stage_id: str) -> dict[str, Any]:
    """续做一个未完成的 stage：把剩下的 move 应用完并提交。

    什么时候该 resume 而不是 rollback：调用方**知道**这次导入是想要的（例如用户
    再点了一次「导入」，或后台 worker 重试同一个 job）。此时回滚再重做会白搬一遍
    几十 MB；resume 只补做没做完的那几条。
    """
    stage = PackageStage(root, stage_id).load()
    applied = stage.apply()
    stage.commit()
    return {"stage_id": stage.stage_id, "applied": applied,
            "moves": len(stage.moves), "action": "resumed"}


def cleanup_stage(root: str | os.PathLike[str], stage_id: str) -> dict[str, Any]:
    """强制清理：回滚残余并删除暂存目录。"""
    stage = PackageStage(root, stage_id).load()
    stage.rollback()
    return {"stage_id": stage.stage_id, "action": "rolled_back"}


def recover_stages(root: str | os.PathLike[str]) -> dict[str, list[str]]:
    """启动时把所有 staging 残骸处理干净。

    判定规则（与 ARTEX ``recoverTaskArchiveRestoreStages`` 同思路）：

      · 没有 journal：还没搬过任何文件，直接删；
      · 有 ``committed`` 标记 / 全部 move 已生效：装成功了，只清理——
        回滚会把一个**已经成功**的导入撤销掉，那是更糟的失败；
      · 一条都没生效：还没开始，直接删；
      · 部分生效：回滚（目标目录恢复原样），交给上层重试。
    """
    summary: dict[str, list[str]] = {"cleaned": [], "rolled_back": [],
                                     "completed": [], "errors": []}
    for info in list_stages(root):
        stage_id = info["stage_id"]
        state = info["state"]
        try:
            if state in ("no_journal", "broken", "staged"):
                _rm_stage(Path(info["dir"]), root)
                summary["cleaned"].append(stage_id)
            elif state in ("committed", "completed"):
                _rm_stage(Path(info["dir"]), root)
                summary["completed"].append(stage_id)
            else:
                cleanup_stage(root, stage_id)
                summary["rolled_back"].append(stage_id)
        except ArchiveError as exc:
            summary["errors"].append(f"{stage_id}:{exc.code}")
        except OSError as exc:  # pragma: no cover - 权限/占用
            summary["errors"].append(f"{stage_id}:{exc}")
    return summary


def stage_package_delete(package_path: str | os.PathLike[str],
                         archive_id: str) -> tuple[str, bool]:
    """两阶段删包的第一步：改名成 ``.deleting-{id}``，返回 ``(暂存路径, 是否搬动)``。

    为什么不直接 ``unlink``：删包和删索引行不在一个事务里。先把包改名，于是
    「索引行还在、包已改名」这个中间态可以被恢复逻辑认出来（继续删），而
    「索引行已删、包还在」则会留下一个永远没人管的孤儿文件占着配额。
    """
    path = Path(package_path)
    staged = path.with_name(path.name + f".deleting-{archive_id}")
    if staged.exists():
        if path.exists():
            raise ArchiveError(ERR_EXISTS, "归档包原文件与删除暂存文件同时存在",
                               detail={"path": str(path), "staged": str(staged)})
        return str(staged), True
    if not path.exists():
        raise ArchiveError(ERR_NOT_FOUND, f"归档包不存在：{path}",
                           detail={"path": str(path)})
    os.replace(path, staged)
    return str(staged), True


def recover_delete_packages(root: str | os.PathLike[str],
                            known_ids: Iterable[str] = ()) -> dict[str, list[str]]:
    """清理 ``.deleting-*`` 残留。

    ``known_ids``：仍然存在于索引里的归档 ID。若某个 ``.deleting-{id}`` 对应的行
    还在（说明删到一半），把它**改名回去**——重试删除比留一个残缺状态更好；
    行已不在的，直接删文件。
    """
    base = Path(root)
    summary: dict[str, list[str]] = {"removed": [], "restored": [], "errors": []}
    if not base.exists():
        return summary
    alive = {str(item) for item in known_ids}
    for child in sorted(base.iterdir()):
        name = child.name
        marker = ".deleting-"
        at = name.rfind(marker)
        if at < 0 or child.is_dir():
            continue
        archive_id = name[at + len(marker):]
        original = base / name[:at]
        try:
            if archive_id in alive:
                if original.exists():
                    summary["errors"].append(f"{name}:原文件已存在")
                    continue
                os.replace(child, original)
                summary["restored"].append(name)
            else:
                child.unlink()
                summary["removed"].append(name)
        except OSError as exc:  # pragma: no cover - 权限/占用
            summary["errors"].append(f"{name}:{exc}")
    return summary


def package_size_summary(root: str | os.PathLike[str]) -> dict[str, int]:
    """统计归档目录占用（配额判断用；坏文件也算进去，否则配额永远拦不住）。"""
    base = Path(root)
    total = 0
    count = 0
    if not base.exists():
        return {"bytes": 0, "packages": 0}
    for child in base.iterdir():
        if not child.is_file():
            continue
        try:
            total += child.stat().st_size
            count += 1
        except OSError:  # pragma: no cover - 统计失败不该让导出失败
            continue
    return {"bytes": total, "packages": count}


__all__ = [
    "MAX_PACKAGE_BYTES",
    "MAX_EXPANDED_BYTES",
    "MAX_ENTRIES",
    "MAX_MEMBER_BYTES",
    "PackageStats",
    "PackageContent",
    "PackageStage",
    "StagedFile",
    "build_payload",
    "write_package",
    "read_package",
    "peek_manifest",
    "replay_timeline",
    "render_logs",
    "count_tree_nodes",
    "list_stages",
    "resume_stage",
    "cleanup_stage",
    "recover_stages",
    "stage_package_delete",
    "recover_delete_packages",
    "package_size_summary",
]
