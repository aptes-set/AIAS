"""``app.common.fs.safe_rmtree`` 的回归测试（门禁 ``SAFE_RMTREE`` 的牙）。

事故：2026-12-14 13:50 / 13:53，``skill_service`` 的 ``finally`` 里
``shutil.rmtree(Path('.'))`` 把跑 pytest 的 CWD（``ai-platform``）整棵删了两次。
全仓 14 处裸 ``shutil.rmtree`` 于 2026-12-14 全部换成 ``safe_rmtree``。

这里锁三件事：

1. 守卫本身把这四种形态挡掉：``Path('.')`` / 空串 / ``None`` / 根；
2. 每个迁移过的站点在「路径配错」时**一个字节都不删**（用 tmp 目录验证）；
3. 正常路径仍然删得掉（别为了安全把功能砍了）。
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest

from app.common.fs import refusal_reason, safe_rmtree


# ---------------------------------------------------------------- 守卫 1：类型


@pytest.mark.parametrize("bad", [None, 0, 1.5, b"/tmp/x", object()])
def test_rejects_non_path_types(bad):
    assert safe_rmtree(bad) is False


@pytest.mark.parametrize("bad", ["", "   ", "."])
def test_rejects_empty_or_dot_strings(bad):
    """空串/空白/``.``：``Path("")`` 就是 ``Path(".")``，等于删 CWD。"""
    assert safe_rmtree(bad) is False


def test_rejects_path_dot():
    assert safe_rmtree(Path()) is False
    assert safe_rmtree(Path(".")) is False


# ---------------------------------------------------------------- 守卫 2：位置


def test_rejects_cwd_and_ancestors():
    cwd = Path.cwd()
    assert safe_rmtree(cwd) is False
    for parent in cwd.parents:
        assert safe_rmtree(parent) is False, parent


def test_rejects_filesystem_root():
    root = Path(Path.cwd().anchor)
    assert safe_rmtree(root) is False


def test_rejects_home():
    assert safe_rmtree(Path.home()) is False


def test_rejects_too_shallow(tmp_path: Path):
    shallow = Path(Path.cwd().anchor) / "aias-guard-shallow"
    assert refusal_reason(shallow, min_components=3) is not None


# ---------------------------------------------------------------- 守卫 2-d / 3 / 4


def test_must_be_under_is_strict(tmp_path: Path):
    root = tmp_path / "root"
    root.mkdir()
    child = root / "task"
    child.mkdir()
    sibling = tmp_path / "elsewhere"
    sibling.mkdir()

    assert refusal_reason(child, must_be_under=(root,)) is None
    assert refusal_reason(root, must_be_under=(root,)) is not None      # 根本身不行
    assert refusal_reason(sibling, must_be_under=(root,)) is not None   # 树外不行
    assert safe_rmtree(sibling, must_be_under=(root,)) is False
    assert sibling.is_dir()                                            # 真没删
    assert safe_rmtree(child, must_be_under=(root,)) is True
    assert not child.exists()


def test_require_prefix(tmp_path: Path):
    root = tmp_path / "root"
    root.mkdir()
    good = root / ".install-abc"
    good.mkdir()
    bad = root / "user-data"
    bad.mkdir()

    assert safe_rmtree(bad, require_prefix=True, prefixes=(".install-",)) is False
    assert bad.is_dir()
    assert safe_rmtree(good, require_prefix=True, prefixes=(".install-",)) is True
    assert not good.exists()


def test_refuses_symlink(tmp_path: Path):
    if os.name == "nt":
        pytest.skip("符号链接在 Windows 上需要额外权限")
    real = tmp_path / "real"
    real.mkdir()
    (real / "keep.txt").write_text("x", encoding="utf-8")
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    assert safe_rmtree(link) is False
    assert (real / "keep.txt").exists()


def test_refuses_plain_file(tmp_path: Path):
    f = tmp_path / "file.txt"
    f.write_text("x", encoding="utf-8")
    assert safe_rmtree(f) is False
    assert f.exists()


def test_missing_dir_is_false_not_error(tmp_path: Path):
    assert safe_rmtree(tmp_path / "nope") is False


# ---------------------------------------------------------------- 迁移站点


def test_overlay_destroy_does_not_delete_cwd():
    """``OverlayRoot("").destroy()``：空 task_dir 不许删到 CWD。"""
    from app.sandbox.overlay import OverlayRoot

    before = sorted(p.name for p in Path.cwd().iterdir())
    overlay = OverlayRoot("", base=Path.cwd().parent)
    overlay.destroy()
    after = sorted(p.name for p in Path.cwd().iterdir())
    assert before == after
    assert Path.cwd().is_dir()


def test_overlay_destroy_stays_under_base(tmp_path: Path):
    from app.sandbox.overlay import OverlayRoot

    base = tmp_path / "tasks"
    base.mkdir()
    task = base / "t-1"
    task.mkdir()
    (task / "upper").mkdir()

    overlay = OverlayRoot(task, base=base)
    assert overlay.destroy() is True
    assert not task.exists()
    assert base.is_dir()


def test_overlay_destroy_skips_outside_base(tmp_path: Path):
    from app.sandbox.overlay import OverlayRoot

    base = tmp_path / "tasks"
    base.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()

    overlay = OverlayRoot(outside, base=base)
    overlay.destroy()
    assert outside.is_dir()


def test_snapshots_rm_guards_task_dir(tmp_path: Path):
    from app.sandbox.snapshots import SnapshotStore

    task = tmp_path / "task"
    task.mkdir()
    store = SnapshotStore(task, task / "workdir", task / "upper", task / "merged")
    store.snapshots_dir.mkdir()
    good = store.snapshots_dir / "snap-1"
    good.mkdir()
    assert store._rm(good, prefixes=("snap-",)) is True
    assert not good.exists()

    stranger = tmp_path / "stranger"
    stranger.mkdir()
    assert store._rm(stranger) is False
    assert stranger.is_dir()


def test_workspace_clear_task_refuses_outside_root(tmp_path: Path, monkeypatch):
    """``clear_task``：算出来的任务目录在 root 之外时 → 拒绝且一个字节不删。"""
    from app.workspace.workspace_store import DiskWorkspaceStore, PathRejected

    root = tmp_path / "ws"
    root.mkdir()
    store = DiskWorkspaceStore(root)
    outside = tmp_path / "outside-task"
    outside.mkdir()
    (outside / "keep.txt").write_text("x", encoding="utf-8")

    monkeypatch.setattr(store, "task_root", lambda task: outside)
    with pytest.raises(PathRejected):
        store.clear_task("t-abc")
    assert (outside / "keep.txt").exists()


def test_archive_rm_stage_guards_root(tmp_path: Path):
    from app.archive.archive_package import _rm_stage

    root = tmp_path / "staging"
    root.mkdir()
    stage = root / "stage-1"
    stage.mkdir()
    assert _rm_stage(stage, root) is True
    assert not stage.exists()

    outside = tmp_path / "outside"
    outside.mkdir()
    assert _rm_stage(outside, root) is False
    assert outside.is_dir()


def test_traffic_ca_cleanup_only_own_dir(tmp_path: Path):
    from app.traffic.traffic_ca import CertificateAuthority

    own = Path(tempfile.mkdtemp(prefix="aias-traffic-ca-"))
    (own / "x.txt").write_text("y", encoding="utf-8")
    ca = CertificateAuthority(common_name="t", workdir=None)
    ca._dir = own  # 冒充自己的临时目录
    ca._owns_dir = True
    ca.cleanup()
    assert not own.exists()

    borrowed = tmp_path / "borrowed"
    borrowed.mkdir()
    ca2 = CertificateAuthority(common_name="t", workdir=borrowed)
    ca2.cleanup()
    assert borrowed.is_dir()  # 别人的目录不删
