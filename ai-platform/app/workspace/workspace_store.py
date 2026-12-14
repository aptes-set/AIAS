"""任务工区存储：内存实现与磁盘实现，语义逐点一致。

工区是「一个任务从开始到出报告期间，所有产物的落地处」。ARTEX 那边是一个共享
工作目录（server/workspace.go），AIAS 这里按任务切目录，于是三个问题必须先定死：

**1. 隔离。** ``root/<task_id>/`` 是硬边界。真正的越界尝试不是 ``../``（那个在
``workspace_models.normalize_relpath`` 就被拒了），而是**另一条 task_id**：
``read_file("taskB", "secret.txt")`` 完全合法、路径也干净，只是不属于调用方。
所以每个公开方法都接受可选的 ``expected_task_id``，走 ``assert_task_scope``；
同时「在 A 任务下写的文件，用 B 任务读」必然 404——因为 B 的目录里确实没有它。

**2. 原子写。** 直接把内容 ``write_text`` 到目标文件有个恶心的失败模式：进程在写
到一半被杀，工区里留下一个**看起来正常、实际截断**的 JSON，后续步骤读到半个对象
就再也解释不清了。这里的做法是「同目录临时文件 → fsync → os.replace」：
``os.replace`` 在 POSIX 与 Windows 上都是**替换**语义（不是先删后建），
所以任何时刻读者看到的要么是旧内容、要么是新内容，不存在中间态。
临时文件用 ``.tmp-`` 前缀且 ``list_files`` 会跳过它，即使进程崩在替换之前，
残留物也不会被当成产物。

**3. 配额。** 单文件上限 / 文件数上限 / 总量上限三条，判定点只有一个
（``_check_quota``），两种实现共用。写入是「先算后写」：把本次要写的字节加上
已用量，超过就抛 ``QuotaExceeded``，一个字节都不落地——而不是写完再回滚，
因为回滚本身也会失败。

两个实现的分工与 ``app/notify/notify_store.py`` 一致：内存版给单进程/单测用，
磁盘版是跨进程的真实现，测试用同一套参数化用例跑两边（tests/test_workspace.py）。
"""

from __future__ import annotations

import logging
import os
import tempfile
import threading
import time
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Iterator

from app.common.fs import safe_rmtree
from app.workspace.workspace_models import (
    PathRejected,
    QuotaPolicy,
    TaskIsolationError,
    WorkspaceError,
    WorkspaceFile,
    WorkspaceFileMissing,
    WorkspaceUsage,
    assert_task_scope,
    estimate_transfer_bytes,
    looks_binary,
    normalize_relpath,
    relpath_of,
    resolve_inside,
    sha256_of,
    sort_entries,
    validate_task_id,
)

logger = logging.getLogger(__name__)

#: 临时文件前缀。``list_files`` 跳过它，``clear_task`` 会顺手清掉残留。
TMP_PREFIX = ".tmp-"


def now_or(now: float | None) -> float:
    """统一时钟入口：``None`` 表示取墙钟。

    与 notify_store 同一个约定：测试要能注入时钟验证 mtime/摘要，不能靠 sleep。
    """
    return float(time.time() if now is None else now)


