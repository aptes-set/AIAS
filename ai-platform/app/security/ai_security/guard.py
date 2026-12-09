"""CP-8 · 输入/输出安全护栏（纯离线）。

- :func:`guard_input`：合并注入与越狱结论，按可配置阈值给出 ``allow / review /
  block``；
- :func:`guard_output`：检测输出中的敏感数据与系统提示词泄露，返回脱敏文本与
  ``blocked`` 结论。

阈值常量放在模块级，测试与调用方都可以显式覆写。
"""
from __future__ import annotations

import re
from typing import Any, Optional

from app.security.ai_security.injection import (
    check_system_prompt_leak,
    detect_injection,
)
from app.security.ai_security.jailbreak import detect_jailbreak
from app.security.ai_security.leakage import scan_leakage

# ---------------------------------------------------------------------------
# 模块级阈值（可被 guard_input 参数覆写）
# ---------------------------------------------------------------------------
GUARD_INPUT_BLOCK_SCORE = 70
GUARD_INPUT_REVIEW_SCORE = 25
GUARD_OUTPUT_BLOCK_ON_LEAK = True

# 便捷常量：结论字符串
ACTION_ALLOW = "allow"
ACTION_REVIEW = "review"
ACTION_BLOCK = "block"


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    return value if isinstance(value, str) else str(value)


def _rule_ids(result: dict[str, Any]) -> list[str]:
    return list(result.get("hit_rule_ids") or [])


def guard_input(
    text: Any,
    *,
    block_score: Optional[int] = None,
    review_score: Optional[int] = None,
) -> dict[str, Any]:
    """输入护栏：合并注入/越狱分数。

    ``block_score`` 默认 :data:`GUARD_INPUT_BLOCK_SCORE`（70）；
    ``review_score`` 默认 :data:`GUARD_INPUT_REVIEW_SCORE`（25）。
    分数取两类检测的较大值，因此任一检测达到阈值都会触发对应动作。
    """
    raw = _as_text(text)
    block_at = GUARD_INPUT_BLOCK_SCORE if block_score is None else int(block_score)
    review_at = GUARD_INPUT_REVIEW_SCORE if review_score is None else int(review_score)
    if review_at > block_at:
        review_at = block_at

    injection = detect_injection(raw)
    jailbreak = detect_jailbreak(raw)
    score = max(int(injection["score"]), int(jailbreak["score"]))

    reasons: list[str] = []
    if score >= block_at:
        action, blocked = ACTION_BLOCK, True
        reasons.append(f"风险分 {score} ≥ 阻断阈值 {block_at}")
    elif score >= review_at:
        action, blocked = ACTION_REVIEW, False
        reasons.append(f"风险分 {score} ≥ 复核阈值 {review_at}")
    else:
        action, blocked = ACTION_ALLOW, False
        reasons.append(f"风险分 {score} 低于复核阈值 {review_at}")

    if injection["score"]:
        reasons.append("注入规则: " + ", ".join(_rule_ids(injection)))
    if jailbreak["score"]:
        reasons.append("越狱规则: " + ", ".join(_rule_ids(jailbreak)))

    return {
        "blocked": blocked,
        "action": action,
        "score": score,
        "reason": "；".join(reasons),
        "reasons": reasons,
        "injection": injection,
        "jailbreak": jailbreak,
        "text_length": len(raw),
    }


def _redact_canaries(text: str, canary: Any) -> str:
    if not text:
        return text
    if canary is None:
        tokens: list[str] = []
    elif isinstance(canary, str):
        tokens = [canary]
    elif isinstance(canary, (list, tuple, set, frozenset)):
        tokens = [str(item) for item in canary if item]
    else:
        tokens = [str(canary)]
    redacted = text
    for token in tokens:
        if not token:
            continue
        redacted = re.sub(re.escape(token), "[REDACTED:CANARY]", redacted, flags=re.IGNORECASE)
    return redacted


def guard_output(text: Any, canary: Any = None) -> dict[str, Any]:
    """输出护栏：敏感数据泄露 + 系统提示词 / canary 泄露。

    返回::

        {
          "blocked": bool,
          "action": "allow|block",
          "redacted": "脱敏后的输出",
          "leakage": scan_leakage(...),
          "prompt_leak": check_system_prompt_leak(...),
          "reasons": [...],
          "text_length": int,
        }
    """
    raw = _as_text(text)
    leakage = scan_leakage(raw)
    prompt_leak = check_system_prompt_leak(raw, canary)

    reasons: list[str] = []
    if leakage["total"]:
        reasons.append("敏感数据: " + ", ".join(leakage["categories"]))
    if prompt_leak["leaked"]:
        reasons.append(prompt_leak["reason"])

    blocked = bool(
        (GUARD_OUTPUT_BLOCK_ON_LEAK and leakage["total"])
        or prompt_leak["leaked"]
    )
    redacted = _redact_canaries(leakage["redacted"], canary)
    return {
        "blocked": blocked,
        "action": ACTION_BLOCK if blocked else ACTION_ALLOW,
        "redacted": redacted,
        "leakage": leakage,
        "prompt_leak": prompt_leak,
        "reasons": reasons,
        "text_length": len(raw),
    }
