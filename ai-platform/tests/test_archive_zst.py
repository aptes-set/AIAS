"""A3-01 regression suite: deterministic tar.zst package read/write/peek."""
from __future__ import annotations

import zipfile
from dataclasses import replace

import pytest

from app.archive.archive_models import ERR_CHECKSUM, ArchiveError
from app.archive.archive_package import (
    _is_zstd_magic,
    build_payload,
    peek_manifest,
    read_package,
    write_package,
)


def _payload():
    return build_payload(
        {"task_id": "t1", "state": "done", "url": "https://example.test"},
        [{"type": "start", "seq": 1}, {"type": "done", "seq": 2}],
        {"nodes": [{"id": "n1"}]},
        task_id="t1", archive_id="a1", created_at=1000.0)


def test_zstd_zip_roundtrip_and_determinism(tmp_path):
    manifest, files = _payload()
    zpath = tmp_path / "package.zip"
    write_package(zpath, files, manifest, archive_format="zip")
    read_zip = read_package(zpath, expected_task_id="t1")
    assert read_zip.task["task_id"] == "t1"
    with zipfile.ZipFile(zpath, "r") as archive:
        assert "manifest.json" in archive.namelist()

    p1 = tmp_path / "a.tar.zst"
    p2 = tmp_path / "b.tar.zst"
    s1 = write_package(p1, files, manifest, archive_format="tar.zst")
    s2 = write_package(p2, files, manifest, archive_format="tar.zst")
    assert s1.package_sha256 == s2.package_sha256  # 同内容同字节
    assert _is_zstd_magic(p1) is True
    assert _is_zstd_magic(zpath) is False

    content = read_package(p1, expected_task_id="t1", expected_sha256=s1.package_sha256)
    assert content.task == read_zip.task
    assert content.events == read_zip.events
    assert content.tree == read_zip.tree
    assert len(content.manifest.entries) == len(read_zip.manifest.entries)
    assert peek_manifest(p1).task_id == "t1"
    assert peek_manifest(zpath).task_id == "t1"


def test_zstd_member_checksum_failure(tmp_path):
    manifest, files = _payload()
    manifest.entries[0] = replace(manifest.entries[0], sha256="0" * 64)
    path = tmp_path / "bad.tar.zst"
    write_package(path, files, manifest, archive_format="tar.zst")
    with pytest.raises(ArchiveError) as caught:
        read_package(path)
    assert caught.value.code == ERR_CHECKSUM


def test_unsupported_format_is_rejected(tmp_path):
    manifest, files = _payload()
    with pytest.raises(ArchiveError):
        write_package(tmp_path / "x.bin", files, manifest, archive_format="rar")
