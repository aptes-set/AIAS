"""Qdrant 客户端版本对齐（遗留：client 1.20 vs server 1.12.4）。

Qdrant 客户端与服务端的 major 必须一致、minor 差不超过 1；否则客户端会在
每次请求时打印兼容警告，且新客户端可能调用旧服务端没有的接口。
这里把"期望区间"固化成常量，并在建连时检查 + 给出可操作的提示。
"""
from __future__ import annotations

import logging
from importlib import metadata

from packaging.version import InvalidVersion, Version

logger = logging.getLogger(__name__)

#: 与 docker-compose 中的 qdrant 服务版本（1.12.4）对齐
QDRANT_CLIENT_SPEC = ">=1.12,<1.13"


def installed_version() -> str:
    try:
        return metadata.version("qdrant-client")
    except metadata.PackageNotFoundError:
        return ""


def is_compatible(version: str | None = None) -> bool:
    """major=1、minor=12 才视为与 server 1.12.x 兼容。"""
    raw = version if version is not None else installed_version()
    if not raw:
        return False
    try:
        parsed = Version(raw)
    except InvalidVersion:
        return False
    return (parsed.major, parsed.minor) == (1, 12)


def check_compatible() -> bool:
    """建连前调用；不兼容时记一条可操作的 warning（不阻断降级路径）。"""
    version = installed_version()
    if version and not is_compatible(version):
        logger.warning(
            "qdrant-client %s 与 server 1.12.x 不匹配；请安装 %s（离线 wheel 待下载后重建 ai 镜像）",
            version, QDRANT_CLIENT_SPEC,
        )
        return False
    return True
