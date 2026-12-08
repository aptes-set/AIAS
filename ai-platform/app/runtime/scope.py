"""Scope normalization (P3-07 / P3-08).

The backend owns the task scope (``TaskView.scope``). The runtime must never
invent it and must fail safe when a key is missing: an absent key means "no
extra permission", never "no restriction".
"""
from __future__ import annotations

from typing import Any, Iterable

RISK_ORDER: dict[str, int] = {"low": 1, "medium": 2, "high": 3, "critical": 4}
DEFAULT_MAX_RISK = "high"

# Only these keys may influence routing and may be echoed into the LLM payload.
SCOPE_KEYS: tuple[str, ...] = (
    "read_only",
    "allowed_capabilities",
    "denied_domains",
    "max_risk",
)


def _as_list(value: Any) -> list[str]:
    """Accept list/tuple/set/comma-string; drop blanks; keep order."""
    if value is None:
        return []
    if isinstance(value, str):
        parts: Iterable[Any] = value.replace(",", " ").split()
    elif isinstance(value, (list, tuple, set, frozenset)):
        parts = value
    else:
        parts = [value]
    out: list[str] = []
    for item in parts:
        text = str(item or "").strip()
        if text and text not in out:
            out.append(text)
    return out


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    return str(value).strip().lower() in ("1", "true", "yes", "on", "read_only", "readonly")


def _risk(value: Any) -> str | None:
    text = str(value or "").strip().lower()
    return text if text in RISK_ORDER else None


def stricter_risk(first: Any, second: Any) -> str:
    """Return the stricter of two risk ceilings (the lower rank wins)."""
    a = _risk(first)
    b = _risk(second)
    if a and b:
        return a if RISK_ORDER[a] <= RISK_ORDER[b] else b
    return a or b or DEFAULT_MAX_RISK


def normalize_scope(
    scope: Any,
    *,
    read_only: bool = False,
    max_risk: str = DEFAULT_MAX_RISK,
) -> dict[str, Any]:
    """Merge the backend task scope with the caller's request-level limits.

    Request-level ``read_only=True`` / a lower ``max_risk`` can only tighten the
    task scope, never loosen it.
    """
    raw = scope if isinstance(scope, dict) else {}
    allowed = _as_list(raw.get("allowed_capabilities") or raw.get("allowedCapabilities"))
    denied = _as_list(raw.get("denied_domains") or raw.get("deniedDomains"))
    scope_read_only = _as_bool(raw.get("read_only") if "read_only" in raw else raw.get("readOnly"))
    return {
        "read_only": bool(scope_read_only or read_only),
        "allowed_capabilities": allowed,
        "denied_domains": denied,
        "max_risk": stricter_risk(raw.get("max_risk") or raw.get("maxRisk"), max_risk),
    }


def scope_summary(scope: dict[str, Any] | None) -> dict[str, Any]:
    """Whitelisted scope view for the LLM payload (P3-09)."""
    normalized = normalize_scope(scope)
    return {key: normalized[key] for key in SCOPE_KEYS}


def capability_allowed(scope: dict[str, Any] | None, capability: str) -> bool:
    allowed = _as_list((scope or {}).get("allowed_capabilities"))
    return not allowed or capability in allowed


def domain_denied(scope: dict[str, Any] | None, domains: Iterable[str]) -> str:
    """Return the first denied domain hit, or an empty string."""
    denied = set(_as_list((scope or {}).get("denied_domains")))
    if not denied:
        return ""
    for domain in domains or []:
        if str(domain) in denied:
            return str(domain)
    return ""
