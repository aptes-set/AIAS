"""沙箱资源档位（P4-5 的雏形，P4-1 先用它统一超时/网络默认值）。

档位不是"越大越好"：``standard`` 是默认值，``deep``/``aggressive`` 只在用户显式选择时使用，
``custom`` 允许调用方覆盖单项。真正的 CPU/内存/磁盘限额在 P4-5 落到 cgroup/quota，
这里先把**契约**定下来，避免后面改签名。
"""
from __future__ import annotations

from dataclasses import dataclass, replace

DEFAULT_PROFILE = "standard"


@dataclass(frozen=True)
class SandboxProfile:
    """一个任务执行环境的资源档位。"""

    name: str
    cpu_seconds: int = 120
    memory_mb: int = 1024
    pids: int = 256
    disk_mb: int = 4096
    timeout_s: int = 120
    network: bool = False

    def with_overrides(self, **overrides) -> "SandboxProfile":
        clean = {k: v for k, v in overrides.items() if v is not None and k != "name"}
        return replace(self, **clean) if clean else self


PROFILES: dict[str, SandboxProfile] = {
    # 日常脚本/编码转换：断网、2 分钟
    "standard": SandboxProfile(name="standard"),
    # 深度分析：允许更长时间与更大磁盘（装包/编译）
    # 内存 4G：hashcat/pocl 这类会按 CPU 核数起线程，2G 地址空间会 pthread_create EAGAIN（实测）
    "deep": SandboxProfile(
        name="deep", cpu_seconds=600, memory_mb=4096, pids=512,
        disk_mb=8192, timeout_s=600, network=True,
    ),
    # 攻击性任务：最长 20 分钟、8G 地址空间、16G 盘（仍需审批，见 ApprovalPolicy）
    "aggressive": SandboxProfile(
        name="aggressive", cpu_seconds=1200, memory_mb=8192, pids=1024,
        disk_mb=16384, timeout_s=1200, network=True,
    ),
    # 自定义：字段由调用方覆盖，未覆盖的取 standard
    "custom": SandboxProfile(name="custom", cpu_seconds=300, memory_mb=1024, timeout_s=300),
}


def resolve_profile(name: str | None = None, **overrides) -> SandboxProfile:
    """按名字取档位，并应用覆盖；未知名字回退 ``standard``（不抛异常，避免打断任务）。"""
    base = PROFILES.get((name or "").strip().lower() or DEFAULT_PROFILE)
    if base is None:
        base = PROFILES[DEFAULT_PROFILE]
    return base.with_overrides(**overrides)
