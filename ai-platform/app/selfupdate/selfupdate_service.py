"""S8-02 自更新 · 编排层：检查 / 更新 / 回滚 三个动作，以及可供 API 复用的形状。

对齐参考：``ARTEX-main/selfupdate/stage.go``（``Stage``：下载 → 校验 → 解压 → 冒烟
→ 暂存）与 ``server/update.go``（``/api/update/check|apply|rollback``）。

设计要点只有一条：**下载器必须可注入**。自更新的输入来自网络，而"网络"在单测、
离线环境、内网私有仓库里长得完全不一样；把 ``http`` 写死在编排层，就只能靠
mock 整个 socket 来测，测试一多就没人跑。所以这里定义一个五方法的
:class:`ReleaseFetcher` 协议，生产用 HTTP 版、测试与离线用 :class:`LocalDirFetcher`
（``file://`` 语义，零网络）。

三个动作彼此独立，都可以单独调用：

* :meth:`SelfUpdateService.check`  —— 只读，不落盘
* :meth:`SelfUpdateService.update` —— 下载 → sha256 → 冒烟 → 停服 → 换装 → 起服 → 记状态
* :meth:`SelfUpdateService.rollback` —— 退回 ``.old``，坏件留 ``.failed``
"""

from __future__ import annotations

import contextlib
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Protocol, runtime_checkable

from .selfupdate_manifest import (
    SUMS_FILENAME,
    ChecksumMismatch,
    ManifestError,
    MissingAsset,
    asset_name,
    detect_target,
    parse_sums,
    pick_asset,
    read_sums,
    require_digest,
    verify_sha256,
)
from .selfupdate_swap import (
    MAX_START_ATTEMPTS,
    DEFAULT_SMOKE_FLAGS,
    SMOKE_TIMEOUT,
    RollbackResult,
    SelfUpdateError,
    StartAttemptOutcome,
    SwapResult,
    atomic_swap,
    backup_path,
    enforce_start_budget,
    extract_binary,
    read_state,
    reset_start_attempts,
    rollback as swap_rollback,
    smoke_test,
    state_default,
    update_state,
    write_state,
)
from .selfupdate_signature import verify_signature_chain
from .selfupdate_version import (
    InvalidVersion,
    UNKNOWN_VERSION,
    Version,
    current_version as read_current_version,
    is_newer,
)

__all__ = [
    "ACTIONS",
    "CheckResult",
    "FetcherError",
    "LocalDirFetcher",
    "ReleaseFetcher",
    "SelfUpdateService",
    "UpdateResult",
    "UnknownAction",
]

#: API 暴露的三个动作，顺序即前端按钮顺序：检查 → 更新 → 回滚。
ACTIONS = ("check", "update", "rollback")

#: 默认发布包主名（与 release 资产命名 ``aias-<version>-<os>-<arch>.<ext>`` 对齐）。
DEFAULT_STEM = "aias"


class FetcherError(SelfUpdateError):
    """取不到元数据或发布包（等价于 ARTEX 的 HTTP 非 200）。"""


class UnknownAction(SelfUpdateError):
    """API 收到未知动作 —— 明确失败，而不是静默什么都不做。"""


@dataclass(frozen=True)
class CheckResult:
    """``check`` 的结论，字段名与前端契约一致。"""

    current: str
    latest: str
    needs_update: bool
    download_url: "str | None"
    sums_url: str
    asset: "str | None"
    target: str
    reason: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "current": self.current,
            "latest": self.latest,
            "needs_update": self.needs_update,
            "download_url": self.download_url,
            "sums_url": self.sums_url,
            "asset": self.asset,
            "target": self.target,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class UpdateResult:
    """``update`` 的结论。``updated=False`` 时看 ``reason``。"""

    updated: bool
    dry_run: bool
    from_version: str
    to_version: str
    current_path: str
    backup_path: "str | None" = None
    staged_path: "str | None" = None
    extracted_path: "str | None" = None
    sha256: str = ""
    restarted: bool = False
    reason: str = ""
    plan: dict[str, Any] = field(default_factory=dict)
    smoke: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "updated": self.updated,
            "dry_run": self.dry_run,
            "from": self.from_version,
            "to": self.to_version,
            "current_path": self.current_path,
            "backup_path": self.backup_path,
            "staged_path": self.staged_path,
            "extracted_path": self.extracted_path,
            "sha256": self.sha256,
            "restarted": self.restarted,
            "reason": self.reason,
            "plan": self.plan,
            "smoke": self.smoke,
        }


