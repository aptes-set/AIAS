"""ToolForge（P4-4）：生成 → 回归 → 注册临时工具。

用法（编排器/工具层）::

    from app.forge import get_forge
    forge = get_forge()
    result = await forge.forge(name="forge_sum", description="...", code=..., cases=[...])
"""
from __future__ import annotations

from app.forge.toolforge import ToolForge, get_forge, set_forge

__all__ = ["ToolForge", "get_forge", "set_forge"]
