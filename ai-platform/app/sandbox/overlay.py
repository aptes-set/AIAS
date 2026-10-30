"""每任务一个可写根：overlayfs（P4-1，ADR-007）。

为什么用 overlay：任务要能 ``apt-get install``/``pip install``/编译，写操作必须落在**本任务**
而不是镜像层。lower 用 runner 的只读根（镜像内容），upper 用任务卷，任务销毁 = 删 upper。

实测约束：upperdir 必须放在 Docker 卷（ext3/ext4）上；放在容器 overlay 根上会
``filesystem not supported as upperdir``。runner 因此单独挂 ``sx_task_workspaces`` 卷。
"""
from __future__ import annotations

import logging
import shutil
import subprocess
from pathlib import Path

logger = logging.getLogger(__name__)


class OverlayError(RuntimeError):
    """overlay 挂载/卸载失败（调用方按 fail-closed 处理）。"""


def _mountinfo_entries() -> list[str]:
    try:
        with open("/proc/self/mountinfo", "r", encoding="utf-8", errors="replace") as fh:
            return fh.read().splitlines()
    except OSError:  # pragma: no cover - /proc 不可用（非 Linux 测试环境）
        return []


def is_mounted(mountpoint: str | Path) -> bool:
    """只查 /proc/self/mountinfo，不调用外部命令。"""
    target = str(Path(mountpoint))
    for line in _mountinfo_entries():
        fields = line.split(" ")
        # mountinfo: id parent major:minor root mountpoint ...
        if len(fields) > 4 and fields[4] == target:
            return True
    return False


class OverlayRoot:
    """一个任务的 overlay 根。

    目录布局::

        <task>/
          upper/    # 可写层（装过的包在这里）
          work/     # overlayfs workdir
          merged/   # 挂载点 = 沙箱的 /
          workdir/  # 沙箱的 /work（任务工作区，不属于根）
    """

    def __init__(self, task_dir: str | Path) -> None:
        self.task_dir = Path(task_dir)
        self.upper = self.task_dir / "upper"
        self.work = self.task_dir / "work"
        self.merged = self.task_dir / "merged"
        self.workdir = self.task_dir / "workdir"

    def prepare(self) -> "OverlayRoot":
        for path in (self.upper, self.work, self.merged, self.workdir):
            path.mkdir(parents=True, exist_ok=True)
        return self

    def exists(self) -> bool:
        return self.task_dir.is_dir()

    def mount(self) -> Path:
        """挂载（幂等）：已挂载直接返回 merged。"""
        self.prepare()
        if is_mounted(self.merged):
            return self.merged
        if not is_mounted("/"):
            raise OverlayError("runner 根 / 不是挂载点，overlay 需要 lowerdir=/")
        opts = (
            f"lowerdir=/,upperdir={self.upper},workdir={self.work}"
        )
        proc = subprocess.run(
            ["mount", "-t", "overlay", "overlay", "-o", opts, str(self.merged)],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if proc.returncode != 0:
            raise OverlayError(
                f"overlay mount failed: {(proc.stderr or proc.stdout or '').strip()[:400]}"
            )
        return self.merged

    def unmount(self) -> bool:
        """卸载（幂等），返回是否真的卸掉了。"""
        if not is_mounted(self.merged):
            return False
        for args in (["umount", str(self.merged)], ["umount", "-l", str(self.merged)]):
            proc = subprocess.run(args, capture_output=True, text=True, timeout=60, check=False)
            if proc.returncode == 0:
                return True
        logger.warning("overlay unmount failed: %s", self.merged)
        return False

    def destroy(self) -> bool:
        """卸载 + 删除整个任务目录；幂等。"""
        existed = self.exists()
        self.unmount()
        shutil.rmtree(self.task_dir, ignore_errors=True)
        return existed
