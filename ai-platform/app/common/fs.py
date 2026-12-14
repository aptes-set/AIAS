"""进程级文件系统守卫：**删除目录只有一条路 —— ``safe_rmtree``**。

## 为什么存在

`shutil.rmtree` 接受任意 ``Path``。一个「已经换走」的哨兵如果被写成 ``Path()``，
它就是 ``Path('.')``——**真值**、``.exists()`` 为真、``.is_dir()`` 为真，于是
``if tmp and tmp.exists(): shutil.rmtree(tmp)`` 删掉的是**进程的当前工作目录**。
2026-12-14 13:50 / 13:53 各发生一次：跑 pytest 时 CWD 是 ``ai-platform``，
每跑一次测试整棵树消失一次（774 → 809 个文件）。

同一类事故的第二种形态是空串：``Path("")`` 等价 ``Path('.')``；
第三种是 ``None`` 被 ``str()`` 成 ``"None"``；第四种是调用方把根目录/盘符传进来
（``destroy()`` 里 ``task_dir`` 配成空 → 删 CWD）。

所以本模块不提供「更安全的 rmtree」，而是提供**唯一的删除入口**，四道守卫在
删除之前把上面四种形态全部挡掉；挡掉时记 ``logger.error`` 并返回 ``False``，
调用方据此判断「没删成」。

## 四道守卫

1. **类型**：只接受 ``Path`` 或非空 ``str``。``None`` 永远表示「没有东西要删」，
   不是「删当前目录」。
2. **位置**：解析后的绝对路径不得是 CWD、不得是 CWD 的祖先、不得是盘符/文件系统
   根、不得是用户 home；路径深度少于 ``MIN_COMPONENTS`` 段一律拒绝。
3. **身份**：``require_prefix`` 时目录名必须带调用方自己的前缀（``.install-`` /
   ``.trash-`` / ``.restore-`` …），防止「删到了别人的目录」；``must_be_under``
   时路径必须是所列根目录的**严格子孙**，防止「删到了自己不该管的树」。
4. **形态**：必须是真实目录（``is_dir()``）且不是符号链接——链接会把删除动作
   转发到别处。

``protected`` 允许调用方追加额外禁区（例如任务根目录本身），仍是拒绝优先。
"""

from __future__ import annotations

import logging
import os
import shutil
from pathlib import Path
from typing import Iterable

logger = logging.getLogger(__name__)

#: 路径解析后至少要有这么多段。``C:\`` 是 1 段、``/`` 是 1 段，都 < 2。
MIN_COMPONENTS = 2

#: 名字层面的禁区（相对路径写法的「当前目录」）。
FORBIDDEN_NAMES = frozenset({"", ".", "..", os.sep})

#: 默认前缀集合：本仓自己的临时/垃圾目录命名习惯。
DEFAULT_PREFIXES = (".install-", ".trash-", ".restore-", ".tmp-", ".old-")


def _coerce_path(path: object) -> Path | None:
    """守卫 1：只认 ``Path`` 与非空字符串。"""
    if isinstance(path, Path):
        return path
    if isinstance(path, str):
        if not path.strip() or path.strip() in FORBIDDEN_NAMES:
            return None
        return Path(path)
    return None


def _forbidden_roots() -> list[Path]:
    """守卫 2 的禁区：CWD、CWD 的祖先、home。根目录单独判（见下）。"""
    roots: list[Path] = []
    with_suppress = True  # 解析失败不抛，宁可不删
    try:
        roots.append(Path.cwd().resolve(strict=False))
    except OSError:  # pragma: no cover
        pass
    try:
        roots.append(Path.home().resolve(strict=False))
    except (OSError, RuntimeError):  # pragma: no cover - 无 home 的容器
        pass
    if not with_suppress:  # pragma: no cover - 占位，保持语义可读
        return []
    return roots


