"""归档服务层：导出 / 导入 / 列表 / 删除 / 批量（含拓扑排序）。

服务层要回答的是「业务上什么叫一次成功的归档」，而三件最容易做错的事都在这里：

**一、归档必须读写真实任务存储**
``TaskRegistry`` 把每个任务落在 ``data/agent_tasks/{task_id}.json``，这就是唯一
真相。导出时**原样读那份 JSON**，导入时**原样写回那份 JSON**（连 ``json.dumps``
的 ``indent=2`` 都保持一致），于是「导出→删除→导入」之后，任务字段、事件条数、
tree 逐个相等——不是「我们觉得等价」，是字节级可 diff 的相等。

为什么不用 ``AgentTask.from_dict`` 转一道：它只认识自己列出的字段，``paused_at``
``timeout_at`` 这些在 ``from_dict`` 里根本没有赋值，转一圈就丢了。归档功能最不能
做的就是「顺手规范化」。

**二、批量恢复要按依赖顺序**
任务 A 是从任务 B 派生的（``source_task_ids`` 里有 B）。批量恢复 ``[A, B]`` 时若先
装 A，A 就指向一个还不存在的 B；下游的树/报告关联会立刻报「父任务不存在」。
所以恢复走**源在前**的拓扑序，归档/删除走**派生在前**的拓扑序（反向），
环则退化成输入顺序（数据坏了也要能用，不能死循环）。

**三、坏包不许动现有数据**
所有校验（整包 sha、成员 sha、路径净化、格式版本）都在 ``PackageStage`` **之前**
完成；真正改任务目录只有 ``stage.plan → apply`` 那一段，而它有回滚。于是
「导入一个坏包」的副作用是零：任务目录字节不变，索引行不变。

配额与大小限制放在写包**之前**判断：先写 300 MB 再说「超配额」等于把磁盘当垃圾桶。
"""

from __future__ import annotations

import json
import logging
import os
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from app.archive.archive_models import (
    ERR_BAD_REQUEST,
    ERR_CONFLICT,
    ERR_DEPENDENCY,
    ERR_EXISTS,
    ERR_IO,
    ERR_NOT_FOUND,
    ERR_QUOTA,
    ERR_STATE,
    ERR_TASK_NOT_FOUND,
    ERR_TOO_LARGE,
    ArchiveError,
    ArchiveState,
    merge_warnings,
    normalize_archive_id,
    normalize_task_id,
    now_or,
)
from app.archive.archive_package import (
    MAX_PACKAGE_BYTES,
    PackageContent,
    PackageStage,
    build_payload,
    package_size_summary,
    peek_manifest,
    read_package,
    recover_delete_packages,
    recover_stages,
    stage_package_delete,
    write_package,
)
from app.archive.archive_store import (
    ArchiveRecord,
    ArchiveStore,
    open_store,
)

logger = logging.getLogger(__name__)

# --------------------------------------------------------------------- 默认值与配额

#: 归档根目录的环境变量（默认 ``<tasks_dir>/../archives``，与 ARTEX 的
#: ``dataDir/archives/tasks`` 同形）。
ENV_ARCHIVE_DIR = "AIAS_ARCHIVE_DIR"
#: 索引库路径（默认 ``<tasks_dir>/../archives/archive_index.db``）。
ENV_ARCHIVE_DB = "AIAS_ARCHIVE_DB"
#: 任务数据目录（API 进程没有 registry 时只能靠它定位真实存储）。
ENV_TASKS_DIR = "AIAS_ARCHIVE_TASKS_DIR"

#: 默认总配额 2 GiB。归档是「冷数据」，不该无限增长；超了就让人先删。
DEFAULT_QUOTA_BYTES = 2 * 1024 * 1024 * 1024
#: 默认单包上限，与包层一致（可被构造参数覆盖，方便单测把上限压到几 KB）。
DEFAULT_MAX_PACKAGE_BYTES = MAX_PACKAGE_BYTES
#: 默认最多保留多少个归档（防止「一秒一个包」把索引撑爆）。
DEFAULT_MAX_ARCHIVES = 5000
#: 批量操作单次上限，与 ARTEX 的 100 对齐；再大就该走后台任务了。
DEFAULT_MAX_BATCH = 100

#: 冲突策略。``rename`` 是默认：运维误点「导入」不该覆盖正在跑的任务。
CONFLICT_POLICIES = ("rename", "overwrite", "skip")
DEFAULT_CONFLICT = "rename"


def default_tasks_dir() -> Path:
    """默认任务数据目录：``AIAS_ARCHIVE_TASKS_DIR`` → ``data/agent_tasks``。

    与 ``tests/conftest.py`` 里 ``CVE_DB_PATH=os.path.join("data","cve.db")`` 的
    约定一致：相对当前工作目录的 ``data/``。
    """
    raw = (os.getenv(ENV_TASKS_DIR) or "").strip()
    return Path(raw) if raw else Path("data") / "agent_tasks"


