"""S8-02 自更新 · 冒烟、原子换装、回滚与启动尝试预算。

对齐参考：``ARTEX-main/selfupdate/bootstrap.go``（``smokeTest`` / ``swap`` /
``rollback`` / ``confirmOrRollback``）与 ``selfupdate.go`` 的 ``marker``。

这是整条升级链路里唯一敢覆盖正在使用中的文件的地方，所以每个函数都只做一件事，
并且**失败时不留中间态**：

* :func:`smoke_test`  —— 新件在当前系统上真能跑起来吗？非 0 退出即否决。
* :func:`atomic_swap` —— 先备份 ``current -> current.old``，再换名。第二步失败
  必须把第一步撤回去，否则下次启动连可执行文件都没有。
* :func:`rollback`    —— 退回去，并把坏件改名 ``.failed`` 留作排查（不删）。
* :func:`enforce_start_budget` —— 换装后连续 ``limit``（默认 3）次启动失败，
  自动回滚。计数只在"代码真的跑起来了"之后递增，因此它补的正是冒烟测试挡不住的
  那一半故障：能 exec、但初始化就崩（配置不兼容、端口被占、迁移炸了）。

状态文件（JSON）也用同一套原子写：``写 tmp -> fsync -> os.replace``。半个 JSON
等于没有状态，而"没有状态"会让自动回滚彻底失灵。
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import subprocess
import sys
import time
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .selfupdate_manifest import file_sha256

__all__ = [
    "DEFAULT_SMOKE_FLAGS",
    "MAX_START_ATTEMPTS",
    "SMOKE_ENV",
    "SMOKE_TIMEOUT",
    "RollbackError",
    "RollbackResult",
    "SelfUpdateError",
    "SmokeResult",
    "SmokeTestError",
    "StartAttemptOutcome",
    "StateError",
    "SwapError",
    "SwapResult",
    "atomic_swap",
    "backup_path",
    "enforce_start_budget",
    "extract_binary",
    "failed_path",
    "read_state",
    "record_start_attempt",
    "reset_start_attempts",
    "rollback",
    "smoke_test",
    "state_default",
    "update_state",
    "write_state",
]

#: 冒烟测试用的环境变量：子进程见到它就跳过后台自举，避免递归触发升级。
SMOKE_ENV = "AIAS_SELFUPDATE_SMOKE"

#: 依次尝试的冒烟参数。``-h`` 是 ARTEX 的约定；有些精简包装只认 ``--version``。
DEFAULT_SMOKE_FLAGS: tuple[str, ...] = ("-h", "--version")

#: 冒烟超时。新件无响应（死锁、等 stdin、动态链接卡住）必须当失败处理。
SMOKE_TIMEOUT = 10.0

#: 换装后允许的启动尝试次数；连续失败到这一次就自动回滚。
MAX_START_ATTEMPTS = 3

#: 解压出的可执行文件体积上限，防畸形压缩包把磁盘写满。
MAX_BINARY_BYTES = 512 << 20

#: 归档内需要跳过的成员（清单/说明/隐藏文件）。
_ARCHIVE_SKIP = {"sha256sums", "readme", "readme.md", "license", "changelog"}


# --------------------------------------------------------------------- 异常
class SelfUpdateError(RuntimeError):
    """自更新各阶段错误的基类。"""


class SmokeTestError(SelfUpdateError):
    """新件在本机跑不起来 —— 拒绝换装。"""

    def __init__(self, path: "str | Path", detail: str, *, returncode: "int | None" = None,
                 output: str = "", timed_out: bool = False) -> None:
        self.path = Path(path)
        self.returncode = returncode
        self.output = output
        self.timed_out = timed_out
        self.detail = detail
        super().__init__(f"冒烟测试失败：{self.path.name} {detail}")


class SwapError(SelfUpdateError):
    """换装失败（备份失败/换名失败/复原失败）。"""


class RollbackError(SelfUpdateError):
    """回滚失败（没有备份、坏件挪不动、旧件装不回）。"""


class StateError(SelfUpdateError):
    """升级状态文件读写失败。"""


# --------------------------------------------------------------- 结果结构
@dataclass(frozen=True)
class SmokeResult:
    """一次冒烟测试的结论。"""

    path: Path
    flag: str
    returncode: int
    output: str
    duration: float

    def as_dict(self) -> dict[str, Any]:
        return {
            "path": str(self.path),
            "flag": self.flag,
            "returncode": self.returncode,
            "output": self.output[:2000],
            "duration": round(self.duration, 4),
        }


@dataclass(frozen=True)
class SwapResult:
    """换装结论：新件在哪、旧件备份到哪、两侧摘要。"""

    current: Path
    old: Path
    new_sha256: str
    old_sha256: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "current": str(self.current),
            "backup": str(self.old),
            "new_sha256": self.new_sha256,
            "old_sha256": self.old_sha256,
        }


@dataclass(frozen=True)
class RollbackResult:
    """回滚结论：恢复了哪一份、坏件留在哪、退回到哪个版本。"""

    current: Path
    restored_from: Path
    failed_artifact: Path
    to_version: str
    reason: str
    attempts: int
    restored_sha256: str = ""
    state: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "current": str(self.current),
            "restored_from": str(self.restored_from),
            "failed_artifact": str(self.failed_artifact),
            "to_version": self.to_version,
            "reason": self.reason,
            "attempts": self.attempts,
            "restored_sha256": self.restored_sha256,
        }


@dataclass(frozen=True)
class StartAttemptOutcome:
    """一次"启动尝试"记账后的局面。"""

    attempts: int
    rolled_back: bool
    limit: int
    rollback_result: "RollbackResult | None" = None
    state: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "attempts": self.attempts,
            "limit": self.limit,
            "rolled_back": self.rolled_back,
            "rollback": self.rollback_result.as_dict() if self.rollback_result else None,
            "pending": self.state.get("pending"),
        }


# --------------------------------------------------------------- 路径推导
def backup_path(current: "str | Path") -> Path:
    """旧件备份路径：``<current>.old``。

    ARTEX 会把 ``artex.exe`` 拆成 ``artex.old.exe``（Windows 的 rename 要求后缀
    保持可执行）；Python 这边换装的对象是脚本/打包产物，直接追加后缀更不容易
    猜错，也让测试里的断言（"``.old`` 存在"）名副其实。
    """
    return Path(str(current) + ".old")


def failed_path(current: "str | Path") -> Path:
    """坏件留档路径：``<current>.failed``。"""
    return Path(str(current) + ".failed")


def _swap_tmp_path(current: "str | Path") -> Path:
    """回滚时周转用的临时名（回滚之后还能再滚回来）。"""
    return Path(str(current) + ".swap")


# --------------------------------------------------------------- 状态文件
def _now_iso(clock: "Callable[[], Any] | None" = None) -> str:
    value = clock() if clock else datetime.now(timezone.utc)
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.isoformat()
    return str(value)


def state_default(current_version: str = "") -> dict[str, Any]:
    """新建状态文件的骨架。``schema`` 便于将来迁移，不用猜内容形状。"""
    return {
        "schema": 1,
        "current_version": current_version,
        "pending": None,
        "last_check": None,
        "last_update": None,
        "last_rollback": None,
        "updates": [],
        "rollbacks": [],
        "events": [],
    }


def _normalize_state(raw: Any) -> dict[str, Any]:
    state = state_default()
    if isinstance(raw, dict):
        state.update(raw)
    for key in ("updates", "rollbacks", "events"):
        if not isinstance(state.get(key), list):
            state[key] = []
    if not isinstance(state.get("schema"), int):
        state["schema"] = 1
    return state


def read_state(state_file: "str | Path | None") -> dict[str, Any]:
    """读状态文件。文件不存在 → 空状态；内容坏了 → 空状态（并保留现场）。

    坏文件不抛异常是有意的：状态只影响"能不能自动回滚"，让一个损坏的 JSON 把
    服务启动堵死，比失去自动回滚更糟。现场文件原样留着，人还能查。
    """
    if state_file is None:
        return state_default()
    path = Path(state_file)
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return state_default()
    except OSError:
        return state_default()
    try:
        return _normalize_state(json.loads(raw))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return state_default()


def write_state(state_file: "str | Path", payload: dict[str, Any], *,
                replace: Callable[[Any, Any], None] = os.replace,
                clock: "Callable[[], Any] | None" = None) -> Path:
    """原子写状态 JSON：``写 tmp -> fsync -> replace``，异常时删 tmp。

    直接 ``open(path, "w")`` 写一半被 kill，留下的是半个 JSON——下次读回来
    "没有待确认升级"，自动回滚就此失灵。所以先写同目录 tmp（同一文件系统才能
    rename），落盘后再换名；中途任何异常都把 tmp 清掉，保证目录里不留垃圾。
    """
    path = Path(state_file)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    payload.setdefault("updated_at", _now_iso(clock))
    data = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            tmp.unlink()
        raise
    return path


def update_state(state_file: "str | Path", mutator: Callable[[dict[str, Any]], Any], *,
                 replace: Callable[[Any, Any], None] = os.replace,
                 clock: "Callable[[], Any] | None" = None) -> dict[str, Any]:
    """读-改-写状态文件，返回改完的状态。"""
    state = read_state(state_file)
    mutator(state)
    write_state(state_file, state, replace=replace, clock=clock)
    return state


def _add_event(state: dict[str, Any], kind: str, detail: str,
               clock: "Callable[[], Any] | None" = None) -> dict[str, Any]:
    event = {"at": _now_iso(clock), "kind": kind, "detail": detail}
    state.setdefault("events", []).append(event)
    return event


# --------------------------------------------------------------- 冒烟测试
def _build_command(path: Path, flag: str, *, python: "str | None" = None,
                   comspec: "str | None" = None) -> list[str]:
    """按文件类型拼出可执行命令行。

    * ``.py``  → ``<python> <path> <flag>``（测试与"脚本形态的发布包"都靠它）
    * ``.bat`` / ``.cmd`` → 必须经 ``cmd /c``，CreateProcess 不认批处理
    * 其它    → 直接执行（真二进制/带 shebang 的脚本）
    """
    suffix = path.suffix.lower()
    if suffix == ".py":
        return [python or sys.executable, str(path), flag]
    if suffix in (".bat", ".cmd"):
        shell = comspec or os.environ.get("COMSPEC") or "cmd.exe"
        return [shell, "/c", str(path), flag]
    return [str(path), flag]


def smoke_test(path: "str | Path", *, flags: tuple[str, ...] = DEFAULT_SMOKE_FLAGS,
               timeout: float = SMOKE_TIMEOUT, python: "str | None" = None,
               env: "dict[str, str] | None" = None) -> SmokeResult:
    """把新件拉起来跑一次，跑得通才算候选。

    判定规则与 ARTEX 一致：**非 0 退出即失败**（不是"看输出里有没有报错"）。
    多个候选参数依次尝试（``-h`` 不行再 ``--version``），全部失败才抛
    :class:`SmokeTestError`；超时视为失败，因为"卡住"在生产上等于起不来。

    这一层挡住的是：下载截断、架构选错（exec format error）、缺动态库、
    shebang 指错解释器——也就是"根本 exec 不起来"的那一半故障。
    """
    target = Path(path)
    if not target.exists():
        raise SmokeTestError(target, "文件不存在")
    if target.stat().st_size == 0:
        raise SmokeTestError(target, "文件是空的")
    if os.name != "nt":
        with contextlib.suppress(OSError):
            target.chmod(0o755)

    child_env = dict(os.environ)
    if env:
        child_env.update(env)
    child_env[SMOKE_ENV] = "1"

    failures: list[str] = []
    for flag in flags:
        command = _build_command(target, flag, python=python)
        started = time.monotonic()
        try:
            completed = subprocess.run(
                command,
                capture_output=True,
                text=True,
                errors="replace",
                timeout=timeout,
                env=child_env,
                cwd=str(target.parent),
            )
        except subprocess.TimeoutExpired:
            raise SmokeTestError(
                target, f"{flag} 在 {timeout:g}s 内无响应（新件卡死）", timed_out=True
            ) from None
        except OSError as exc:
            raise SmokeTestError(target, f"{flag} 无法执行：{exc}", output=str(exc)) from exc
        duration = time.monotonic() - started
        output = (completed.stdout or "") + (completed.stderr or "")
        if completed.returncode == 0:
            return SmokeResult(
                path=target,
                flag=flag,
                returncode=0,
                output=output.strip(),
                duration=duration,
            )
        failures.append(f"{flag} -> exit {completed.returncode}: {output.strip()[:200]}")
    raise SmokeTestError(target, "；".join(failures) or "所有候选参数均失败")


def extract_binary(archive: "str | Path", dest_dir: "str | Path", *,
                   target: "str | None" = None, stem: "str | None" = None,
                   max_bytes: int = MAX_BINARY_BYTES) -> Path:
    """从发布包里取出可执行文件；非 zip 直接返回原路径。

    成员匹配按**基名**而不是完整路径：包内目录名带版本号，拼错一个字符整个升级
    就失败，按基名+平台标签找容错得多（同 ARTEX 的 ``extractBinary``）。
    解压体积有上限，畸形压缩包（zip bomb）在这里被挡住而不是把磁盘写满。
    """
    path = Path(archive)
    if path.suffix.lower() != ".zip":
        return path
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path) as bundle:
        candidates: list[zipfile.ZipInfo] = []
        for info in bundle.infolist():
            if info.is_dir():
                continue
            base = Path(info.filename).name
            if not base or base.lower() in _ARCHIVE_SKIP or base.startswith("."):
                continue
            if info.file_size <= 0 or info.file_size > max_bytes:
                continue
            candidates.append(info)
        if not candidates:
            raise SelfUpdateError(f"{path.name} 里没有可用的可执行文件")

        def rank(info: zipfile.ZipInfo) -> tuple:
            base = Path(info.filename).name.lower()
            has_target = bool(target) and target.lower() in base  # type: ignore[union-attr]
            has_stem = bool(stem) and base.startswith(stem.lower())  # type: ignore[union-attr]
            return (0 if has_target else 1, 0 if has_stem else 1, len(base), base)

        best = sorted(candidates, key=rank)[0]
        out_path = dest_dir / Path(best.filename).name
        with bundle.open(best) as source, open(out_path, "wb") as sink:
            shutil.copyfileobj(source, sink, length=1 << 20)
        if out_path.stat().st_size != best.file_size:
            raise SelfUpdateError(f"解压 {best.filename} 不完整")
    if os.name != "nt":
        with contextlib.suppress(OSError):
            out_path.chmod(0o755)
    return out_path


# --------------------------------------------------------------- 原子换装
def atomic_swap(current: "str | Path", new: "str | Path", *,
                old: "str | Path | None" = None,
                replace: Callable[[Any, Any], None] = os.replace) -> SwapResult:
    """把 ``new`` 换装成 ``current``，旧件备份为 ``.old``。

    顺序是硬要求（对应 ARTEX ``swap``）：**先备份再换名**。反过来的话，一旦换名
    失败，磁盘上就只剩一个不完整的新件，旧件已经没了。

    第二步失败时必须把第一步撤回去——"备份还在、但 current 不存在"会让守护进程
    反复拉起一个不存在的文件，比不升级糟得多。
    """
    current_path = Path(current)
    new_path = Path(new)
    backup = Path(old) if old is not None else backup_path(current_path)
    if not current_path.exists():
        raise SwapError(f"当前文件不存在，无法换装：{current_path}")
    if not new_path.exists():
        raise SwapError(f"待装文件不存在：{new_path}")
    if new_path.stat().st_size == 0:
        raise SwapError(f"待装文件是空的，拒绝换装：{new_path}")

    old_digest = file_sha256(current_path)
    new_digest = file_sha256(new_path)

    if backup.exists():
        with contextlib.suppress(OSError):
            backup.unlink()  # Windows 的历史遗留：rename 不覆盖已存在的目标
    try:
        replace(current_path, backup)
    except OSError as exc:
        raise SwapError(f"备份当前版本失败（{backup}）：{exc}") from exc
    try:
        replace(new_path, current_path)
    except OSError as exc:
        # 当前版本已被挪走，必须原样放回，否则下次启动没有可执行文件。
        try:
            replace(backup, current_path)
        except OSError as restore_exc:
            raise SwapError(
                f"装入新版本失败（{exc}），且恢复当前版本也失败（{restore_exc}），"
                f"请手工把 {backup} 改回 {current_path}"
            ) from exc
        raise SwapError(f"装入新版本失败，已复原当前版本：{exc}") from exc
    return SwapResult(
        current=current_path,
        old=backup,
        new_sha256=new_digest,
        old_sha256=old_digest,
    )


# ------------------------------------------------------------------- 回滚
def rollback(current: "str | Path", *, state_file: "str | Path | None" = None,
             old: "str | Path | None" = None,
             failed: "str | Path | None" = None,
             replace: Callable[[Any, Any], None] = os.replace,
             clock: "Callable[[], Any] | None" = None,
             reason: str = "") -> RollbackResult:
    """把 ``.old`` 换回来，坏件改名 ``.failed``。

    坏件**不删**：它是唯一能解释"为什么新版起不来"的证据（配置不兼容？缺库？
    数据目录权限？）。删掉它，第二天只能凭日志猜。
    """
    current_path = Path(current)
    backup = Path(old) if old is not None else backup_path(current_path)
    failed_target = Path(failed) if failed is not None else failed_path(current_path)

    if not backup.exists():
        raise RollbackError(f"没有可回滚的备份：{backup}（上一版本已被清理）")
    if not current_path.exists():
        raise RollbackError(f"当前文件不存在，无法回滚：{current_path}")

    state = read_state(state_file)
    pending = state.get("pending") or {}
    to_version = str(pending.get("from") or state.get("current_version") or "")
    attempts = int(pending.get("attempts") or 0)

    restored_digest = file_sha256(backup)
    if failed_target.exists():
        with contextlib.suppress(OSError):
            failed_target.unlink()
    try:
        replace(current_path, failed_target)
    except OSError as exc:
        raise RollbackError(f"移走失败的版本失败：{exc}") from exc
    try:
        replace(backup, current_path)
    except OSError as exc:
        try:
            replace(failed_target, current_path)
        except OSError as restore_exc:
            raise RollbackError(
                f"恢复旧版本失败（{exc}），且放回失败版本也失败（{restore_exc}）"
            ) from exc
        raise RollbackError(f"恢复旧版本失败，已放回原文件：{exc}") from exc

    if state_file is not None:
        _add_event(state, "rollback", reason or f"回滚到 {to_version or '上一版本'}", clock)
        state["rollbacks"].append({
            "at": _now_iso(clock),
            "from": pending.get("to", ""),
            "to": to_version,
            "attempts": attempts,
            "failed_artifact": str(failed_target),
            "reason": reason,
        })
        state["last_rollback"] = state["rollbacks"][-1]
        if to_version:
            state["current_version"] = to_version
        state["pending"] = None
        write_state(state_file, state, replace=replace, clock=clock)

    return RollbackResult(
        current=current_path,
        restored_from=backup,
        failed_artifact=failed_target,
        to_version=to_version,
        reason=reason,
        attempts=attempts,
        restored_sha256=restored_digest,
        state=state,
    )


# --------------------------------------------------- 启动尝试计数 / 自动回滚
def record_start_attempt(state_file: "str | Path", *,
                         clock: "Callable[[], Any] | None" = None,
                         replace: Callable[[Any, Any], None] = os.replace) -> int:
    """给"换装后的这次启动"记一笔，返回累计尝试次数。

    计数放在状态文件而不是内存里：崩掉的进程没有机会保存内存变量，而"崩了几次"
    恰恰是回滚决策的唯一输入。
    """
    state = read_state(state_file)
    pending = state.get("pending") or {}
    if not pending:
        return 0
    attempts = int(pending.get("attempts") or 0) + 1
    pending["attempts"] = attempts
    pending["last_attempt_at"] = _now_iso(clock)
    pending.setdefault("first_attempt_at", pending["last_attempt_at"])
    state["pending"] = pending
    _add_event(state, "start_attempt", f"第 {attempts} 次启动尝试", clock)
    write_state(state_file, state, replace=replace, clock=clock)
    return attempts


def reset_start_attempts(state_file: "str | Path", *,
                         clock: "Callable[[], Any] | None" = None,
                         replace: Callable[[Any, Any], None] = os.replace,
                         ok_version: str = "") -> int:
    """新版本活下来了：清掉待确认标记，返回被清掉的尝试次数。"""
    state = read_state(state_file)
    pending = state.get("pending") or {}
    attempts = int(pending.get("attempts") or 0)
    if pending:
        _add_event(state, "settled", f"新版本稳定运行（{attempts} 次尝试）", clock)
        if ok_version:
            state["current_version"] = ok_version
        elif pending.get("to"):
            state["current_version"] = pending["to"]
    state["pending"] = None
    write_state(state_file, state, replace=replace, clock=clock)
    return attempts


def enforce_start_budget(state_file: "str | Path", current: "str | Path", *,
                         old: "str | Path | None" = None,
                         limit: int = MAX_START_ATTEMPTS,
                         replace: Callable[[Any, Any], None] = os.replace,
                         clock: "Callable[[], Any] | None" = None) -> StartAttemptOutcome:
    """启动尝试预算：连崩 ``limit`` 次就自动回滚。

    调用点在服务的最开头（监听端口、开数据库之前）。没有待确认升级时是纯 no-op，
    所以每次启动都调也不会污染状态。回滚本身失败时不抛异常（抛出去会让守护进程
    陷入重启死循环），而是把失败写进事件流并清掉 pending，让人至少能在日志里看到。
    """
    attempts = record_start_attempt(state_file, clock=clock, replace=replace)
    if attempts < limit:
        return StartAttemptOutcome(attempts=attempts, rolled_back=False, limit=limit,
                                   state=read_state(state_file))
    try:
        result = rollback(
            current,
            state_file=state_file,
            old=old,
            replace=replace,
            clock=clock,
            reason=f"连续 {limit} 次启动失败，自动回滚",
        )
    except RollbackError as exc:
        state = read_state(state_file)
        _add_event(state, "rollback_failed", f"自动回滚失败：{exc}", clock)
        state["pending"] = None
        write_state(state_file, state, replace=replace, clock=clock)
        return StartAttemptOutcome(attempts=attempts, rolled_back=False, limit=limit,
                                   state=state)
    return StartAttemptOutcome(attempts=attempts, rolled_back=True, limit=limit,
                               rollback_result=result, state=read_state(state_file))
