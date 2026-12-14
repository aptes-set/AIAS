"""``app.sidequestion``：主任务执行中的旁路提问（S7-01）。

用法::

    manager = SideQuestionManager(
        task_id="task-42",
        intent_id="intent-7",
        answer_fn=lambda prompt: ("受影响的版本是 1.2.0 - 1.4.2", 37),
        per_task_quota=8,
        max_concurrency=2,
    )
    manager.bind_main_context(main_ctx)          # 只记录指纹，不持有引用

    sq = manager.ask(
        "这个 CVE 影响哪些版本？",
        asker="alice",
        context_provider=lambda: {"summary": ..., "facts": [...],
                                  "messages": main_ctx.messages,
                                  "token_count": main_ctx.token_count},
    )
    assert sq.state == "answered"
    assert manager.main_context_untouched(main_ctx)   # 主上下文零污染
    assert manager.assert_isolated(main_ctx)
    manager.export_for_asker("alice")                 # bob 看不到 alice 的提问

约定：

* ``context_provider`` 是对主任务的**只读**取数口，返回上下文对象或
  ``{"summary", "facts", "messages", "token_count"}`` 切片；管理器只在
  ``ask()`` 期间调用它一次，随后把摘要/事实切片 ``deepcopy`` 成独立快照。
* 管理器不保存 provider、不保存主上下文对象，也不保存答案回写路径，
  因此旁路提问对主任务上下文（消息序列 + token 记账）零污染。
* ``answer_fn`` 必须注入，管理器绝不自行调用任何模型。
"""
from .side_question import (
    AccessDeniedError,
    IsolationBreachError,
    MainContextLeakError,
    QuotaExceededError,
    STATE_ANSWERED,
    STATE_FAILED,
    STATE_QUEUED,
    STATE_REJECTED,
    SideQuestion,
    SideQuestionError,
    SideQuestionManager,
    SideStore,
    build_side_prompt,
    context_fingerprint,
    estimate_tokens,
    messages_of,
    sha256_hex,
    slice_context,
)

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
