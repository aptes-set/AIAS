"""S8-02 自更新包：检查（版本）→ 下载（SHA256SUMS 校验）→ 冒烟 → 换装 → 回滚。

对外只暴露"能直接用"的名字，模块内部结构（version / manifest / swap / service）
留给单元测试与调试；调用方只需要 :class:`SelfUpdateService` 和几个异常类型。

一次升级在磁盘上的全部痕迹::

    <current>              # 正在跑的那份
    <current>.old          # 上一版备份，换装后才存在，回滚的来源
    <current>.failed       # 回滚时挪走的坏件（留作排查，不删）
    <current>.update.json  # 升级状态：pending / attempts / events
    staging/<asset>.part   # 下载暂存，成功后清理

对 ARTEX（``selfupdate/`` 952 行 Go）的映射：

============================  ==========================================
ARTEX                          AIAS
============================  ==========================================
``selfupdate.go  CompareVersions``  :func:`selfupdate_version.compare`
``selfupdate.go  ResolvePaths``      :func:`selfupdate_swap.backup_path` 等
``stage.go       parseSums``         :func:`selfupdate_manifest.parse_sums`
``stage.go       download``          :meth:`SelfUpdateService.update`
``bootstrap.go   smokeTest``         :func:`selfupdate_swap.smoke_test`
``bootstrap.go   swap``              :func:`selfupdate_swap.atomic_swap`
``bootstrap.go   rollback``          :func:`selfupdate_swap.rollback`
``bootstrap.go   confirmOrRollback`` :func:`selfupdate_swap.enforce_start_budget`
``server/update.go  /api/update/*``  :meth:`SelfUpdateService.handle`
============================  ==========================================
"""

from __future__ import annotations

from .selfupdate_manifest import (
    SUMS_FILENAME,
    ChecksumMismatch,
    InvalidChecksumFormat,
    ManifestError,
    MissingAsset,
    asset_name,
    detect_target,
    file_sha256,
    parse_sums,
    pick_asset,
    platform_tag,
    read_sums,
    require_digest,
    sha256_matches,
    verify_sha256,
)
from .selfupdate_service import (
    ACTIONS,
    CheckResult,
    FetcherError,
    LocalDirFetcher,
    ReleaseFetcher,
    SelfUpdateService,
    UnknownAction,
    UpdateResult,
    ensure_state,
    iter_events,
    verify_archive_against_sums,
)
from .selfupdate_swap import (
    DEFAULT_SMOKE_FLAGS,
    MAX_START_ATTEMPTS,
    SMOKE_ENV,
    RollbackError,
    RollbackResult,
    SelfUpdateError,
    SmokeResult,
    SmokeTestError,
    StartAttemptOutcome,
    StateError,
    SwapError,
    SwapResult,
    atomic_swap,
    backup_path,
    enforce_start_budget,
    extract_binary,
    failed_path,
    read_state,
    record_start_attempt,
    reset_start_attempts,
    rollback,
    smoke_test,
    state_default,
    update_state,
    write_state,
)
from .selfupdate_version import (
    ENV_VERSION,
    UNKNOWN_VERSION,
    InvalidVersion,
    Version,
    compare,
    current_version,
    is_newer,
    is_older,
    parse,
    pick_latest,
    read_version_file,
    sort_versions,
)

__version__ = "1.0.0"

__all__ = [
    "ACTIONS",
    "ChecksumMismatch",
    "CheckResult",
    "DEFAULT_SMOKE_FLAGS",
    "ENV_VERSION",
    "FetcherError",
    "InvalidChecksumFormat",
    "InvalidVersion",
    "LocalDirFetcher",
    "MAX_START_ATTEMPTS",
    "ManifestError",
    "MissingAsset",
    "ReleaseFetcher",
    "RollbackError",
    "RollbackResult",
    "SMOKE_ENV",
    "SUMS_FILENAME",
    "SelfUpdateError",
    "SelfUpdateService",
    "SmokeResult",
    "SmokeTestError",
    "StartAttemptOutcome",
    "StateError",
    "SwapError",
    "SwapResult",
    "UNKNOWN_VERSION",
    "UnknownAction",
    "UpdateResult",
    "Version",
    "asset_name",
    "atomic_swap",
    "backup_path",
    "compare",
    "current_version",
    "detect_target",
    "ensure_state",
    "enforce_start_budget",
    "extract_binary",
    "failed_path",
    "file_sha256",
    "is_newer",
    "is_older",
    "iter_events",
    "parse",
    "parse_sums",
    "pick_asset",
    "pick_latest",
    "platform_tag",
    "read_state",
    "read_sums",
    "read_version_file",
    "record_start_attempt",
    "require_digest",
    "reset_start_attempts",
    "rollback",
    "sha256_matches",
    "smoke_test",
    "sort_versions",
    "state_default",
    "update_state",
    "verify_archive_against_sums",
    "verify_sha256",
    "write_state",
]
