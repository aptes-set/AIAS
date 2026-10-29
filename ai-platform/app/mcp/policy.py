"""MCP 工具调用策略（CP-7.6）。

默认拒绝模式：外部 MCP 服务不可信，工具调用前必须过策略：
- 工具名必须在 allow 列表（为空则全部拒绝 —— fail-closed）
- 参数 JSON 大小不超过上限
- 工具名命中危险关键词（shell/exec/eval/write/delete/kill）时拒绝，除非显式放行
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

DANGEROUS = re.compile(
    r"(shell|exec|eval|spawn|write|delete|remove|kill|rm[_-]?file|upload)",
    re.IGNORECASE,
)


@dataclass
class ToolPolicy:
    allow: set[str] = field(default_factory=set)
    max_args_bytes: int = 64 * 1024
    allow_dangerous: bool = False

    def check(self, name: str, arguments: dict | None) -> tuple[bool, str]:
        if not self.allow:
            return False, "policy: allowlist is empty (fail-closed)"
        if name not in self.allow:
            return False, f"policy: tool not allowed: {name}"
        if DANGEROUS.search(name) and not self.allow_dangerous:
            return False, f"policy: dangerous tool name: {name}"
        payload = json.dumps(arguments or {}, ensure_ascii=False)
        if len(payload.encode("utf-8")) > self.max_args_bytes:
            return False, f"policy: arguments too large ({len(payload)} chars)"
        return True, "ok"
