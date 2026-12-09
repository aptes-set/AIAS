"""Executor: only routed tools, only validated arguments, normalized output.

Output schema handling is tiered (P3-02): a core tool is strict - a schema
violation makes the observation fail and is never treated as evidence - while a
non-core tool keeps its result but records an explicit warning so the contract
can be tightened later without losing the step.

PH-01..PH-04：``compile_args`` 之后、``invoke_tool`` 之前，``args`` 里的
``{{stepN.field}}`` / ``{{session.cookie}}`` / ``{{last.url}}`` 在这里被替换成
前序步骤的真实产出（唯一注入口，见 ``runtime/placeholder.py``）。解析失败
返回 ``error=placeholder_undefined`` + ``available``，绝不静默替换为空串。
解析成功时把记录挂到 ``observation["placeholders_resolved"]``——``compiled_args``
事件由 service 写，这里只负责把事实交给它。
"""
from __future__ import annotations

import logging
from functools import lru_cache
from typing import Any, Iterable

from app.agent.manifest import manifest_for
from app.agent.observation import normalize
from app.kernel.invoke import invoke_tool
from app.kernel.types import InvocationContext

from . import arg_hints, placeholder
from .models import DecisionFrame, RoutedTool
from .schema import validate_args

logger = logging.getLogger(__name__)

# Mirror of app.agent.planner.CORE_TOOL_NAMES; planner.py is read-only, so the
# set is imported lazily and this copy is only the fallback for broken imports.
_RUNTIME_CORE_TOOL_NAMES: frozenset[str] = frozenset({
    "tool_search", "browser_capture", "crawl_website", "fetch_js_content",
    "http_request", "execute_code", "decode_js_strings", "decode_base64",
    "analyze_js", "analyze_crypto", "analyze_dataflow", "analyze_dev_mindset",
    "analyze_psychology", "evidence_get", "search_knowledge",
    "cve_search", "cve_get", "cpe_search", "kev_lookup", "epss_lookup",
    "web_search", "advisory_search", "exploit_search", "community_search",
    "tree_update",
    "attack_chain_build", "finding_create",
    "session_create", "session_switch", "mutate_compare",
    "ctf_login", "ctf_list_challenges", "ctf_download_attachment",
    "ctf_submit_flag", "ctf_dasctf_submit",
})


@lru_cache(maxsize=1)
def core_tool_names() -> frozenset[str]:
    """Core (strict output schema) tools, sourced from the agent planner."""
    try:
        from app.agent.planner import CORE_TOOL_NAMES

        names = frozenset(str(name) for name in CORE_TOOL_NAMES)
        return names or _RUNTIME_CORE_TOOL_NAMES
    except Exception as exc:  # planner import must never break the runtime
        logger.warning("core tool names fallback used: %s", exc)
        return _RUNTIME_CORE_TOOL_NAMES


def is_core_tool(name: str) -> bool:
    return name in core_tool_names()


class Executor:
    def __init__(
        self,
        *,
        user_id: int = 0,
        history: Iterable[dict[str, Any]] | None = None,
        session: dict[str, Any] | None = None,
        placeholder_max_depth: int = placeholder.DEFAULT_MAX_DEPTH,
    ):
        self.user_id = user_id
        # 前序 observation（旧→新）与当前会话：占位符解析的唯一输入。
        # service 可以不传（老调用方零改动），也可以每步用 execute(history=...)
        # 覆盖；两条路都走同一个解析器。
        self.history = list(history or [])
        self.session = session
        self.placeholder_max_depth = int(placeholder_max_depth or placeholder.DEFAULT_MAX_DEPTH)

    async def execute(
        self,
        frame: DecisionFrame,
        routed: list[RoutedTool],
        tool_name: str,
        args: dict[str, Any] | None = None,
        *,
        approved: set[str] | None = None,
        available: dict[str, Any] | None = None,
        history: Iterable[dict[str, Any]] | None = None,
        session: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        names = {item.name for item in routed}
        if tool_name not in names:
            raise ValueError(f"tool {tool_name!r} is not in the routed top-k set")

        steps = list(history) if history is not None else list(self.history)
        current_session = session if session is not None else self.session
        resolved_args, resolutions, ph_error = placeholder.resolve_or_error(
            args or {},
            history=steps,
            session=current_session,
            max_depth=self.placeholder_max_depth,
        )
        if ph_error is not None:
            return {
                "tool": tool_name,
                "evidence_ids": [],
                "artifacts": [],
                "data": {},
                "validation_errors": [],
                "frame_id": frame.frame_id,
                "hypothesis_id": frame.current_hypothesis,
                "placeholders_resolved": [],
                **ph_error.payload(),
            }
        args = resolved_args if resolved_args is not None else (args or {})

        manifest = manifest_for(tool_name) or {}
        errors = validate_args(manifest.get("input_schema"), args or {})
        if errors:
            # 1B（任务书 ⑤a）：参数缺失必须告诉模型"该填什么"+"上一步哪些值可复用"，
            # 否则它会用同一个 {} 反复砸（实测 10~29 次）。
            payload = arg_hints.invalid_args_payload(
                tool_name, manifest.get("input_schema"), errors, available)
            return {
                "tool": tool_name,
                "summary": payload["summary"],
                "evidence_ids": [],
                "artifacts": [],
                "data": {},
                "validation_errors": errors[:20],
                "frame_id": frame.frame_id,
                "hypothesis_id": frame.current_hypothesis,
                **{k: payload[k] for k in
                   ("ok", "error", "hint", "available", "example", "required", "optional")},
            }

        ctx = InvocationContext(
            user_id=self.user_id,
            task_id=frame.task_id,
            approved=approved or set(),
            phase="reasoning-runtime",
        )
        result = await invoke_tool(tool_name, args or {}, ctx)
        observation = normalize(tool_name, result)
        manifest = manifest_for(tool_name) or {}
        output_errors = validate_args(manifest.get("output_schema"), observation)
        strict = is_core_tool(tool_name)
        observation["output_schema_ok"] = not output_errors
        observation["output_schema_strict"] = strict
        if output_errors:
            observation["output_validation_errors"] = output_errors[:20]
            if strict:
                observation["ok"] = False
                observation["error"] = "output_schema_invalid"
            else:
                # Non-core tools keep their result and surface a warn (P3-02).
                observation["output_schema_warn"] = output_errors[:20]
                logger.warning(
                    "output schema warn (non-core tool %s): %s",
                    tool_name,
                    "; ".join(output_errors[:4]),
                )
        observation["frame_id"] = frame.frame_id
        observation["hypothesis_id"] = frame.current_hypothesis
        observation["routed_rank"] = next(
            (index + 1 for index, item in enumerate(routed) if item.name == tool_name), None
        )
        # PH-03：替换记录必须能被 service 读到（它写 compiled_args 事件）。
        # 没有占位符时不写这个键——老事件形状保持不变。
        if resolutions:
            observation["placeholders_resolved"] = resolutions
        return observation
