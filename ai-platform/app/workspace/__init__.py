"""任务工区（S8-06）：按 task 隔离的产物存储 + 路径净化 + 配额。

对外只需要记住四个名字：

    from app.workspace import open_store, WorkspaceFile, QuotaPolicy, PathRejected

``open_store(path)`` 给 ``None`` 走内存实现，给目录走磁盘实现，两者语义由同一份
基类逻辑保证（见 ``workspace_store`` 的模块 docstring）。
"""

from app.workspace.workspace_models import (
    BLOCKED_CHARS,
    MAX_PATH_LEN,
    MAX_SEGMENT_LEN,
    PathRejected,
    QuotaExceeded,
    QuotaPolicy,
    RESERVED_NAMES,
    TaskIsolationError,
    WorkspaceError,
    WorkspaceFile,
    WorkspaceFileMissing,
    WorkspaceUsage,
    assert_task_scope,
    estimate_transfer_bytes,
    human_bytes,
    looks_binary,
    normalize_relpath,
    quota_for,
    relpath_of,
    resolve_inside,
    sha256_of,
    sort_entries,
    validate_task_id,
)
from app.workspace.workspace_store import (
    TMP_PREFIX,
    DiskWorkspaceStore,
    MemoryWorkspaceStore,
    WorkspaceStore,
    now_or,
    open_store,
)

__all__ = [
    "BLOCKED_CHARS",
    "TMP_PREFIX",
    "DiskWorkspaceStore",
    "MAX_PATH_LEN",
    "MAX_SEGMENT_LEN",
    "MemoryWorkspaceStore",
    "PathRejected",
    "QuotaExceeded",
    "QuotaPolicy",
    "RESERVED_NAMES",
    "TaskIsolationError",
    "WorkspaceError",
    "WorkspaceFile",
    "WorkspaceFileMissing",
    "WorkspaceStore",
    "WorkspaceUsage",
    "assert_task_scope",
    "estimate_transfer_bytes",
    "human_bytes",
    "looks_binary",
    "normalize_relpath",
    "now_or",
    "open_store",
    "quota_for",
    "relpath_of",
    "resolve_inside",
    "sha256_of",
    "sort_entries",
    "validate_task_id",
]
