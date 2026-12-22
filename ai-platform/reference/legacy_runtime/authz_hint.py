"""Detect "this step probably needs a second account" and describe the hint.

Why a separate module: the detector has to be unit-testable without the runtime
plumbing, and the frontend contract (``authz_need_detected``) must stay stable
across refactors of the decision loop.

Triggers (any one is enough):
  1. the decision frame asks for the ``authz.idor`` capability;
  2. the claim / next_action talks about object-level authorization
     (越权 / IDOR / 水平权限 / 对象级授权 / 他人数据 — matched case-insensitively
     and also against the English spellings);
  3. the URL the frame wants to hit carries an object identifier
     (``/users/{id}``, ``/orders/{id}``, ``?userId=``, ``/v2/member/{id}/...``).

The detector never suppresses a hint because a session is missing: deciding
whether the second account already exists is the caller's job (it knows the
session store), and the UI dedupes per task.
"""
from __future__ import annotations

import re
from typing import Any

OBJECT_PATH_PATTERNS = (
    re.compile(r"/users?/[^/?#\s]+/[^/?#\s]*", re.IGNORECASE),
    re.compile(r"/orders?/[^/?#\s]+", re.IGNORECASE),
    re.compile(r"/accounts?/[^/?#\s]+", re.IGNORECASE),
    re.compile(r"/member/[^/?#\s]+", re.IGNORECASE),
    re.compile(r"/profile/[^/?#\s]+", re.IGNORECASE),
    re.compile(r"/invoices?/[^/?#\s]+", re.IGNORECASE),
)
OBJECT_QUERY_PATTERN = re.compile(
    r"[?&](user_?id|account_?id|owner_?id|member_?id|order_?id|uid)=", re.IGNORECASE
)
CLAIM_PATTERNS = (
    re.compile(r"越权|水平权限|对象级授权|他人数据|别人的数据|身份证"),
    re.compile(r"\bIDOR\b", re.IGNORECASE),
    re.compile(r"\bBOLA\b|\bBFLA\b", re.IGNORECASE),
)
URL_IN_TEXT = re.compile(r"https?://[^\s'\"<>]+")


def _candidate_urls(frame: Any) -> list[str]:
    urls: list[str] = []
    hint = getattr(frame, "args_hint", None) or {}
    if isinstance(hint, dict):
        for key in ("url", "endpoint", "target", "path"):
            value = hint.get(key)
            if isinstance(value, str) and value:
                urls.append(value)
    text = " ".join(
        str(getattr(frame, name, "") or "") for name in ("claim", "next_action", "gap")
    )
    urls.extend(URL_IN_TEXT.findall(text))
    if not urls:
        urls.extend(re.findall(r"/[\w./{}-]{3,}", text))
    return urls


def endpoint_with_object_id(urls: list[str]) -> str | None:
    for url in urls:
        for pattern in OBJECT_PATH_PATTERNS:
            if pattern.search(url):
                return url
        if OBJECT_QUERY_PATTERN.search(url):
            return url
    return None


def detect_authz_need(frame: Any) -> dict | None:
    """Return ``{reason, endpoint, suggested}`` when the step looks like IDOR work."""
    capability = str(getattr(frame, "required_capability", "") or "").strip().lower()
    claim = " ".join(
        str(getattr(frame, name, "") or "") for name in ("claim", "next_action")
    )
    urls = _candidate_urls(frame)
    endpoint = endpoint_with_object_id(urls) or (urls[0] if urls else "")

    reasons: list[str] = []
    if capability == "authz.idor":
        reasons.append("required_capability=authz.idor")
    for pattern in CLAIM_PATTERNS:
        if pattern.search(claim):
            reasons.append(f"claim_matches:{pattern.pattern[:24]}")
            break
    if endpoint and (endpoint_with_object_id([endpoint]) or OBJECT_QUERY_PATTERN.search(endpoint)):
        reasons.append("object_id_in_endpoint")
    if not reasons:
        return None
    return {
        "reason": "; ".join(reasons),
        "endpoint": endpoint[:300],
        "suggested": "add_second_session",
    }
