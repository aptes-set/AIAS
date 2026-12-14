"""ARTEX A2 —— 会话线程与消息历史（对齐 ARTEX ``conversations.go``）。

本模块是**服务层**：路由（``app/routers/conversations_api.py``）只负责 HTTP 形状，
所有线程 / 消息 / 游标语义都在这里，测试可以直接驱动它。

## 实体

``ConversationMessage``：``seq``（会话内 1-based 单调，不因裁剪回退）、``role``
（``user`` / ``assistant`` / ``system`` / ``tool``）、``content``、``created_at``、
``metadata``（dict，用来记 provider / model / usage 这类附属信息）。

``Conversation``：``id``（uuid4 hex）、``agent_key``、``title``、``llm_profile_id``、
``created_at`` / ``updated_at``、``messages``。序列化分两档：列表页给 ``to_summary()``
（只带 ``message_count`` / ``running`` 这类轻字段），单条 GET 给 ``to_dict()``（带
``messages``）。

## 存储语义

* ``path=None`` = 纯进程内存储（测试 / 无盘环境），不落盘；
* 给 ``path`` = JSON 文件持久化。**所有写盘都走 :func:`atomic`**：同目录临时文件 →
  ``flush`` + ``fsync`` → ``os.replace``。``os.replace`` 在两个平台上都是"替换"而不是
  "先删后建"，所以任何时刻目标文件要么是旧版本、要么是新版本，不会是半截 JSON。
* **坏 JSON 不崩**：解析失败 / 结构不对时按空库启动，``logger.warning`` 留痕；下一次
  写操作会把坏文件覆盖掉（用户数据本来就不可读，留着也没意义）。
* 所有读写都在 ``RLock`` 下；临时文件名带 pid / 线程 id / uuid，多线程写同一 store
  不会互相踩临时文件。

## 上限（与 ARTEX 同名口径）

==============================  ==========================================
``MAX_CONVERSATION_AGENT_KEY``   ``agent_key`` 最长 120 字符（超出抛错）
``MAX_CONVERSATION_TITLE``       ``title`` 最长 200 字符（超出**按字符截断**）
``MAX_CONVERSATION_MESSAGE_CHARS`` 单条消息最长 64000 字符（超出抛错）
``MAX_CONVERSATION_REQUEST_BYTES`` 单请求 64 KiB（``ensure_request_bytes``）
``MAX_CONVERSATION_MESSAGES``    每会话最多 2000 条
==============================  ==========================================

条数上限采用**丢最旧**语义（聊天线程要的是最近上下文，不是历史归档）：超出时从头部
丢弃最旧消息，``seq`` 继续单调递增，已发给客户端的游标不会指到"另一条消息"。
``ConversationStore(max_messages=...)`` 可把上限调小（测试用）。

## 回答回合

:meth:`ConversationStore.answer_turn` 是"一次真实对话"的服务层入口：

1. 先 ``append_message(user)`` 并落盘——**用户说的话不能因为 LLM 挂了而丢**；
2. 取新消息之前的最近 ``history_limit`` 条作为 ``history``；
3. 调 ``app.services.chat.answer(content, history=..., provider=..., model=...)``
   （惰性 import；测试可注入 ``answer_fn``，签名一致，sync / async 都接受）；
4. 拿到回答后 ``append_message(assistant)``，把 provider / model / usage 等能拿到的
   字段写进 ``metadata``；
5. 第 3 步抛异常：user 消息保留、异常原样向上抛（路由映射 502），**绝不伪造
   assistant 消息**。

``running`` 由 store 在回合进行中标记，列表页据此给前端"正在生成"状态。

## 错误

:class:`ConversationError` 带稳定 ``code``；:class:`ConversationNotFound` 表示会话
不存在（路由 404）；:class:`ConversationAnswerError` 表示回答侧不可用（路由 502）。
"""

from __future__ import annotations

import inspect
import json
import logging
import os
import threading
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping, TextIO

logger = logging.getLogger(__name__)

# --------------------------------------------------------------------- 上限常量

#: 会话标题最长字符数（超出按字符截断，不抛错 —— 标题是展示字段）。
MAX_CONVERSATION_TITLE = 200

