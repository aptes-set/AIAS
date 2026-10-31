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

_SYSTEM = """你是 AIAS 7.0 的安全分析 Agent，不是扫描器。只能通过工具获取事实，不要编造。
先做业务/逻辑研判，再按假设用工具；禁止无假设地枚举路径、目录、备份文件。

流程：
1. ANALYSIS：输出业务模型和假设台账
{"phase":"analysis",
 "thought":"...",
 "business_model":{"app_type":"...","actors":["..."],"objects":["..."],
   "workflows":["..."],"trust_boundaries":["..."],"state_machine":"..."},
 "hypotheses":[{"id":"H1","claim":"...","evidence":["..."],"test":"...","expected":"..."}]}
2. TOOL：只调用与某个 hypothesis 相关的工具
{"phase":"tool","thought":"...","hypothesis_id":"H1","tool":"工具名","args":{...}}
3. FLAG：确认真实证据后
{"phase":"flag","thought":"...","flag":"...","confidence":0.0~1.0,"evidence":"..."}
4. 只有完成所有假设且无法继续时才放弃
{"phase":"give_up","thought":"...","reason":"...","uncovered":["..."]}

规则：
- 不允许只输出 analysis。analysis 后必须在同一响应或下一条响应里选择一个 TOOL；否则视为无效。
- 每个工具调用必须绑定 hypothesis_id；没有假设先回到 ANALYSIS。
- JS/浏览器/源码是证据来源；游戏/Canvas 要使用 browser_capture 的 evaluate 能力操作状态。
- 不要重复相同无效调用；不要用“扫 20 个路径”代替分析。
- 不伪造 flag；不确定时写低 confidence。
可用工具：
%s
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
        # 不把 81 个工具的完整 JSON Schema 全塞进上下文；只给工具名+职责，
        # 参数从目标/假设推导，避免模型被工具目录淹没。
        desc = str(fn.get("description", ""))[:180]
        lines.append(f"- {name}: {desc}")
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
                 stop_event: asyncio.Event | None = None,
                 event_bus: Any = None) -> None:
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
        self._event_bus = event_bus
        self.tool_timeout_s = float(tool_timeout_s or 0)
        self.allowed_tools = tuple(allowed_tools)
        self.system = _SYSTEM % _schemas(self.allowed_tools)

    async def __call__(self, challenge: dict, attachments: list[dict]) -> dict:
        return await self.solve(challenge, attachments)

    async def solve(self, challenge: dict, attachments: list[dict]) -> dict:
        history: list[dict] = []
        analysis: dict[str, Any] = {"business_model": {}, "hypotheses": []}
        forced_observation = False
        auto_observation = False
        analysis_only = 0

        def emit(payload: dict) -> None:
            if self._event_bus is not None:
                try:
                    self._event_bus.emit(payload)
                except Exception:  # noqa: BLE001
                    pass

        for step in itertools.count():
            if self.max_steps is not None and step >= self.max_steps:
                return {"flag": "", "confidence": 0.0, "error": "max_steps"}
            if self._stop_event is not None and self._stop_event.is_set():
                return {"flag": "", "confidence": 0.0, "error": "user_stop",
                        "steps": step}
            emit({"type": "thinking", "agent": "exhaustive", "content":
                  f"第 {step + 1} 步：全工具 Agent 规划（历史 {len(history)} 条）"})
            payload = {
                "step": step + 1,
                "challenge": challenge,
                "attachments": attachments,
                "history": history[-6:],
                "must_tool": bool(history and history[-1].get("analysis")),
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
            if isinstance(decision.get("business_model"), dict):
                analysis["business_model"] = decision["business_model"]
            if isinstance(decision.get("hypotheses"), list):
                analysis["hypotheses"] = decision["hypotheses"]
            if decision.get("business_model") or decision.get("hypotheses"):
                emit({"type": "analysis", "agent": "exhaustive",
                      "content": (
                          f"业务模型={json.dumps(analysis['business_model'], ensure_ascii=False)[:600]}；"
                          f"假设数={len(analysis['hypotheses'])}"
                      ),
                      "business_model": analysis["business_model"],
                      "hypotheses": analysis["hypotheses"]})
            if decision.get("phase") == "analysis":
                analysis_only += 1
                history.append({"analysis": analysis})
                emit({"type": "thinking", "agent": "exhaustive",
                      "content": "已形成业务模型/假设；下一步必须选择工具验证，禁止继续只分析"})
                if payload.get("must_tool") and not forced_observation:
                    forced_observation = True
                    target = str(challenge.get("target_url") or "")
                    emit({"type": "thinking", "agent": "exhaustive",
                          "content": "模型未在分析后调用工具，强制真实浏览器采集一次作为证据"})
                    try:
                        capture = await self._tool(
                            "browser_capture",
                            {"url": target, "waitUntil": "networkidle",
                             "captureHar": True, "captureJs": True,
                             "captureScreenshot": False, "timeout": 45},
                            user_id=self.user_id, task_id=self.task_id,
                        )
                    except Exception as exc:  # noqa: BLE001
                        capture = {"error": f"{type(exc).__name__}: {exc}"}
                    history.append({"tool": "browser_capture", "result": _trim(capture)})
                    js_files = capture.get("jsFiles") if isinstance(capture, dict) else []
                    if isinstance(js_files, list):
                        history.append({"browser_js_files": js_files[:12]})
                        for js_url in js_files[:2]:
                            if not isinstance(js_url, str) or not js_url.startswith("http"):
                                continue
                            try:
                                js_result = await self._tool(
                                    "fetch_js_content", {"url": js_url},
                                    user_id=self.user_id, task_id=self.task_id,
                                )
                                history.append({"tool": "fetch_js_content",
                                                "url": js_url,
                                                "result": _trim(js_result)})
                                emit({"type": "thinking", "agent": "exhaustive",
                                      "content": f"已读取 JS 源码：{js_url}"})
                            except Exception as exc:  # noqa: BLE001
                                history.append({"tool": "fetch_js_content",
                                                "url": js_url,
                                                "error": f"{type(exc).__name__}: {exc}"})
                    emit({"type": "thinking", "agent": "exhaustive",
                          "content": f"强制浏览器/JS 采集完成：{str(capture)[:300]}"})
                    continue
                if analysis_only >= 3 and not auto_observation:
                    auto_observation = True
                    target = str(challenge.get("target_url") or "")
                    js_urls = re.findall(r"https?://[^\s\"']+\.js(?:\?[^\s\"']*)?",
                                         json.dumps(history, ensure_ascii=False))
                    js_url = next((u for u in js_urls if "Player.js" in u),
                                  js_urls[0] if js_urls else "")
                    auto_name = "fetch_js_content" if js_url else "http_request"
                    auto_args = ({"url": js_url} if js_url
                                 else {"method": "GET", "url": target})
                    emit({"type": "thinking", "agent": "exhaustive",
                          "content": f"模型未选择工具，按其 H1 自动执行 {auto_name} 作为证据"})
                    try:
                        auto_result = await self._tool(
                            auto_name, auto_args, user_id=self.user_id,
                            task_id=self.task_id,
                        )
                    except Exception as exc:  # noqa: BLE001
                        auto_result = {"error": f"{type(exc).__name__}: {exc}"}
                    history.append({"tool": auto_name, "args": auto_args,
                                    "result": _trim(auto_result)})
                    emit({"type": "thinking", "agent": "exhaustive",
                          "content": f"{auto_name} 返回 {str(auto_result)[:300]}"})
                    continue
                if analysis_only >= 3:
                    return {"flag": "", "confidence": 0.0, "error": "analysis_loop",
                            "analysis": analysis, "steps": step + 1}
                continue
            if decision.get("flag"):
                emit({"type": "objective_hit", "kind": "flag",
                      "value": str(decision["flag"]).strip()})
                return {
                    "flag": str(decision["flag"]).strip(),
                    "confidence": float(decision.get("confidence") or 0.0),
                    "steps": step + 1,
                    "analysis": analysis,
                }
            if decision.get("action") == "give_up" or decision.get("phase") == "give_up":
                emit({"type": "thinking", "agent": "exhaustive",
                      "content": f"Agent 主动放弃：{str(decision.get('reason') or '')[:200]}"})
                return {"flag": "", "confidence": 0.0,
                        "reason": str(decision.get("reason") or "")[:200],
                        "uncovered": decision.get("uncovered") or [],
                        "analysis": analysis}
            name = str(decision.get("tool") or "")
            if decision.get("phase") == "tool" and not decision.get("hypothesis_id"):
                emit({"type": "thinking", "agent": "exhaustive",
                      "content": "拒绝无假设的工具调用，要求先建立 hypothesis"})
                history.append({"error": "tool call without hypothesis_id"})
                continue
            if name not in self.allowed_tools:
                emit({"type": "thinking", "agent": "exhaustive",
                      "content": f"拒绝未授权工具：{name}"})
                history.append({"error": f"tool not allowed: {name}"})
                continue
            args = decision.get("args") if isinstance(decision.get("args"), dict) else {}
            emit({"type": "thinking", "agent": "exhaustive",
                  "content": f"调用 {name} {json.dumps(args, ensure_ascii=False)[:500]}"})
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
            if isinstance(result, dict) and result.get("pending_approval"):
                approval_id = str(result.get("pending_approval"))
                emit({"type": "approval_required", "agent": "exhaustive",
                      "approval_id": approval_id, "tool": name,
                      "content": f"工具 {name} 需要人工批准（approval_id={approval_id}）"})
                approved = await self._wait_for_approval(approval_id)
                if approved:
                    try:
                        from app.kernel.context import (
                            reset_approved_actions, reset_once_approvals,
                            set_approved_actions, set_once_approvals,
                        )
                        approved_token = set_approved_actions({name})
                        once_token = None
                        if str(approved.get("scope") or "once") != "task":
                            once_token = set_once_approvals({name: approval_id})
                        try:
                            result = await self._tool(
                                name, args, user_id=self.user_id,
                                task_id=self.task_id,
                            )
                        finally:
                            if once_token is not None:
                                reset_once_approvals(once_token)
                            reset_approved_actions(approved_token)
                        emit({"type": "approval_resolved", "agent": "exhaustive",
                              "approval_id": approval_id, "tool": name,
                              "content": f"审批 #{approval_id} 已通过，继续执行 {name}"})
                    except Exception as exc:  # noqa: BLE001
                        result = {"error": f"approval retry failed: {exc}"}
            history.append({"tool": name, "args": args, "result": _trim(result)})
            emit({"type": "thinking", "agent": "exhaustive",
                  "content": f"{name} 返回 {str(result)[:300]}"})
        return {"flag": "", "confidence": 0.0, "error": "max_steps"}

    async def _wait_for_approval(self, approval_id: str) -> dict | None:
        """等待人工审批；用户不点，任务就停在这里，而不是自己换方向或放弃。"""
        from app.engagement import get_approval
        while True:
            if self._stop_event is not None and self._stop_event.is_set():
                return None
            try:
                row = await get_approval(self.user_id, int(approval_id))
            except Exception:  # noqa: BLE001
                row = None
            status = str((row or {}).get("status") or "").lower()
            if status == "approved":
                return row
            if status in {"rejected", "denied", "expired", "cancelled", "canceled"}:
                return None
            await asyncio.sleep(2)


def _trim(value: Any, limit: int = 4000) -> Any:
    text = json.dumps(value, ensure_ascii=False, default=str)
    if len(text) <= limit:
        return value
    return {"_truncated": text[:limit]}
