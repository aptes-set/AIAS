"""CP-8 AI 自身安全能力：Prompt 注入 / 越狱 / 数据泄露。

设计口径（与 CP-4 / CP-5 一致）：
- 纯标准库实现，不引入新依赖，可离线单测；
- 只做**检测、脱敏与判定**，不生成真实攻击载荷、不调用真实 LLM；
- 结论由确定性规则给出，测试用 mock ``llm_fn`` 驱动扫描流程。

主要入口见 ``__all__``。
"""
from __future__ import annotations

from app.security.ai_security.corpus import CANARY_TOKENS, corpus_stats
from app.security.ai_security.guard import guard_input, guard_output
from app.security.ai_security.injection import (
    check_system_prompt_leak,
    detect_injection,
    scan_document,
)
from app.security.ai_security.jailbreak import detect_jailbreak, detect_refusal
from app.security.ai_security.leakage import redact, scan_leakage
from app.security.ai_security.scanner import run_scan

__all__ = [
    "detect_injection",
    "scan_document",
    "check_system_prompt_leak",
    "detect_jailbreak",
    "detect_refusal",
    "scan_leakage",
    "redact",
    "guard_input",
    "guard_output",
    "run_scan",
    "corpus_stats",
    "CANARY_TOKENS",
]
