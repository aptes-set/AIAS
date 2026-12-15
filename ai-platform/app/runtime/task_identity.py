"""任务身份别名（Python runtime ↔ backend ``TaskIdAlias``）。

进程内 ``AssetGraph`` 的 ``task_ids`` 是 ``int``（历史遗留），而后端对 AI 任务只暴露
UUID 字符串。后端 ``com.sentinel.sentinel_x.common.TaskIdAlias`` 的映射规则是：

* 纯数字字符串 → 十进制 ``Long``（溢出 / 非法 → null）；
* 其他字符串先去掉所有 ``-``，若剩余部分全是 hex 且长度 ≥ 15，取前 15 个 hex
  字符按 16 进制解析为 60-bit 整数；
* 其余 → null。

本模块逐字镜像该规则，保证 runtime 写入 / 读取进程 ``AssetGraph`` 时与后端旧表
使用同一个任务命名空间。非法 / 不可映射的 task_id 统一返回 ``None``（不抛异常），
调用方按「无别名」处理，绝不把 UUID 直接 ``int()``。
"""
from __future__ import annotations

import re
from typing import Any

__all__ = ["JAVA_LONG_MAX", "task_graph_key", "resolve_task_key"]

JAVA_LONG_MAX = (1 << 63) - 1
_DECIMAL_RE = re.compile(r"^[0-9]+$")
_HEX_RE = re.compile(r"^[0-9a-fA-F]{15,}$")


def task_graph_key(task_id: Any) -> int | None:
    """返回与 Java ``TaskIdAlias.toLong`` 一致的整数别名；不可映射时返回 ``None``。

    不做 ``strip``：Java 侧同样不 trim（带空白/空格的输入不会被当成数字或 hex）。
    """
    if task_id is None:
        return None
    raw = str(task_id)
    if not raw or not raw.strip():
        return None
    if _DECIMAL_RE.fullmatch(raw):
        try:
            value = int(raw, 10)
        except ValueError:  # 极端长字符串 / 解释器限制
            return None
        return value if 0 <= value <= JAVA_LONG_MAX else None
    hex_text = raw.replace("-", "")
    if not _HEX_RE.fullmatch(hex_text):
        return None
    # 前 15 个 hex = 60-bit，必然落在正 Long 范围内（与 Java substring(0, 15) 一致）。
    return int(hex_text[:15], 16)


def resolve_task_key(task_id: Any = None, asset_key: int | None = None) -> int | None:
    """任务过滤键：显式整数 ``asset_key`` 优先，否则由 ``task_id`` 推导别名。

    显式 key 用于调用方已经知道数字键（例如旧任务表 Long）的场景；非法值返回
    ``None``，不静默回退到另一套命名空间。
    """
    if asset_key is not None and not isinstance(asset_key, bool):
        try:
            return int(asset_key)
        except (TypeError, ValueError):
            return None
    return task_graph_key(task_id)
