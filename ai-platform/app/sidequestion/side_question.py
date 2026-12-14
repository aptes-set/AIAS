"""S7-01 旁路提问（side question）：主任务执行中回答旁路问题，主上下文零污染。

设计要点（对齐 ``docs/PROMPT-FINAL-2026-12-14.md`` §8 与 ARTEX ``sidequestion/``）:

1. **隔离上下文（isolated context）**：``SideQuestionManager.ask()`` 只通过注入的
   ``context_provider`` 对主任务做**一次**只读读取，随后 ``slice_context`` 把主上下文
   压成「摘要 + 事实切片」，再 ``copy.deepcopy`` 成全新对象。管理器**不保存**
   provider、不保存主上下文对象，也不保留任何指向主消息容器的强引用——所以主任务的
   token 预算和消息序列都不会因为旁路提问发生任何变化。
   生产上必须开独立快照（fresh context）：主任务只出借一段摘要/事实切片，
   旁路提问在自己的上下文里完成推理，答案不回灌。
2. **旁路存**：回答只写入 ``SideStore``，按 asker 分区；``export_for_asker`` 严格按
   asker 过滤，两个提问者互相不可见（``get(qid, asker=...)`` 越权直接抛
   ``AccessDeniedError``）。
3. **硬保证**：``main_context_untouched(ctx)`` 对比绑定时的上下文指纹（消息数 / 内容
   摘要 / token 计数 / 消息对象 id / 消息列表对象 id）；``assert_isolated(ctx)`` 额外
   检查快照与主上下文**零对象共享**，以及任何回答文本都没有出现在主上下文中。
4. **配额与并发**：每任务配额 + 并发上限；超限拒绝并给出可读理由
   （``quota_exceeded`` / ``concurrency_limit``），拒绝本身也不触碰主任务。
5. **绝不真实调用 LLM**：``answer_fn(prompt) -> (text, tokens)`` 一律注入，
   缺省缺失时构造阶段即报错，不做任何网络回退。
"""
from __future__ import annotations

import copy
import hashlib
import json
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable, Sequence

# ---------------------------------------------------------------- 常量

STATE_QUEUED = "queued"
STATE_ANSWERED = "answered"
STATE_REJECTED = "rejected"
STATE_FAILED = "failed"

DEFAULT_PER_TASK_QUOTA = 8
DEFAULT_MAX_CONCURRENCY = 2
DEFAULT_QUEUE_TIMEOUT = 5.0
SNAPSHOT_MAX_MESSAGES = 4
SNAPSHOT_MAX_CHARS = 800
AUDIT_MAXLEN = 200

_UNSET = object()
_ATOMS = (str, bytes, int, float, bool, type(None))


# ---------------------------------------------------------------- 异常

class SideQuestionError(RuntimeError):
    """旁路提问的基础异常。"""


class IsolationBreachError(SideQuestionError):
    """快照与主上下文发生了对象共享，或答案出现在主上下文中。"""


class MainContextLeakError(SideQuestionError):
    """主上下文的指纹与绑定基线不一致（说明被改动了）。"""


class QuotaExceededError(SideQuestionError):
    """每任务旁路配额用尽（``ask`` 内部改用 rejected 记录，不抛此异常）。"""


class AccessDeniedError(SideQuestionError):
    """跨 asker 读取旁路历史。"""


# ---------------------------------------------------------------- 小工具

def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()


