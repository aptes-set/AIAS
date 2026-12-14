"""自定义工具与工具用量的 HTTP 入口（S8-08 接线，ARTEX A7 对等）。

六条路由都**真的穿过** ``app.runtime.tool_custom`` / ``app.runtime.tool_usage`` 的实现，
不是只 import 一层：

    GET    /custom-tools                 已注册的自定义工具（含启用状态与 kind）
    POST   /custom-tools                 注册/更新一条定义（校验失败按错误码映射 4xx）
    DELETE /custom-tools/{name}          注销（不存在 → 404，不静默成功）
    POST   /custom-tools/{name}/run      真跑一次并记一条用量
    GET    /tool-usage                   全工具汇总（调用/成功失败/耗时/最后使用）
    GET    /tool-usage/{name}            单工具 + 按任务聚合（分位耗时也在这里）

错误码 → HTTP 状态：这是路由层唯一的判断逻辑，规则集中在这里，别散到各 handler 里。
``run`` 走 ``run_custom_tool``，它**不抛**：超时/非零退出/参数不合法都是返回结构里的
``error_code``，路由只负责把它翻译成合适的状态码（超时 504、参数 422、未知 404），
这样调用方既能靠状态码分流，也能从 body 里拿到原始输出。

依赖注入：``configure(tool_store=..., usage_store=...)`` 换存储（测试/灰度）。
默认惰性建（``AIAS_CUSTOM_TOOL_DB`` / ``AIAS_TOOL_USAGE_DB`` 指定 SQLite 路径，
未指定则进程内存储）。
"""
from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.runtime.tool_custom import (
    CustomToolStore,
    configure as configure_custom_tools,
    get_custom_tool,
    get_store as get_custom_tool_store,
    list_custom_tools,
    register_custom_tool,
    run_custom_tool,
    unregister_custom_tool,
)
from app.runtime.tool_usage import (
    ToolUsageStore,
    configure as configure_usage,
    get_store as get_usage_store,
    tool_usage_record,
    tool_usage_stats,
)

router = APIRouter()

logger = logging.getLogger(__name__)

#: 注册失败里「定义写错了」的一类 → 422（客户端要改定义本身，重试没有用）。
_DEFINITION_ERROR_CODES = frozenset({
    "invalid_definition", "invalid_name", "invalid_kind", "invalid_exec",
    "invalid_schema", "invalid_risk", "interpreter_not_allowed",
})
#: 注册失败里「名字被占」的一类 → 409。
_CONFLICT_ERROR_CODES = frozenset({"name_conflict", "duplicate_tool"})
#: 运行失败 → 状态码映射（其余一律 200：工具跑完了，失败在 body 里）。
_RUN_STATUS = {
    "unknown_tool": 404,
    "tool_disabled": 409,
    "invalid_args": 422,
    "invalid_exec": 422,
    "interpreter_not_allowed": 422,
    "interpreter_not_found": 501,
    "timeout": 504,
}


def configure(*, tool_store: CustomToolStore | None = None,
              usage_store: ToolUsageStore | None = None) -> dict[str, Any]:
    """注入两套存储（任一为 ``None`` 时只换另一个）。"""
    replaced: dict[str, Any] = {}
    if tool_store is not None:
        replaced["tool_store"] = configure_custom_tools(store=tool_store)
    if usage_store is not None:
        replaced["usage_store"] = configure_usage(store=usage_store)
    return replaced


# --------------------------------------------------------------------- 请求模型

class CustomToolIn(BaseModel):
    """一条自定义工具定义。``exec`` 的结构随 ``kind`` 不同（command/script/http）。"""

    name: str = Field(..., description="小写字母开头，仅含小写字母/数字/下划线，2-48 字符")
    description: str = ""
    kind: str = Field(..., description="command / script / http")
    exec: dict[str, Any] = Field(default_factory=dict,
                                 description="command: {command:[argv], timeout_ms}; "
                                             "script: {code, interpreter}; "
                                             "http: {method, url, headers, body}")
    input_schema: dict[str, Any] = Field(default_factory=dict,
                                         description="参数 JSON Schema（http 必填）")
    enabled: bool = True
    risk: str = ""
    side_effects: str = ""
    requires_approval: bool | None = None
    timeout_ms: int | None = None
    replace: bool = Field(False, description="同名已存在时覆盖（默认拒绝）")