#: ``agent_key`` 最长字符数（超出抛 ``agent_key_too_long``）。
MAX_CONVERSATION_AGENT_KEY = 120

#: 单个 HTTP 请求体的字节上限（64 KiB）。服务层与路由共同把关。
MAX_CONVERSATION_REQUEST_BYTES = 64 << 10

#: 单条消息内容最长字符数（超出抛 ``message_too_large``）。
MAX_CONVERSATION_MESSAGE_CHARS = 64_000

#: 每个会话保留的消息条数上限（超出丢最旧，见模块 docstring）。
MAX_CONVERSATION_MESSAGES = 2_000

#: ``messages_since`` / 列表接口的默认与最大 ``limit``。
DEFAULT_MESSAGES_LIMIT = 100
MAX_MESSAGES_LIMIT = MAX_CONVERSATION_MESSAGES

#: 默认传给 LLM 的历史消息条数。
DEFAULT_HISTORY_LIMIT = 20

#: 空标题 / 空 agent_key 的兜底标题。
DEFAULT_CONVERSATION_TITLE = "新对话"

#: 合法消息角色（小写）。
CONVERSATION_ROLES = ("user", "assistant", "system", "tool")

#: 落盘格式版本号（以后加字段时迁移用）。
SCHEMA_VERSION = 1

#: ``update_conversation`` 的三态哨兵：缺省 = 不改；``None`` = 清除。
_UNSET = object()


# --------------------------------------------------------------------- 错误


class ConversationError(Exception):
    """会话层的参数 / 状态错误，``code`` 是稳定字符串（路由据此映射 HTTP）。"""

    code = "conversation_error"

    def __init__(self, message: str = "", *, code: str | None = None) -> None:
        super().__init__(message)
        if code:
            self.code = code


class ConversationNotFound(ConversationError):
    """会话不存在（含已被删除）。"""

    code = "conversation_not_found"


class ConversationAnswerError(ConversationError):
    """回答侧不可用：``answer_fn`` 返回空 / 形状不可识别。"""

    code = "answer_failed"


# --------------------------------------------------------------------- 时间与原子写


def _utc_now() -> str:
    """默认时钟：UTC ISO-8601（微秒精度，带 ``Z``），字典序即时间序。"""
    return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


