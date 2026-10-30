"""bubblewrap 参数构造（P4-1，ADR-007）。

只做"把意图翻译成 argv"，不执行任何东西——这样参数能单测，不需要特权内核。
安全默认：

- ``--clearenv`` + 固定环境变量：API key / DB 口令绝不下传；
- 默认 ``--unshare-net``：要联网必须调用方显式 ``network=True``；
- ``--die-with-parent``：runner 死了，任务进程跟着死；
- 任务目录在沙箱内被 tmpfs 遮住，看不到别的任务的 upper/merged。
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

# 卷在 runner 里的挂载点（每个任务的 upper/merged 都在这里，必须遮住）
TASKS_MOUNT = "/var/lib/sentinel/tasks"

# bwrap 的可执行文件候选（runner 镜像里固定在 /usr/bin/bwrap）
BWAP_CANDIDATES = ("/usr/bin/bwrap", "/usr/local/bin/bwrap", "/bin/bwrap")

DEFAULT_PATH = "/work/.local/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"

# 需要从 runner 真实根绑进沙箱的配置（overlay lower 看不到 Docker 的 bind mount）
_RESOLV_FILES = ("/etc/resolv.conf", "/etc/hosts")


def find_bwrap(candidates: tuple[str, ...] = BWAP_CANDIDATES) -> str | None:
    """找到可执行的 bwrap；找不到返回 None（调用方据此 fail-closed）。"""
    for path in candidates:
        if os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return shutil.which("bwrap")


def bwrap_version(bwrap: str | None = None) -> str | None:
    exe = bwrap or find_bwrap()
    if not exe:
        return None
    try:
        out = subprocess.run(
            [exe, "--version"], capture_output=True, text=True, timeout=10, check=False
        )
    except Exception:  # noqa: BLE001  版本号只用于展示，失败不影响执行
        return None
    text = (out.stdout or out.stderr or "").strip()
    return text.splitlines()[0] if text else None


def sandbox_env(extra: dict | None = None) -> dict[str, str]:
    """沙箱内允许存在的环境变量（白名单，不含任何密钥）。"""
    env = {
        "PATH": DEFAULT_PATH,
        "HOME": "/work",
        "TMPDIR": "/tmp",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "TERM": "dumb",
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUNBUFFERED": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONPATH": "/work",
        "PIP_DISABLE_PIP_VERSION_CHECK": "1",
        "DEBIAN_FRONTEND": "noninteractive",
        # userns 里 _apt(42) 没有映射，apt 降权会失败；manager 会在任务初始化时
        # 写 /work/.sx/apt.conf（APT::Sandbox::User "root";），这里只负责指路。
        "APT_CONFIG": "/work/.sx/apt.conf",
    }
    for key, value in (extra or {}).items():
        if not isinstance(key, str) or not isinstance(value, str):
            continue
        if not key or "\x00" in key or "\x00" in value:
            continue
        env[key] = value
    return env


def build_argv(
    *,
    rootfs: str | Path,
    workdir: str | Path,
    cmd: list[str],
    bwrap: str | None = None,
    network: bool = False,
    env: dict | None = None,
) -> list[str]:
    """构造一条完整的 bwrap 命令行。

    ``rootfs`` 是每任务的 overlay merged 目录；``workdir`` 是宿主机上的任务工作目录，
    在沙箱内固定挂到 ``/work``。
    """
    exe = bwrap or find_bwrap()
    if not exe:
        raise FileNotFoundError("bwrap not found")
    if not cmd:
        raise ValueError("empty command")

    argv: list[str] = [
        exe,
        "--die-with-parent",
        "--new-session",
        "--unshare-pid",
        "--unshare-uts",
        "--unshare-ipc",
        # 用户命名空间：沙箱内 root 只在这个映射里有效（uid 0 → runner root），
        # 即使沙箱内拿到全部 caps，也出不了这个 userns。
        # 代价：apt 的 _apt(42) 没有映射，必须用 APT_CONFIG 让它不降权（见下）。
        "--unshare-user",
        "--uid", "0",
        "--gid", "0",
        # 可写 overlay 根；写操作全部落在本任务的 upper 层
        "--bind", str(rootfs), "/",
        # overlay 的 lower 层看不到 Docker 挂进来的 /etc/resolv.conf（空文件），
        # 不显式绑回去则沙箱内 DNS 全挂（实测 gaierror -3，但直连 IP 正常）。
        *sum((["--ro-bind", p, p] for p in _RESOLV_FILES if os.path.exists(p)), []),
        # 离线资产（scripts/fetch_artifacts.py 抓取）：有就只读挂进来，没有不影响
        *(["--ro-bind", "/artifacts", "/artifacts"] if os.path.isdir("/artifacts") else []),
        "--dev", "/dev",
        "--proc", "/proc",
        # pocl/opencl、jit 等要看 CPU 拓扑与内存（/sys/devices/system/...），
        # 没有 /sys 会 "failed to find sysfs cpu topology" / "Not enough memory"。
        "--ro-bind-try", "/sys", "/sys",
        "--tmpfs", "/tmp",
        # 遮住 runner 的任务卷，避免任务之间互相读取 upper/merged
        "--tmpfs", TASKS_MOUNT,
        # 工作区
        "--bind", str(workdir), "/work",
        "--chdir", "/work",
        # 先清空再白名单设置（顺序不能反）
        "--clearenv",
    ]

    for key, value in sandbox_env(env).items():
        argv += ["--setenv", key, value]

    if not network:
        argv += ["--unshare-net"]

    argv += list(cmd)
    return argv
