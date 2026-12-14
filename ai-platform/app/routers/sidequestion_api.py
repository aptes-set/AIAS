"""旁路提问的 HTTP 入口（S7-01 接线）。

三条路由都真的落在 ``SideQuestionManager`` 上：

    POST   /tasks/{task_id}/side-questions            提问（管理器切片+作答，答案只进旁路存）
    GET    /tasks/{task_id}/side-questions?asker=...  读回（按 asker 隔离导出）
    DELETE /tasks/{task_id}/side-questions?asker=...  清空旁路历史（主任务上下文不参与）

两条硬约束由管理器保证、这里只负责接线：

* ``answer_fn`` **必须注入**；生产缺省是"未配置回答器"的桩（返回一段说明，
  不抛异常），因此没有配模型时接口仍返回 200 + 明确回答，而不是 500。
* 主任务上下文只被读一次做切片；``bind_main_context`` 记录的是基线指纹，
  不持有 ctx 引用（``main_context_untouched`` 可复核）。

依赖注入：``configure(answer_fn=..., context_provider=..., per_task_quota=...)``；
``set_manager(task_id, manager)`` 直接换掉某个任务的管理器；``reset()`` 全清。
"""
from __future__ import annotations

import logging
import threading
from typing import Any, Callable

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.sidequestion.side_question import (
    AccessDeniedError,
    SideQuestionError,
    SideQuestionManager,
)

router = APIRouter()

logger = logging.getLogger(__name__)

#: 生产缺省回答器：不抛异常，返回一段明确说明（"没配模型"要能看懂）
UNCONFIGURED_ANSWER = "未配置回答器"
DEFAULT_PER_TASK_QUOTA = 8
DEFAULT_MAX_CONCURRENCY = 2


def default_answer_fn(prompt: str) -> tuple[str, int]:
    """缺省回答器：没有真模型时返回说明文本，token 记 0。"""
    return UNCONFIGURED_ANSWER, 0


def default_context_provider(task_id: str) -> dict[str, Any]:
    """缺省上下文：一个最小、可切片的只读切片（不假装有主任务上下文）。"""
    return {
        "summary": f"任务 {task_id}（未接入主上下文，旁路提问按空上下文作答）",
        "facts": [],
        "messages": [],
        "token_count": 0,
    }


# --------------------------------------------------------------------- 依赖注入
_LOCK = threading.RLock()
_MANAGERS: dict[str, SideQuestionManager] = {}
_CONFIG: dict[str, Any] = {
    "answer_fn": default_answer_fn,
    "context_provider": default_context_provider,
    "per_task_quota": DEFAULT_PER_TASK_QUOTA,
    "max_concurrency": DEFAULT_MAX_CONCURRENCY,
}


def configure(
    *,
    answer_fn: Callable[[str], tuple[str, int]] | None = None,
    context_provider: Callable[[str], Any] | None = None,
    per_task_quota: int | None = None,
    max_concurrency: int | None = None,
    reset: bool = True,
) -> None:
    """配置新管理器用的依赖。``reset=True`` 时把已建管理器一起丢掉。"""
    with _LOCK:
        if answer_fn is not None:
            _CONFIG["answer_fn"] = answer_fn
        if context_provider is not None:
            _CONFIG["context_provider"] = context_provider
        if per_task_quota is not None:
            _CONFIG["per_task_quota"] = int(per_task_quota)
        if max_concurrency is not None:
            _CONFIG["max_concurrency"] = int(max_concurrency)
        if reset:
            _MANAGERS.clear()


def set_manager(task_id: str, manager: SideQuestionManager) -> SideQuestionManager:
    """直接挂一个管理器（测试/灰度），并顺手绑定它的主上下文基线。"""
    task = _task_key(task_id)
    with _LOCK:
        _MANAGERS[task] = manager
    _bind(manager, task)
    return manager


def reset() -> None:
    """丢掉全部管理器（下一个请求重新惰性建）。"""
    with _LOCK:
        _MANAGERS.clear()


