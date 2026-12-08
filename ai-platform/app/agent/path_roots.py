"""可移植的「本机只读路径白名单」。

背景（P1-9 / P5 真实靶场）：
`binary_tools` / `ad_endpoint_tools` / `privacy_tools` 原来把白名单写死成 POSIX 路径
（`/app/data`、`/tmp`、`/var/tmp`、`/etc`、`/root`、`/home`），在 Windows 上
`tempfile.gettempdir()` 与用户目录都不在里面，于是本机跑真实靶场/单测时所有文件类
工具都返回 `path outside ... roots`——看起来像“工具坏了”，其实是白名单不可移植。

这里给出一份跨平台根目录集合：
- 容器里仍然是 /app/data、/tmp、/var/tmp、/etc、/root、/home（行为不变）；
- 宿主机（Windows/macOS）额外允许系统临时目录与当前用户目录，便于离线分析与本地靶场；
- 用 ``Path.is_relative_to`` 做前缀判断，避免 Windows 反斜杠把 `startswith` 判断搞错。
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

_BASE_ROOTS = (
    os.getenv("CTF_ATTACHMENT_DIR") or "/app/data",
    "/app/data",
    "/tmp",
    "/var/tmp",
    "/etc",
    "/root",
    "/home",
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
    candidates = list(_BASE_ROOTS) + list(extra) + [
        tempfile.gettempdir(),   # Windows: C:\Users\...\Temp / macOS: /var/folders/...
        str(Path.home()),        # 宿主机离线分析与本地靶场
    ]
    roots: list[str] = []
    for candidate in candidates:
        resolved = _resolve(str(candidate))
        if resolved and resolved not in roots:
            roots.append(resolved)
    return tuple(roots)


def within_roots(path: Path | str, roots: tuple[str, ...] | None = None) -> bool:
    """path 是否落在任一允许根目录内（含根本身）。"""
    try:
        target = Path(path).expanduser().resolve()
    except (OSError, RuntimeError, ValueError):
        return False
    for root in roots if roots is not None else allowed_roots():
        try:
            if target == Path(root) or target.is_relative_to(Path(root)):
                return True
        except (OSError, ValueError):
            continue
    return False