def refusal_reason(
    path: object,
    *,
    require_prefix: bool = False,
    prefixes: Iterable[str] = DEFAULT_PREFIXES,
    protected: Iterable[Path | str] = (),
    must_be_under: Iterable[Path | str] = (),
    min_components: int = MIN_COMPONENTS,
) -> str | None:
    """返回拒绝原因；``None`` 表示「可以删」。拆出来是为了让调用方/测试单独断言。"""
    p = _coerce_path(path)
    if p is None:
        return f"not a Path/non-empty str: {path!r}"

    if p.name in FORBIDDEN_NAMES:
        return f"forbidden name {p.name!r}"

    try:
        resolved = p.resolve(strict=False)
    except OSError:
        return f"cannot resolve {p}"

    # 守卫 2-a：根与深度
    if resolved.parent == resolved:
        return f"filesystem root: {resolved}"
    if len(resolved.parts) < max(1, int(min_components)):
        return f"too shallow ({len(resolved.parts)} < {min_components}): {resolved}"

    # 守卫 2-b：CWD / CWD 祖先 / home
    cwd_candidates: list[Path] = []
    try:
        cwd_candidates.append(Path.cwd().resolve(strict=False))
    except OSError:  # pragma: no cover
        pass
    for forbid in _forbidden_roots():
        if resolved == forbid or resolved in forbid.parents:
            return f"cwd/home guard: {resolved}"
    for cand in cwd_candidates:
        if resolved == cand or resolved in cand.parents:
            return f"cwd guard: {resolved}"

    # 守卫 2-c：调用方显式禁区
    for item in protected:
        root = _coerce_path(item)
        if root is None:
            continue
        try:
            root_r = root.resolve(strict=False)
        except OSError:  # pragma: no cover
            continue
        if resolved == root_r or resolved in root_r.parents or root_r in resolved.parents:
            return f"protected path {root_r} covers {resolved}"

    # 守卫 2-d：必须落在调用方声明的根之下（严格子孙，不含根本身）
    roots = [r for r in (_coerce_path(x) for x in must_be_under) if r is not None]
    if roots:
        ok = False
        for root in roots:
            try:
                root_r = root.resolve(strict=False)
            except OSError:  # pragma: no cover
                continue
            if resolved != root_r and root_r in resolved.parents:
                ok = True
                break
        if not ok:
            return f"outside declared roots {[str(r) for r in roots]}: {resolved}"

    # 守卫 3：身份前缀
    if require_prefix and not p.name.startswith(tuple(prefixes)):
        return f"name lacks required prefix {tuple(prefixes)}: {p.name!r}"

    # 守卫 4：形态
    if p.is_symlink():
        return f"symlink refused: {resolved}"
    if not p.is_dir():
        return f"not a directory (or missing): {resolved}"
    return None


def safe_rmtree(
    path: object,
    *,
    require_prefix: bool = False,
    prefixes: Iterable[str] = DEFAULT_PREFIXES,
    protected: Iterable[Path | str] = (),
    must_be_under: Iterable[Path | str] = (),
    min_components: int = MIN_COMPONENTS,
) -> bool:
    """删除 ``path``（仅当它是本进程有权删的真实目录）。返回是否真的删了。

    拒绝时：``logger.error`` + 返回 ``False``，**不动磁盘**。
    删除失败（占用、权限）时：``ignore_errors`` 语义，返回 ``True``（曾是真目录）。
    """
    reason = refusal_reason(
        path,
        require_prefix=require_prefix,
        prefixes=prefixes,
        protected=protected,
        must_be_under=must_be_under,
        min_components=min_components,
    )
    if reason is not None:
        logger.error("拒绝删除目录 %r：%s", path, reason)
        return False
    target = _coerce_path(path)
    assert target is not None  # refusal_reason 已保证
    shutil.rmtree(target, ignore_errors=True)
    return True


__all__ = [
    "DEFAULT_PREFIXES",
    "FORBIDDEN_NAMES",
    "MIN_COMPONENTS",
    "refusal_reason",
    "safe_rmtree",
]
