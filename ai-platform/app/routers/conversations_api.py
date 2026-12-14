"""会话线程的 HTTP 面（A2 接线，对齐 ARTEX ``conversations.go`` 的路由层）。

路由一览（前缀 ``/api/v1/conversations``）::

    GET    /api/v1/conversations                       会话列表（轻量：message_count/running）
    POST   /api/v1/conversations                       新建会话（201）
    GET    /api/v1/conversations/{id}?since=&limit=    单个会话 + messages
    PATCH  /api/v1/conversations/{id}                  改 title / llm_profile_id（三态）
    DELETE /api/v1/conversations/{id}                  删除
    GET    /api/v1/conversations/{id}/messages         消息增量（since 游标 + next_since）
    POST   /api/v1/conversations/{id}/messages         发消息：generate=true 走回答回合

``POST .../messages`` 的两条路径：

* ``generate=true``（默认）→ :meth:`ConversationStore.answer_turn`：先落 user 消息，
  再真调 ``app.services.chat.answer``，成功才落 assistant；LLM 失败 → user 消息保留 +
  502，绝不伪造回答。
* ``generate=false`` → 只 :meth:`ConversationStore.append_message` 落一条 user 消息。

## 错误形状

统一 ``detail={"code": ..., "message": ...}``，``code`` 来自
:mod:`app.conversations` 的稳定字符串：

* :class:`ConversationNotFound` → 404；
* 其它 :class:`ConversationError`（含 ``request_too_large`` / ``empty_message`` /
  ``message_too_large`` / ``invalid_*``）→ 400；
* 回答侧失败（``answer_failed`` 或 ``answer_fn`` 自己抛的异常）→ 502。

请求体上限 64 KiB 由 :func:`app.conversations.ensure_request_bytes` 在服务层把关
（整个 body 的 UTF-8 字节数），不依赖 Pydantic 的字符长度约束 —— 中文字符的字节数
是字符数的三倍，只数字符会漏。

## 依赖注入（测试 / 灰度）

``configure_store(store)`` / ``get_store()`` / ``reset_store()`` 换掉整个 store；
``configure_answer_fn(fn)`` / ``get_answer_fn()`` 只换 LLM 那一层（``None`` = 用真实
``app.services.chat.answer``）。默认 store 路径取 ``AIAS_CONVERSATIONS_PATH``，否则
``data/conversations.json``（目录不存在会自动建；文件不存在按空库启动）。
"""

from __future__ import annotations

import logging
import os
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from app.conversations import (
    DEFAULT_MESSAGES_LIMIT,
    MAX_CONVERSATION_MESSAGE_CHARS,
    MAX_CONVERSATION_REQUEST_BYTES,
    MAX_MESSAGES_LIMIT,
    ConversationAnswerError,
    ConversationError,
    ConversationNotFound,
    ConversationStore,
    ensure_request_bytes,
)

router = APIRouter(tags=["conversations"])
logger = logging.getLogger(__name__)

#: 路由常量（gate / 前端都按字面量核对，统一在这里定义）。
PREFIX = "/api/v1/conversations"
CONVERSATIONS_PATH = PREFIX
CONVERSATION_PATH = PREFIX + "/{conversation_id}"
#: 消息子路由后缀；完整路径由 ``MESSAGES_ROUTE`` 拼出来。
MESSAGES_PATH = "/{conversation_id}/messages"
MESSAGES_ROUTE = PREFIX + MESSAGES_PATH

#: 默认 store 路径的环境变量与文件相对路径（相对于 ai-platform 工作目录）。
ENV_CONVERSATIONS_PATH = "AIAS_CONVERSATIONS_PATH"
DEFAULT_CONVERSATIONS_PATH = os.path.join("data", "conversations.json")

_LOCK = threading.RLock()
_STORE: ConversationStore | None = None
_ANSWER_FN: Callable[..., Any] | None = None


# --------------------------------------------------------------------- 依赖注入


def default_store_path() -> str:
    """默认存储路径：``AIAS_CONVERSATIONS_PATH`` 优先，否则 ``data/conversations.json``。"""
    override = os.getenv(ENV_CONVERSATIONS_PATH, "").strip()
    return override or DEFAULT_CONVERSATIONS_PATH


def build_default_store(path: str | os.PathLike[str] | None = None) -> ConversationStore:
    """按默认路径建 store；路径不可用（权限 / 非法字符）时退化为进程内存储。"""
    target = path if path is not None else default_store_path()
    try:
        Path(target).expanduser().parent.mkdir(parents=True, exist_ok=True)
        return ConversationStore(Path(target))
    except (OSError, ValueError) as exc:
        logger.warning("会话存储不可用，退化为进程内存储：%s", exc)
        return ConversationStore(None)