def estimate_tokens(text: str) -> int:
    """粗略 token 估算，仅用于「旁路侧」记账，绝不写回主任务。"""
    if not text:
        return 0
    return max(1, len(text) // 4)


def _new_id() -> str:
    return f"sq-{uuid.uuid4().hex[:12]}"


def _message_text(message: Any) -> str:
    """把任意形态的一条上下文单元拍平成 ``role:content`` 文本。

    兼容三种载体：``{"role","content"}`` 消息、``{"step","action","reason"}`` 形式的
    决策/证据条目（生产 ``TaskContext.recent_decisions``）、以及带同名属性的对象。
    """
    role: Any = ""
    content: Any = message
    if isinstance(message, dict):
        role = message.get("role", "")
        if "content" in message:
            content = message["content"]
        elif "text" in message:
            content = message["text"]
        elif "body" in message:
            content = message["body"]
        else:
            content = {k: v for k, v in message.items() if k != "role"}
    elif isinstance(message, (list, tuple)) and len(message) == 2:
        role, content = message
    elif hasattr(message, "content") or hasattr(message, "role"):
        role = getattr(message, "role", "")
        content = getattr(message, "content", "")
    if not isinstance(content, str):
        content = json.dumps(content, ensure_ascii=False, sort_keys=True, default=str)
    return f"{role}:{content}" if role else content


def _fact_text(fact: Any) -> str:
    if isinstance(fact, str):
        return fact
    if isinstance(fact, dict):
        for key in ("text", "fact", "claim", "value", "note", "summary"):
            if isinstance(fact.get(key), str):
                return fact[key]
        return json.dumps(fact, ensure_ascii=False, sort_keys=True, default=str)
    return str(fact)


def _raw_messages(ctx: Any) -> Any:
    messages = getattr(ctx, "messages", None)
    if messages is None:
        messages = getattr(ctx, "history", None)
    if messages is None and isinstance(ctx, dict):
        messages = ctx.get("messages", ctx.get("history"))
    return messages


# 生产形态 ``app.runtime.models.TaskContext`` 没有 messages：它的「上下文流」是
# 最近决策 / 证据摘要 / 已穷尽摘要 / 前沿节点，同样必须可切片、可指纹、可验零污染。
_UNIT_FIELDS = ("recent_decisions", "evidence_digest", "exhausted_summary", "frontier")


def _field_of(ctx: Any, name: str) -> Any:
    value = getattr(ctx, name, _UNSET)
    if value is not _UNSET:
        return value
    if isinstance(ctx, dict):
        return ctx.get(name)
    return None


def _unit_stream(ctx: Any) -> tuple[Any, list[Any]]:
    """返回（承载容器, 单元列表）：消息优先，其次 TaskContext 的决策/证据流。"""
    raw = _raw_messages(ctx)
    if raw:
        return raw, list(raw)
    for name in _UNIT_FIELDS:
        raw = _field_of(ctx, name)
        if raw:
            return raw, list(raw)
    return None, []


def messages_of(ctx: Any) -> list[Any]:
    """上下文单元列表：messages/history，或 TaskContext 的决策/证据流。"""
    return _unit_stream(ctx)[1]


def tokens_of(ctx: Any) -> Any:
    """token 计数：优先显式字段，其次 budget / projection 里的记账。"""
    for name in ("token_count", "tokens", "total_tokens", "used_tokens"):
        value = _field_of(ctx, name)
        if value is not None:
            return value
    for holder in ("budget", "projection"):
        bucket = _field_of(ctx, holder)
        if not isinstance(bucket, dict):
            continue
        for key in ("tokens_spent", "token_spent", "tokens_used", "used_tokens", "tokens"):
            value = bucket.get(key)
            if isinstance(value, int):
                return value
        inner = bucket.get("budget")
        if isinstance(inner, dict):
            for key in ("tokens_spent", "used_tokens", "tokens"):
                value = inner.get(key)
                if isinstance(value, int):
                    return value
    return None


def context_fingerprint(ctx: Any) -> dict[str, Any]:
    """主上下文指纹：单元数 / 内容摘要 / token 计数 / 对象 id。

    指纹本身**只保存标量**（int / str / tuple[int]），不含任何对象引用，
    因此把它存在管理器里不会延长主上下文的生命周期。
    """
    raw, units = _unit_stream(ctx)
    texts = [_message_text(unit) for unit in units]
    return {
        "count": len(units),
        "digest": sha256_hex("\x1f".join(texts)),
        "tokens": tokens_of(ctx),
        "list_id": id(raw) if raw is not None else 0,
        "ids": tuple(id(unit) for unit in units),
    }


def _collect_container_ids(obj: Any, *, limit: int = 5000) -> set[int]:
    """收集对象图里**可变容器/实例**的 id；字符串等原子对象不参与比对。"""
    seen: set[int] = set()
    stack: list[Any] = [obj]
    while stack and len(seen) < limit:
        cur = stack.pop()
        if isinstance(cur, _ATOMS):
            continue
        if id(cur) in seen:
            continue
        seen.add(id(cur))
        if isinstance(cur, dict):
            for key, value in cur.items():
                stack.append(key)
                stack.append(value)
        elif isinstance(cur, (list, tuple, set, frozenset)):
            stack.extend(cur)
        else:
            slots = getattr(cur, "__dict__", None)
            if isinstance(slots, dict):
                stack.append(slots)
    return seen


# ---------------------------------------------------------------- 上下文切片

def slice_context(
    source: Any,
    *,
    max_messages: int = SNAPSHOT_MAX_MESSAGES,
    max_chars: int = SNAPSHOT_MAX_CHARS,
) -> dict[str, Any]:
    """从主任务上下文里取一份「摘要 + 事实切片」。

    只读、只产出**纯数据**（str / int），不含任何源对象引用；
    调用方随后必须 ``deepcopy`` 并核验零共享（见 ``_isolated_snapshot``）。
    """
    units = messages_of(source)
    excerpt_parts: list[str] = []
    for unit in units[-max_messages:]:
        text = _message_text(unit)
        if len(text) > max_chars:
            text = text[:max_chars] + "…"
        excerpt_parts.append(text)
    excerpt = "\n".join(excerpt_parts)

    head = _field_of(source, "summary") or ""
    if not isinstance(head, str):
        head = _fact_text(head)
    if not head:
        # 生产 ``TaskContext`` 没有 summary：退回 user_intent / target 做切片抬头。
        for name in ("user_intent", "target"):
            candidate = _field_of(source, name) or ""
            if candidate:
                head = candidate if isinstance(candidate, str) else _fact_text(candidate)
                break
    facts_raw = (
        _field_of(source, "facts")
        or _field_of(source, "findings")
        or _field_of(source, "notes")
        or []
    )
    if isinstance(facts_raw, str):
        facts_raw = [facts_raw]
    facts = [_fact_text(fact)[:max_chars] for fact in (facts_raw or [])]

    fingerprint = context_fingerprint(source)
    body = "\n".join(part for part in (head, excerpt) if part)
    return {
        "kind": "side-snapshot",
        "summary": body[: max_chars * max(1, max_messages)],
        "facts": facts,
        "message_count": fingerprint["count"],
        "source_tokens": fingerprint["tokens"],
        "source_digest": fingerprint["digest"],
        "snapshot_tokens": estimate_tokens(body + "".join(facts)),
    }


def build_side_prompt(question: str, snapshot: dict[str, Any], *, asker: str = "",
                      history: Sequence[dict[str, Any]] | None = None) -> str:
    """把切片、可选的同提问者旁路历史与问题拼成旁路提示词。

    历史只来自 ``SideStore`` 中同一 asker 已回答的旁路问题（不触碰主上下文）；
    调用方需显式传 ``history``（A8-02 由 ``include_history`` 开关控制）。
    """
    facts = snapshot.get("facts") or []
    lines = [
        "# 旁路提问（独立上下文，答案只回给提问者，不写回主任务）",
        f"提问者: {asker or 'unknown'}",
        "",
        "## 主任务事实切片",
        snapshot.get("summary", "") or "(无摘要)",
    ]
    if facts:
        lines.append("## 已知事实")
        lines.extend(f"- {fact}" for fact in facts)
    if history:
        lines.append("## 旁路历史（同一提问者的先前旁路问答，仅供延续，不是主任务事实）")
        for item in history:
            q = str(item.get("question") or "")[:500]
            a = str(item.get("answer") or "")[:800]
            lines.extend([f"Q: {q}", f"A: {a}"])
    lines.extend(["", "## 问题", question, "", "## 回答"])
    return "\n".join(lines)


# ---------------------------------------------------------------- 数据模型

@dataclass
class SideQuestion:
    """一条旁路提问的完整记录（答案只存在于旁路存）。"""

    id: str
    task_id: str
    intent_id: str = ""
    asker: str = ""
    question: str = ""
    answer: str | None = None
    created_at: float = 0.0
    tokens: int = 0
    state: str = STATE_QUEUED
    answered_at: float | None = None
    reason: str = ""
    error: str = ""
    context: dict[str, Any] = field(default_factory=dict, repr=False)
    context_digest: str = ""
    prompt_digest: str = ""
    answer_digest: str = ""

    def __post_init__(self) -> None:
        if not self.created_at:
            self.created_at = time.time()

    @property
    def answered(self) -> bool:
        return self.state == STATE_ANSWERED and self.answer is not None

    def as_dict(self, *, include_context: bool = False) -> dict[str, Any]:
        out: dict[str, Any] = {
            "id": self.id,
            "task_id": self.task_id,
            "intent_id": self.intent_id,
            "asker": self.asker,
            "question": self.question,
            "answer": self.answer,
            "created_at": self.created_at,
            "answered_at": self.answered_at,
            "tokens": self.tokens,
            "state": self.state,
            "reason": self.reason,
            "error": self.error,
            "context_digest": self.context_digest,
            "prompt_digest": self.prompt_digest,
            "answer_digest": self.answer_digest,
        }
        if include_context:
            out["context"] = self.context
        return out


# ---------------------------------------------------------------- 旁路存

class SideStore:
    """旁路存：线程安全、按 asker 分区、可整体删除且与主任务无关。"""

    def __init__(self) -> None:
        self._items: dict[str, SideQuestion] = {}
        self._order: list[str] = []
        self._lock = threading.RLock()

    def put(self, question: SideQuestion) -> None:
        with self._lock:
            if question.id not in self._items:
                self._order.append(question.id)
            self._items[question.id] = question

    def get(self, question_id: str) -> SideQuestion | None:
        with self._lock:
            return self._items.get(question_id)

    def all(self) -> list[SideQuestion]:
        with self._lock:
            return [self._items[qid] for qid in self._order if qid in self._items]

    def for_asker(
        self, asker: str, *, states: Sequence[str] | None = None
    ) -> list[SideQuestion]:
        wanted = set(states) if states else None
        with self._lock:
            out = []
            for qid in self._order:
                item = self._items.get(qid)
                if item is None or item.asker != asker:
                    continue
                if wanted is not None and item.state not in wanted:
                    continue
                out.append(item)
            return out

    def export(
        self,
        *,
        asker: str | None = None,
        states: Sequence[str] | None = (STATE_ANSWERED,),
        include_context: bool = False,
    ) -> list[dict[str, Any]]:
        wanted = set(states) if states else None
        with self._lock:
            out = []
            for qid in self._order:
                item = self._items.get(qid)
                if item is None:
                    continue
                if asker is not None and item.asker != asker:
                    continue
                if wanted is not None and item.state not in wanted:
                    continue
                out.append(item.as_dict(include_context=include_context))
            return out

    def delete(
        self,
        *,
        asker: str | None = None,
        task_id: str | None = None,
    ) -> int:
        with self._lock:
            doomed = [
                qid
                for qid in self._order
                if (asker is None or self._items[qid].asker == asker)
                and (task_id is None or self._items[qid].task_id == task_id)
            ]
            for qid in doomed:
                self._items.pop(qid, None)
            self._order = [qid for qid in self._order if qid in self._items]
            return len(doomed)

    def tokens(self) -> int:
        with self._lock:
            return sum(item.tokens for item in self._items.values())

    def __len__(self) -> int:
        with self._lock:
            return len(self._items)

    def __contains__(self, question_id: object) -> bool:
        with self._lock:
            return question_id in self._items


# ---------------------------------------------------------------- 管理器

class SideQuestionManager:
    """旁路提问管理器：独立快照上下文，主任务上下文只读一次。

    ``answer_fn`` 必须注入，形如 ``answer_fn(prompt) -> (text, tokens)``；
    管理器不会自己调用任何模型。
    """

    def __init__(
        self,
        *,
        task_id: str,
        intent_id: str = "",
        answer_fn: Callable[[str], tuple[str, int]] | None = None,
        per_task_quota: int = DEFAULT_PER_TASK_QUOTA,
        max_concurrency: int = DEFAULT_MAX_CONCURRENCY,
        queue_timeout: float = DEFAULT_QUEUE_TIMEOUT,
        prompt_builder: Callable[..., str] = build_side_prompt,
        clock: Callable[[], float] = time.time,
        snapshot_max_messages: int = SNAPSHOT_MAX_MESSAGES,
        snapshot_max_chars: int = SNAPSHOT_MAX_CHARS,
    ) -> None:
        if not (task_id or "").strip():
            raise SideQuestionError("task_id is required")
        if answer_fn is None or not callable(answer_fn):
            raise SideQuestionError(
                "answer_fn must be injected: answer_fn(prompt) -> (text, tokens)"
            )
        if per_task_quota <= 0:
            raise SideQuestionError("per_task_quota must be positive")
        if max_concurrency <= 0:
            raise SideQuestionError("max_concurrency must be positive")
        self.task_id = task_id.strip()
        self.intent_id = intent_id or ""
        self.answer_fn = answer_fn
        self.per_task_quota = int(per_task_quota)
        self.max_concurrency = int(max_concurrency)
        self.queue_timeout = float(queue_timeout)
        self.prompt_builder = prompt_builder
        self.snapshot_max_messages = int(snapshot_max_messages)
        self.snapshot_max_chars = int(snapshot_max_chars)
        self._clock = clock

        self.store = SideStore()
        self._lock = threading.RLock()
        self._cond = threading.Condition()
        self._active = 0
        self._quota_used = 0
        self._accepted = 0
        self._answered = 0
        self._failed = 0
        self._side_tokens = 0
        self._contexts_built = 0
        self._rejections: list[dict[str, Any]] = []
        self._audit: deque[dict[str, Any]] = deque(maxlen=AUDIT_MAXLEN)
        self._baseline: dict[str, Any] | None = None
        self._mutation_attempts = 0

    # -------------------------------------------------- 主上下文绑定（只存指纹）

    def bind_main_context(self, ctx: Any) -> dict[str, Any]:
        """记录主上下文基线指纹；**不保存 ctx 引用**。"""
        fingerprint = context_fingerprint(ctx)
        baseline = {
            "count": fingerprint["count"],
            "digest": fingerprint["digest"],
            "tokens": fingerprint["tokens"],
            "list_id": fingerprint["list_id"],
            "msg_ids": tuple(fingerprint["ids"]),
        }
        with self._lock:
            self._baseline = baseline
        self._record(
            "bind_main_context",
            f"messages={baseline['count']} tokens={baseline['tokens']}",
        )
        return {
            "count": baseline["count"],
            "digest": baseline["digest"],
            "tokens": baseline["tokens"],
        }

    @property
    def baseline(self) -> dict[str, Any] | None:
        with self._lock:
            return None if self._baseline is None else dict(self._baseline)

    # -------------------------------------------------- 主流程

    def _history_for_prompt(self, asker: str, *, limit: int = 5) -> list[dict[str, Any]]:
        """同一 asker 已回答的旁路历史（旁路 store，不含主上下文）。"""
        try:
            rows = self.store.for_asker(asker, states=(STATE_ANSWERED,))
        except Exception:  # noqa: BLE001
            return []
        out = []
        for row in rows[-max(1, int(limit)):]:
            if not row.answer:
                continue
            out.append({"question": row.question[:500], "answer": row.answer[:800]})
        return out

    def ask(
        self,
        question: str,
        asker: str,
        context_provider: Callable[[], Any],
        *,
        intent_id: str | None = None,
        include_history: bool = False,
        history_limit: int = 5,
    ) -> SideQuestion:
        """提一个旁路问题。

        流程：配额门 → 并发门 → 一次性只读取切片 → deepcopy 隔离 → 注入了
        ``answer_fn`` 的旁路上下文作答 → 答案只落 ``SideStore``。
        """
        asker = (asker or "").strip()
        text = (question or "").strip()
        if not asker:
            raise SideQuestionError("asker is required (答案只回给提问者)")
        if not text:
            raise SideQuestionError("question is required")
        if not callable(context_provider):
            raise SideQuestionError("context_provider must be callable")

        sq = SideQuestion(
            id=_new_id(),
            task_id=self.task_id,
            intent_id=self.intent_id if intent_id is None else intent_id,
            asker=asker,
            question=text,
            created_at=self._clock(),
        )

        with self._lock:
            if self._quota_used >= self.per_task_quota:
                sq.state = STATE_REJECTED
                sq.reason = (
                    f"quota_exceeded: task={self.task_id} "
                    f"used={self._quota_used}/{self.per_task_quota}"
                )
                self._rejections.append(sq.as_dict())
                self._record("reject_quota", sq.reason, question_id=sq.id, asker=asker)
                return sq
            self._quota_used += 1
            self._accepted += 1

        if not self._acquire_slot():
            sq.state = STATE_REJECTED
            sq.reason = (
                f"concurrency_limit: task={self.task_id} "
                f"active>={self.max_concurrency} waited={self.queue_timeout:.2f}s"
            )
            with self._lock:
                self._rejections.append(sq.as_dict())
            self._record("reject_concurrency", sq.reason, question_id=sq.id, asker=asker)
            return sq

        try:
            snapshot = self._isolated_snapshot(context_provider)
            sq.context = snapshot
            sq.context_digest = str(snapshot.get("source_digest", ""))
            history = self._history_for_prompt(asker, limit=history_limit) if include_history else []
            if history:
                prompt = self.prompt_builder(text, snapshot, asker=asker, history=history)
            else:
                prompt = self.prompt_builder(text, snapshot, asker=asker)
            sq.prompt_digest = sha256_hex(prompt)
            try:
                answer, tokens = self._call_answer_fn(prompt)
            except Exception as exc:  # noqa: BLE001 - 记录后按契约抛出
                sq.state = STATE_FAILED
                sq.error = f"{type(exc).__name__}: {exc}"
                self.store.put(sq)
                with self._lock:
                    self._failed += 1
                self._record(
                    "answer_failed", sq.error, question_id=sq.id, asker=asker
                )
                raise SideQuestionError(
                    f"answer_fn failed for {sq.id}: {sq.error}"
                ) from exc

            sq.answer = answer
            sq.tokens = tokens
            sq.answer_digest = sha256_hex(answer)
            sq.state = STATE_ANSWERED
            sq.answered_at = self._clock()
            self.store.put(sq)
            with self._lock:
                self._answered += 1
                self._side_tokens += tokens
                self._contexts_built += 1
            self._record(
                "answered",
                f"tokens={tokens} snapshot_tokens={snapshot.get('snapshot_tokens')}",
                question_id=sq.id,
                asker=asker,
            )
            return sq
        finally:
            self._release_slot()

    # -------------------------------------------------- 隔离快照

    def _isolated_snapshot(self, context_provider: Callable[[], Any]) -> dict[str, Any]:
        """只读一次主任务 → 切片 → 深拷贝 → 核验与主上下文零对象共享。"""
        source = context_provider()  # 唯一一次接触主任务
        if source is None:
            raise SideQuestionError("context_provider returned None")
        sliced = slice_context(
            source,
            max_messages=self.snapshot_max_messages,
            max_chars=self.snapshot_max_chars,
        )
        isolated = copy.deepcopy(sliced)
        isolated["snapshot_id"] = _new_id()
        isolated["task_id"] = self.task_id
        foreign = _collect_container_ids(isolated) & _collect_container_ids(source)
        if foreign:
            raise IsolationBreachError(
                f"snapshot shares {len(foreign)} container(s) with main context"
            )
        del sliced, source  # 不把源对象带出本函数
        return isolated

    # -------------------------------------------------- 并发门

    def _acquire_slot(self) -> bool:
        deadline = time.monotonic() + self.queue_timeout
        with self._cond:
            while self._active >= self.max_concurrency:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._cond.wait(remaining)
            self._active += 1
            return True

    def _release_slot(self) -> None:
        with self._cond:
            self._active = max(0, self._active - 1)
            self._cond.notify_all()

    def _call_answer_fn(self, prompt: str) -> tuple[str, int]:
        out = self.answer_fn(prompt)
        if not isinstance(out, (tuple, list)) or len(out) != 2:
            raise SideQuestionError("answer_fn must return (text, tokens)")
        text, tokens = out
        text = "" if text is None else str(text)
        try:
            value = int(tokens)
        except (TypeError, ValueError):
            value = estimate_tokens(text)
        if value < 0:
            raise SideQuestionError("answer_fn returned negative tokens")
        return text, value

    # -------------------------------------------------- 硬保证

    def main_context_untouched(self, ctx: Any = None) -> bool:
        """主上下文是否逐位未变。

        传 ``ctx`` 时对比绑定基线指纹（消息数 / 摘要 / token 数 / 对象 id）；
        不传时退化为管理侧自检：所有快照容器与基线里的主消息对象零共享，
        且管理器从未尝试写主任务（``_mutation_attempts == 0``）。
        """
        with self._lock:
            baseline = None if self._baseline is None else dict(self._baseline)
            attempts = self._mutation_attempts
        if baseline is None:
            return True
        if ctx is not None:
            now = context_fingerprint(ctx)
            return (
                now["count"] == baseline["count"]
                and now["digest"] == baseline["digest"]
                and now["tokens"] == baseline["tokens"]
                and now["list_id"] == baseline["list_id"]
                and tuple(now["ids"]) == tuple(baseline["msg_ids"])
            )
        if attempts:
            return False
        guarded = set(baseline["msg_ids"])
        guarded.add(baseline["list_id"])
        for sq in self.store.all():
            if not sq.context:
                continue
            if _collect_container_ids(sq.context) & guarded:
                return False
        return True

    def assert_untouched(self, ctx: Any = None) -> bool:
        if self.main_context_untouched(ctx):
            return True
        if ctx is not None and self._baseline is not None:
            now = context_fingerprint(ctx)
            diff = {
                key: (self._baseline[key], now[key])
                for key in ("count", "digest", "tokens", "list_id")
                if self._baseline[key] != now[key]
            }
            raise MainContextLeakError(f"main context changed: {diff}")
        raise MainContextLeakError("main context fingerprint is not clean")

    def assert_isolated(self, ctx: Any = None) -> bool:
        """硬校验：快照零共享 + 答案/问题文本没有出现在主上下文。"""
        problems: list[str] = []
        guarded: set[int] = set()
        with self._lock:
            if self._baseline is not None:
                guarded = set(self._baseline["msg_ids"])
                guarded.add(self._baseline["list_id"])
        main_text = ""
        if ctx is not None:
            main_text = "\n".join(_message_text(m) for m in messages_of(ctx))
            main_text += "\n" + (getattr(ctx, "summary", "") or "")

        for sq in self.store.all():
            if sq.context:
                if sq.context.get("kind") != "side-snapshot":
                    problems.append(f"{sq.id}: snapshot kind is not side-snapshot")
                if sq.context.get("task_id") != self.task_id:
                    problems.append(f"{sq.id}: snapshot bound to another task")
                shared = _collect_container_ids(sq.context) & guarded
                if shared:
                    problems.append(
                        f"{sq.id}: snapshot shares {len(shared)} object(s) with main context"
                    )
            if ctx is not None:
                if sq.answer and len(sq.answer) >= 8 and sq.answer in main_text:
                    problems.append(f"{sq.id}: answer leaked into main context")
                if sq.question and len(sq.question) >= 8 and sq.question in main_text:
                    problems.append(f"{sq.id}: question leaked into main context")
        if problems:
            raise IsolationBreachError("; ".join(problems))
        if not self.main_context_untouched(ctx):
            self.assert_untouched(ctx)
            raise MainContextLeakError("main context is not clean")
        return True

    # -------------------------------------------------- 查询 / 删除

    def get(self, question_id: str, *, asker: str) -> SideQuestion | None:
        sq = self.store.get(question_id)
        if sq is None:
            return None
        if (asker or "").strip() != sq.asker:
            raise AccessDeniedError(
                f"side question {question_id} belongs to another asker"
            )
        return sq

    def export_for_asker(
        self,
        asker: str,
        *,
        states: Sequence[str] | None = (STATE_ANSWERED,),
        include_context: bool = False,
    ) -> list[dict[str, Any]]:
        """按 asker 隔离导出；两个提问者互相不可见。"""
        asker = (asker or "").strip()
        if not asker:
            raise AccessDeniedError("asker is required for export")
        return self.store.export(
            asker=asker, states=states, include_context=include_context
        )

    def delete_history(
        self,
        *,
        asker: str | None = None,
        keep_quota: bool = True,
    ) -> int:
        """删除旁路历史。主任务上下文完全不参与，因此不可能被影响。"""
        removed = self.store.delete(asker=(asker or None), task_id=self.task_id)
        if not keep_quota:
            with self._lock:
                self._quota_used = 0
        self._record("delete_history", f"removed={removed} asker={asker or '*'}")
        return removed

    def reset_quota(self) -> None:
        with self._lock:
            self._quota_used = 0
        self._record("reset_quota", f"quota={self.per_task_quota}")

    # -------------------------------------------------- 记账

    @property
    def side_tokens(self) -> int:
        with self._lock:
            return self._side_tokens

    @property
    def main_tokens_charged(self) -> int:
        """旁路提问对主任务 token 记账的贡献：恒为 0。"""
        return 0

    def rejections(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(item) for item in self._rejections]

    def audit_log(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(item) for item in self._audit]

    def stats(self) -> dict[str, Any]:
        with self._lock:
            return {
                "task_id": self.task_id,
                "intent_id": self.intent_id,
                "quota": self.per_task_quota,
                "quota_used": self._quota_used,
                "quota_left": max(0, self.per_task_quota - self._quota_used),
                "accepted": self._accepted,
                "answered": self._answered,
                "failed": self._failed,
                "rejected": len(self._rejections),
                "side_tokens": self._side_tokens,
                "main_tokens_charged": 0,
                "contexts_built": self._contexts_built,
                "store_size": len(self.store),
                "active": self._active,
                "max_concurrency": self.max_concurrency,
            }

    def _record(
        self,
        event: str,
        note: str = "",
        *,
        question_id: str = "",
        asker: str = "",
    ) -> None:
        with self._lock:
            self._audit.append(
                {
                    "at": self._clock(),
                    "event": event,
                    "question_id": question_id,
                    "asker": asker,
                    "note": note,
                }
            )

    def __len__(self) -> int:
        return len(self.store)


__all__ = [
    "AccessDeniedError",
    "IsolationBreachError",
    "MainContextLeakError",
    "QuotaExceededError",
    "STATE_ANSWERED",
    "STATE_FAILED",
    "STATE_QUEUED",
    "STATE_REJECTED",
    "SideQuestion",
    "SideQuestionError",
    "SideQuestionManager",
    "SideStore",
    "build_side_prompt",
    "context_fingerprint",
    "estimate_tokens",
    "messages_of",
    "sha256_hex",
    "slice_context",
]
