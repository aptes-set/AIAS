"""任务快照 / 回滚（P4-2，ADR-007 §7.4）。

一个任务环境有两层可变状态：

- ``workdir``（沙箱里的 ``/work``）：任务数据、脚本、下载物；
- ``upper``（overlay 可写层）：装过的包、改过的 ``/etc``、编译产物。

快照就是这两层的 tar.gz（`work` / `root` / `all` 三种范围），存在
``<task>/snapshots/<id>/`` 里，跟任务同生命周期（任务销毁时一起删）。

回滚是**替换式**的：先把归档解到临时目录，再原子换名覆盖旧目录，失败则换回，
不会出现"解到一半任务坏掉"的状态。
"""
from __future__ import annotations

import json
import logging
import subprocess
import time
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path

from app.common.fs import safe_rmtree

logger = logging.getLogger(__name__)

SCOPES = ("work", "root", "all")

# root 快照排除"可再生产物"：apt 缓存/lists 动辄几百 MB，回滚它们没有意义
ROOT_EXCLUDES = (
    "var/cache/apt/archives",
    "var/lib/apt/lists",
    "var/cache/debconf",
)


class SnapshotError(RuntimeError):
    """快照/回滚失败（调用方按 fail-closed 处理）。"""


@dataclass
class SnapshotMeta:
    id: str
    scope: str
    label: str
    created_at: float
    bytes: int
    work_archive: str | None = None
    root_archive: str | None = None

    @property
    def dir_name(self) -> str:
        return self.id