def resolve_defaults(tasks_dir: str | os.PathLike[str] | None = None
                     ) -> tuple[Path, Path]:
    """由任务目录推导 ``(归档根目录, 索引库路径)``。

    推导规则放在这里（而不是各处各写一遍），是为了让「默认数据目录下真的写出
    zip 与索引行」这条要求只有一个实现；``task_registry.delete`` 的自动归档
    与 API 的惰性默认都调它。
    """
    base = Path(tasks_dir) if tasks_dir else default_tasks_dir()
    archives = Path((os.getenv(ENV_ARCHIVE_DIR) or "").strip()
                    or (base.parent / "archives"))
    db = Path((os.getenv(ENV_ARCHIVE_DB) or "").strip()
              or (archives / "archive_index.db"))
    return archives / "tasks", db


# --------------------------------------------------------------------- 拓扑排序


def topo_order(ids: Sequence[str],
               dependencies: Mapping[str, Iterable[str]],
               *, restore: bool = True) -> list[str]:
    """按依赖关系排序，保留输入顺序作为同层内的稳定次序。

    ``restore=True``：**源在前**（先 B 后 A），用于恢复；
    ``restore=False``：**派生在前**（先 A 后 B），用于归档/删除——先删派生任务，
    被依赖的那个才不会在删除过程中变成「被别人指着」的状态。

    环（理论上创建时不可能出现，但数据被外部改坏时可能）不抛错，而是把剩下的
    元素按输入顺序追加——「坏数据也要能操作」比「严格但卡死」更有用。
    """
    ordered_input: list[str] = []
    seen_input: set[str] = set()
    for item in ids:
        if item not in seen_input:
            seen_input.add(item)
            ordered_input.append(item)
    wanted = set(ordered_input)

    adjacency: dict[str, list[str]] = {}
    indegree: dict[str, int] = {item: 0 for item in ordered_input}
    for dependent, sources in dependencies.items():
        if dependent not in wanted:
            continue
        for source in sources:
            if source not in wanted or source == dependent:
                continue
            first, second = (source, dependent) if restore else (dependent, source)
            adjacency.setdefault(first, []).append(second)
            indegree[second] = indegree.get(second, 0) + 1

    queue = [item for item in ordered_input if indegree.get(item, 0) == 0]
    result: list[str] = []
    while queue:
        current = queue.pop(0)
        result.append(current)
        for nxt in adjacency.get(current, []):
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                queue.append(nxt)
    if len(result) != len(ordered_input):
        done = set(result)
        result.extend(item for item in ordered_input if item not in done)
    return result


# --------------------------------------------------------------------- 结果结构


@dataclass
class ImportResult:
    """一次导入的结果。``action`` 区分「真的装了」与「按策略跳过了」。"""

    record: ArchiveRecord | None
    task_id: str
    action: str = "imported"
    conflict: str = DEFAULT_CONFLICT
    renamed_from: str = ""
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "task_id": self.task_id,
            "conflict": self.conflict,
            "renamed_from": self.renamed_from,
            "warnings": list(self.warnings),
            "archive": self.record.summary() if self.record else None,
        }


@dataclass
class BatchItem:
    """批量操作的单条结果（失败不抛整体异常，逐条记账）。"""

    key: str
    ok: bool
    archive_id: str = ""
    task_id: str = ""
    error: str = ""
    code: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"key": self.key, "ok": self.ok, "archive_id": self.archive_id,
                "task_id": self.task_id, "error": self.error, "code": self.code}


def _dump_task_json(snapshot: Mapping[str, Any]) -> bytes:
    """按 ``TaskRegistry._write_json`` 完全一致的格式序列化。

    ``indent=2`` / ``ensure_ascii=False`` 都必须一致：导回去的文件要和 registry
    自己写的长得一模一样，否则「导入后重新导出」会得到不同的字节，
    「同一份任务导两次哈希相同」的幂等断言就只是运气。
    """
    return json.dumps(dict(snapshot), ensure_ascii=False, indent=2).encode("utf-8")


# --------------------------------------------------------------------- 服务