def get_store() -> ConversationStore:
    """当前 store（惰性单例；默认 JSON 文件）。"""
    global _STORE
    with _LOCK:
        if _STORE is None:
            _STORE = build_default_store()
        return _STORE


def configure_store(store: ConversationStore | None) -> ConversationStore | None:
    """注入 / 重置 store（``None`` = 下次请求按默认路径重建）。"""
    global _STORE
    with _LOCK:
        _STORE = store
        return _STORE


def reset_store() -> None:
    """丢弃当前 store（测试收尾 / 热重载用）。"""
    configure_store(None)


def configure_answer_fn(fn: Callable[..., Any] | None) -> None:
    """注入回答函数（签名同 ``answer_turn(answer_fn=...)``；``None`` = 真实 chat.answer）。"""
    global _ANSWER_FN
    with _LOCK:
        _ANSWER_FN = fn


def get_answer_fn() -> Callable[..., Any] | None:
    with _LOCK:
        return _ANSWER_FN


# --------------------------------------------------------------------- 错误映射


def _http_error(exc: ConversationError) -> HTTPException:
    """``ConversationError`` → HTTP 异常（404 / 502 / 400 三档）。"""
    if isinstance(exc, ConversationNotFound):
        status_code = 404
    elif isinstance(exc, ConversationAnswerError):
        status_code = 502
    else:
        status_code = 400
    return HTTPException(
        status_code=status_code,
        detail={"code": exc.code, "message": str(exc)},
    )


@contextmanager
def _mapped_errors() -> Iterator[None]:
    """把 store 层异常统一翻译成 HTTP 异常。"""
    try:
        yield
    except ConversationNotFound as exc:
        raise _http_error(exc) from exc
    except ConversationAnswerError as exc:
        raise _http_error(exc) from exc
    except ConversationError as exc:
        raise _http_error(exc) from exc


def _guard_request_size(payload: Any) -> None:
    """请求体超 64 KiB 直接 400（``request_too_large``）。"""
    try:
        ensure_request_bytes(payload)
    except ConversationError as exc:
        raise _http_error(exc) from exc


# --------------------------------------------------------------------- 请求模型


class ConversationCreateRequest(BaseModel):
    agent_key: str = ""
    title: str = ""
    llm_profile_id: int | None = None


class ConversationUpdateRequest(BaseModel):
    """两个字段都是可选：**没出现的字段不动**，显式 ``null`` 各有语义。"""

    title: str | None = None
    llm_profile_id: int | None = None


class MessageSendRequest(BaseModel):
    content: str = ""
    generate: bool = True
    provider: str | None = None
    model: str | None = None


# --------------------------------------------------------------------- 会话


@router.get(CONVERSATIONS_PATH)
def list_conversations(
    agent_key: str | None = Query(default=None, description="按 agent_key 过滤"),
) -> dict[str, Any]:
    """会话列表（``updated_at`` 倒序）。列表页不带 messages，只给计数与 running。"""
    store = get_store()
    with _mapped_errors():
        summaries = store.list_summaries(agent_key=agent_key)
    return {"conversations": summaries}


@router.post(CONVERSATIONS_PATH, status_code=201)
def create_conversation(payload: ConversationCreateRequest) -> dict[str, Any]:
    """新建会话（``title`` 空 → ``新对话``）。"""
    _guard_request_size(payload.model_dump())
    store = get_store()
    with _mapped_errors():
        conversation = store.create_conversation(
            payload.agent_key,
            title=payload.title,
            llm_profile_id=payload.llm_profile_id,
        )
    return conversation.to_dict()


@router.get(CONVERSATION_PATH)
def get_conversation(
    conversation_id: str,
    since: int = Query(default=0, ge=0, description="只返回 seq > since 的消息"),
    limit: int = Query(
        default=DEFAULT_MESSAGES_LIMIT, ge=1, le=MAX_MESSAGES_LIMIT, description="本页消息条数"
    ),
) -> dict[str, Any]:
    """单个会话 + 一页 messages（带 ``next_since`` 游标）。"""
    store = get_store()
    with _mapped_errors():
        summary = store.summary(conversation_id)
        rows = store.messages_since(conversation_id, since=since, limit=limit)
    payload = dict(summary)
    payload["messages"] = [message.to_dict() for message in rows]
    payload["returned"] = len(rows)
    payload["next_since"] = rows[-1].seq if rows else since
    return payload


