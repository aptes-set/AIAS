"""执行内核：工具注册表 + 策略链 + 唯一调用入口（ADR-004）。

设计要点
--------
1. **kernel 不 import executor**。注册方向是 ``executor -> kernel``：executor 在模块尾
   把自己注册进来。这样工具实现可以随时替换/新增，内核不用改。
2. **默认行为与重构前逐字一致**。策略链默认全部放行，仅做观察与记录；
   每条策略用 ``KERNEL_<NAME>_ENABLED`` 单独打开，可灰度、可关闭。
3. **错误契约不变**：未知工具、已注册未实现、异常，返回的 dict 与旧实现一致。
"""
from __future__ import annotations

from app.kernel.types import (
    Decision,
    Invocation,
    InvocationContext,
    ToolSpec,
)
from app.kernel.registry import (
    all_specs,
    get_spec,
    register,
    registered_names,
    unregister,
)
from app.kernel.invoke import invoke_tool
from app.kernel.policy import build_policy_chain

__all__ = [
    "Decision",
    "Invocation",
    "InvocationContext",
    "ToolSpec",
    "all_specs",
    "get_spec",
    "register",
    "registered_names",
    "unregister",
    "invoke_tool",
    "build_policy_chain",
]
