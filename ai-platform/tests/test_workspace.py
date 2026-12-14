"""S8-06 工区验收测试：路径净化 / 原子写 / 配额 / 按任务隔离 / 双存储一致。

测试原则（与 tests/test_notify.py 同一套）：

1. **两个实现跑同一套断言**：``store`` fixture 参数化 memory / disk，
   行为分叉会立刻红，而不是等到上线换存储那天才发现。
2. **不 sleep**：mtime 全部走注入时钟（``now=``），所以「同一秒写两次」
   这类断言不会因为跑得慢而偶发失败。
3. **越界用例一条不少**：``..``、绝对路径、驱动器号、UNC、保留名、符号链接、
   ``%2e%2e``——每一条都对应一个真实的绕过家族，删掉任何一条都等于放走一类。
4. **隔离要双向验**：既验「A 写的 B 读不到」，也验「拿 A 的身份读 B 的路径会被拒」。
   只验其中一半，跨任务泄漏仍可能从另一个方向进来。
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from app.workspace import (
    PathRejected,
    QuotaExceeded,
    QuotaPolicy,
    TaskIsolationError,
    WorkspaceFileMissing,
    normalize_relpath,
    open_store,
    resolve_inside,
)


# =========================================================== 夹具


@pytest.fixture(params=["memory", "disk"])
def store(request, tmp_path):
    """参数化双存储：同一个用例跑内存版与磁盘版。"""
    if request.param == "memory":
        return open_store(None)
    return open_store(tmp_path / "ws")


@pytest.fixture()
def disk_store(tmp_path):
    """只在磁盘语义下成立的用例（符号链接、临时文件残留）用它。"""
    return open_store(tmp_path / "ws-disk")


# =========================================================== 路径净化


@pytest.mark.parametrize("bad", [
    "../etc/passwd",
    "a/../../b",
    "/etc/passwd",
    "\\\\server\\share\\x",
    "C:/Windows/win.ini",
    "c:relative.txt",
    "a//b",
    "a/",
    "CON",
    "nul.txt",
    "com1.log",
    "x.",
    "x ",
    "带%2e%2e的路径",
    "a\x00b",
    "a\u202eb",
    "",
])
def test_normalize_relpath_rejects_escape_families(bad):
    """每一类绕过都必须抛 ``PathRejected``，不能「规范化后放行」。"""
    with pytest.raises(PathRejected):
        normalize_relpath(bad)


@pytest.mark.parametrize("good,expected", [
    ("evidence/a.txt", "evidence/a.txt"),
    ("报告/漏洞证据-01.md", "报告/漏洞证据-01.md"),
    ("a/b/c.json", "a/b/c.json"),
    ("单层.txt", "单层.txt"),
])
def test_normalize_relpath_keeps_legal_paths(good, expected):
    """合法路径（含中文与连字符）必须原样通过——净化不能严到把产物名拒掉。"""
    assert normalize_relpath(good) == expected


def test_normalize_rejects_overlong_path():
    with pytest.raises(PathRejected):
        normalize_relpath("a" * 600)


def test_resolve_inside_blocks_symlink_escape(disk_store, tmp_path):
    """根目录里被塞一个指向外面的符号链接时，解析必须失败。"""
    root = tmp_path / "ws-sym"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("x", encoding="utf-8")
    link = root / "link"
    try:
        os.symlink(outside, link, target_is_directory=True)
    except (OSError, NotImplementedError):  # pragma: no cover - 无权限的 Windows
        pytest.skip("当前环境无法创建符号链接")
    with pytest.raises(PathRejected):
        resolve_inside(root, "link/secret.txt")
    with pytest.raises(PathRejected):
        disk_store.write_file("t1", "link/secret.txt", "boom")


# =========================================================== 读写


def test_write_read_roundtrip(store):
    meta = store.write_file("t1", "evidence/a.txt", "你好世界", now=1000.0)
    assert meta.path == "evidence/a.txt"
    assert meta.size == len("你好世界".encode("utf-8"))
    assert meta.mtime == 1000.0
    assert meta.sha256 and not meta.is_binary
    read = store.read_file("t1", "evidence/a.txt")
    assert read.content == "你好世界"
    assert read.truncated is False


def test_write_bytes_and_binary_detection(store):
    payload = b"\x00\x01\x02binary"
    meta = store.write_file("t1", "evidence/blob.bin", payload)
    assert meta.is_binary is True
    assert meta.content is None
    assert store.read_bytes("t1", "evidence/blob.bin") == payload


def test_truncation_uses_read_limit(tmp_path):
    """读取上限：超过就 ``truncated=True`` 且内容被截断（ARTEX 的 too_large 语义）。"""
    store = open_store(None, quota=QuotaPolicy(max_read_bytes=10,
                                               max_file_bytes=1024,
                                               max_bytes=1024 * 1024))
    store.write_file("t1", "a.txt", "0123456789ABCDEF")
    meta = store.read_file("t1", "a.txt")
    assert meta.size == 16
    assert meta.truncated is True
    assert meta.content == "0123456789"


def test_append_text_concatenates(store):
    store.write_file("t1", "log.txt", "a")
    store.append_text("t1", "log.txt", "b")
    assert store.read_file("t1", "log.txt").content == "ab"


def test_atomic_write_leaves_no_tmp_file(disk_store, tmp_path):
    """原子写不留 ``.tmp-`` 残留，且列表里看不到临时文件。"""
    disk_store.write_file("t1", "a/b.txt", "x" * 100)
    task_dir = Path(tmp_path / "ws-disk") / "t1"
    leftovers = [item.name for item in task_dir.rglob(".tmp-*")]
    assert leftovers == []
    assert [item.path for item in disk_store.list_files("t1")] == ["a/b.txt"]


def test_overwrite_replaces_content(store):
    store.write_file("t1", "a.txt", "旧内容", now=1.0)
    store.write_file("t1", "a.txt", "新内容", now=2.0)
    meta = store.read_file("t1", "a.txt")
    assert meta.content == "新内容"
    assert meta.mtime == 2.0


# =========================================================== 隔离


def test_cross_task_read_is_missing(store):
    """A 任务写的文件，用 B 任务读必须 404（不是 403——B 目录里确实没有它）。"""
    store.write_file("taskA", "secret.txt", "A 的产物")
    with pytest.raises(WorkspaceFileMissing):
        store.read_file("taskB", "secret.txt")
    assert store.exists("taskB", "secret.txt") is False


def test_expected_task_id_mismatch_is_rejected(store):
    """调用方声明的任务与请求不一致 → ``TaskIsolationError``（语义闸门）。"""
    store.write_file("taskA", "a.txt", "x")
    with pytest.raises(TaskIsolationError):
        store.read_file("taskA", "a.txt", expected_task_id="taskB")
    with pytest.raises(TaskIsolationError):
        store.write_file("taskA", "b.txt", "x", expected_task_id="taskB")


@pytest.mark.parametrize("rel", [
    "../taskB/secret.txt",
    "..\\taskB\\secret.txt",
])
def test_cannot_climb_into_sibling_task(store, rel):
    """跨任务最直接的尝试：``../<另一任务>`` 必须被路径层拒掉。"""
    store.write_file("taskB", "secret.txt", "B 的产物")
    with pytest.raises(PathRejected):
        store.read_file("taskA", rel)


def test_task_id_must_be_safe(store):
    with pytest.raises(TaskIsolationError):
        store.write_file("../escape", "a.txt", "x")
    with pytest.raises(TaskIsolationError):
        store.write_file("", "a.txt", "x")


# =========================================================== 配额


def test_quota_single_file():
    store = open_store(None, quota=QuotaPolicy(max_file_bytes=8))
    with pytest.raises(QuotaExceeded):
        store.write_file("t1", "big.txt", "0123456789")


def test_quota_total_bytes_counts_replacement_once():
    """覆盖同一个文件不该把「旧的那份」再算一次（否则越写越报超限）。"""
    store = open_store(None, quota=QuotaPolicy(max_bytes=20, max_file_bytes=20))
    store.write_file("t1", "a.txt", "0123456789")     # 10 字节
    store.write_file("t1", "a.txt", "0123456789")     # 覆盖：仍是 10 字节
    assert store.usage("t1").used_bytes == 10
    store.write_file("t1", "b.txt", "0123456789")     # 恰好 20 字节，允许
    with pytest.raises(QuotaExceeded):
        store.write_file("t1", "c.txt", "0")          # 21 字节，超限


def test_quota_file_count():
    store = open_store(None, quota=QuotaPolicy(max_files=2))
    store.write_file("t1", "a.txt", "1")
    store.write_file("t1", "b.txt", "2")
    with pytest.raises(QuotaExceeded):
        store.write_file("t1", "c.txt", "3")


def test_quota_failure_writes_nothing():
    """超限时一个字节都不落地（先判定后写，不是写完回滚）。"""
    store = open_store(None, quota=QuotaPolicy(max_file_bytes=4))
    with pytest.raises(QuotaExceeded):
        store.write_file("t1", "a.txt", "0123456789")
    assert store.list_files("t1") == []


# =========================================================== 列表 / 删除


def test_list_prefix_and_directories(store):
    store.write_file("t1", "evidence/a.json", "{}")
    store.write_file("t1", "evidence/sub/b.txt", "b")
    store.write_file("t1", "report.md", "r")
    assert [item.path for item in store.list_files("t1")] == [
        "evidence/a.json", "evidence/sub/b.txt", "report.md"]
    assert [item.path for item in store.list_files("t1", "evidence")] == [
        "evidence/a.json", "evidence/sub/b.txt"]
    assert store.directories("t1") == ["evidence", "evidence/sub"]


def test_delete_file_and_clear_task(store):
    store.write_file("t1", "a.txt", "x")
    store.write_file("t1", "b/c.txt", "y")
    assert store.delete_file("t1", "a.txt") is True
    assert store.delete_file("t1", "a.txt") is False
    assert store.exists("t1", "a.txt") is False
    assert store.clear_task("t1") == 1
    assert store.list_files("t1") == []


def test_delete_directory_via_file_api_is_rejected(disk_store):
    disk_store.write_file("t1", "d/a.txt", "x")
    with pytest.raises(PathRejected):
        disk_store.delete_file("t1", "d")


def test_usage_reports_quota(store):
    store.write_file("t1", "a.txt", "0123456789")
    usage = store.usage("t1").to_dict()
    assert usage["file_count"] == 1
    assert usage["used_bytes"] == 10
    assert usage["free_bytes"] == usage["quota"]["max_bytes"] - 10


def test_sha256_is_stable_across_stores(tmp_path):
    """同一份内容在两个实现里的摘要必须相同（否则去重逻辑会分叉）。"""
    memory = open_store(None)
    disk = open_store(tmp_path / "ws-hash")
    left = memory.write_file("t1", "a.txt", "同内容")
    right = disk.write_file("t1", "a.txt", "同内容")
    assert left.sha256 == right.sha256