def _task_key(task_id: str) -> str:
    task = (task_id or "").strip()
    if not task:
        raise HTTPException(status_code=400, detail="task_id 不能为空")
    return task


def _bind(manager: SideQuestionManager, task_id: str) -> None:
    """绑定主上下文基线（只记录指纹）。没有 provider 就跳过。"""
    provider = _CONFIG.get("context_provider")
    if provider is None:
        return
    try:
        ctx = provider(task_id)
    except Exception:  # noqa: BLE001 - 取上下文失败不该打死旁路提问
        logger.exception("side question context_provider failed task=%s", task_id)
        return
    if ctx is None:
        return
    try:
        manager.bind_main_context(ctx)
    except SideQuestionError:
        logger.exception("bind_main_context failed task=%s", task_id)


def get_manager(task_id: str) -> SideQuestionManager:
    """取任务的管理器（惰性建 + 绑定主上下文基线）。"""
    task = _task_key(task_id)
    with _LOCK:
        manager = _MANAGERS.get(task)
        if manager is not None:
            return manager
        manager = SideQuestionManager(
            task_id=task,
            answer_fn=_CONFIG["answer_fn"],
            per_task_quota=int(_CONFIG["per_task_quota"]),
            max_concurrency=int(_CONFIG["max_concurrency"]),
        )
        _MANAGERS[task] = manager
    _bind(manager, task)
    return manager


# --------------------------------------------------------------------- 请求模型
class SideQuestionIn(BaseModel):
    """一次旁路提问。``asker`` 必填：答案只回给提问者。"""

    question: str = Field(..., min_length=1, max_length=4000)
    asker: str = Field(..., min_length=1, max_length=128)
    intent_id: str = ""
    include_history: bool = False
    history_limit: int = Field(5, ge=1, le=20)


# --------------------------------------------------------------------- 路由
@router.post(
    "/tasks/{task_id}/side-questions",
    tags=["sidequestion"],
    summary="提一个旁路问题（独立上下文，答案不写回主任务）",
    responses={
        400: {"description": "task_id/asker/question 缺失"},
        422: {"description": "载荷非法"},
    },
)
def ask_side_question(task_id: str, body: SideQuestionIn) -> dict[str, Any]:
    manager = get_manager(task_id)
    try:
        sq = manager.ask(
            body.question,
            body.asker,
            lambda: _CONFIG["context_provider"](manager.task_id),
            intent_id=body.intent_id or None,
            include_history=body.include_history,
            history_limit=body.history_limit,
        )
    except AccessDeniedError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except SideQuestionError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"question": sq.as_dict(), "stats": manager.stats()}


@router.get(
    "/tasks/{task_id}/side-questions",
    tags=["sidequestion"],
    summary="读回某个提问者的旁路问答（互相不可见）",
    responses={403: {"description": "越权读取他人的提问"}},
)
def list_side_questions(
    task_id: str,
    asker: str = Query(..., min_length=1, description="只返回该提问者的问答"),
    states: str = Query("answered", description="逗号分隔：answered/rejected/failed/queued"),
) -> dict[str, Any]:
    manager = get_manager(task_id)
    wanted = tuple(part.strip() for part in states.split(",") if part.strip()) or None
    try:
        items = manager.export_for_asker(asker, states=wanted)
    except AccessDeniedError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return {
        "task_id": manager.task_id,
        "asker": asker,
        "questions": items,
        "count": len(items),
        "stats": manager.stats(),
    }


@router.delete(
    "/tasks/{task_id}/side-questions",
    tags=["sidequestion"],
    summary="清空旁路历史（可按 asker 限定）",
)
def delete_side_questions(
    task_id: str,
    asker: str | None = Query(None, description="只删该提问者的记录；缺省删全部"),
) -> dict[str, Any]:
    manager = get_manager(task_id)
    removed = manager.delete_history(asker=asker)
    return {
        "task_id": manager.task_id,
        "asker": asker or "",
        "removed": removed,
        "remaining": len(manager),
        "stats": manager.stats(),
    }