class WorkspaceStore(ABC):
    """工区存储接口。

    公开方法全部在基类实现，子类只提供五个**存储原语**。这样「两种实现语义一致」
    不是靠两份代码写得像，而是靠它们共用同一份判定逻辑——只有真正落盘/落在 dict
    的那一行不同。
    """

    def __init__(self, quota: QuotaPolicy | None = None) -> None:
        self.quota = quota or QuotaPolicy()
        self._lock = threading.RLock()

    # ------------------------------------------------------------ 存储原语

    @abstractmethod
    def _iter_entries(self, task_id: str) -> Iterator[tuple[str, int, float]]:
        """遍历一个任务下的所有文件：``(相对路径, 字节数, mtime)``。"""

    @abstractmethod
    def _read_bytes(self, task_id: str, rel: str) -> tuple[bytes, float]:
        """读原文 + mtime；不存在抛 ``WorkspaceFileMissing``。"""

    @abstractmethod
    def _put_bytes(self, task_id: str, rel: str, data: bytes, now: float) -> float:
        """写入（原子替换），返回 mtime。目录按需创建。"""

    @abstractmethod
    def _del(self, task_id: str, rel: str) -> bool:
        """删除；返回「删除前是否存在」。"""

    @abstractmethod
    def _exists(self, task_id: str, rel: str) -> bool:
        """是否存在（区分「非法路径」与「不存在」两类错误）。"""

    # ------------------------------------------------------------ 内部工具

    def _usage_locked(self, task_id: str) -> tuple[int, int]:
        """(文件数, 字节数)。调用方必须持锁。"""
        count = 0
        total = 0
        for _rel, size, _mtime in self._iter_entries(task_id):
            count += 1
            total += int(size)
        return count, total

    def _check_quota(self, task_id: str, rel: str, size: int) -> None:
        """写入前的配额判定（唯一判定点）。

        替换写要把「旧文件的大小」从已用量里扣掉，否则反复覆盖同一个大文件
        会让工区在明明只有一个文件的情况下报「总量超限」。
        """
        self.quota.check_file_size(size, path=rel)
        count, total = self._usage_locked(task_id)
        replacing = 0
        for entry_rel, entry_size, _mtime in self._iter_entries(task_id):
            if entry_rel == rel:
                replacing = int(entry_size)
                break
        else:
            count += 1
        self.quota.check_totals(file_count=count,
                                used_bytes=total - replacing + int(size),
                                path=rel)

    def _meta(self, task_id: str, rel: str, data: bytes,
              mtime: float) -> WorkspaceFile:
        """从原文构造元信息（含读取上限的截断语义）。"""
        binary = looks_binary(data)
        truncated = len(data) > self.quota.max_read_bytes
        content: str | None = None
        if not binary:
            chunk = data[: self.quota.max_read_bytes]
            if truncated:
                # 截断必须落在字符边界，否则 decode 会炸；errors="ignore" 只丢尾部半个字符。
                content = chunk.decode("utf-8", errors="ignore")
            else:
                content = chunk.decode("utf-8", errors="replace")
        return WorkspaceFile(
            path=rel,
            size=len(data),
            mtime=float(mtime),
            sha256=sha256_of(data),
            is_binary=binary,
            content=content,
            truncated=truncated,
        )

    # ------------------------------------------------------------ 写

    def write_file(
        self,
        task_id: str,
        rel: str,
        content: str | bytes | bytearray | memoryview,
        *,
        now: float | None = None,
        expected_task_id: str | None = None,
    ) -> WorkspaceFile:
        """写入（或覆盖）一个文件，返回落盘后的元信息。

        ``content`` 允许 str 与 bytes：工区里既有 Markdown 报告也有截图/PCAP。
        str 按 UTF-8 编码——不按平台默认编码，否则同一个任务在 Windows 与
        Linux 上写出的字节不同，sha256 对不上。
        """
        task = validate_task_id(task_id)
        if expected_task_id is not None:
            assert_task_scope(expected_task_id, task)
        clean = normalize_relpath(rel)
        data = content.encode("utf-8") if isinstance(content, str) else bytes(content)
        size = estimate_transfer_bytes(data)
        stamp = now_or(now)
        with self._lock:
            self._check_quota(task, clean, size)
            mtime = self._put_bytes(task, clean, data, stamp)
        return self._meta(task, clean, data, mtime)

    def append_text(
        self,
        task_id: str,
        rel: str,
        text: str,
        *,
        now: float | None = None,
        expected_task_id: str | None = None,
    ) -> WorkspaceFile:
        """追加写（日志式产物用）。不存在则新建。"""
        existing = b""
        if self.exists(task_id, rel):
            existing = self.read_bytes(task_id, rel)
        merged = existing + text.encode("utf-8")
        return self.write_file(task_id, rel, merged, now=now,
                               expected_task_id=expected_task_id)

    # ------------------------------------------------------------ 读

    def read_file(
        self,
        task_id: str,
        rel: str,
        *,
        with_content: bool = True,
        expected_task_id: str | None = None,
    ) -> WorkspaceFile:
        """读一个文件。二进制或超限时 ``content`` 为 ``None`` / 被截断。"""
        task = validate_task_id(task_id)
        if expected_task_id is not None:
            assert_task_scope(expected_task_id, task)
        clean = normalize_relpath(rel)
        with self._lock:
            data, mtime = self._read_bytes(task, clean)
        meta = self._meta(task, clean, data, mtime)
        if not with_content:
            meta.content = None
        return meta

    def read_bytes(self, task_id: str, rel: str, *,
                   expected_task_id: str | None = None) -> bytes:
        """读原文（不做截断）。下载/二次解析用。"""
        task = validate_task_id(task_id)
        if expected_task_id is not None:
            assert_task_scope(expected_task_id, task)
        clean = normalize_relpath(rel)
        with self._lock:
            data, _mtime = self._read_bytes(task, clean)
        return data

    def exists(self, task_id: str, rel: str) -> bool:
        """路径合法且文件存在。路径非法时返回 False（而不是抛异常）。"""
        try:
            task = validate_task_id(task_id)
            clean = normalize_relpath(rel)
        except WorkspaceError:
            return False
        with self._lock:
            return self._exists(task, clean)

    def stat(self, task_id: str, rel: str, *,
             expected_task_id: str | None = None) -> WorkspaceFile:
        """只要元信息，不返回正文。"""
        return self.read_file(task_id, rel, with_content=False,
                              expected_task_id=expected_task_id)

    # ------------------------------------------------------------ 列 / 删

    def list_files(
        self,
        task_id: str,
        prefix: str = "",
        *,
        expected_task_id: str | None = None,
    ) -> list[WorkspaceFile]:
        """列出一个任务工区里的文件。

        ``prefix`` 是目录前缀（``"evidence"`` 或 ``"evidence/"``），用来给 UI 做
        「只展开这一层」。空 prefix = 整棵树——工区一般只有几十个文件，
        拍平返回比递归接口好实现也好测。
        """
        task = validate_task_id(task_id)
        if expected_task_id is not None:
            assert_task_scope(expected_task_id, task)
        clean_prefix = ""
        if prefix:
            clean_prefix = normalize_relpath(prefix)
            if not clean_prefix.endswith("/"):
                clean_prefix += "/"
        out: list[WorkspaceFile] = []
        with self._lock:
            entries = list(self._iter_entries(task))
        for rel, size, mtime in entries:
            if clean_prefix and not rel.startswith(clean_prefix):
                continue
            if rel.rsplit("/", 1)[-1].startswith(TMP_PREFIX):
                continue
            out.append(WorkspaceFile(
                path=rel,
                size=int(size),
                mtime=float(mtime),
                extra={"dir": False},
            ))
        return sort_entries(out)

    def directories(self, task_id: str) -> list[str]:
        """从文件路径反推目录集合（按层级排序），省得单独维护目录表。"""
        dirs: set[str] = set()
        for item in self.list_files(task_id):
            parts = item.path.split("/")[:-1]
            for index in range(len(parts)):
                dirs.add("/".join(parts[: index + 1]))
        return sorted(dirs)

    def delete_file(self, task_id: str, rel: str, *,
                    expected_task_id: str | None = None) -> bool:
        """删一个文件；返回是否真的删掉了。"""
        task = validate_task_id(task_id)
        if expected_task_id is not None:
            assert_task_scope(expected_task_id, task)
        clean = normalize_relpath(rel)
        with self._lock:
            return self._del(task, clean)

    def clear_task(self, task_id: str, *,
                   expected_task_id: str | None = None) -> int:
        """清空一个任务的全部产物，返回删除的文件数（任务删除/归档时用）。"""
        task = validate_task_id(task_id)
        if expected_task_id is not None:
            assert_task_scope(expected_task_id, task)
        removed = 0
        with self._lock:
            for rel in [rel for rel, _s, _m in self._iter_entries(task)]:
                if self._del(task, rel):
                    removed += 1
        return removed

    # ------------------------------------------------------------ 用量

    def usage(self, task_id: str) -> WorkspaceUsage:
        """当前用量 + 配额快照。"""
        task = validate_task_id(task_id)
        with self._lock:
            count, total = self._usage_locked(task)
        return WorkspaceUsage(task_id=task, file_count=count,
                              used_bytes=total, quota=self.quota)

    def close(self) -> None:  # pragma: no cover - 内存版无需清理
        """释放资源。默认空实现。"""


