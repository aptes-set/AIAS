"""跨模块公共工具。

目前只有一件事：**目录删除的唯一入口**。``app.common.fs.safe_rmtree`` 收口了
全仓的 ``shutil.rmtree``（门禁 ``SAFE_RMTREE`` 卡的就是这个数，现在要求为 0）。

原来它叫 ``skillpkg.skill_service._safe_rmtree``，是那场「删掉整个 ai-platform」
事故之后就地打的补丁；sandbox / archive / workspace / agent 都要删自己的目录，
各自抄一份等于四处各自漏一次，所以提到这里。
"""

from app.common.fs import (  # noqa: F401
    DEFAULT_PREFIXES,
    MIN_COMPONENTS,
    refusal_reason,
    safe_rmtree,
)

__all__ = ["DEFAULT_PREFIXES", "MIN_COMPONENTS", "refusal_reason", "safe_rmtree"]
