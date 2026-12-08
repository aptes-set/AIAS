"""声明式登录 adapter（P2-07 AUTH-CAPTCHA）。

模块划分：

- ``schema``    adapter v2 声明校验（纯函数，无 IO）
- ``registry``  目录加载 + 启动时严格校验（导入即校验）
- ``discover``  DOM 字段识别 → 中文标签（识别不了就 ``needs_browser``）
- ``sessions``  session_token 会话隔离（adapter_id + task_id + TTL）
- ``redact``    密码红线（日志/响应/异常/事件四类出口）
- ``service``   challenge / submit（多步骤状态机）/ send-code / captcha refresh
"""

from __future__ import annotations

from .discover import discover
from .schema import AdapterError, assert_valid_adapter, validate_adapter

__all__ = ["AdapterError", "assert_valid_adapter", "validate_adapter", "discover"]
