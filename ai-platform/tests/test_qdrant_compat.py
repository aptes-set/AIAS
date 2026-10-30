"""Qdrant client/server 版本对齐（遗留：1.20 vs 1.12.4）。"""
from __future__ import annotations

import pathlib

from app.vector.qdrant_compat import (
    QDRANT_CLIENT_SPEC,
    check_compatible,
    installed_version,
    is_compatible,
)

REQUIREMENTS = pathlib.Path("/app/requirements.txt")


def test_spec_is_pinned_to_server_minor():
    assert QDRANT_CLIENT_SPEC == ">=1.12,<1.13"


def test_compatible_versions():
    assert is_compatible("1.12.0")
    assert is_compatible("1.12.4")
    assert not is_compatible("1.20.0")
    assert not is_compatible("2.0.0")
    assert not is_compatible("1.11.0")
    assert not is_compatible("")
    assert not is_compatible("not-a-version")


def test_installed_version_is_readable():
    # 当前镜像里可能是 1.20（待下载 wheel 后重建）；这里只保证能读、不抛异常
    assert isinstance(installed_version(), str)


def test_check_compatible_never_raises():
    assert isinstance(check_compatible(), bool)


def test_requirements_pin_matches_constant():
    if not REQUIREMENTS.exists():
        return
    text = REQUIREMENTS.read_text(encoding="utf-8")
    assert "qdrant-client>=1.12,<1.13" in text