@router.patch(CONVERSATION_PATH)
def update_conversation(
    conversation_id: str, payload: ConversationUpdateRequest
) -> dict[str, Any]:
    """改名 / 换 ``llm_profile_id``。

    * ``title`` 缺省 → 不动；``null`` 或 ``""`` → 归位 ``新对话``；
    * ``llm_profile_id`` 缺省 → 不动；``null`` → 清除；整数 → 设置。
    """
    provided = payload.model_dump(exclude_unset=True)
    _guard_request_size(provided)
    store = get_store()
    kwargs: dict[str, Any] = {}
    if "title" in provided:
        value = provided["title"]
        kwargs["title"] = "" if value is None else value
    if "llm_profile_id" in provided:
        kwargs["llm_profile_id"] = provided["llm_profile_id"]
    with _mapped_errors():
        store.update_conversation(conversation_id, **kwargs)
        summary = store.summary(conversation_id)
    return summary


@router.delete(CONVERSATION_PATH)
def delete_conversation(conversation_id: str) -> dict[str, Any]:
    """删除会话（同时清掉 running 标记与消息）。"""
    store = get_store()
    with _mapped_errors():
        store.delete_conversation(conversation_id)
    return {"deleted": True, "id": conversation_id}


# --------------------------------------------------------------------- 消息


@router.get(MESSAGES_ROUTE)
def list_messages(
    conversation_id: str,
    since: int = Query(default=0, ge=0),
    limit: int = Query(default=DEFAULT_MESSAGES_LIMIT, ge=1, le=MAX_MESSAGES_LIMIT),
) -> dict[str, Any]:
    """增量拉消息：``{"messages": [...], "next_since": ...}``。"""
    store = get_store()
    with _mapped_errors():
        rows = store.messages_since(conversation_id, since=since, limit=limit)
        total = store.message_count(conversation_id)
    return {
        "conversation_id": conversation_id,
        "messages": [message.to_dict() for message in rows],
        "next_since": rows[-1].seq if rows else since,
        "message_count": total,
    }


@router.post(MESSAGES_ROUTE, status_code=201)
async def post_message(
    conversation_id: str, payload: MessageSendRequest
) -> dict[str, Any]:
    """发一条消息。

    ``generate=true``：:meth:`ConversationStore.answer_turn` 真跑一轮问答（LLM 故障
    → 502，user 消息保留）；``generate=false``：只落 user 消息。
    """
    _guard_request_size(
        {
            "content": payload.content,
            "provider": payload.provider,
            "model": payload.model,
            "generate": payload.generate,
        }
    )
    store = get_store()

    if not payload.generate:
        with _mapped_errors():
            message = store.append_message(conversation_id, "user", payload.content)
            summary = store.summary(conversation_id)
        return {
            "conversation_id": conversation_id,
            "generate": False,
            "message": message.to_dict(),
            "messages": [message.to_dict()],
            "message_count": summary["message_count"],
            "running": summary["running"],
        }

    try:
        turn = await store.answer_turn(
            conversation_id,
            payload.content,
            answer_fn=get_answer_fn(),
            provider=payload.provider,
            model=payload.model,
        )
    except ConversationNotFound as exc:
        raise _http_error(exc) from exc
    except ConversationAnswerError as exc:
        raise _http_error(exc) from exc
    except ConversationError as exc:
        raise _http_error(exc) from exc
    except Exception as exc:  # 回答侧任何失败都是上游不可用
        logger.warning("会话 %s 回答失败：%s: %s", conversation_id, type(exc).__name__, exc)
        raise HTTPException(
            status_code=502,
            detail={
                "code": "answer_failed",
                "message": f"{type(exc).__name__}: {exc}",
            },
        ) from exc

    data = turn.to_dict()
    with _mapped_errors():
        summary = store.summary(conversation_id)
    data["generate"] = True
    data["message_count"] = summary["message_count"]
    data["running"] = summary["running"]
    return data


__all__ = [
    "CONVERSATIONS_PATH",
    "CONVERSATION_PATH",
    "DEFAULT_CONVERSATIONS_PATH",
    "ENV_CONVERSATIONS_PATH",
    "MESSAGES_PATH",
    "MESSAGES_ROUTE",
    "PREFIX",
    "build_default_store",
    "configure_answer_fn",
    "configure_store",
    "default_store_path",
    "get_answer_fn",
    "get_store",
    "reset_store",
    "router",
]