class ArchiveService:
    """归档服务。所有方法同步、显式传入时钟，便于单测与批处理复用。"""

    def __init__(
        self,
        store: ArchiveStore,
        *,
        tasks_dir: str | os.PathLike[str] | None = None,
        archive_root: str | os.PathLike[str] | None = None,
        clock: Any = None,
        quota_bytes: int = DEFAULT_QUOTA_BYTES,
        max_package_bytes: int = DEFAULT_MAX_PACKAGE_BYTES,
        max_archives: int = DEFAULT_MAX_ARCHIVES,
        max_batch: int = DEFAULT_MAX_BATCH,
    ) -> None:
        self.store = store
        resolved_root, _ = resolve_defaults(tasks_dir)
        self.tasks_dir = Path(tasks_dir) if tasks_dir else default_tasks_dir()
        self.archive_root = Path(archive_root) if archive_root else resolved_root
        self.clock = clock
        self.quota_bytes = int(quota_bytes)
        self.max_package_bytes = int(max_package_bytes)
        self.max_archives = int(max_archives)
        self.max_batch = int(max_batch)
        self._lock = threading.RLock()

    # ---------------------------------------------------------------- 构造

    @classmethod
    def for_tasks_dir(cls, tasks_dir: str | os.PathLike[str], *,
                      store: ArchiveStore | None = None,
                      store_path: str | os.PathLike[str] | None = None,
                      archive_root: str | os.PathLike[str] | None = None,
                      **kwargs: Any) -> "ArchiveService":
        """按任务目录建服务（自动推导归档目录与索引路径）。"""
        root, db = resolve_defaults(tasks_dir)
        if store is None:
            store = open_store(str(store_path) if store_path else str(db))
        return cls(store, tasks_dir=tasks_dir,
                   archive_root=archive_root or root, **kwargs)

    def _now(self, now: float | None) -> float:
        if now is not None:
            return float(now)
        if callable(self.clock):
            return float(self.clock())
        return now_or(None)

    # ---------------------------------------------------------------- 路径

    def package_path(self, archive_id: str, task_id: str | None = None) -> Path:
        """``task-{archive_id}.zip``，与 ARTEX 的 ``task-{task_id}-{id}.tar.zst`` 同形。

        ``archive_id`` 本身以 ``{task_id}-{毫秒}`` 开头，所以文件名里再拼一次任务 ID
        只会得到 ``task-abc-abc-123.zip`` 这种重复。``task_id`` 参数保留是为了调用方
        可读性（一眼看出包属于谁）。
        """
        del task_id
        clean_archive = normalize_archive_id(archive_id)
        return self.archive_root / f"task-{clean_archive}.zip"

    @property
    def staging_root(self) -> Path:
        """两阶段换装的暂存根（``<archive_root>/.staging``）。"""
        return self.archive_root / ".staging"

    # ---------------------------------------------------------------- 任务读写

    def task_json_path(self, task_id: str) -> Path:
        """真实存储里的任务文件路径。**这是唯一真相**，所有导出都从这里读。"""
        return self.tasks_dir / f"{normalize_task_id(task_id)}.json"

    def load_task(self, task_id: str) -> dict[str, Any]:
        """读真实任务 JSON。缺文件 → ``ERR_TASK_NOT_FOUND``（不是 500）。"""
        clean = normalize_task_id(task_id)
        path = self.task_json_path(clean)
        if not path.is_file():
            raise ArchiveError(ERR_TASK_NOT_FOUND,
                               f"任务不存在：{clean}",
                               detail={"task_id": clean, "path": str(path)})
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ArchiveError(ERR_IO, f"任务 JSON 损坏：{clean}",
                               detail={"task_id": clean, "error": str(exc)}) from exc
        except OSError as exc:
            raise ArchiveError(ERR_IO, f"读取任务失败：{clean}",
                               detail={"task_id": clean, "error": str(exc)}) from exc
        if not isinstance(data, dict):
            raise ArchiveError(ERR_IO, f"任务 JSON 不是对象：{clean}",
                               detail={"task_id": clean})
        return data

    @staticmethod
    def derive_dependencies(snapshot: Mapping[str, Any]) -> list[str]:
        """从任务快照里找依赖（派生自哪些任务）。

        真实 ``AgentTask`` 目前没有依赖字段，所以这里**容忍缺失**：显式传入优先，
        其次才看快照里可能出现的几个键。依赖为空不影响导出，只影响批量恢复的顺序。
        """
        found: list[str] = []
        for key in ("source_task_ids", "sourceTaskIds", "parent_task_id",
                    "derived_from"):
            value = snapshot.get(key)
            if isinstance(value, str) and value.strip():
                found.append(value.strip())
            elif isinstance(value, (list, tuple)):
                found.extend(str(item).strip() for item in value if str(item).strip())
        out: list[str] = []
        for item in found:
            try:
                clean = normalize_task_id(item)
            except ArchiveError:
                # 依赖 ID 坏了只丢这条依赖，不该让整个导出失败。
                continue
            if clean not in out:
                out.append(clean)
        return out

    # ---------------------------------------------------------------- 配额

    def quota_status(self) -> dict[str, int]:
        """当前用量与上限（``compressed_bytes`` 取包目录实际占用，坏文件也算）。"""
        usage = package_size_summary(self.archive_root)
        stats = self.store.stats()
        return {
            "archives": int(stats.get("total", 0)),
            "max_archives": self.max_archives,
            "compressed_bytes": usage["bytes"],
            "quota_bytes": self.quota_bytes,
            "max_package_bytes": self.max_package_bytes,
            "packages_on_disk": usage["packages"],
            "indexed_bytes": int(stats.get("compressed_bytes", 0)),
        }

    def _check_quota(self, *, extra_bytes: int = 0, extra_count: int = 1) -> None:
        """写包之前的配额检查。超了就抛，不写任何东西。"""
        stats = self.store.stats()
        if int(stats.get("total", 0)) + extra_count > self.max_archives:
            raise ArchiveError(
                ERR_QUOTA,
                f"归档数量已达上限 {self.max_archives}，请先删除旧归档",
                detail={"archives": int(stats.get("total", 0)),
                        "max_archives": self.max_archives},
            )
        used = package_size_summary(self.archive_root)["bytes"]
        if extra_bytes and used + int(extra_bytes) > self.quota_bytes:
            raise ArchiveError(
                ERR_QUOTA,
                f"归档占用 {used + int(extra_bytes)} 字节将超过配额 {self.quota_bytes}",
                detail={"used": used, "extra": int(extra_bytes),
                        "quota": self.quota_bytes},
            )

    # ---------------------------------------------------------------- 导出

    def export_task(
        self,
        task_id: str,
        *,
        label: str = "",
        source_task_ids: Iterable[str] | None = None,
        snapshot: Mapping[str, Any] | None = None,
        extra_logs: Mapping[str, str] | None = None,
        now: float | None = None,
    ) -> ArchiveRecord:
        """把一个任务导成 zip 包并登记索引行。

        ``snapshot`` 允许调用方直接给内存里的任务字典（``TaskRegistry`` 的自动归档
        就这么用）：内存里的事件可能比磁盘新（落盘是每 25 条一次），
        先落盘再读会丢掉最近几条——而「零丢失」正是本功能的核心承诺。

        导出末尾会**回读自己刚写的包**（``read_package`` 全量校验）。这一步看着
        多余，但它把「写坏了」的发现时机从「用户点恢复时」提前到「导出时」，
        而那时任务数据还在。
        """
        clean_task = normalize_task_id(task_id)
        stamp = self._now(now)
        data = dict(snapshot) if snapshot is not None else self.load_task(clean_task)
        # 快照里若带着别的 task_id（重命名导入后再导出），以文件名上的 ID 为准。
        data["task_id"] = clean_task

        deps = [normalize_task_id(item) for item in (source_task_ids or [])] \
            if source_task_ids is not None else self.derive_dependencies(data)

        archive_id = self._next_archive_id(clean_task, stamp)
        package_path = self.package_path(archive_id, clean_task)

        events = data.get("events") or []
        if not isinstance(events, list):
            raise ArchiveError(ERR_BAD_REQUEST, "任务 events 不是数组",
                               detail={"task_id": clean_task})
        tree = data.get("tree") or {}
        if not isinstance(tree, dict):
            tree = {}

        manifest, files = build_payload(
            data, events, tree,
            task_id=clean_task,
            archive_id=archive_id,
            created_at=stamp,
            source_task_ids=deps,
            label=label,
            extra_logs=extra_logs,
        )
        estimated = sum(len(blob) for blob in files.values())
        self._check_quota(extra_bytes=estimated)

        record = ArchiveRecord(
            archive_id=archive_id,
            task_id=clean_task,
            state=ArchiveState.ARCHIVING,
            created_at=stamp,
            updated_at=stamp,
            label=label,
            package_path=str(package_path),
            format_version=int(manifest.format_version),
            source_task_ids=list(deps),
            event_count=int(manifest.event_count),
            entry_count=len(manifest.entries),
            original_size=int(manifest.total_bytes),
            tree_nodes=int(manifest.tree_nodes),
        )
        with self._lock:
            try:
                stats = write_package(package_path, files, manifest)
                # 自证：读回来逐成员校验。写坏了在这里暴露，而不是在恢复时。
                verify = read_package(package_path,
                                      expected_sha256=stats.package_sha256,
                                      expected_task_id=clean_task,
                                      max_bytes=self.max_package_bytes)
            except BaseException:
                try:
                    package_path.unlink()
                except OSError:  # pragma: no cover
                    pass
                raise

            record.package_sha256 = stats.package_sha256
            record.compressed_size = int(stats.compressed_size)
            record.original_size = int(stats.original_size)
            record.entry_count = int(stats.entry_count)
            record.event_count = int(verify.event_count)
            record.tree_nodes = int(verify.manifest.tree_nodes)
            record.warnings = merge_warnings(manifest.warnings,
                                             verify.manifest.warnings)
            record.touch(now=stamp, state=ArchiveState.READY, error="")
            return self.store.save(record)

    def _next_archive_id(self, task_id: str, stamp: float) -> str:
        """生成不与现有行/现有文件冲突的归档 ID（同一毫秒内多次导出也不撞）。"""
        base = f"{task_id}-{int(stamp * 1000)}"
        candidate = base
        suffix = 1
        while (self.store.get(candidate) is not None
               or self.package_path(candidate).exists()):
            suffix += 1
            candidate = f"{base}-{suffix}"
        return candidate

    # ---------------------------------------------------------------- 导入

    def import_package(
        self,
        package_path: str | os.PathLike[str],
        *,
        task_id: str | None = None,
        conflict: str = DEFAULT_CONFLICT,
        expected_sha256: str = "",
        now: float | None = None,
    ) -> ImportResult:
        """把一个包装回真实任务存储。

        冲突策略：
          · ``rename``（默认）：``{task_id}-r1``、``-r2``…，**不覆盖**已存在的任务。
            注意任务 JSON 里的 ``task_id`` 也必须一起改，否则 registry 加载时会
            按旧 ID 再建一份，等于凭空多出一个任务。
          · ``overwrite``：覆盖同名任务（有备份可回滚，但语义上就是覆盖）。
          · ``skip``：发现同名就整体跳过，返回 ``action="skipped"``，不动任何文件。

        所有校验在读包阶段完成；真正落盘只有 ``stage.plan → apply``，且失败回滚。
        """
        policy = str(conflict or DEFAULT_CONFLICT).strip().lower()
        if policy not in CONFLICT_POLICIES:
            raise ArchiveError(ERR_BAD_REQUEST,
                              f"未知冲突策略 {conflict!r}"
                              f"（支持 {list(CONFLICT_POLICIES)}）")
        stamp = self._now(now)
        content = read_package(package_path,
                               expected_sha256=expected_sha256,
                               max_bytes=self.max_package_bytes)
        origin_task = content.manifest.task_id
        final_task = normalize_task_id(task_id) if task_id else origin_task
        warnings = list(content.manifest.warnings)

        target_path = self.task_json_path(final_task)
        if target_path.exists() and policy != "overwrite":
            if policy == "skip":
                logger.info("[archive] 导入跳过（同名任务已存在）：%s", final_task)
                return ImportResult(record=None, task_id=final_task, action="skipped",
                                    conflict=policy, warnings=warnings)
            final_task = self._next_task_id(final_task)
            target_path = self.task_json_path(final_task)
            warnings.append(f"同名任务已存在，按 rename 策略装为 {final_task}")

        snapshot = dict(content.task)
        snapshot["task_id"] = final_task
        # 事件与树以**包内为准**：任务快照里的 events 可能因为落盘节流比包里的旧。
        snapshot["events"] = content.events
        snapshot["tree"] = content.tree
        payload = {f"{final_task}.json": _dump_task_json(snapshot)}

        renamed_from = origin_task if final_task != origin_task else ""
        with self._lock:
            self._install(payload, now=stamp)
            record = self._record_import(content, final_task,
                                         renamed_from=renamed_from,
                                         warnings=warnings, now=stamp)
        self._refresh_registry(final_task, snapshot)
        return ImportResult(record=record, task_id=final_task, action="imported",
                            conflict=policy, renamed_from=renamed_from,
                            warnings=warnings)

    def _next_task_id(self, base: str) -> str:
        """``{base}-r{n}`` 找一个不冲突的任务 ID。"""
        suffix = 1
        while True:
            candidate = f"{base}-r{suffix}"
            try:
                normalize_task_id(candidate)
            except ArchiveError:
                # 超长之类的极端情况：退化成截断 + 序号，仍然安全可用。
                candidate = f"{base[:40]}-r{suffix}"
            if not self.task_json_path(candidate).exists():
                return candidate
            suffix += 1
            if suffix > 9999:  # pragma: no cover - 病态目录
                raise ArchiveError(ERR_CONFLICT, f"无法为 {base} 生成不冲突的新 ID")

    def _install(self, files: Mapping[str, bytes], *, now: float) -> None:
        """两阶段换装：stage → apply，失败回滚。

        这是全服务里**唯一**改任务目录的地方。回滚保证「坏包/中途失败 → 目录字节
        不变」，因此上游不需要再写一堆补偿逻辑。
        """
        stage_id = f"import-{int(float(now) * 1000)}-{os.getpid()}"
        stage = PackageStage(self.staging_root, stage_id)
        stage.prepare(meta={"kind": "import", "started_at": float(now),
                            "target_root": str(self.tasks_dir)})
        try:
            stage.plan(self.tasks_dir, files)
            stage.apply()
        except BaseException:
            try:
                stage.rollback()
            except ArchiveError:
                logger.exception("[archive] 换装回滚失败，staging 目录保留待恢复：%s",
                                 stage.dir)
            raise
        stage.commit()

    def _record_import(self, content: PackageContent, task_id: str, *,
                       renamed_from: str, warnings: list[str],
                       now: float) -> ArchiveRecord:
        """导入成功后更新索引行。

        已有行（同 ``archive_id``）就更新成 ``RESTORED``；没有就新建一条，
        于是「别人给你的包」也能出现在列表里，带完整溯源信息。
        """
        existing = self.store.get(content.manifest.archive_id)
        record = existing or ArchiveRecord(
            archive_id=content.manifest.archive_id,
            task_id=task_id,
            created_at=float(content.manifest.created_at or now),
            package_path=content.package_path,
            package_sha256=content.package_sha256,
            original_size=sum(entry.size for entry in content.manifest.entries),
            compressed_size=int(content.compressed_size),
            entry_count=len(content.manifest.entries),
            event_count=int(content.event_count),
            tree_nodes=int(content.manifest.tree_nodes),
            format_version=int(content.manifest.format_version),
            source_task_ids=list(content.manifest.source_task_ids),
            label=content.manifest.label,
        )
        record.task_id = task_id
        record.package_path = content.package_path
        record.package_sha256 = content.package_sha256 or record.package_sha256
        record.event_count = int(content.event_count)
        hint = (f"按 rename 策略装为 {task_id}（原 {renamed_from}）"
                if renamed_from else "")
        record.warnings = merge_warnings(record.warnings, warnings,
                                         content.manifest.warnings,
                                         [hint] if hint else [])
        record.restored_at = float(now)
        record.touch(now=now, state=ArchiveState.RESTORED, error="")
        return self.store.save(record)

    def _refresh_registry(self, task_id: str, snapshot: Mapping[str, Any]) -> None:
        """尽力把新任务塞回**单例 registry 的内存表**。

        只做「磁盘已经写对之后的内存同步」。registry 未初始化、依赖缺失、
        版本不匹配……任何异常都只记日志：磁盘文件才是真相，内存表是缓存。
        """
        try:
            from app.agent import task_registry as registry_module

            registry = getattr(registry_module, "_registry", None)
            if registry is None:
                return
            task = registry_module.AgentTask.from_dict(dict(snapshot))
            registry._tasks[task_id] = task  # noqa: SLF001 - 见 docstring
            logger.info("[archive] 已同步内存任务表：%s", task_id)
        except Exception as exc:  # noqa: BLE001 - 缓存同步失败不影响导入结果
            logger.warning("[archive] 内存任务表同步失败 task=%s err=%s", task_id, exc)

    # ---------------------------------------------------------------- 恢复

    def restore_archive(self, archive_id: str, *,
                        conflict: str = DEFAULT_CONFLICT,
                        now: float | None = None) -> ImportResult:
        """按归档 ID 恢复：读索引行 → 校验收到的包 → 走 import。

        ``RESTORING`` 中间态是给运维看的：包很大时它会停留几秒，
        列表页能看出「这个归档正在被恢复」，而不是卡在 ``READY`` 上没反应。
        """
        clean = normalize_archive_id(archive_id)
        record = self.store.get(clean)
        if record is None:
            raise ArchiveError(ERR_NOT_FOUND, f"归档不存在：{clean}",
                               detail={"archive_id": clean})
        if record.state is ArchiveState.DELETED:
            raise ArchiveError(ERR_STATE, f"归档已删除，无法恢复：{clean}",
                               detail={"archive_id": clean,
                                       "state": record.state.value})
        path = Path(record.package_path)
        if not path.is_file():
            raise ArchiveError(ERR_NOT_FOUND,
                               f"归档包文件缺失：{path}",
                               detail={"archive_id": clean, "path": str(path)})
        stamp = self._now(now)
        record.touch(now=stamp, state=ArchiveState.RESTORING, error="")
        self.store.save(record)
        try:
            result = self.import_package(path, task_id=record.task_id,
                                         conflict=conflict,
                                         expected_sha256=record.package_sha256,
                                         now=stamp)
        except BaseException as exc:
            record.touch(now=self._now(None), state=ArchiveState.FAILED,
                         error=f"{type(exc).__name__}: {exc}")
            self.store.save(record)
            raise
        if result.record is not None:
            result.record.restored_at = stamp
        return result

    # ---------------------------------------------------------------- 查询

    def list_archives(self, *, state: ArchiveState | str | None = None,
                      task_id: str | None = None,
                      limit: int = 100) -> list[ArchiveRecord]:
        """列归档（``created_at`` 倒序）。``limit`` 上限 500，防止列表页拖库。"""
        return self.store.list_archives(state=state, task_id=task_id,
                                        limit=max(0, min(int(limit), 500)))

    def get_archive(self, archive_id: str) -> dict[str, Any]:
        """详情：索引行 + 从包里读出的清单摘要。

        包文件丢了/被改坏时**不让详情页 500**：返回索引行 + ``integrity`` 字段说明
        发生了什么。运维要的往往是「这个包还在不在、能不能恢复」这个答案本身。
        """
        clean = normalize_archive_id(archive_id)
        record = self.store.get(clean)
        if record is None:
            raise ArchiveError(ERR_NOT_FOUND, f"归档不存在：{clean}",
                               detail={"archive_id": clean})
        detail = record.detail()
        detail["integrity"] = self._integrity(record)
        return detail

    def _integrity(self, record: ArchiveRecord) -> dict[str, Any]:
        """只读的完整性探针（不抛异常，把结论放进返回值）。"""
        path = Path(record.package_path)
        if not record.package_path:
            return {"ok": False, "reason": "索引行没有包路径"}
        if not path.is_file():
            return {"ok": False, "reason": "包文件不存在", "path": str(path)}
        try:
            manifest = peek_manifest(path, max_bytes=self.max_package_bytes)
        except ArchiveError as exc:
            return {"ok": False, "reason": exc.message, "code": exc.code,
                    "path": str(path)}
        return {"ok": True, "path": str(path),
                "task_id": manifest.task_id,
                "entry_count": len(manifest.entries),
                "event_count": manifest.event_count,
                "source_task_ids": list(manifest.source_task_ids),
                "declared_bytes": int(manifest.total_bytes)}

    # ---------------------------------------------------------------- 删除

    def delete_archive(self, archive_id: str, *,
                       now: float | None = None) -> dict[str, Any]:
        """删归档：两阶段（改名 → 删索引行 → 删文件）。

        顺序很关键：先把包改名成 ``.deleting-{id}``，再删索引行。反过来（先删行）
        一旦在删文件前失败，就会留下一个「索引里没有、目录里还在」的孤儿包，
        谁都再也找不到它，配额却一直被它占着。
        """
        clean = normalize_archive_id(archive_id)
        record = self.store.get(clean)
        if record is None:
            raise ArchiveError(ERR_NOT_FOUND, f"归档不存在：{clean}",
                               detail={"archive_id": clean})
        if not record.state.is_deletable:
            raise ArchiveError(
                ERR_STATE,
                f"归档处于 {record.state.value}，当前不可删除",
                detail={"archive_id": clean, "state": record.state.value},
            )
        stamp = self._now(now)
        record.touch(now=stamp, state=ArchiveState.DELETE_QUEUED, error="")
        self.store.save(record)
        staged_path = ""
        try:
            if record.package_path and Path(record.package_path).exists():
                staged_path, _moved = stage_package_delete(record.package_path, clean)
            self.store.delete(clean)
            if staged_path:
                Path(staged_path).unlink(missing_ok=True)
        except BaseException as exc:
            # 包已改名但索引行还在 → 改回去并标失败，保证「列表里有的包一定在」。
            if staged_path and Path(staged_path).exists():
                try:
                    os.replace(staged_path, record.package_path)
                except OSError:  # pragma: no cover - 连改名都失败，只能记着
                    pass
            record.touch(now=self._now(None), state=ArchiveState.DELETE_FAILED,
                         error=f"{type(exc).__name__}: {exc}")
            self.store.save(record)
            raise
        return {"archive_id": clean, "task_id": record.task_id,
                "state": ArchiveState.DELETED.value}

    # ---------------------------------------------------------------- 批量

    def _check_batch_size(self, items: Sequence[Any], what: str) -> list[Any]:
        """批量入参非空 + 数量上限。空列表是参数错误，不是「什么都不做」。"""
        if not items:
            raise ArchiveError(ERR_BAD_REQUEST, f"{what} 不能为空")
        if len(items) > self.max_batch:
            raise ArchiveError(ERR_BAD_REQUEST,
                              f"{what} 一次最多 {self.max_batch} 条，"
                              f"收到 {len(items)}",
                              detail={"count": len(items), "max": self.max_batch})
        return list(items)

    def archive_many(self, task_ids: Sequence[str], *,
                     now: float | None = None,
                     label: str = "") -> list[BatchItem]:
        """批量导出（派生任务在前：先归档 A 再归档它依赖的 B）。

        与 ARTEX 的 ``orderLiveTaskArchiveBatch`` 同一个理由：归档/删除是「从热到冷」
        的动作，派生任务的数据里带着对源任务的引用，先把它挪走能让被依赖的任务
        尽早进入「已归档且无引用」的状态。
        """
        clean_ids = [normalize_task_id(item)
                     for item in self._check_batch_size(task_ids, "task_ids")]
        dependencies: dict[str, list[str]] = {}
        for item in clean_ids:
            try:
                dependencies[item] = self.derive_dependencies(self.load_task(item))
            except ArchiveError:
                dependencies[item] = []
        ordered = topo_order(clean_ids, dependencies, restore=False)
        stamp = self._now(now)
        results: list[BatchItem] = []
        for item in ordered:
            try:
                record = self.export_task(item, label=label, now=stamp)
                results.append(BatchItem(key=item, ok=True,
                                         archive_id=record.archive_id,
                                         task_id=item))
            except ArchiveError as exc:
                results.append(BatchItem(key=item, ok=False, task_id=item,
                                         error=exc.message, code=exc.code))
        return results

    def restore_many(self, archive_ids: Sequence[str], *,
                     conflict: str = DEFAULT_CONFLICT,
                     now: float | None = None) -> list[BatchItem]:
        """批量恢复：**被依赖的先恢复**（拓扑序，源在前）。

        例：A 依赖 B。``restore_many([A, B])`` 的实际顺序是 ``[B, A]``——
        否则装好的 A 会指向一个还不存在的 B。
        """
        clean_ids = [normalize_archive_id(item)
                     for item in self._check_batch_size(archive_ids, "archive_ids")]
        task_to_archive: dict[str, str] = {}
        dependencies: dict[str, list[str]] = {}
        for archive_id in clean_ids:
            record = self.store.get(archive_id)
            if record is None:
                # 不抛整体异常：批量操作里「一个 ID 写错」不该让其余 99 个都不做。
                continue
            task_to_archive[record.task_id] = archive_id
            dependencies[record.task_id] = list(record.source_task_ids)
        ordered_tasks = topo_order(list(task_to_archive),
                                   dependencies, restore=True)
        stamp = self._now(now)
        results: list[BatchItem] = []
        for task_id in ordered_tasks:
            archive_id = task_to_archive[task_id]
            try:
                result = self.restore_archive(archive_id, conflict=conflict,
                                              now=stamp)
                results.append(BatchItem(key=archive_id, ok=True,
                                         archive_id=archive_id,
                                         task_id=result.task_id))
            except ArchiveError as exc:
                results.append(BatchItem(key=archive_id, ok=False,
                                         archive_id=archive_id, task_id=task_id,
                                         error=exc.message, code=exc.code))
        for archive_id in clean_ids:
            if archive_id not in task_to_archive.values():
                results.append(BatchItem(
                    key=archive_id, ok=False, archive_id=archive_id,
                    error="归档不存在", code=ERR_NOT_FOUND,
                ))
        return results

    def delete_many(self, archive_ids: Sequence[str], *,
                    now: float | None = None) -> list[BatchItem]:
        """批量删除：派生任务先删（``restore=False``，与恢复相反）。"""
        clean_ids = [normalize_archive_id(item)
                     for item in self._check_batch_size(archive_ids, "archive_ids")]
        task_to_archive: dict[str, str] = {}
        dependencies: dict[str, list[str]] = {}
        for archive_id in clean_ids:
            record = self.store.get(archive_id)
            if record is None:
                continue
            task_to_archive[record.task_id] = archive_id
            dependencies[record.task_id] = list(record.source_task_ids)
        ordered_tasks = topo_order(list(task_to_archive), dependencies,
                                   restore=False)
        stamp = self._now(now)
        results: list[BatchItem] = []
        for task_id in ordered_tasks:
            archive_id = task_to_archive[task_id]
            try:
                self.delete_archive(archive_id, now=stamp)
                results.append(BatchItem(key=archive_id, ok=True,
                                         archive_id=archive_id, task_id=task_id))
            except ArchiveError as exc:
                results.append(BatchItem(key=archive_id, ok=False,
                                         archive_id=archive_id, task_id=task_id,
                                         error=exc.message, code=exc.code))
        for archive_id in clean_ids:
            if archive_id not in task_to_archive.values():
                results.append(BatchItem(key=archive_id, ok=False,
                                         archive_id=archive_id,
                                         error="归档不存在", code=ERR_NOT_FOUND))
        return results

    # ---------------------------------------------------------------- 维护

    def stats(self) -> dict[str, Any]:
        """索引统计 + 配额用量（``GET /archive/list`` 的附带信息）。"""
        return {**self.store.stats(), **self.quota_status(),
                "archive_root": str(self.archive_root),
                "tasks_dir": str(self.tasks_dir)}

    def recover(self) -> dict[str, Any]:
        """启动时/定时调用的恢复入口：收拾 staging 残留与删除残留。"""
        alive = [row.archive_id for row in
                 self.store.list_archives(limit=max(1, self.max_archives))]
        stages = recover_stages(self.staging_root)
        deletes = recover_delete_packages(self.archive_root, known_ids=alive)
        summary = {"stages": stages, "deletes": deletes}
        if stages.get("rolled_back") or deletes.get("restored") or stages.get("errors"):
            logger.warning("[archive] 恢复摘要：%s", summary)
        return summary


