"""S8-04 任务归档与归档包（ARTEX A3 组）：导出 / 导入 / 列表 / 删除 / 批量。

一个任务「冷下来」时，把它在**真实任务存储**里的全部状态（``data/agent_tasks/
{task_id}.json``：字段、事件环形、tree）打成一个自描述的 zip 包；用户点恢复时，
再把这个包原样装回去。语义对齐 ARTEX 的 ``server/task_archives.go`` 与
``server/task_archive_package.go``：**清单 + 逐成员 sha256 + 整包 sha256 +
临时文件原子改名 + journal 两阶段换装 + 启动时恢复残骸 + 依赖拓扑排序**。

五个模块的分工：

    archive_models   清单/条目/状态机/错误码 + 路径与 ID 归一化（纯数据、纯函数）
    archive_package  zip 读写、两阶段换装（stage→commit/rollback）、中断恢复、日志重放
    archive_store    Memory / SQLite 两种索引，共享同一套语义
    archive_service  编排：export / import / list / delete / 批量拓扑序 / 配额
    routers.archive_api   FastAPI 路由（错误码 → HTTP 状态）

最短用法::

    from app.archive import ArchiveService, auto_archive_task

    service = ArchiveService.for_tasks_dir("data/agent_tasks")
    record = service.export_task("3f2a...", label="手工归档")
    result = service.import_package(record.package_path, conflict="rename")
    print(result.task_id, result.action, service.list_archives(limit=10))
    service.delete_archive(record.archive_id)

删除任务时的自动归档（``TaskRegistry.delete`` 已接线，fail-open）::

    auto_archive_task(task.to_dict(), tasks_dir="data/agent_tasks")

三条硬约束（也是本模块全部复杂度的来源）：

  1. **零丢失**：导出→删除→导入之后，任务字段、事件条数、tree 逐个相等；
     所以导出读的是原始 JSON、导入写回的也是原始 JSON，中间不做任何「规范化」。
  2. **不动坏数据**：所有校验在换装之前完成，换装本身有回滚；导入坏包对现有
     任务目录是零副作用。
  3. **可续做**：写包、换装、删包三处都留了 journal / 暂存标记，进程被强杀后
     要么续做、要么回滚，绝不留下「一半新一半旧」的任务文件。
"""

from app.archive.archive_models import (
    ERROR_HTTP_STATUS,
    FORMAT_VERSION,
    SUPPORTED_FORMAT_VERSIONS,
    ArchiveEntry,
    ArchiveError,
    ArchiveManifest,
    ArchiveState,
    dumps_canonical,
    ensure_unique_paths,
    is_reserved_name,
    normalize_archive_id,
    normalize_task_id,
    sanitize_relative_path,
    sha256_bytes,
    sha256_file,
)
from app.archive.archive_package import (
    MAX_ENTRIES,
    MAX_EXPANDED_BYTES,
    MAX_PACKAGE_BYTES,
    PackageContent,
    PackageStage,
    PackageStats,
    build_payload,
    cleanup_stage,
    list_stages,
    peek_manifest,
    read_package,
    recover_delete_packages,
    recover_stages,
    render_logs,
    replay_timeline,
    resume_stage,
    stage_package_delete,
    write_package,
)
from app.archive.archive_service import (
    CONFLICT_POLICIES,
    DEFAULT_CONFLICT,
    DEFAULT_MAX_ARCHIVES,
    DEFAULT_MAX_PACKAGE_BYTES,
    DEFAULT_QUOTA_BYTES,
    ArchiveService,
    BatchItem,
    ImportResult,
    auto_archive_task,
    default_tasks_dir,
    resolve_defaults,
    topo_order,
)
from app.archive.archive_store import (
    ArchiveRecord,
    ArchiveStore,
    MemoryArchiveStore,
    SQLiteArchiveStore,
    open_store,
)

__all__ = [
    # 服务层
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
    "DEFAULT_MAX_ARCHIVES",
    "DEFAULT_MAX_PACKAGE_BYTES",
    "DEFAULT_QUOTA_BYTES",
    # 存储
    "ArchiveStore",
    "MemoryArchiveStore",
    "SQLiteArchiveStore",
    "open_store",
    # 包格式
    "MAX_ENTRIES",
    "MAX_EXPANDED_BYTES",
    "MAX_PACKAGE_BYTES",
    "PackageContent",
    "PackageStage",
    "PackageStats",
    "build_payload",
    "write_package",
    "read_package",
    "peek_manifest",
    "replay_timeline",
    "render_logs",
    "list_stages",
    "resume_stage",
    "cleanup_stage",
    "recover_stages",
    "stage_package_delete",
    "recover_delete_packages",
    # 模型
    "ERROR_HTTP_STATUS",
    "FORMAT_VERSION",
    "SUPPORTED_FORMAT_VERSIONS",
    "ArchiveEntry",
    "ArchiveError",
    "ArchiveManifest",
    "ArchiveState",
    "dumps_canonical",
    "ensure_unique_paths",
    "is_reserved_name",
    "normalize_archive_id",
    "normalize_task_id",
    "sanitize_relative_path",
    "sha256_bytes",
    "sha256_file",
]
