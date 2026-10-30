"""P4 任务级执行环境（ADR-007）。

- :mod:`app.sandbox.manager` + :mod:`app.sandbox.runner_api`：runner 侧（特权、独立网络）；
- :mod:`app.sandbox.client`：AI 侧客户端，经内核工具 ``execute_code`` 调用；
- :mod:`app.sandbox.bwrap` / :mod:`app.sandbox.overlay`：命名空间与可写根的实现细节。

默认 ``SANDBOX_BACKEND=process``：仍走旧的 ``app.agent.sandbox.CodeSandbox``，行为不变。
"""
from __future__ import annotations

from app.sandbox.profiles import DEFAULT_PROFILE, PROFILES, SandboxProfile, resolve_profile

__all__ = ["DEFAULT_PROFILE", "PROFILES", "SandboxProfile", "resolve_profile"]