class SnapshotStore:
    """任务目录内的快照集合（不依赖特权，纯文件操作）。"""

    def __init__(self, task_dir: str | Path, workdir: str | Path, upper: str | Path,
                 merged: str | Path, *, keep: int = 5) -> None:
        self.task_dir = Path(task_dir)
        self.workdir = Path(workdir)
        self.upper = Path(upper)
        self.merged = Path(merged)
        self.snapshots_dir = self.task_dir / "snapshots"
        self.keep = max(1, int(keep))

    # ---------- 基本 ----------

    def _rm(self, path: Path, *, prefixes: tuple[str, ...] | None = None) -> bool:
        """删本快照库自己造出来的东西。

        三道约束**同时**成立才动手：必须在本任务的 ``task_dir`` 之下（``must_be_under``，
        排除「task_dir 被配成空 → 删到 CWD 或整棵树」）、必须是真实目录、给了
        ``prefixes`` 时目录名还得带我们自己写的前缀。实现见 ``app.common.fs``。
        """
        return safe_rmtree(
            path,
            must_be_under=(self.task_dir,),
            require_prefix=prefixes is not None,
            prefixes=prefixes or (),
        )

    def _dir(self, snapshot_id: str) -> Path:
        # id 由我们自己生成（snap-<ts>-<hex>），仍然拒绝任何路径分隔符
        if not snapshot_id or "/" in snapshot_id or "\\" in snapshot_id or snapshot_id.startswith("."):
            raise SnapshotError(f"invalid snapshot id: {snapshot_id!r}")
        return self.snapshots_dir / snapshot_id

    def get(self, snapshot_id: str) -> SnapshotMeta | None:
        meta_path = self._dir(snapshot_id) / "meta.json"
        if not meta_path.is_file():
            return None
        try:
            data = json.loads(meta_path.read_text(encoding="utf-8"))
            return SnapshotMeta(**data)
        except (OSError, ValueError, TypeError):
            return None

    def list(self) -> list[SnapshotMeta]:
        if not self.snapshots_dir.is_dir():
            return []
        metas = []
        for child in self.snapshots_dir.iterdir():
            if not child.is_dir():
                continue
            meta = self.get(child.name)
            if meta is not None:
                metas.append(meta)
        return sorted(metas, key=lambda m: m.created_at, reverse=True)

    # ---------- 创建 ----------

    def create(self, scope: str = "work", label: str = "") -> SnapshotMeta:
        scope = (scope or "work").strip().lower()
        if scope not in SCOPES:
            raise SnapshotError(f"invalid scope: {scope!r} (expected one of {SCOPES})")
        snapshot_id = f"snap-{int(time.time())}-{uuid.uuid4().hex[:8]}"
        target = self.snapshots_dir / snapshot_id
        try:
            target.mkdir(parents=True, exist_ok=False)
        except OSError as exc:
            raise SnapshotError(f"cannot create snapshot dir: {exc}") from exc

        meta = SnapshotMeta(id=snapshot_id, scope=scope, label=label or "",
                            created_at=time.time(), bytes=0)
        try:
            if scope in ("work", "all"):
                archive = target / "work.tar.gz"
                self._tar_create(self.workdir, archive, excludes=())
                meta.work_archive = archive.name
            if scope in ("root", "all"):
                archive = target / "root.tar.gz"
                self._tar_create(self.upper, archive, excludes=ROOT_EXCLUDES)
                meta.root_archive = archive.name
            meta.bytes = sum(p.stat().st_size for p in target.glob("*.tar.gz"))
            (target / "meta.json").write_text(
                json.dumps(asdict(meta), ensure_ascii=False, indent=1), encoding="utf-8"
            )
        except Exception as exc:  # noqa: BLE001
            self._rm(target, prefixes=("snap-",))
            if isinstance(exc, SnapshotError):
                raise
            raise SnapshotError(f"snapshot failed: {exc}") from exc

        self.prune()
        return meta

    # ---------- 回滚 ----------

    def restore(self, snapshot_id: str = "latest", scope: str | None = None) -> dict:
        meta = self.resolve(snapshot_id)
        if meta is None:
            raise SnapshotError(f"snapshot not found: {snapshot_id}")
        scope = (scope or meta.scope).strip().lower()
        if scope not in ("work", "root", "all"):
            raise SnapshotError(f"invalid scope: {scope!r}")

        restored: list[str] = []
        if scope in ("work", "all") and meta.work_archive:
            self._restore_dir(meta, meta.work_archive, self.workdir, "work")
            restored.append("work")
        if scope in ("root", "all") and meta.root_archive:
            self._restore_dir(meta, meta.root_archive, self.upper, "root")
            restored.append("root")
        if not restored:
            raise SnapshotError(f"snapshot {meta.id} 没有可恢复的层（scope={scope}）")
        return {
            "restored": True,
            "snapshot_id": meta.id,
            "scope": scope,
            "layers": restored,
            "created_at": meta.created_at,
            "label": meta.label,
        }

    def resolve(self, snapshot_id: str) -> SnapshotMeta | None:
        sid = (snapshot_id or "latest").strip()
        if sid in ("latest", "last", ""):
            metas = self.list()
            return metas[0] if metas else None
        return self.get(sid)

    def _restore_dir(self, meta: SnapshotMeta, archive_name: str, dest: Path, layer: str) -> None:
        archive = self._dir(meta.id) / archive_name
        if not archive.is_file():
            raise SnapshotError(f"archive missing: {archive}")
        tmp = self.task_dir / f".restore-{layer}-{uuid.uuid4().hex[:8]}"
        old = dest.with_name(dest.name + f".old-{uuid.uuid4().hex[:8]}")
        tmp.mkdir(parents=True, exist_ok=False)
        try:
            try:
                self._tar_extract(archive, tmp)
                if not any(tmp.iterdir()):
                    raise SnapshotError(f"archive {archive_name} 是空的，拒绝覆盖 {dest}")
            except Exception:
                self._rm(tmp, prefixes=(".restore-",))
                raise
            dest.rename(old)
            tmp.rename(dest)
            self._rm(old)
        except Exception as exc:  # noqa: BLE001
            # 尽力回滚：旧目录还在就换回来
            if old.exists() and not dest.exists():
                try:
                    old.rename(dest)
                except OSError:
                    logger.exception("snapshot restore: failed to move old dir back")
            self._rm(tmp, prefixes=(".restore-",))
            if isinstance(exc, SnapshotError):
                raise
            raise SnapshotError(f"restore {layer} failed: {exc}") from exc

    # ---------- 清理 ----------

    def delete(self, snapshot_id: str) -> bool:
        path = self._dir(snapshot_id)
        existed = path.is_dir()
        self._rm(path, prefixes=("snap-",))
        return existed

    def prune(self) -> int:
        """只保留最新的 ``keep`` 个快照。"""
        removed = 0
        for meta in self.list()[self.keep:]:
            if self.delete(meta.id):
                removed += 1
        return removed

    # ---------- tar ----------

    @staticmethod
    def _tar_create(src: Path, archive: Path, excludes: tuple[str, ...]) -> None:
        args = ["tar", "-czf", str(archive), "-C", str(src)]
        for pattern in excludes:
            args.append(f"--exclude={pattern}")
        args.append(".")
        proc = subprocess.run(args, capture_output=True, text=True, timeout=1800, check=False)
        if proc.returncode != 0:
            raise SnapshotError(f"tar create failed: {(proc.stderr or '')[:300]}")

    @staticmethod
    def _tar_extract(archive: Path, dest: Path) -> None:
        proc = subprocess.run(
            ["tar", "-xzf", str(archive), "-C", str(dest)],
            capture_output=True, text=True, timeout=1800, check=False,
        )
        if proc.returncode != 0:
            raise SnapshotError(f"tar extract failed: {(proc.stderr or '')[:300]}")
