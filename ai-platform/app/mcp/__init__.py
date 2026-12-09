"""MCP 适配层（CP-7.6 + N-21 三层）。

三层结构（从下往上）：

1. :mod:`app.mcp.client` —— stdio JSON-RPC 客户端（协议面），并在 ``start`` /
   ``tools/call`` 两处强制过闸门 + 写审计；
2. :mod:`app.mcp.catalog` / :mod:`app.mcp.state` —— 内置清单（只读，默认 disabled）
   + 用户级启用位（``python -m app.mcp.enable <name>``）；
3. :mod:`app.mcp.gate` + :mod:`app.mcp.audit` —— engagement/scope 授权判定与
   ``mcp_call`` / ``mcp_denied`` 事件。

策略仍由 :class:`app.mcp.policy.ToolPolicy` 做工具名白名单（fail-closed 不变）。
"""

from .client import McpError, McpTimeout, PROTOCOL_VERSION, StdioMcpClient, python_server
from .policy import ToolPolicy

__all__ = [
    "McpError",
    "McpTimeout",
    "PROTOCOL_VERSION",
    "StdioMcpClient",
    "ToolPolicy",
    "python_server",
    "audit",
    "catalog",
    "gate",
    "state",
]