class RunIn(BaseModel):
    """``POST /custom-tools/{name}/run`` 的调用参数。"""

    args: dict[str, Any] = Field(default_factory=dict)
    task_id: str = Field("", description="记用量时的任务归属（可空）")
    record_usage: bool = Field(True, description="是否记一条用量（调试编辑器可关掉）")


def _fail(status: int, error_code: str, error: str) -> JSONResponse:
    return JSONResponse(status_code=status,
                        content={"ok": False, "error": error, "error_code": error_code})


# --------------------------------------------------------------------- 路由

@router.get("/custom-tools", tags=["custom-tools"], summary="自定义工具清单")
def list_tools(enabled_only: bool = Query(False, description="只看启用的工具")) -> dict[str, Any]:
    tools = list_custom_tools(enabled_only=enabled_only)
    return {
        "tools": [
            {
                "name": item.get("name"),
                "description": item.get("description"),
                "kind": item.get("kind"),
                "enabled": bool(item.get("enabled")),
                "risk": item.get("risk"),
                "requires_approval": bool(item.get("requires_approval")),
                "timeout_ms": item.get("timeout_ms"),
                "input_schema": item.get("input_schema") or {},
            }
            for item in tools
        ],
        "count": len(tools),
        "enabled": sum(1 for item in tools if item.get("enabled")),
    }


@router.post("/custom-tools", tags=["custom-tools"], summary="注册/更新一条自定义工具")
def create_tool(body: CustomToolIn):
    payload = body.model_dump(exclude_none=True)
    replace = bool(payload.pop("replace", False))
    outcome = register_custom_tool(payload, replace=replace)
    if not outcome.get("ok"):
        error_code = str(outcome.get("error_code") or "invalid_definition")
        error = str(outcome.get("error") or "注册失败")
        if error_code in _CONFLICT_ERROR_CODES:
            return _fail(409, error_code, error)
        if error_code in _DEFINITION_ERROR_CODES:
            return _fail(422, error_code, error)
        logger.warning("custom tool register failed: %s %s", error_code, error)
        return _fail(400, error_code, error)
    tool = outcome.get("tool") or {}
    return {
        "ok": True,
        "tool": {
            "name": tool.get("name"),
            "kind": tool.get("kind"),
            "enabled": bool(tool.get("enabled")),
            "risk": tool.get("risk"),
            "timeout_ms": tool.get("timeout_ms"),
        },
    }


@router.delete("/custom-tools/{name}", tags=["custom-tools"], summary="注销一条自定义工具")
def delete_tool(name: str):
    outcome = unregister_custom_tool(name)
    if not outcome.get("ok"):
        return _fail(404, str(outcome.get("error_code") or "unknown_tool"),
                     str(outcome.get("error") or "未注册"))
    return {"ok": True, "deleted": outcome.get("deleted")}


@router.post("/custom-tools/{name}/run", tags=["custom-tools"], summary="执行一次自定义工具")
def run_tool(name: str, body: RunIn | None = None):
    params = body or RunIn()
    if get_custom_tool(name) is None:
        return _fail(404, "unknown_tool", f"未注册的工具: {name}")
    result = run_custom_tool(name, params.args)
    # 用量记在「执行之后」：ARTEX 的 meteredTool 是在调用前记一行，
    # 但那里没有耗时；这里要分位耗时，只能在拿到 elapsed_ms 之后记。
    if params.record_usage:
        tool_usage_record(name, ok=bool(result.get("ok")),
                          elapsed_ms=float(result.get("elapsed_ms") or 0.0),
                          task_id=params.task_id,
                          error=str(result.get("error") or ""),
                          kind=str(result.get("kind") or ""))
    status = _RUN_STATUS.get(str(result.get("error_code") or ""), 200)
    return JSONResponse(status_code=status, content=result)


@router.get("/tool-usage", tags=["tool-usage"], summary="全工具用量汇总")
def usage_summary() -> dict[str, Any]:
    return tool_usage_stats()


@router.get("/tool-usage/{name}", tags=["tool-usage"],
            summary="单工具用量（累计与分位耗时、最后使用时间、按任务聚合）")
def usage_of_tool(name: str, task_limit: int = Query(20, ge=1, le=200)) -> dict[str, Any]:
    stats = tool_usage_stats(name, task_limit=task_limit)
    # 没调用过也返回 200 + found=false：把「没被用过」和「服务挂了」区分开，
    # 调用方不该用 404 去猜这两种截然不同的情况。
    return stats


__all__ = ["router", "configure", "CustomToolIn", "RunIn",
           "get_custom_tool_store", "get_usage_store"]
