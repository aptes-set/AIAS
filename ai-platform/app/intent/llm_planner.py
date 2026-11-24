"""LLM-first intent classification.

The deterministic planner is still responsible for the executable plan, but it
must not decide CTF vs authorized assessment from a local keyword list.  The LLM
reads the user's request first; the rules below are only a guardrail for the
user's explicit instruction and a fallback when the LLM is unavailable.
"""
from __future__ import annotations

import json
from typing import Any

from app.intent.planner import analyze_intent, build_plan, explain
from app.intent.taxonomy import explicit_ctf_signals

ALLOWED_TASK_TYPES = {"ctf", "pentest", "audit", "research", "incident", "question"}
ALLOWED_TARGET_TYPES = {
    "web", "api", "network", "cloud", "llm", "binary", "mobile",
    "source", "forensics", "unknown",
}
ALLOWED_GOALS = {"flag", "shell", "proof", "report", "data", "persistence", "assess"}
ALLOWED_FOCUS = {
    "idor", "sqli", "xss", "ssrf", "upload", "lfi", "deserialization",
    "jwt", "oauth", "graphql", "business", "auth", "authz", "info",
    "rce", "cloud", "llm", "crypto", "pwn", "reverse", "stego", "forensics",
}

SYSTEM_PROMPT = """You are the primary intent classifier for an authorized security testing platform.

Return ONE JSON object only:
{
  "task_type": "ctf|pentest|audit|research|incident|question",
  "target_type": "web|api|network|cloud|llm|binary|mobile|source|forensics|unknown",
  "goals": ["assess"|"proof"|"report"|"flag"|"shell"|"data"|"persistence"],
  "focus": ["authz"|"auth"|"idor"|"sqli"|"xss"|"ssrf"|"upload"|"lfi"|"rce"|"business"|"jwt"|"crypto"|"stego"|"forensics"|"info"|"cloud"|"llm"],
  "ctf_category": "web|crypto|pwn|reverse|misc|forensics|blockchain|",
  "confidence": 0,
  "reason": "short reason in Chinese"
}

Hard rules — follow the user's words, not platform defaults:
1. CTF ONLY when the user explicitly labels the task as CTF/flag/夺旗/解题/writeup/签到题/AWD.
2. NEVER infer CTF merely from 靶场, 靶机, 题目, 挑战, 附件, challenge, 比赛, 作业.
3. If the user says 不是 CTF / 非 CTF / not CTF, task_type MUST NOT be ctf.
4. A target domain containing "ctf" is not enough by itself.
5. Otherwise prefer pentest for an authorized target, audit for source, research for 0day/fuzzing, incident for forensics/response, question for pure knowledge questions.
6. Do not invent a target, finding, flag, or category.
"""


def _list(value: Any, allowed: set[str]) -> list[str]:
    if not isinstance(value, list):
        return []
    out: list[str] = []
    for item in value:
        text = str(item or "").strip().lower()
        if text in allowed and text not in out:
            out.append(text)
    return out


def _merge(llm: dict, fallback: dict, raw_text: str) -> dict:
    profile = dict(fallback)
    task_type = str(llm.get("task_type") or "").strip().lower()
    if task_type not in ALLOWED_TASK_TYPES:
        task_type = profile["task_type"]

    explicit_ctf = bool(explicit_ctf_signals(raw_text))
    # User's explicit instruction is a hard boundary: the LLM cannot turn an
    # authorized lab into CTF, and cannot erase an explicit CTF request.
    if explicit_ctf:
        if task_type != "ctf":
            task_type = "ctf"
    elif task_type == "ctf":
        task_type = "pentest" if profile.get("targets") else "pentest"

    target_type = str(llm.get("target_type") or "").strip().lower()
    if target_type not in ALLOWED_TARGET_TYPES:
        target_type = profile["target_type"]

    goals = _list(llm.get("goals"), ALLOWED_GOALS) or profile["goals"]
    focus = _list(llm.get("focus"), ALLOWED_FOCUS) or profile["focus"]
    category = str(llm.get("ctf_category") or "").strip().lower()
    if task_type != "ctf":
        category = ""
    elif category not in {"web", "crypto", "pwn", "reverse", "misc", "forensics", "blockchain"}:
        category = (profile.get("ctf") or {}).get("category") or (
            "web" if target_type in ("web", "api") else "misc"
        )

    profile.update({
        "task_type": task_type,
        "target_type": target_type,
        "goals": goals[:8],
        "focus": focus[:8],
        "ctf": ({
            "category": category,
            "confidence": int(llm.get("confidence") or 40),
            "scores": {},
            "signals": explicit_ctf_signals(raw_text),
        } if task_type == "ctf" else None),
        "intent_source": "llm",
        "intent_reason": str(llm.get("reason") or "")[:500],
        "plan": build_plan({
            **profile,
            "task_type": task_type,
            "target_type": target_type,
            "goals": goals,
            "focus": focus,
            "ctf": ({"category": category} if task_type == "ctf" else None),
        }),
    })
    profile["summary"] = explain(profile)
    return profile


async def classify_intent(text: str, *, target: str = "", mode: str = "auto",
                          max_exploits: int | None = None) -> dict:
    """Ask the LLM first; deterministic rules are fallback, never the primary."""
    fallback = analyze_intent(text, target=target, mode=mode, max_exploits=max_exploits)
    try:
        from app.llm import llm

        raw = await llm.chat_json(SYSTEM_PROMPT, {
            "text": text,
            "target": target,
            "mode": mode,
        })
        if isinstance(raw, str):
            raw = json.loads(raw)
        if not isinstance(raw, dict):
            raise ValueError("LLM intent response is not an object")
        return _merge(raw, fallback, text)
    except Exception as exc:  # noqa: BLE001  LLM outage must not block the UI
        fallback["intent_source"] = "rules_fallback"
        fallback["intent_error"] = f"{type(exc).__name__}: {exc}"[:500]
        fallback["intent_reason"] = "LLM 不可用，使用确定性规则兜底；未默认判为 CTF。"
        fallback["summary"] = explain(fallback)
        return fallback
