"""工具注册表（ADR-004）。

只存规格，不做任何执行逻辑。注册是幂等的（同名覆盖 + 记日志），
方便测试里替换 handler。
"""
from __future__ import annotations

import logging

from app.kernel.types import ToolSpec

logger = logging.getLogger(__name__)

_SPECS: dict[str, ToolSpec] = {}
_BUILTINS_LOADED = False


def ensure_builtins() -> None:
    """确保内置工具已注册（懒加载，避免 kernel 与 executor 的循环 import）。

    生产路径上 ``executor`` 总是先被 import，这里不会真的触发；
    直接使用 kernel 的调用方（测试、脚本、P3 规划器）靠它拿到完整注册表。
    """
    global _BUILTINS_LOADED
    if _BUILTINS_LOADED:
        return
    _BUILTINS_LOADED = True
    try:
        from app.agent import executor  # noqa: F401  导入即注册

        executor._register_tools()  # 幂等；防止模块已被 import 但注册表被清空
    except Exception:  # 绝不因为懒加载失败而让内核不可用
        # 审计修复：失败时必须把标记复位，否则后续调用会"静默空注册表"
        # （表现为所有工具都 unknown tool，极难排查）
        _BUILTINS_LOADED = False
        logger.exception("kernel: ensure_builtins failed")


def register(spec: ToolSpec, *, replace: bool = True) -> ToolSpec:
    """注册一个工具规格。同名重复注册默认覆盖（测试替换用）。"""
    if spec.name in _SPECS and not replace:
        raise ValueError(f"duplicate tool spec: {spec.name}")
    if spec.name in _SPECS and _SPECS[spec.name] is not spec:
        logger.debug("tool spec replaced: %s", spec.name)
    _SPECS[spec.name] = spec
    return spec


def get_spec(name: str) -> ToolSpec | None:
    ensure_builtins()
    return _SPECS.get(name)


def registered_names() -> set[str]:
    ensure_builtins()
    return set(_SPECS)


def unregister(name: str) -> None:
    """移除一个注册（测试与灰度用；生产不调用）。"""
    _SPECS.pop(name, None)


def all_specs() -> dict[str, ToolSpec]:
    ensure_builtins()
    return dict(_SPECS)


def clear() -> None:
    """仅测试使用：清空注册表。会同时重置懒加载标记，下次访问自动重建。"""
    global _BUILTINS_LOADED
    _SPECS.clear()
    _BUILTINS_LOADED = False