@runtime_checkable
class ReleaseFetcher(Protocol):
    """发布源协议（五个方法，全部同步）。

    刻意不叫 ``Client``：它的职责是"把上游的一份 release 变成字节 + 名字"，
    不关心走 HTTP、file:// 还是内网 Nexus。
    """

    def latest_version(self) -> str:
        """上游最新版本字符串（``1.4.2`` / ``v1.4.2-3-gabc1234``）。"""

    def asset_names(self) -> list[str]:
        """该 release 提供的全部资产文件名。"""

    def asset_url(self, name: str) -> "str | None":
        """资产下载地址；不存在返回 ``None``。"""

    def sums_url(self) -> str:
        """``SHA256SUMS`` 的地址。"""

    def fetch_text(self, url: str) -> str:
        """取文本内容（清单）。"""

    def fetch(self, url: str, dest: "str | Path") -> Path:
        """把内容落到 ``dest``，返回落盘路径。"""


class LocalDirFetcher:
    """``file://`` 语义的发布源：一个本地目录就是一次 release。

    目录布局（与 GitHub Release 资产一一对应）::

        release/
          LATEST                 # 可选，内容是最新版本号
          SHA256SUMS
          aias-1.4.2-win-amd64.zip

    这是测试与离线升级的路径，也是唯一被允许出现在单测里的"网络"。``LATEST``
    缺失时退化为从资产名里推版本，方便手搓目录。
    """

    def __init__(self, release_dir: "str | Path", latest: "str | None" = None) -> None:
        self.root = Path(release_dir)
        if not self.root.is_dir():
            raise FetcherError(f"发布目录不存在：{self.root}")
        self._latest = latest
        self.fetched: list[str] = []  # 审计用：测试可以断言"只取过这些"

    # -- 名字/地址 ----------------------------------------------------
    def _url_for(self, name: str) -> str:
        return (self.root / name).resolve().as_uri()

    def _path_for(self, url: str) -> Path:
        if url.startswith("file://"):
            from urllib.parse import unquote, urlparse

            parsed = urlparse(url)
            return Path(unquote(parsed.path.lstrip("/") if parsed.netloc in ("", "localhost")
                                else f"//{parsed.netloc}{parsed.path}"))
        candidate = Path(url)
        if candidate.is_absolute():
            return candidate
        return self.root / url

    def latest_version(self) -> str:
        if self._latest:
            return self._latest
        marker = self.root / "LATEST"
        if marker.is_file():
            text = marker.read_text(encoding="utf-8", errors="replace").strip()
            if text:
                return text
        names = [name for name in self.asset_names() if name.lower() != SUMS_FILENAME.lower()]
        versions: list[str] = []
        for name in names:
            parts = name.split("-")
            for part in parts[1:]:
                try:
                    Version.parse(part)
                except InvalidVersion:
                    continue
                versions.append(part)
                break
        if not versions:
            raise FetcherError(f"{self.root} 里找不到版本号（缺 LATEST 或资产命名不符约定）")
        return max(versions, key=lambda item: Version.parse(item).key)

    def asset_names(self) -> list[str]:
        return sorted(path.name for path in self.root.iterdir() if path.is_file())

    def asset_url(self, name: str) -> "str | None":
        path = self.root / name
        return self._url_for(name) if path.is_file() else None

    def sums_url(self) -> str:
        path = self.root / SUMS_FILENAME
        if not path.is_file():
            raise FetcherError(f"{self.root} 没有 {SUMS_FILENAME}，拒绝升级")
        return self._url_for(SUMS_FILENAME)

    # -- 取内容 --------------------------------------------------------
    def fetch_text(self, url: str) -> str:
        path = self._path_for(url)
        self.fetched.append(str(path))
        try:
            return path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            raise FetcherError(f"读取 {path} 失败：{exc}") from exc

    def fetch(self, url: str, dest: "str | Path") -> Path:
        source = self._path_for(url)
        target = Path(dest)
        target.parent.mkdir(parents=True, exist_ok=True)
        self.fetched.append(str(source))
        try:
            shutil.copyfile(source, target)
        except OSError as exc:
            raise FetcherError(f"下载 {source} 失败：{exc}") from exc
        return target


