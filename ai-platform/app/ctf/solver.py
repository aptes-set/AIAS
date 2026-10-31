"""P7 AgentSolver：复用 AIAS 现有云端 LLM + 工具循环。

LLM 不需要原生 function-calling：要求模型输出 JSON 决策：
  {"thought": "...", "action": "tool", "tool": "...", "args": {...}}
  {"thought": "...", "flag": "flag{...}", "confidence": 0.9}

工具仍走 ``execute_tool``，因此 kernel 的 budget/approval/egress/read-only 全部生效。
"""
from __future__ import annotations

import asyncio
import itertools
import json
import logging
import re
from typing import Any, Awaitable, Callable

from app.agent.tools import ALL_TOOLS

logger = logging.getLogger(__name__)

LlmFn = Callable[[str, Any], Awaitable[str]]
ToolFn = Callable[..., Awaitable[dict]]

DEFAULT_TOOLS = (
    "execute_code", "sandbox_http", "http_request", "crawl_website",
    "fetch_js_content", "analyze_js", "analyze_crypto", "hash_text",
    "decode_base64", "jwt_analyze", "strings_extract", "file_type",
    "zip_list", "pcap_summary", "log_timeline", "ioc_extract",
    "solidity_scan", "search_knowledge", "browser_capture",
    "session_create", "session_switch", "evidence_get",
)

ALL_TOOL_NAMES = tuple(
    (item.get("function") or {}).get("name")
    for item in ALL_TOOLS
    if (item.get("function") or {}).get("name")
)

_SYSTEM = """你是 AIAS 7.0 的 CTF 解题 Agent。只能通过工具获取事实，不要编造。
每一步只输出一个 JSON 对象，不要 Markdown：
- 调工具：{"thought":"...","action":"tool","tool":"工具名","args":{...}}
- 得到 flag：{"thought":"...","flag":"flag{...}","confidence":0.0~1.0}
- 放弃：{"thought":"...","action":"give_up","reason":"..."}
可用工具：
%s
规则：
1. 先读题/附件，再选择工具；不要重复相同无效调用。
2. 代码执行只用于计算/解码/脚本，不做破坏性操作。
3. 不确定时给出低 confidence；不要伪造 flag。
"""


def _schemas(names: tuple[str, ...]) -> str:
    index = {}
    for item in ALL_TOOLS:
        fn = item.get("function") or {}
        if fn.get("name"):
            index[fn["name"]] = fn
    lines = []
    for name in names:
        fn = index.get(name)
        if not fn:
            continue
        lines.append(f"- {name}: {fn.get('description', '')} args={json.dumps(fn.get('parameters', {}), ensure_ascii=False)}")
    return "\n".join(lines)


def _extract_json(text: str) -> dict:
    text = (text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        obj = json.loads(text)
        return obj if isinstance(obj, dict) else {}
    except ValueError:
        pass
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        try:
            obj = json.loads(text[start:end + 1])
            return obj if isinstance(obj, dict) else {}
        except ValueError:
            return {}
    return {}


class AgentSolver:
    def __init__(self, llm_fn: LlmFn | None = None, tool_fn: ToolFn | None = None,
                 *, user_id: int = 0, task_id: str = "", max_steps: int | None = 8,
                 tool_timeout_s: float = 60.0,
                 allowed_tools: tuple[str, ...] = DEFAULT_TOOLS,
                 stop_event: asyncio.Event | None = None) -> None:
        if llm_fn is None or tool_fn is None:
            from app.agent.executor import execute_tool
            from app.llm import chat

            llm_fn = llm_fn or chat
            tool_fn = tool_fn or execute_tool
        self._llm = llm_fn
        self._tool = tool_fn
        self.user_id = user_id
        self.task_id = task_id
        self.max_steps = None if max_steps is None or int(max_steps) <= 0 else int(max_steps)
        self._stop_event = stop_event
        self.tool_timeout_s = float(tool_timeout_s or 0)
        self.allowed_tools = tuple(allowed_tools)
        self.system = _SYSTEM % _schemas(self.allowed_tools)

    async def __call__(self, challenge: dict, attachments: list[dict]) -> dict:
        return await self.solve(challenge, attachments)

    async def solve(self, challenge: dict, attachments: list[dict]) -> dict:
        history: list[dict] = []
        for step in itertools.count():
            if self.max_steps is not None and step >= self.max_steps:
                return {"flag": "", "confidence": 0.0, "error": "max_steps"}
            if self._stop_event is not None and self._stop_event.is_set():
                return {"flag": "", "confidence": 0.0, "error": "user_stop",
                        "steps": step}
            payload = {
                "step": step + 1,
                "challenge": challenge,
                "attachments": attachments,
                "history": history[-6:],
            }
            try:
                raw = await self._llm(self.system, payload)
            except Exception as exc:  # noqa: BLE001
                logger.warning("AgentSolver LLM failed: %s", type(exc).__name__)
                return {"flag": "", "confidence": 0.0, "error": "llm_failed"}
            decision = _extract_json(str(raw))
            if not decision:
                history.append({"error": "non-json LLM output", "raw": str(raw)[:300]})
                continue
            if decision.get("flag"):
                return {
                    "flag": str(decision["flag"]).strip(),
                    "confidence": float(decision.get("confidence") or 0.0),
                    "steps": step + 1,
                }
            if decision.get("action") == "give_up":
                return {"flag": "", "confidence": 0.0, "reason": str(decision.get("reason") or "")[:200]}
            name = str(decision.get("tool") or "")
            if name not in self.allowed_tools:
                history.append({"error": f"tool not allowed: {name}"})
                continue
            args = decision.get("args") if isinstance(decision.get("args"), dict) else {}
            try:
                if self.tool_timeout_s > 0:
                    result = await asyncio.wait_for(
                        self._tool(name, args, user_id=self.user_id, task_id=self.task_id),
                        timeout=self.tool_timeout_s)
                else:
                    result = await self._tool(name, args, user_id=self.user_id, task_id=self.task_id)
            except asyncio.TimeoutError:
                history.append({"tool": name, "error": "tool timeout"})
                continue
            except Exception as exc:  # noqa: BLE001
                history.append({"tool": name, "error": f"{type(exc).__name__}: {exc}"})
                continue
            history.append({"tool": name, "args": args, "result": _trim(result)})
        return {"flag": "", "confidence": 0.0, "error": "max_steps"}


def _trim(value: Any, limit: int = 4000) -> Any:
    text = json.dumps(value, ensure_ascii=False, default=str)
    if len(text) <= limit:
        return value
    return {"_truncated": text[:limit]}