@contextmanager
def atomic(path: str | os.PathLike[str], *, encoding: str = "utf-8") -> Iterator[TextIO]:
    """原子写文本文件：同目录临时文件 → ``flush`` + ``fsync`` → ``os.replace``。

    用法::

        with atomic(target) as handle:
            handle.write(payload)

    正常退出才替换目标文件；``with`` 块内抛异常时删掉临时文件、目标文件保持原样
    （包括"目标原本不存在"这一情形）。``fsync`` 不能省：``os.replace`` 只保证目录项
    换掉了，不保证内容已经落盘。
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(
        f".{target.name}.{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex[:8]}.tmp"
    )
    handle: TextIO | None = None
    try:
        handle = open(tmp, "w", encoding=encoding, newline="\n")
        yield handle
        handle.flush()
        os.fsync(handle.fileno())
        handle.close()
        handle = None
        os.replace(tmp, target)
        tmp = None  # type: ignore[assignment]  # 已被换走，finally 不必删
        _fsync_dir(target.parent)
    finally:
        if handle is not None:  # pragma: no cover - 只有 write 异常会走到
            try:
                handle.close()
            except OSError:  # pragma: no cover
                pass
        if tmp is not None:
            try:
                os.unlink(tmp)
            except OSError:  # pragma: no cover - 临时文件已不在
                pass


def _fsync_dir(directory: Path) -> None:
    """尽力 fsync 目录项（POSIX 才有意义；Windows 打开目录会失败，直接跳过）。"""
    try:
        fd = os.open(str(directory), os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:  # pragma: no cover - 某些文件系统不支持
        pass
    finally:
        os.close(fd)


# --------------------------------------------------------------------- 序列化小工具


def _json_safe(value: Any) -> Any:
    """能让 ``json.dumps`` 通过就原样返回，否则降级成 ``str``（metadata 永远可落盘）。"""
    try:
        json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError):
        return str(value)
    return value


def _coerce_metadata(metadata: Any) -> dict[str, Any]:
    if metadata is None:
        return {}
    if not isinstance(metadata, Mapping):
        raise ConversationError("metadata 必须是 dict", code="invalid_metadata")
    return {str(key): _json_safe(value) for key, value in metadata.items()}


def normalize_title(title: Any) -> str:
    """标题归一化：``None`` / 空白 → ``新对话``；超长按字符截断到 200。"""
    if title is None:
        return DEFAULT_CONVERSATION_TITLE
    if not isinstance(title, str):
        raise ConversationError("对话标题必须是字符串", code="invalid_title")
    text = title.strip()
    if not text:
        return DEFAULT_CONVERSATION_TITLE
    return text[:MAX_CONVERSATION_TITLE]


def normalize_agent_key(agent_key: Any) -> str:
    """``agent_key`` 归一化：非空、≤120 字符。"""
    if not isinstance(agent_key, str):
        raise ConversationError("agent_key 必须是字符串", code="invalid_agent_key")
    text = agent_key.strip()
    if not text:
        raise ConversationError("agent_key 不能为空", code="empty_agent_key")
    if len(text) > MAX_CONVERSATION_AGENT_KEY:
        raise ConversationError(
            f"agent_key 超过 {MAX_CONVERSATION_AGENT_KEY} 字符",
            code="agent_key_too_long",
        )
    return text


def normalize_role(role: Any) -> str:
    if not isinstance(role, str):
        raise ConversationError("role 必须是字符串", code="invalid_role")
    text = role.strip().lower()
    if text not in CONVERSATION_ROLES:
        raise ConversationError(
            f"未知角色 {role!r}，只接受 {CONVERSATION_ROLES}", code="invalid_role"
        )
    return text


def validate_content(content: Any) -> str:
    if not isinstance(content, str):
        raise ConversationError("content 必须是字符串", code="invalid_content")
    if not content.strip():
        raise ConversationError("content 不能为空", code="empty_message")
    if len(content) > MAX_CONVERSATION_MESSAGE_CHARS:
        raise ConversationError(
            f"消息超过 {MAX_CONVERSATION_MESSAGE_CHARS} 字符", code="message_too_large"
        )
    return content


def _coerce_profile_id(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConversationError("llm_profile_id 必须是整数或 null", code="invalid_llm_profile_id")
    if value < 0:
        raise ConversationError("llm_profile_id 不能为负", code="invalid_llm_profile_id")
    return value


def _coerce_since(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConversationError("since 必须是整数", code="invalid_since")
    if value < 0:
        raise ConversationError("since 不能为负", code="invalid_since")
    return value


def _coerce_limit(value: Any, *, default: int = DEFAULT_MESSAGES_LIMIT) -> int:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConversationError("limit 必须是整数", code="invalid_limit")
    if value < 1 or value > MAX_MESSAGES_LIMIT:
        raise ConversationError(
            f"limit 必须在 1..{MAX_MESSAGES_LIMIT}", code="invalid_limit"
        )
    return value


# --------------------------------------------------------------------- 请求体上限


def request_bytes(payload: Any) -> int:
    """估算一次请求的 UTF-8 字节数（bytes / str / 可 JSON 化对象三种形态）。"""
    if isinstance(payload, (bytes, bytearray)):
        return len(payload)
    if isinstance(payload, str):
        return len(payload.encode("utf-8"))
    try:
        text = json.dumps(payload, ensure_ascii=False, default=str)
    except (TypeError, ValueError):  # pragma: no cover - default=str 已兜底
        text = str(payload)
    return len(text.encode("utf-8"))


def ensure_request_bytes(
    payload: Any, *, limit: int = MAX_CONVERSATION_REQUEST_BYTES
) -> int:
    """请求体超过 ``limit``（默认 64 KiB）时抛 ``request_too_large``，返回实际字节数。"""
    size = request_bytes(payload)
    if size > limit:
        raise ConversationError(
            f"请求体 {size} 字节超过上限 {limit} 字节", code="request_too_large"
        )
    return size


# --------------------------------------------------------------------- 实体


@dataclass
class ConversationMessage:
    """一条会话消息。``seq`` 在会话内 1-based 单调递增。"""

    seq: int
    role: str
    content: str
    created_at: str
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "seq": self.seq,
            "role": self.role,
            "content": self.content,
            "created_at": self.created_at,
            "metadata": dict(self.metadata),
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "ConversationMessage":
        if not isinstance(payload, Mapping):
            raise ConversationError("消息必须是对象", code="invalid_message")
        try:
            seq = int(payload.get("seq", 0))
        except (TypeError, ValueError) as exc:
            raise ConversationError("消息 seq 非法", code="invalid_message") from exc
        created_at = str(payload.get("created_at") or "")
        metadata = payload.get("metadata") or {}
        if not isinstance(metadata, Mapping):
            metadata = {}
        return cls(
            seq=seq,
            role=normalize_role(payload.get("role", "")),
            content=str(payload.get("content") or ""),
            created_at=created_at or _utc_now(),
            metadata=_coerce_metadata(metadata),
        )


@dataclass
class Conversation:
    """一个会话线程；``messages`` 按 ``seq`` 升序。"""

    id: str
    agent_key: str
    title: str = DEFAULT_CONVERSATION_TITLE
    llm_profile_id: int | None = None
    created_at: str = ""
    updated_at: str = ""
    messages: list[ConversationMessage] = field(default_factory=list)

    # -- 派生属性 -----------------------------------------------------

    @property
    def message_count(self) -> int:
        return len(self.messages)

    @property
    def last_seq(self) -> int:
        return self.messages[-1].seq if self.messages else 0

    def next_seq(self) -> int:
        """下一条消息的 ``seq``（裁剪最旧消息不回退序号）。"""
        return self.last_seq + 1

    # -- 序列化 -------------------------------------------------------

    def to_summary(self, *, running: bool = False) -> dict[str, Any]:
        """列表页轻量形状：不带 ``messages``。"""
        return self.to_dict(include_messages=False, running=running)

    def to_dict(
        self, *, include_messages: bool = True, running: bool = False
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "id": self.id,
            "agent_key": self.agent_key,
            "title": self.title,
            "llm_profile_id": self.llm_profile_id,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "message_count": self.message_count,
            "running": bool(running),
        }
        if include_messages:
            payload["messages"] = [message.to_dict() for message in self.messages]
        return payload

    def copy_with_messages(self, messages: list[ConversationMessage]) -> "Conversation":
        """深拷贝一个会话（消息对象也不共享，外部改动不会污染 store）。"""
        return Conversation(
            id=self.id,
            agent_key=self.agent_key,
            title=self.title,
            llm_profile_id=self.llm_profile_id,
            created_at=self.created_at,
            updated_at=self.updated_at,
            messages=[ConversationMessage(**message.to_dict()) for message in messages],
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "Conversation":
        if not isinstance(payload, Mapping):
            raise ConversationError("会话必须是对象", code="invalid_conversation")
        conversation_id = str(payload.get("id") or "").strip()
        if not conversation_id:
            raise ConversationError("会话缺 id", code="invalid_conversation")
        raw_messages = payload.get("messages") or []
        if not isinstance(raw_messages, list):
            raw_messages = []
        messages: list[ConversationMessage] = []
        for item in raw_messages:
            try:
                messages.append(ConversationMessage.from_dict(item))
            except ConversationError as exc:  # 单条坏消息不拖垮整个文件
                logger.warning("会话 %s 的消息丢弃：%s", conversation_id, exc)
        messages.sort(key=lambda message: message.seq)
        created_at = str(payload.get("created_at") or "")
        updated_at = str(payload.get("updated_at") or "") or created_at
        return cls(
            id=conversation_id,
            agent_key=normalize_agent_key(payload.get("agent_key") or "unknown"),
            title=normalize_title(payload.get("title")),
            llm_profile_id=_coerce_profile_id(payload.get("llm_profile_id")),
            created_at=created_at or _utc_now(),
            updated_at=updated_at or created_at or _utc_now(),
            messages=messages,
        )


@dataclass
class TurnResult:
    """一次回答回合的结果（user 消息 + assistant 消息）。"""

    conversation_id: str
    user: ConversationMessage
    assistant: ConversationMessage

    def to_dict(self) -> dict[str, Any]:
        metadata = dict(self.assistant.metadata)
        return {
            "conversation_id": self.conversation_id,
            "answer": self.assistant.content,
            "provider": metadata.get("provider"),
            "model": metadata.get("model"),
            "usage": metadata.get("usage"),
            "user": self.user.to_dict(),
            "assistant": self.assistant.to_dict(),
        }


# --------------------------------------------------------------------- 默认回答器


def _default_answer_fn() -> Callable[..., Any]:
    """惰性取 ``app.services.chat.answer``（同一模块里 ``answer = chat`` 的别名）。

    惰性 import 是刻意的：路由层 import 本模块时不该把 LLM / provider 依赖一起拖起来，
    单测里注入 ``answer_fn`` 时也完全不会碰到这条路径。
    """
    from app.services import chat as chat_service  # noqa: PLC0415 - 刻意惰性

    fn = getattr(chat_service, "answer", None) or getattr(chat_service, "chat", None)
    if fn is None:  # pragma: no cover - app.services.chat 一定有 answer/chat
        raise ConversationAnswerError("app.services.chat 没有 answer/chat 可调用")
    return fn


def _normalize_answer_result(
    raw: Any, *, provider: str | None, model: str | None
) -> tuple[str, dict[str, Any]]:
    """把 ``answer_fn`` 的返回值归一成 ``(文本, assistant metadata)``。"""
    if raw is None:
        raise ConversationAnswerError("answer_fn 返回 None")

    metadata: dict[str, Any] = {}
    if provider:
        metadata["provider"] = provider
    if model:
        metadata["model"] = model

    text = ""
    if isinstance(raw, Mapping):
        answer_value: Any = raw.get("answer")
        if answer_value is None:
            for key in ("content", "text", "message"):
                if raw.get(key):
                    answer_value = raw[key]
                    break
        if answer_value is None:
            text = json.dumps(raw, ensure_ascii=False, default=str) if raw else ""
        elif isinstance(answer_value, (dict, list)):
            text = json.dumps(answer_value, ensure_ascii=False, default=str)
        else:
            text = str(answer_value)

        for key in ("provider", "model"):
            if raw.get(key):
                metadata[key] = str(raw[key])
        usage = raw.get("usage")
        if isinstance(usage, Mapping):
            metadata["usage"] = {str(k): _json_safe(v) for k, v in usage.items()}
        for key in ("sources", "citations", "fallback"):
            if key in raw:
                metadata[key] = _json_safe(raw[key])
    elif isinstance(raw, str):
        text = raw
    else:
        text = str(raw)

    if not text.strip():
        raise ConversationAnswerError("answer_fn 返回了空回答")
    return text, metadata


# --------------------------------------------------------------------- store


class ConversationStore:
    """会话线程存储（JSON 文件 / 进程内），线程安全。

    :param path: JSON 文件路径；``None`` = 纯进程内（不落盘）。
    :param clock: 时间源，返回字符串；默认 UTC ISO-8601。测试可注入假时钟。
    :param max_messages: 每会话消息上限，默认 :data:`MAX_CONVERSATION_MESSAGES`。
    """

    def __init__(
        self,
        path: str | Path | None = None,
        clock: Callable[[], str] | None = None,
        max_messages: int = MAX_CONVERSATION_MESSAGES,
    ) -> None:
        if isinstance(max_messages, bool) or not isinstance(max_messages, int):
            raise ConversationError("max_messages 必须是整数", code="invalid_max_messages")
        if max_messages < 1:
            raise ConversationError("max_messages 必须 ≥ 1", code="invalid_max_messages")
        self._path: Path | None = Path(path) if path is not None else None
        self._clock: Callable[[], str] = clock or _utc_now
        self._max_messages = max_messages
        self._lock = threading.RLock()
        self._conversations: dict[str, Conversation] = {}
        self._running: set[str] = set()
        self._load()

    # -- 基本属性 -----------------------------------------------------

    @property
    def path(self) -> Path | None:
        return self._path

    @property
    def max_messages(self) -> int:
        return self._max_messages

    def __len__(self) -> int:
        with self._lock:
            return len(self._conversations)

    def __contains__(self, conversation_id: object) -> bool:
        with self._lock:
            return isinstance(conversation_id, str) and conversation_id in self._conversations

    def is_running(self, conversation_id: str) -> bool:
        """该会话是否正在跑一个回答回合。"""
        with self._lock:
            return conversation_id in self._running

    # -- 持久化 -------------------------------------------------------

    def _snapshot_locked(self) -> dict[str, Any]:
        return {
            "schema_version": SCHEMA_VERSION,
            "conversations": [
                conversation.to_dict() for conversation in self._ordered_locked()
            ],
        }

    def snapshot(self) -> dict[str, Any]:
        """当前全量快照（调试 / 导入导出用）。"""
        with self._lock:
            return self._snapshot_locked()

    def _persist_locked(self) -> None:
        """把内存状态原子写到磁盘（``path=None`` 时什么都不做）。"""
        if self._path is None:
            return
        payload = json.dumps(
            self._snapshot_locked(), ensure_ascii=False, indent=2, sort_keys=True
        )
        with atomic(self._path) as handle:
            handle.write(payload)
            handle.write("\n")

    def _load(self) -> None:
        """启动加载：文件不存在 / 空 / 坏 JSON / 结构不对 → 空库 + warning。"""
        if self._path is None:
            return
        try:
            raw = self._path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return
        except OSError as exc:
            logger.warning("会话存储读取失败，按空库启动：%s", exc)
            return
        if not raw.strip():
            logger.warning("会话存储 %s 是空文件，按空库启动", self._path)
            return
        try:
            payload = json.loads(raw)
        except (json.JSONDecodeError, ValueError) as exc:
            logger.warning("会话存储 %s JSON 损坏，按空库启动：%s", self._path, exc)
            return
        items = payload.get("conversations") if isinstance(payload, Mapping) else None
        if not isinstance(items, list):
            logger.warning("会话存储 %s 结构不符合预期，按空库启动", self._path)
            return
        with self._lock:
            for item in items:
                try:
                    conversation = Conversation.from_dict(item)
                except (ConversationError, TypeError, ValueError) as exc:
                    logger.warning("会话存储 %s 跳过坏条目：%s", self._path, exc)
                    continue
                self._conversations[conversation.id] = conversation

    # -- 内部工具 -----------------------------------------------------

    def _now(self) -> str:
        return str(self._clock())

    def _ordered_locked(self) -> list[Conversation]:
        return sorted(
            self._conversations.values(),
            key=lambda item: (item.updated_at, item.created_at, item.id),
            reverse=True,
        )

    def _require_locked(self, conversation_id: Any) -> Conversation:
        if not isinstance(conversation_id, str) or not conversation_id.strip():
            raise ConversationNotFound("会话 id 不能为空")
        conversation = self._conversations.get(conversation_id)
        if conversation is None:
            raise ConversationNotFound(f"会话 {conversation_id} 不存在")
        return conversation

    # -- 会话 CRUD ----------------------------------------------------

    def create_conversation(
        self,
        agent_key: str,
        title: str = "",
        llm_profile_id: int | None = None,
    ) -> Conversation:
        """新建会话；``agent_key`` 必填、``title`` 空则用 ``新对话``。"""
        agent = normalize_agent_key(agent_key)
        normalized_title = normalize_title(title)
        profile_id = _coerce_profile_id(llm_profile_id)
        now = self._now()
        conversation = Conversation(
            id=uuid.uuid4().hex,
            agent_key=agent,
            title=normalized_title,
            llm_profile_id=profile_id,
            created_at=now,
            updated_at=now,
            messages=[],
        )
        with self._lock:
            self._conversations[conversation.id] = conversation
            self._persist_locked()
            return conversation.copy_with_messages(conversation.messages)

    def list_conversations(self, *, agent_key: str | None = None) -> list[Conversation]:
        """会话列表（``updated_at`` 倒序）；可选按 ``agent_key`` 过滤。"""
        with self._lock:
            conversations = self._ordered_locked()
            if agent_key is not None:
                wanted = agent_key.strip()
                conversations = [
                    item for item in conversations if item.agent_key == wanted
                ]
            return [
                item.copy_with_messages(item.messages) for item in conversations
            ]

    def list_summaries(self, *, agent_key: str | None = None) -> list[dict[str, Any]]:
        """列表页轻量形状（不带 messages，带 ``message_count`` / ``running``）。"""
        with self._lock:
            conversations = self._ordered_locked()
            if agent_key is not None:
                wanted = agent_key.strip()
                conversations = [
                    item for item in conversations if item.agent_key == wanted
                ]
            return [
                item.to_summary(running=item.id in self._running)
                for item in conversations
            ]

    def summary(self, conversation_id: str) -> dict[str, Any]:
        """单个会话的轻量形状（不存在抛 :class:`ConversationNotFound`）。"""
        with self._lock:
            conversation = self._require_locked(conversation_id)
            return conversation.to_summary(running=conversation.id in self._running)

    def get_conversation(self, conversation_id: str, since: int = 0) -> Conversation:
        """取会话（深拷贝）；``since > 0`` 时只返回 ``seq > since`` 的消息。"""
        start = _coerce_since(since)
        with self._lock:
            conversation = self._require_locked(conversation_id)
            messages = [
                message for message in conversation.messages if message.seq > start
            ]
            return conversation.copy_with_messages(messages)

    def update_conversation(
        self,
        conversation_id: str,
        title: str | None = None,
        llm_profile_id: int | None | object = _UNSET,
    ) -> Conversation:
        """改名 / 换 LLM profile。

        * ``title=None``（默认）不动；``title=""`` 归位成 ``新对话``；
        * ``llm_profile_id`` 三态：**缺省**不动、``None`` 清除、整数设置。
        """
        with self._lock:
            conversation = self._require_locked(conversation_id)
            changed = False
            if title is not None:
                normalized = normalize_title(title)
                if normalized != conversation.title:
                    conversation.title = normalized
                    changed = True
            if llm_profile_id is not _UNSET:
                profile_id = _coerce_profile_id(llm_profile_id)
                if profile_id != conversation.llm_profile_id:
                    conversation.llm_profile_id = profile_id
                    changed = True
            if changed:
                conversation.updated_at = self._now()
                self._persist_locked()
            return conversation.copy_with_messages(conversation.messages)

    def delete_conversation(self, conversation_id: str) -> bool:
        """删除会话；不存在抛 :class:`ConversationNotFound`。"""
        with self._lock:
            conversation = self._require_locked(conversation_id)
            del self._conversations[conversation.id]
            self._running.discard(conversation.id)
            self._persist_locked()
            return True

    # -- 消息 ---------------------------------------------------------

    def append_message(
        self,
        conversation_id: str,
        role: str,
        content: str,
        metadata: Mapping[str, Any] | None = None,
    ) -> ConversationMessage:
        """追加一条消息（``seq`` 单调 +1）；超过条数上限时丢最旧。"""
        normalized_role = normalize_role(role)
        text = validate_content(content)
        extra = _coerce_metadata(metadata)
        with self._lock:
            conversation = self._require_locked(conversation_id)
            message = ConversationMessage(
                seq=conversation.next_seq(),
                role=normalized_role,
                content=text,
                created_at=self._now(),
                metadata=extra,
            )
            conversation.messages.append(message)
            overflow = len(conversation.messages) - self._max_messages
            if overflow > 0:
                del conversation.messages[:overflow]
            conversation.updated_at = message.created_at
            self._persist_locked()
            return ConversationMessage(**message.to_dict())

    def messages_since(
        self,
        conversation_id: str,
        since: int = 0,
        limit: int = DEFAULT_MESSAGES_LIMIT,
    ) -> list[ConversationMessage]:
        """按 ``seq > since`` 取消息，最多 ``limit`` 条（按 seq 升序）。"""
        start = _coerce_since(since)
        count = _coerce_limit(limit)
        with self._lock:
            conversation = self._require_locked(conversation_id)
            rows = [message for message in conversation.messages if message.seq > start]
            return [ConversationMessage(**message.to_dict()) for message in rows[:count]]

    def message_count(self, conversation_id: str) -> int:
        """会话当前保存的消息条数（裁剪后口径）。"""
        with self._lock:
            return self._require_locked(conversation_id).message_count

    def _history_before(
        self, conversation_id: str, *, before_seq: int, limit: int
    ) -> list[dict[str, Any]]:
        with self._lock:
            conversation = self._require_locked(conversation_id)
            rows = [message for message in conversation.messages if message.seq < before_seq]
            rows = rows[-limit:] if limit > 0 else []
            return [
                {"seq": message.seq, "role": message.role, "content": message.content}
                for message in rows
            ]

    # -- 回答回合 -----------------------------------------------------

    async def answer_turn(
        self,
        conversation_id: str,
        content: str,
        *,
        answer_fn: Callable[..., Any] | None = None,
        history_limit: int = DEFAULT_HISTORY_LIMIT,
        provider: str | None = None,
        model: str | None = None,
    ) -> TurnResult:
        """跑一次真实问答回合：append(user) → answer_fn → append(assistant)。

        ``answer_fn`` 缺省时惰性取 ``app.services.chat.answer``；签名与它一致
        （``(content, *, history=..., provider=..., model=...)``），同步 / 异步都接受。

        ``answer_fn`` 抛异常时：user 消息已经落盘并保留，异常原样向上抛，不写 assistant。
        """
        if answer_fn is not None and not callable(answer_fn):
            raise ConversationError("answer_fn 必须可调用", code="invalid_answer_fn")
        if isinstance(history_limit, bool) or not isinstance(history_limit, int):
            raise ConversationError("history_limit 必须是整数", code="invalid_history_limit")
        if history_limit < 0:
            raise ConversationError("history_limit 不能为负", code="invalid_history_limit")

        provider_name = str(provider).strip() if provider else None
        model_name = str(model).strip() if model else None

        # 先确认会话存在，避免"会话不存在却留下一条消息"这种半截状态。
        with self._lock:
            self._require_locked(conversation_id)

        user_message = self.append_message(conversation_id, "user", content)
        history = self._history_before(
            conversation_id, before_seq=user_message.seq, limit=history_limit
        )
        fn = answer_fn if answer_fn is not None else _default_answer_fn()

        with self._lock:
            self._running.add(conversation_id)
        try:
            result = fn(
                user_message.content,
                history=history,
                provider=provider_name,
                model=model_name,
            )
            if inspect.isawaitable(result):
                result = await result
            text, metadata = _normalize_answer_result(
                result, provider=provider_name, model=model_name
            )
            assistant_message = self.append_message(
                conversation_id, "assistant", text, metadata
            )
        finally:
            with self._lock:
                self._running.discard(conversation_id)

        return TurnResult(
            conversation_id=conversation_id,
            user=user_message,
            assistant=assistant_message,
        )


__all__ = [
    "CONVERSATION_ROLES",
    "Conversation",
    "ConversationAnswerError",
    "ConversationError",
    "ConversationMessage",
    "ConversationNotFound",
    "ConversationStore",
    "DEFAULT_CONVERSATION_TITLE",
    "DEFAULT_HISTORY_LIMIT",
    "DEFAULT_MESSAGES_LIMIT",
    "MAX_CONVERSATION_AGENT_KEY",
    "MAX_CONVERSATION_MESSAGES",
    "MAX_CONVERSATION_MESSAGE_CHARS",
    "MAX_CONVERSATION_REQUEST_BYTES",
    "MAX_CONVERSATION_TITLE",
    "MAX_MESSAGES_LIMIT",
    "SCHEMA_VERSION",
    "TurnResult",
    "atomic",
    "ensure_request_bytes",
    "normalize_agent_key",
    "normalize_role",
    "normalize_title",
    "request_bytes",
    "validate_content",
]
