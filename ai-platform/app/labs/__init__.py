"""靶场（lab）相关能力包。

目前只有 P4-04 的验证器：``app.labs.lab_verifier`` —— 12 个靶场的三态判定
（success / negative / untested），零网络、纯函数，真实观测由调用方喂进来。
"""

from app.labs.lab_verifier import (  # noqa: F401
    LAB_IDS,
    LABS,
    PROBE_HINTS,
    LabState,
    UnknownLabError,
    coverage,
    enumerate_labs,
    lab_by_id,
    verify,
    verify_all,
)

__all__ = [
    "LABS",
    "LAB_IDS",
    "PROBE_HINTS",
    "LabState",
    "UnknownLabError",
    "coverage",
    "enumerate_labs",
    "lab_by_id",
    "verify",
    "verify_all",
]