class SelfUpdateService:
    """把 check / update / rollback 编排成一个可注入依赖的对象。

    全部可注入项都有生产默认值，测试只需要替换 ``fetcher`` 与 ``current``：
    没有隐式全局状态，也没有隐藏的网络调用。
    """

    def __init__(
        self,
        current: "str | Path",
        *,
        fetcher: "ReleaseFetcher | None" = None,
        version_file: "str | Path | None" = None,
        state_file: "str | Path | None" = None,
        staging_dir: "str | Path | None" = None,
        target: "str | None" = None,
        stem: str = DEFAULT_STEM,
        smoke_flags: tuple[str, ...] = DEFAULT_SMOKE_FLAGS,
        smoke_timeout: float = SMOKE_TIMEOUT,
        start_failure_limit: int = MAX_START_ATTEMPTS,
        stop_server: "Callable[[], Any] | None" = None,
        start_server: "Callable[[], Any] | None" = None,
        python: "str | None" = None,
        clock: "Callable[[], Any] | None" = None,
        signature_public_keys: "tuple[str, ...] | list[str] | None" = None,
    ) -> None:
        self.current = Path(current)
        self.fetcher = fetcher
        self.version_file = version_file
        self.state_file = Path(state_file) if state_file is not None else None
        self.staging_dir = Path(staging_dir) if staging_dir is not None else \
            self.current.parent / "staging"
        self.target = target or detect_target()
        self.stem = stem
        self.smoke_flags = tuple(smoke_flags)
        self.smoke_timeout = smoke_timeout
        self.start_failure_limit = start_failure_limit
        self.stop_server = stop_server
        self.start_server = start_server
        self.python = python
        self.clock = clock
        self.signature_public_keys = tuple(str(k) for k in (signature_public_keys or ()))

    def verify_release_signature(self, payload: bytes, signature: "str | bytes") -> bool:
        """B6-01：用配置的发布渠道可信公钥链验证分离签名。"""
        return verify_signature_chain(payload, [signature], self.signature_public_keys)

    # ------------------------------------------------------------ 基础信息
    def current_version(self) -> str:
        """当前版本：环境变量/版本文件 > 状态文件 > 占位。"""
        value = read_current_version(self.version_file)
        if value != UNKNOWN_VERSION:
            return value
        state = read_state(self.state_file)
        recorded = str(state.get("current_version") or "").strip()
        return recorded or value

    def _require_fetcher(self) -> "ReleaseFetcher":
        if self.fetcher is None:
            raise FetcherError("没有配置发布源（fetcher），自更新不可用")
        return self.fetcher

    # ---------------------------------------------------------------- check
    def check(self) -> CheckResult:
        """比对当前版本与最新版本，给出下载地址与选中的资产名。

        只读：不创建暂存目录、不写状态文件——"点一下检查"不应该在磁盘上留痕。
        """
        fetcher = self._require_fetcher()
        current = self.current_version()
        latest = fetcher.latest_version()
        try:
            asset = pick_asset(fetcher.asset_names(), self.target)
        except Exception:  # pragma: no cover - 发布源实现异常时退化为约定命名
            asset = None
        if asset is None:
            asset = asset_name(self.stem, latest, self.target)
        download_url = fetcher.asset_url(asset) or asset_name(self.stem, latest, self.target)
        try:
            sums_url = fetcher.sums_url()
        except FetcherError:
            sums_url = SUMS_FILENAME
        try:
            newer = is_newer(current, latest)
            reason = "有新版本" if newer else "已是最新版本"
            if not newer and Version.parse(current).is_dev_build:
                reason = "当前是开发构建，不降级"
        except InvalidVersion as exc:
            raise FetcherError(f"版本号无法比较：{exc}") from exc
        return CheckResult(
            current=current,
            latest=latest,
            needs_update=newer,
            download_url=download_url,
            sums_url=sums_url,
            asset=asset,
            target=self.target,
            reason=reason,
        )

    # --------------------------------------------------------------- update
    def update(self, dry_run: bool = False) -> UpdateResult:
        """检查 → 下载 → sha256 → 冒烟 → 停服 → 换装 → 起服 → 记状态。

        每个"拒绝"分支都保证当前文件一字节未变：

        * 摘要不符 → ``ChecksumMismatch``，暂存件清理，当前文件不动
        * 冒烟失败 → ``SmokeTestError``，暂存件清理，当前文件不动
        * ``dry_run`` → 连暂存目录都不建
        """
        fetcher = self._require_fetcher()
        checked = self.check()
        if not checked.needs_update:
            return UpdateResult(
                updated=False,
                dry_run=dry_run,
                from_version=checked.current,
                to_version=checked.latest,
                current_path=str(self.current),
                reason=checked.reason,
                plan=checked.as_dict(),
            )
        if not checked.asset:
            raise MissingAsset(str(checked.latest))
        sums_text = fetcher.fetch_text(checked.sums_url)
        if self.signature_public_keys:
            signature_text = fetcher.fetch_text(checked.sums_url + ".sig")
            if not self.verify_release_signature(sums_text.encode("utf-8"), signature_text):
                raise FetcherError(f"发布清单签名校验失败：{checked.sums_url}.sig")
        sums = parse_sums(sums_text)
        if not sums:
            raise ManifestError(f"{checked.sums_url} 内容为空或格式无法识别")
        expected = require_digest(sums, checked.asset)

        plan = {
            "current": checked.current,
            "latest": checked.latest,
            "asset": checked.asset,
            "target": self.target,
            "download_url": checked.download_url,
            "sums_url": checked.sums_url,
            "expected_sha256": expected,
            "staging_dir": str(self.staging_dir),
            "current_path": str(self.current),
            "backup_path": str(backup_path(self.current)),
            "steps": ["download", "verify_sha256", "smoke", "stop_server", "swap",
                      "start_server", "record_state"],
        }
        if dry_run:
            return UpdateResult(
                updated=False,
                dry_run=True,
                from_version=checked.current,
                to_version=checked.latest,
                current_path=str(self.current),
                sha256=expected,
                reason="dry_run：已确定计划，未下载、未换装、未写状态",
                plan=plan,
            )

        self.staging_dir.mkdir(parents=True, exist_ok=True)
        part = self.staging_dir / f"{checked.asset}.part"
        archive = self.staging_dir / checked.asset
        try:
            fetcher.fetch(checked.download_url or checked.asset, part)
            if not part.exists() or part.stat().st_size == 0:
                raise FetcherError(f"下载后得到空文件：{part}")
            # 下载用 ``.part`` 后缀（便于一眼看出是半成品），校验/解压前必须换回
            # 真实后缀：解压分支靠 ``.zip`` 判断，留着 ``.part`` 会把压缩包当二进制
            # 拿去冒烟，得到"不是有效的 Win32 应用程序"这种莫名其妙的结果。
            os.replace(part, archive)
            digest = verify_sha256(archive, expected)  # 不符直接抛，绝不换装
            binary = extract_binary(archive, self.staging_dir, target=self.target,
                                    stem=self.stem)
            smoke = smoke_test(binary, flags=self.smoke_flags, timeout=self.smoke_timeout,
                               python=self.python)
            if self.stop_server is not None:
                self.stop_server()
            swap: SwapResult = atomic_swap(self.current, binary)
        except BaseException:
            self._cleanup_staging(part, archive)
            raise
        restarted = False
        if self.start_server is not None:
            try:
                restarted = bool(self.start_server())
            except Exception as exc:  # 起服失败不吞：状态里要留痕，交给人判断
                self._record_update(checked, digest, swap)
                self._cleanup_staging(part, archive)
                raise SelfUpdateError(f"换装完成但启动失败：{exc}") from exc
        self._record_update(checked, digest, swap)
        self._cleanup_staging(part, archive)
        return UpdateResult(
            updated=True,
            dry_run=False,
            from_version=checked.current,
            to_version=checked.latest,
            current_path=str(self.current),
            backup_path=str(swap.old),
            staged_path=str(archive),
            extracted_path=str(binary),
            sha256=digest,
            restarted=restarted,
            reason="换装完成",
            plan=plan,
            smoke=smoke.as_dict(),
        )

    # ------------------------------------------------------------- rollback
    def rollback(self, reason: str = "手工回滚（API 触发）") -> RollbackResult:
        """退回 ``.old``。没有备份就明确失败，不假装成功。"""
        return swap_rollback(
            self.current,
            state_file=self.state_file,
            clock=self.clock,
            reason=reason,
        )

    # -------------------------------------------------- 启动尝试 / 稳定确认
    def note_start_attempt(self) -> StartAttemptOutcome:
        """服务最开头调用：连崩到上限即自动回滚。"""
        return enforce_start_budget(
            self.state_file or self._default_state_file(),
            self.current,
            limit=self.start_failure_limit,
            clock=self.clock,
        )

    def mark_stable(self) -> int:
        """新版本活过初始化：清掉待确认标记，升级正式生效。"""
        return reset_start_attempts(
            self.state_file or self._default_state_file(),
            clock=self.clock,
            ok_version=self.current_version(),
        )

    def _default_state_file(self) -> Path:
        return self.current.parent / f"{self.current.name}.update.json"

    # ---------------------------------------------------------------- API
    def handle(self, action: str, *, dry_run: bool = False) -> dict[str, Any]:
        """API 三动作的统一入口（供 router 直接转发，无需知道内部结构）。"""
        normalized = (action or "").strip().lower()
        if normalized == "check":
            return {"action": "check", "ok": True, "result": self.check().as_dict()}
        if normalized == "update":
            result = self.update(dry_run=dry_run)
            return {"action": "update", "ok": True, "result": result.as_dict()}
        if normalized == "rollback":
            result = self.rollback()
            return {"action": "rollback", "ok": True, "result": result.as_dict()}
        raise UnknownAction(f"未知的自更新动作：{action!r}（可选 {'/'.join(ACTIONS)}）")

    def api_check(self) -> dict[str, Any]:
        return self.handle("check")

    def api_update(self, dry_run: bool = False) -> dict[str, Any]:
        return self.handle("update", dry_run=dry_run)

    def api_rollback(self) -> dict[str, Any]:
        return self.handle("rollback")

    # -------------------------------------------------------------- 内部工具
    def _record_update(self, checked: CheckResult, digest: str, swap: SwapResult) -> None:
        """把"换装成功、等待确认"写进状态文件。

        写失败只影响自动回滚能力，不应让换装结果倒退，因此这里吞掉异常——但要
        记一条事件，方便事后解释"为什么这次升级没有自动回滚保护"。
        """
        if self.state_file is None:
            return

        def mutate(state: dict[str, Any]) -> None:
            entry = {
                "from": checked.current,
                "to": checked.latest,
                "asset": checked.asset,
                "sha256": digest,
                "backup": str(swap.old),
                "at": self._now(),
            }
            state.setdefault("updates", []).append(entry)
            state["last_update"] = entry
            state["current_version"] = checked.latest
            state["pending"] = {
                "from": checked.current,
                "to": checked.latest,
                "attempts": 0,
                "asset": checked.asset,
                "sha256": digest,
                "staged_at": self._now(),
            }
            state.setdefault("events", []).append(
                {"at": self._now(), "kind": "update",
                 "detail": f"{checked.current} -> {checked.latest}"}
            )

        with contextlib.suppress(OSError):
            update_state(self.state_file, mutate, clock=self.clock)

    def _cleanup_staging(self, *paths: Path) -> None:
        """清掉下载残留（``.part`` 与已改名的归档），不删暂存目录本身。"""
        for path in paths:
            with contextlib.suppress(OSError):
                if path.exists():
                    path.unlink()

    def _now(self) -> str:
        from datetime import datetime, timezone

        value = self.clock() if self.clock else datetime.now(timezone.utc)
        return value.isoformat() if hasattr(value, "isoformat") else str(value)


def ensure_state(state_file: "str | Path", current_version: str = "") -> dict[str, Any]:
    """确保状态文件存在且可解析（首启/旧版本升级后调用）。"""
    state = read_state(state_file)
    if not Path(state_file).exists():
        state = state_default(current_version)
        write_state(state_file, state)
    return state


def iter_events(state_file: "str | Path") -> Iterable[dict[str, Any]]:
    """按时间顺序读事件流（只读便利函数，供 API 展示"上次更新发生了什么"）。"""
    return list(read_state(state_file).get("events") or [])


def verify_archive_against_sums(archive: "str | Path", sums_path: "str | Path",
                                name: str) -> str:
    """独立小工具：拿清单校验一个文件，返回实际摘要。

    单独暴露是为了让"只校验不换装"这类需求（运维手工核对、发布前自检）不必
    构造整个 service。
    """
    sums = read_sums(sums_path)
    return verify_sha256(archive, require_digest(sums, name))


def local_checksum_or_raise(path: "str | Path", expected: str) -> str:
    """对外的窄接口：摘要不符时抛 ``ChecksumMismatch``，调用方据此拒绝换装。"""
    try:
        return verify_sha256(path, expected)
    except ChecksumMismatch:
        raise
