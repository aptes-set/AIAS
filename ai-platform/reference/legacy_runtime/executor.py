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
from typing import Any, Iterable, Mapping

from app.agent.manifest import manifest_for
from app.agent.observation import normalize
from app.kernel.context import current_extra
from app.kernel.invoke import invoke_tool
from app.kernel.types import InvocationContext

from reference.legacy_runtime import arg_hints; from reference.legacy_runtime import placeholder
from app.runtime.core_tools import CORE_TOOL_NAMES
from app.runtime.models import DecisionFrame, RoutedTool
from reference.legacy_runtime.schema import validate_args

logger = logging.getLogger(__name__)

@lru_cache(maxsize=1)
def core_tool_names() -> frozenset[str]:
    """Core (strict output schema) tools from the runtime-owned canonical set."""
    return CORE_TOOL_NAMES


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
        read_only: bool | None = None,
        extra: Mapping[str, Any] | None = None,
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

        ctx_extra: dict[str, Any] = {}
        try:
            ctx_extra.update(current_extra() or {})
        except Exception as exc:  # noqa: BLE001 - contextvar 读取失败不阻断执行
            logger.warning("kernel context extras unavailable: %s", exc)
        if read_only:
            ctx_extra["read_only"] = True
        if extra:
            ctx_extra.update(dict(extra))
        ctx = InvocationContext(
            user_id=self.user_id,
            task_id=frame.task_id,
            approved=approved or set(),
            phase="reasoning-runtime",
            extra=ctx_extra,
        )
        result = await invoke_tool(tool_name, args or {}, ctx)
        observation = normalize(tool_name, result)
        if isinstance(result, dict) and (result.get("blocked") or result.get("pending_approval")):
            # 策略链的拦截/挂起必须进入 observation 的可判定字段；只归一成
            # summary JSON 会被 _attempt_status 当成成功，进而把“没执行”记成证据。
            pending = result.get("pending_approval")
            rule = str(result.get("rule") or "")
            observation.update({
                "blocked": bool(result.get("blocked")),
                "pending_approval": str(pending) if pending else "",
                "rule": rule,
                "reason": str(result.get("reason") or ""),
                "ok": False,
                "error": (f"pending_approval: {rule}" if pending else f"blocked: {rule}"),
                "summary": str(result.get("reason") or observation.get("summary") or ""),
            })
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