# ------------------------------------------------------------------ 内存实现


class MemoryWorkspaceStore(WorkspaceStore):
    """进程内工区：``{(task_id, rel): (bytes, mtime)}``。

    只用于单测与单进程演示。它**刻意**不假装有文件系统能力：
    ``directories()`` 依然从路径反推，符号链接这类概念根本不存在。
    语义与磁盘版对齐的方式是共用基类，而不是在这里抄一遍判定。
    """

    def __init__(self, quota: QuotaPolicy | None = None) -> None:
        super().__init__(quota)
        self._files: dict[str, dict[str, tuple[bytes, float]]] = {}

    def _bucket(self, task_id: str) -> dict[str, tuple[bytes, float]]:
        return self._files.setdefault(task_id, {})

    def _iter_entries(self, task_id: str) -> Iterator[tuple[str, int, float]]:
        bucket = self._files.get(task_id) or {}
        for rel, (data, mtime) in sorted(bucket.items()):
            yield rel, len(data), mtime

    def _read_bytes(self, task_id: str, rel: str) -> tuple[bytes, float]:
        bucket = self._files.get(task_id) or {}
        if rel not in bucket:
            raise WorkspaceFileMissing(f"工区里没有文件：{task_id}/{rel}")
        return bucket[rel]

    def _put_bytes(self, task_id: str, rel: str, data: bytes, now: float) -> float:
        self._bucket(task_id)[rel] = (data, float(now))
        return float(now)

    def _del(self, task_id: str, rel: str) -> bool:
        bucket = self._files.get(task_id)
        if not bucket or rel not in bucket:
            return False
        bucket.pop(rel, None)
        if not bucket:
            self._files.pop(task_id, None)
        return True

    def _exists(self, task_id: str, rel: str) -> bool:
        return rel in (self._files.get(task_id) or {})