# --------------------------------------------------------------------- 自动归档


def auto_archive_task(
    task: Mapping[str, Any] | str,
    *,
    tasks_dir: str | os.PathLike[str] | None = None,
    archive_root: str | os.PathLike[str] | None = None,
    store_path: str | os.PathLike[str] | None = None,
    label: str = "auto:delete",
    now: float | None = None,
) -> ArchiveRecord | None:
    """删除任务前的自动归档（**fail-open**）。

    调用约定：``task`` 传内存里的任务字典（``AgentTask.to_dict()``）最准；
    传 ``task_id`` 也行，会从磁盘读。归档失败一律返回 ``None`` 并记 warning——
    删除流程绝不能因为「归档写不进去（磁盘满/权限/索引锁）」而失败，
    否则用户点删除没反应，而任务是活的、还在烧额度。

    默认路径由 ``resolve_defaults`` 推导：``<tasks_dir>/../archives/tasks`` 与
    ``<tasks_dir>/../archives/archive_index.db``，所以「默认数据目录下会真的写出
    zip 与索引行」是这条函数的行为而不是文档承诺。
    """
    try:
        if isinstance(task, Mapping):
            snapshot: Mapping[str, Any] | None = dict(task)
            task_id = str(snapshot.get("task_id") or "")
        else:
            snapshot = None
            task_id = str(task)
        task_id = normalize_task_id(task_id)
        if snapshot is None:
            base = Path(tasks_dir) if tasks_dir else default_tasks_dir()
            path = base / f"{task_id}.json"
            if not path.is_file():
                logger.warning("[archive] 自动归档跳过：任务文件不存在 %s", path)
                return None
            snapshot = json.loads(path.read_text(encoding="utf-8"))

        service = ArchiveService.for_tasks_dir(
            tasks_dir or default_tasks_dir(),
            store_path=store_path,
            archive_root=archive_root,
        )
        try:
            record = service.export_task(task_id, snapshot=snapshot,
                                         label=label, now=now)
            logger.info("[archive] 归档完成 task=%s archive=%s size=%s",
                        task_id, record.archive_id, record.compressed_size)
            return record
        finally:
            try:
                service.store.close()
            except Exception:  # noqa: BLE001 - 关连接失败不影响结果
                pass
    except ArchiveError as exc:
        logger.warning("[archive] 自动归档失败（不阻断删除）task=%s code=%s err=%s",
                       task, exc.code, exc.message)
        return None
    except Exception as exc:  # noqa: BLE001 - fail-open 是硬要求
        logger.warning("[archive] 自动归档异常（不阻断删除）task=%s err=%s", task, exc)
        return None


__all__ = [
    "ArchiveService",
    "ArchiveRecord",
    "ImportResult",
    "BatchItem",
    "auto_archive_task",
    "topo_order",
    "resolve_defaults",
    "default_tasks_dir",
    "CONFLICT_POLICIES",
    "DEFAULT_CONFLICT",
    "DEFAULT_QUOTA_BYTES",
    "DEFAULT_MAX_PACKAGE_BYTES",
    "DEFAULT_MAX_ARCHIVES",
    "DEFAULT_MAX_BATCH",
    "ENV_ARCHIVE_DIR",
    "ENV_ARCHIVE_DB",
    "ENV_TASKS_DIR",
    "ERR_EXISTS",
    "ERR_DEPENDENCY",
]
