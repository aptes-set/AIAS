"""Task-to-lesson experience loop.

- deterministic extraction from completed task
- local JSON store (durable, no external dependency)
- lexical retrieval for next tasks; Qdrant embedding can be added behind this interface
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any

LESSON_DIR = Path(os.getenv("LESSON_DIR", "data/lessons"))


def _tool_names(task: Any) -> list[str]:
    out = []
    for ev in getattr(task, "events", []) or []:
        if isinstance(ev, dict) and ev.get("type") == "tool_call":
            name = ev.get("name")
            if name and name not in out:
                out.append(str(name))
    return out


def _exchange_ids(task: Any) -> list[str]:
    out = []
    for ev in getattr(task, "events", []) or []:
        if not isinstance(ev, dict) or ev.get("type") != "tool_result":
            continue
        res = ev.get("result")
        if isinstance(res, dict) and res.get("exchange_id"):
            v = str(res["exchange_id"])
            if v not in out:
                out.append(v)
    return out


def build_lesson(task: Any) -> dict[str, Any]:
    tree = getattr(task, "tree", {}) or {}
    target = tree.get("target") or {}
    text = str(getattr(task, "report", "") or "")
    flag_re = re.compile(
        r"(?i)(?:DASCTF|CTF2)\{[A-Za-z0-9_\-+=]{4,}\}"
        r"|(?:[A-Za-z0-9_]{1,32})?flag\{[A-Za-z0-9_\-+=]{4,}\}"
    )
    flags = list(dict.fromkeys(flag_re.findall(text)))
    return {
        "task_id": getattr(task, "task_id", ""),
        "url": getattr(task, "url", ""),
        "hint": getattr(task, "hint", ""),
        "state": getattr(task, "state", ""),
        "finalize_reason": getattr(task, "finalize_reason", "") or "",
        "created_at": time.time(),
        "target_features": {
            "app_type": target.get("app_type", "unknown"),
            "actors": target.get("actors", []),
            "objects": target.get("objects", []),
            "workflows": target.get("workflows", []),
            "trust_boundaries": target.get("trust_boundaries", []),
        },
        "hypotheses": [
            {"id": h.get("id"), "claim": h.get("claim"), "status": h.get("status")}
            for h in tree.get("hypotheses", []) if isinstance(h, dict)
        ],
        "tools": _tool_names(task),
        "exchange_ids": _exchange_ids(task),
        "flag_candidates": flags,
        "report_excerpt": text[:2000],
        "outcome": "success" if getattr(task, "state", "") == "done" else
                   "stopped" if getattr(task, "state", "") == "stopped" else "failed",
    }


def save_lesson(task: Any) -> Path | None:
    try:
        LESSON_DIR.mkdir(parents=True, exist_ok=True)
        lesson = build_lesson(task)
        tid = str(lesson.get("task_id") or "unknown")
        path = LESSON_DIR / f"{tid}.json"
        path.write_text(json.dumps(lesson, ensure_ascii=False, indent=2),
                        encoding="utf-8")
        return path
    except Exception:
        return None


def retrieve_lessons(url: str = "", hint: str = "", limit: int = 3) -> list[dict]:
    try:
        if not LESSON_DIR.is_dir():
            return []
        q = f"{url} {hint}".lower()
        scored = []
        for path in LESSON_DIR.glob("*.json"):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                continue
            text = json.dumps(data, ensure_ascii=False, default=str).lower()
            score = sum(1 for token in re.findall(r"[a-zA-Z0-9_\u4e00-\u9fff]{2,}", q)
                        if token in text)
            if url and str(data.get("url") or "") == url:
                score += 5
            if data.get("outcome") == "success":
                score += 3
            elif data.get("outcome") == "failed":
                score -= 1
            if score:
                scored.append((score, data))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [d for _, d in scored[:max(1, limit)]]
    except Exception:
        return []
