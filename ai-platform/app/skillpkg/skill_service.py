"""skill 服务：list / install / uninstall / 可见性 / 用量汇总。

ARTEX 把这几件事全塞在 ``server_mgmt.go`` 的 HTTP handler 里（``fsListSkills`` /
``fsUploadSkill`` / ``fsDeleteSkill`` / ``pgToggleSkillVisibility``），好处是少一层，
坏处是「安装」这一步的安全校验与落盘语义和 ``http.Request`` 绑死，无法在别的入口
（CLI、定时同步、测试）复用。这里把编排抽出来，路由只做参数转换。

**安装的落盘顺序**（顺序本身就是安全性）：

1. ``parse_skill_zip`` 在内存里完成全部校验（方法、路径、体积、压缩比、清单、
   entry 存在性）。任何一条失败，磁盘上**一个字节都没写**。
2. 解到 ``root/.install-xxxx/`` 临时目录；文件逐个用 ``skill_rel_path`` 再校验一次
   （包解析已经校验过，但这里写到真实路径上，宁愿重复一次）。
3. ``os.replace`` 换上去。同名覆盖时先把旧目录改名成 ``.trash-xxxx``，换完再删——
   这样「换上去」和「删旧的」之间崩一次，旧 skill 还在垃圾目录里可救，
   而不是两个都没了。
4. 清计量（可选）由调用方决定；覆盖安装默认**保留**计量，
   因为版本升级不该让历史调用数归零。

**可见性**存 ``root/.visibility.json``（name → bool），而不是塞进 SQLite：
它是「安装态」的一部分，和 skill 目录同生共死；跟着目录一起备份/迁移才不会出现
「skill 有、可见性没了」。写入同样是临时文件 + ``os.replace``。

**计量**：``record_use`` 是唯一入口。skill 不存在时记一条 ``found=False``，
对应 ARTEX 的 miss 账本——它回答的是「下一个 skill 该写什么」。
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import shutil
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator, Mapping

from app.skillpkg.skill_usage import (
    SkillStat,
    SkillUsageStore,
    UsageRow,
    merge_stats,
    open_usage_store,
)
from app.skillpkg.skill_zip import (
    SKILL_MD,
    SkillExistsError,
    SkillManifest,
    SkillNotFoundError,
    SkillPackage,
    SkillPackageError,
    assert_skill_name,
    manifest_json,
    parse_skill_zip,
    skill_rel_path,
)

logger = logging.getLogger(__name__)

#: 可见性文件名（位于 skill 根目录，与 skill 目录同级）。
VISIBILITY_FILE = ".visibility.json"

#: 安装时写入的清单副本：SKILL.md 被手改坏之后仍能知道「装的是什么版本」。
MANIFEST_FILE = ".skill-manifest.json"

#: 临时目录前缀。``.`` 开头保证不会被当成 skill 目录扫描到。
TMP_PREFIX = ".install-"
TRASH_PREFIX = ".trash-"

#: 默认 skill 根目录的环境变量。
SKILL_DIR_ENV = "AIAS_SKILL_DIR"
#: 计量库路径的环境变量（空 = 内存计量）。
SKILL_USAGE_DB_ENV = "AIAS_SKILL_USAGE_DB"


def _safe_rmtree(path: Path | None, *, require_prefix: bool = False) -> bool:
    """删除一个**我们自己创建的**目录，带四道保险。返回是否真的删了。

    事故背景（必须留在这里）：本函数的前身直接在 ``finally`` 里写
    ``if tmp and tmp.exists(): shutil.rmtree(tmp)``，而「已经换走」的哨兵被写成
    ``tmp = Path()``——``Path('.')`` 是**真值**、``.exists()`` 也为真，
    于是安装成功后每次都把进程的**当前工作目录**递归删掉。
    跑 pytest 时 CWD 就是 ``ai-platform``，所以每次跑测试整棵树消失一次。

    四道保险：
    1. 只接受 ``Path`` 或 ``None``，哨兵统一用 ``None``；
    2. 解析后的绝对路径不得是 CWD、不得是 CWD 的祖先、不得是盘符根；
    3. ``require_prefix`` 时目录名必须带 ``.install-`` / ``.trash-`` 前缀；
    4. 必须是真实目录（``is_dir``），文件不走这条路径。
    """
    if not isinstance(path, Path):
        return False
    try:
        resolved = path.resolve(strict=False)
    except OSError:  # pragma: no cover - 解析失败宁可不删
        return False
    cwd = Path.cwd().resolve(strict=False)
    if resolved == cwd or resolved in cwd.parents:
        logger.error("拒绝删除当前工作目录或其祖先：%s", resolved)
        return False
    if resolved.parent == resolved:
        logger.error("拒绝删除盘符根目录：%s", resolved)
        return False
    if require_prefix and not path.name.startswith((TMP_PREFIX, TRASH_PREFIX)):
        logger.error("拒绝删除非本模块创建的目录：%s", resolved)
        return False
    if not path.is_dir():
        return False
    shutil.rmtree(path, ignore_errors=True)
    return True


@dataclass
class SkillInfo:
    """一个已安装 skill 的对外视图。"""

    name: str
    version: str = "0.0.0"
    description: str = ""
    license: str = ""
    entry: str = SKILL_MD
    permissions: list[str] = field(default_factory=list)
    files: list[str] = field(default_factory=list)
    visible: bool = True
    installed_at: float = 0.0
    size_bytes: int = 0
    usage: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "version": self.version,
            "description": self.description,
            "license": self.license,
            "entry": self.entry,
            "permissions": list(self.permissions),
            "files": list(self.files),
            "visible": bool(self.visible),
            "installed_at": float(self.installed_at),
            "size_bytes": int(self.size_bytes),
            "usage": dict(self.usage),
        }


class SkillService:
    """skill 的安装态与计量编排。"""

    def __init__(self, root: str | os.PathLike[str], *,
                 usage_store: SkillUsageStore | None = None,
                 clock=None) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.usage_store = usage_store or open_usage_store(None)
        self._clock = clock or time.time
        self._mutex = threading.RLock()
        self._visibility: dict[str, bool] | None = None

    # ------------------------------------------------------------ 基础

    def now(self) -> float:
        return float(self._clock())

    def _skill_dir(self, name: str) -> Path:
        return self.root / assert_skill_name(name)

    def _visible_map(self) -> dict[str, bool]:
        """读可见性文件（惰性 + 缓存）。坏文件当作「全可见」而不是崩。"""
        with self._mutex:
            if self._visibility is not None:
                return dict(self._visibility)
            path = self.root / VISIBILITY_FILE
            data: dict[str, bool] = {}
            if path.exists():
                try:
                    raw = json.loads(path.read_text(encoding="utf-8"))
                    if isinstance(raw, dict):
                        data = {str(key): bool(value) for key, value in raw.items()}
                except (OSError, json.JSONDecodeError):
                    logger.warning("可见性文件损坏，按默认全可见处理：%s", path)
            self._visibility = data
            return dict(data)

    def _write_visibility(self, data: Mapping[str, bool]) -> None:
        path = self.root / VISIBILITY_FILE
        payload = json.dumps(dict(data), ensure_ascii=False, sort_keys=True, indent=2)
        fd, tmp = tempfile.mkstemp(prefix=".vis-", dir=str(self.root))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, path)
            tmp = ""
        finally:
            if tmp:
                with contextlib.suppress(OSError):
                    os.unlink(tmp)
        with self._mutex:
            self._visibility = dict(data)

    def _scan_names(self) -> list[str]:
        """列出根目录下的 skill 目录（跳过以 ``.`` 开头的临时/隐藏目录）。"""
        if not self.root.exists():
            return []
        names = []
        for child in sorted(self.root.iterdir()):
            if not child.is_dir() or child.name.startswith("."):
                continue
            if not (child / SKILL_MD).exists():
                continue
            names.append(child.name)
        return names

    def _read_installed(self, name: str) -> SkillInfo:
        """从一个已安装目录读出 SkillInfo（坏包不崩，缺字段用默认值）。"""
        directory = self._skill_dir(name)
        manifest_path = directory / MANIFEST_FILE
        manifest: SkillManifest | None = None
        if manifest_path.exists():
            try:
                data = json.loads(manifest_path.read_text(encoding="utf-8"))
                manifest = SkillManifest.from_dict(data)
            except (OSError, json.JSONDecodeError, SkillPackageError):
                manifest = None
        if manifest is None:
            skill_md = directory / SKILL_MD
            text = (skill_md.read_text(encoding="utf-8", errors="replace")
                    if skill_md.exists() else "")
            manifest = SkillManifest.from_frontmatter(text)
            if not manifest.name:
                manifest.name = name
        files: list[str] = []
        size = 0
        for path in sorted(directory.rglob("*")):
            if not path.is_file() or path.name == MANIFEST_FILE:
                continue
            files.append(path.relative_to(directory).as_posix())
            with contextlib.suppress(OSError):
                size += path.stat().st_size
        try:
            installed_at = directory.stat().st_mtime
        except OSError:  # pragma: no cover
            installed_at = 0.0
        visible = self._visible_map().get(name, True)
        return SkillInfo(
            name=name,
            version=manifest.version,
            description=manifest.description,
            license=manifest.license,
            entry=manifest.entry,
            permissions=list(manifest.permissions),
            files=files,
            visible=visible,
            installed_at=float(installed_at),
            size_bytes=int(size),
        )

    # ------------------------------------------------------------ 读

    def list_skills(self, *, include_hidden: bool = True,
                    with_usage: bool = True) -> list[SkillInfo]:
        """列出已安装 skill（含「装了但没调用过」的，usage.calls=0）。"""
        out: list[SkillInfo] = []
        for name in self._scan_names():
            try:
                info = self._read_installed(name)
            except SkillPackageError as exc:
                logger.warning("跳过非法 skill 目录 %s：%s", name, exc)
                continue
            if not include_hidden and not info.visible:
                continue
            out.append(info)
        if with_usage:
            stats = self.usage_store.stats()
            for info in out:
                stat = stats.get(info.name) or SkillStat(skill=info.name)
                info.usage = stat.to_dict()
        return out

    def get(self, name: str) -> SkillInfo:
        """取一个已安装 skill；不存在抛 ``SkillNotFoundError``。"""
        clean = assert_skill_name(name)
        if not (self.root / clean).is_dir():
            raise SkillNotFoundError(f"skill 不存在：{clean}")
        info = self._read_installed(clean)
        stat = self.usage_store.stats().get(clean) or SkillStat(skill=clean)
        info.usage = stat.to_dict()
        return info

    def exists(self, name: str) -> bool:
        try:
            clean = assert_skill_name(name)
        except SkillPackageError:
            return False
        return (self.root / clean).is_dir()

    def manifest_of(self, name: str) -> SkillManifest:
        """读一个已安装 skill 的清单（运行期能力校验要用）。"""
        directory = self._skill_dir(name)
        skill_md = directory / SKILL_MD
        if not skill_md.exists():
            raise SkillNotFoundError(f"skill 不存在：{name}")
        manifest = SkillManifest.from_frontmatter(
            skill_md.read_text(encoding="utf-8", errors="replace"))
        if not manifest.name:
            manifest.name = name
        return manifest

    def visible_skills(self) -> list[str]:
        """当前对 agent 可见的 skill 名（列表页「只显示可见」用）。"""
        return [info.name for info in self.list_skills(with_usage=False) if info.visible]

    # ------------------------------------------------------------ 装 / 卸

    def install_zip(self, data: bytes, *, filename: str = "",
                    overwrite: bool = False, visible: bool = True) -> SkillInfo:
        """从 zip 字节流安装。校验全部通过后才落盘（见模块 docstring）。"""
        package = parse_skill_zip(data, filename=filename)
        return self.install_package(package, overwrite=overwrite, visible=visible)

    def install_bytes(self, data: bytes, *, filename: str = "",
                      overwrite: bool = False, visible: bool = True) -> SkillInfo:
        """从 zip 字节流安装（路由层裸 body 的入口，等价 ``install_zip``）。

        单独留一个名字是为了让调用方语义清楚：这里收的是**原始字节**，
        不做 multipart 解析、不做 base64 解码——两者都可能引入新依赖。
        """
        return self.install_zip(data, filename=filename,
                               overwrite=overwrite, visible=visible)

    def install_package(self, package: SkillPackage, *, overwrite: bool = False,
                        visible: bool = True) -> SkillInfo:
        """把一个已解析的包写到磁盘（原子换入）。"""
        name = assert_skill_name(package.name)
        target = self.root / name
        with self._mutex:
            if target.exists() and not overwrite:
                raise SkillExistsError(
                    f"skill 已存在：{name}（如需覆盖请显式确认 overwrite）"
                )
            tmp: Path | None = Path(tempfile.mkdtemp(prefix=TMP_PREFIX,
                                                     dir=str(self.root)))
            try:
                for rel, payload in package.files.items():
                    # 落盘前再校验一次路径：包解析已校验，但这一层直接对着真实路径写。
                    clean = skill_rel_path(rel)
                    dest = tmp / clean
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(payload)
                (tmp / MANIFEST_FILE).write_text(manifest_json(package.manifest),
                                                 encoding="utf-8")
                if not (tmp / SKILL_MD).exists():
                    raise SkillPackageError("安装内容缺少 SKILL.md")
                trash: Path | None = None
                if target.exists():
                    trash = self.root / f"{TRASH_PREFIX}{uuid.uuid4().hex[:8]}"
                    os.replace(target, trash)
                try:
                    os.replace(tmp, target)
                    tmp = None  # 已经被换走：finally 不许再删（哨兵必须是 None）
                except OSError:
                    if trash is not None and not target.exists():
                        os.replace(trash, target)  # 换入失败：把旧的放回去
                        trash = None
                    raise
                finally:
                    if trash is not None:
                        _safe_rmtree(trash, require_prefix=True)
            finally:
                _safe_rmtree(tmp, require_prefix=True)
            data = self._visible_map()
            data[name] = bool(visible)
            self._write_visibility(data)
        info = self._read_installed(name)
        logger.info("skill 已安装 name=%s version=%s files=%s",
                    name, info.version, len(info.files))
        return info

    def uninstall(self, name: str, *, remove_usage: bool = True) -> bool:
        """卸载 skill（删目录 + 清可见性；计量默认一起清）。"""
        clean = assert_skill_name(name)
        target = self.root / clean
        with self._mutex:
            if not target.exists():
                return False
            # 只删 root/<已校验的 skill 名>；走 _safe_rmtree，防止 root 被配成
            # CWD/祖先时把工作目录一起带走。
            _safe_rmtree(target)
            data = self._visible_map()
            if clean in data:
                data.pop(clean, None)
                self._write_visibility(data)
        if remove_usage:
            with contextlib.suppress(Exception):
                self.usage_store.clear(clean)
        logger.info("skill 已卸载 name=%s", clean)
        return True

    def set_visibility(self, name: str, visible: bool) -> SkillInfo:
        """切换可见性（对应 ARTEX 的 ``pgToggleSkillVisibility``）。"""
        clean = assert_skill_name(name)
        if not (self.root / clean).is_dir():
            raise SkillNotFoundError(f"skill 不存在：{clean}")
        with self._mutex:
            data = self._visible_map()
            data[clean] = bool(visible)
            self._write_visibility(data)
        logger.info("skill 可见性已更新 name=%s visible=%s", clean, bool(visible))
        return self.get(clean)

    # ------------------------------------------------------------ 计量

    def record_use(self, name: str, *, duration_ms: float = 0.0,
                   task_id: str = "", agent_key: str = "",
                   args_len: int = 0, at: float | None = None) -> UsageRow:
        """记一次 skill 使用。skill 不存在 → 记 miss（found=False）。

        判定「存在」用目录而不是清单：目录在就说明装过，
        清单坏了是另一个问题（``get()`` 会报）。
        """
        found = self.exists(name)
        return self.usage_store.record(
            name, duration_ms=duration_ms,
            at=at if at is not None else self.now(),
            task_id=task_id, agent_key=agent_key, found=found, args_len=args_len)

    @contextlib.contextmanager
    def metered(self, name: str, *, task_id: str = "", agent_key: str = "",
                args_len: int = 0) -> Iterator[None]:
        """计时上下文：``with service.metered("api-recon", task_id=tid): ...``。

        异常路径也会记账（``finally`` 里记），因为「skill 调用失败」同样是一次
        使用，不记就看不到「坏了但一直在调」的 skill。
        """
        started = time.perf_counter()
        try:
            yield
        finally:
            elapsed = (time.perf_counter() - started) * 1000.0
            with contextlib.suppress(Exception):
                self.record_use(name, duration_ms=elapsed, task_id=task_id,
                                agent_key=agent_key, args_len=args_len)

    def usage_summary(self, *, limit: int = 20) -> dict[str, Any]:
        """用量汇总：把「已安装」与「真实统计」合并后返回。"""
        installed = [SkillStat(skill=info.name)
                     for info in self.list_skills(with_usage=False)]
        merged = merge_stats(installed, self.usage_store.stats().values())
        ordered = sorted(merged.values(),
                         key=lambda item: (item.calls, item.last_used_at or 0),
                         reverse=True)
        missing = sorted((item for item in merged.values() if item.misses),
                         key=lambda item: item.misses, reverse=True)
        return {
            "installed": len(installed),
            "total_calls": sum(item.calls for item in merged.values()),
            "total_ms": round(sum(item.total_ms for item in merged.values()), 3),
            "skills": [item.to_dict() for item in ordered[: max(0, int(limit))]],
            "missing": [{"skill": item.skill, "misses": item.misses}
                        for item in missing[: max(0, int(limit))]],
        }

    def recent_calls(self, name: str, *, limit: int = 20) -> list[dict[str, Any]]:
        """某个 skill 的最近调用明细（详情面板用）。"""
        clean = assert_skill_name(name)
        return [row.to_dict() for row in self.usage_store.rows(limit=limit, skill=clean)]

    def close(self) -> None:
        self.usage_store.close()


# ---------------------------------------------------------------- 单例注入

_LOCK = threading.RLock()
_SERVICE: SkillService | None = None


def default_root() -> str:
    """默认 skill 根目录：``AIAS_SKILL_DIR`` 优先，否则仓库根的 ``skills/``。"""
    configured = (os.getenv(SKILL_DIR_ENV) or "").strip()
    if configured:
        return configured
    # app/skillpkg/skill_service.py → 上溯三层是 ai-platform/，再上一层是仓库根。
    return str(Path(__file__).resolve().parents[3] / "skills")


def _default_usage_store() -> SkillUsageStore:
    path = (os.getenv(SKILL_USAGE_DB_ENV) or "").strip()
    return open_usage_store(path or None)


def configure(root: str | os.PathLike[str] | None = None, *,
              usage_store: SkillUsageStore | None = None,
              clock=None) -> SkillService:
    """注入服务（测试/灰度）。"""
    global _SERVICE
    with _LOCK:
        _SERVICE = SkillService(root or default_root(),
                                usage_store=usage_store or _default_usage_store(),
                                clock=clock)
        return _SERVICE


def get_service() -> SkillService:
    """取当前服务（惰性建）。"""
    global _SERVICE
    with _LOCK:
        if _SERVICE is None:
            _SERVICE = SkillService(default_root(),
                                    usage_store=_default_usage_store())
        return _SERVICE


def reset_service() -> None:
    """丢弃当前服务。"""
    global _SERVICE
    with _LOCK:
        _SERVICE = None


__all__ = [
    "MANIFEST_FILE",
    "SKILL_DIR_ENV",
    "SKILL_USAGE_DB_ENV",
    "SkillInfo",
    "SkillService",
    "TMP_PREFIX",
    "TRASH_PREFIX",
    "VISIBILITY_FILE",
    "configure",
    "default_root",
    "get_service",
    "reset_service",
]
