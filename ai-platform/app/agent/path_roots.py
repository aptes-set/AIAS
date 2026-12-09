"""可移植的「本机只读路径白名单」（1B 后按工具族收窄）。

背景（P1-9 / P5 真实靶场）：
`binary_tools` / `ad_endpoint_tools` / `privacy_tools` 原来把白名单写死成 POSIX 路径，
在 Windows 上 `tempfile.gettempdir()` 与用户目录都不在里面 → 文件类工具全部返回
`path outside ... roots`，看起来像"工具坏了"，其实是白名单不可移植。

2026-12-10 复审（用户决策）：原白名单**整目录放行** `/etc`、`/root`、`/home`，
等于把容器内的凭据面（/etc/shadow、/etc/ssl/private、/root/.ssh）也开放给
"读本地文件"的三族工具。现在改成**按工具族 + 逐路径**放行：

  放行目录（工作区）：  /app/data、/app/data/ctf_attachments、/app/artifacts、/tmp、/var/tmp
                        + 宿主临时目录（tempfile.gettempdir()，Windows/macOS 需要）
  放行文件（LFI 标准目标，不含平台凭据）：
                        /etc/passwd、/etc/hosts、/etc/os-release、/etc/group
  拒绝：                /etc 下其余（shadow、ssl/private、crontab…）、/root、/home、
                        仓库源码目录（/app/app）、以及任何未列出的路径

说明：`Path.home()` 不再作为根 —— 宿主机上它等于用户主目录（.ssh / .aws / 历史记录）。
宿主临时目录仍单独放行，所以"分析 %TEMP% 里的样本"不受影响。
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

# 工作区：可读可写目录（分析样本、落 artifact）
_WORKSPACE_ROOTS = (
    os.getenv("CTF_ATTACHMENT_DIR") or "/app/data",
    "/app/data",
    "/app/data/ctf_attachments",
    "/app/artifacts",
    "/tmp",
    "/var/tmp",
)

# 逐文件放行：只保留"版本识别"这一类，且无工具强依赖（分析样本时人工补一份即可）。
# 注意：/etc/passwd 是 LFI/traversal 的**远端载荷**（construct_tools / research.fuzz），
# 走 URL 不走本地读，所以不需要在这里放行。
_ALLOWED_FILES = (
    "/etc/os-release",
)

# 显式拒绝（即使将来有人把父目录加回 roots，也不能放开这些）
_DENY_PREFIXES = (
    "/root",
    "/home",
    "/etc/shadow",
    "/etc/gshadow",
    "/etc/ssl/private",
    "/etc/sudoers",
    "/etc/sudoers.d",
)


def _resolve(value: str) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    try:
        return str(Path(text).expanduser().resolve())
    except (OSError, RuntimeError, ValueError):
        return None


def allowed_roots(extra: tuple[str, ...] = ()) -> tuple[str, ...]:
    """返回去重后的绝对根目录列表（保持稳定顺序）。"""
    candidates = list(_WORKSPACE_ROOTS) + list(extra) + [
        tempfile.gettempdir(),   # Windows: C:\\Users\\...\\Temp / macOS: /var/folders/...
    ]
    roots: list[str] = []
    for candidate in candidates:
        resolved = _resolve(str(candidate))
        if resolved and resolved not in roots:
            roots.append(resolved)
    return tuple(roots)


def allowed_files() -> tuple[str, ...]:
    files: list[str] = []
    for candidate in _ALLOWED_FILES:
        resolved = _resolve(candidate)
        if resolved and resolved not in files:
            files.append(resolved)
    return tuple(files)


def denied_prefixes() -> tuple[str, ...]:
    out: list[str] = []
    for candidate in _DENY_PREFIXES:
        resolved = _resolve(candidate)
        if resolved and resolved not in out:
            out.append(resolved)
    return tuple(out)


def _relative_to(target: Path, root: str) -> bool:
    try:
        return target == Path(root) or target.is_relative_to(Path(root))
    except (OSError, ValueError):
        return False


def within_roots(path: Path | str, roots: tuple[str, ...] | None = None) -> bool:
    """path 是否允许被本地文件类工具读取。

    顺序很重要：先判显式拒绝，再判逐文件放行，最后判目录白名单。
    """
    try:
        target = Path(path).expanduser().resolve()
    except (OSError, RuntimeError, ValueError):
        return False

    if any(_relative_to(target, prefix) for prefix in denied_prefixes()):
        return False
    if target in {Path(item) for item in allowed_files()}:
        return True
    for root in roots if roots is not None else allowed_roots():
        if _relative_to(target, root):
            return True
    return False