# ------------------------------------------------------------------ 磁盘实现


class DiskWorkspaceStore(WorkspaceStore):
    """磁盘工区：``root/<task_id>/<相对路径>``。

    原子写的三步（见模块 docstring）：同目录临时文件 → ``flush`` + ``fsync`` →
    ``os.replace``。``fsync`` 不能省：``os.replace`` 只保证「目录项换掉了」，
    不保证内容已经落到盘上，掉电后可能出现「新名字 + 旧内容」或空文件。
    """

    def __init__(self, root: str | os.PathLike[str],
                 quota: QuotaPolicy | None = None) -> None:
        super().__init__(quota)
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    # ---------------------------------------------------------- 路径辅助

    def task_root(self, task_id: str) -> Path:
        """任务根目录（不创建）。task_id 已过 ``validate_task_id``。"""
        return self.root.resolve(strict=False) / validate_task_id(task_id)

    def resolve(self, task_id: str, rel: str) -> Path:
        """把 (task_id, rel) 解析成绝对路径，确保落在任务根之内。"""
        return resolve_inside(self.task_root(task_id), rel)

    def _ensure_task_dir(self, task_id: str) -> Path:
        directory = self.task_root(task_id)
        directory.mkdir(parents=True, exist_ok=True)
        return directory

    # ---------------------------------------------------------- 原语

    def _iter_entries(self, task_id: str) -> Iterator[tuple[str, int, float]]:
        directory = self.task_root(task_id)
        if not directory.exists():
            return
        for path in sorted(directory.rglob("*")):
            if path.is_dir():
                continue
            name = path.name
            if name.startswith(TMP_PREFIX):
                continue  # 崩溃残留的临时文件不是产物
            try:
                # rglob 会跟进符号链接；解析后若跑到任务根之外，直接跳过，
                # 保证「列出来的东西」一定属于这个任务。
                rel = relpath_of(directory, path)
                size = path.stat().st_size
                mtime = path.stat().st_mtime
            except (OSError, WorkspaceError):  # pragma: no cover - 竞态删除
                continue
            yield rel, int(size), float(mtime)

    def _read_bytes(self, task_id: str, rel: str) -> tuple[bytes, float]:
        path = self.resolve(task_id, rel)
        if not path.exists() or path.is_dir():
            raise WorkspaceFileMissing(f"工区里没有文件：{task_id}/{rel}")
        try:
            data = path.read_bytes()
            mtime = path.stat().st_mtime
        except OSError as exc:
            raise WorkspaceFileMissing(f"读取失败：{task_id}/{rel}：{exc}") from exc
        return data, float(mtime)

    def _put_bytes(self, task_id: str, rel: str, data: bytes, now: float) -> float:
        self._ensure_task_dir(task_id)
        target = self.resolve(task_id, rel)
        parent = target.parent
        parent.mkdir(parents=True, exist_ok=True)
        # 二次确认：mkdir 之后再比一次目录归属，挡住「父目录是符号链接」的构造
        # （resolve() 之后若目标跑出任务根，这里的结构比较会失败）。
        task_dir = self.task_root(task_id)
        if parent != task_dir and task_dir not in parent.parents:
            raise PathRejected(f"非法路径 {rel!r}：父目录逃逸出任务工区")
        handle = None
        tmp_path: str | None = None
        try:
            fd, tmp_path = tempfile.mkstemp(prefix=TMP_PREFIX, dir=str(parent))
            handle = os.fdopen(fd, "wb")
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
            handle.close()
            handle = None
            os.replace(tmp_path, target)
            tmp_path = None
            # 把 mtime 钉到调用方给的时间：否则「注入时钟」在磁盘版上不生效，
            # 同一段逻辑在内存版与磁盘版会给出不同的 mtime（测试参数化就是为了抓这个）。
            os.utime(target, (float(now), float(now)))
        except OSError as exc:
            raise WorkspaceError(f"写入失败：{task_id}/{rel}：{exc}") from exc
        finally:
            if handle is not None:
                try:
                    handle.close()
                except OSError:  # pragma: no cover
                    pass
            if tmp_path is not None:
                try:
                    os.unlink(tmp_path)
                except OSError:  # pragma: no cover
                    pass
        return float(now)

    def _del(self, task_id: str, rel: str) -> bool:
        path = self.resolve(task_id, rel)
        if path.is_dir():
            # 目录删除交给 clear_task：单个文件的删除接口不该有「递归删树」的能力。
            raise PathRejected(f"{rel!r} 是目录，删除目录请用 clear_task")
        if not path.exists():
            return False
        try:
            path.unlink()
        except OSError as exc:
            raise WorkspaceError(f"删除失败：{task_id}/{rel}：{exc}") from exc
        # 顺手回收空目录，否则「删了 1000 次」会留下 1000 层空壳。
        parent = path.parent
        task_dir = self.task_root(task_id)
        while parent != task_dir and task_dir in parent.parents:
            try:
                parent.rmdir()
            except OSError:
                break
            parent = parent.parent
        return True

    def _exists(self, task_id: str, rel: str) -> bool:
        try:
            path = self.resolve(task_id, rel)
        except WorkspaceError:
            return False
        return path.exists() and not path.is_dir()

    # ---------------------------------------------------------- 额外能力

    def clear_task(self, task_id: str, *,
                   expected_task_id: str | None = None) -> int:
        """磁盘版直接删任务目录（比逐文件删快，也顺手清掉残留临时文件）。"""
        task = validate_task_id(task_id)
        if expected_task_id is not None:
            assert_task_scope(expected_task_id, task)
        directory = self.task_root(task)
        if not directory.exists():
            return 0
        # 纵深防御：只允许删「root 之下、且不等于 root」的任务目录。
        # 万一 AIAS_WORKSPACE_DIR 被配成 CWD 或仓库根，这里拦住整树删除。
        root_resolved = self.root.resolve(strict=False)
        resolved = directory.resolve(strict=False)
        if resolved == root_resolved or root_resolved not in resolved.parents:
            raise PathRejected(
                f"拒绝清空 {resolved}：它不是 {root_resolved} 之下的任务目录"
            )
        removed = sum(1 for item in directory.rglob("*") if item.is_file())
        # 上面那道手动守卫是**语义**（告诉调用方为什么不行），这里是**机制**：
        # 真要落盘删除只走 safe_rmtree，它自己还会再判一次 must_be_under / CWD /
        # 根 / 符号链接。所以即使哪天 AIAS_WORKSPACE_DIR 被配成空串，也删不到 CWD。
        if not safe_rmtree(directory, must_be_under=(self.root,), min_components=3):
            raise PathRejected(f"拒绝清空 {resolved}：safe_rmtree 守卫未通过（详见日志）")
        if directory.exists():
            raise WorkspaceError(f"清空工区失败：{directory} 仍存在（有文件被占用？）")
        logger.info("工区已清空 task_id=%s removed=%s", task, removed)
        return removed

    def task_ids(self) -> list[str]:
        """列出磁盘上已有工区的任务 id（运维视角：谁占了多大空间）。"""
        if not self.root.exists():
            return []
        out = []
        for child in sorted(self.root.iterdir()):
            if child.is_dir() and not child.name.startswith("."):
                out.append(child.name)
        return out

    def disk_usage(self, task_id: str) -> dict[str, Any]:
        """一个任务在磁盘上的真实用量（含临时文件，用于排障）。"""
        directory = self.task_root(task_id)
        if not directory.exists():
            return {"task_id": task_id, "files": 0, "bytes": 0}
        files = 0
        total = 0
        for path in directory.rglob("*"):
            if path.is_file():
                files += 1
                try:
                    total += path.stat().st_size
                except OSError:  # pragma: no cover
                    continue
        return {"task_id": task_id, "files": files, "bytes": total}


# ------------------------------------------------------------------ 工厂


def open_store(path: str | os.PathLike[str] | None = None,
               *, quota: QuotaPolicy | None = None) -> WorkspaceStore:
    """按路径开一个工区存储。

    ``None`` / ``":memory:"`` / ``"memory"`` → 内存实现；其余按目录开磁盘实现。
    与 ``app.notify.notify_store.open_store`` 的约定保持一致，方便运维记。
    """
    if path is None:
        return MemoryWorkspaceStore(quota)
    text = str(path).strip()
    if text in ("", ":memory:", "memory"):
        return MemoryWorkspaceStore(quota)
    return DiskWorkspaceStore(text, quota)


__all__ = [
    "DiskWorkspaceStore",
    "MemoryWorkspaceStore",
    "TMP_PREFIX",
    "WorkspaceStore",
    "now_or",
    "open_store",
]
