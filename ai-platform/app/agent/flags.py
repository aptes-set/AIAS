"""Flag candidate extraction.

The platform must not hard-code challenge brands. A flag is identified by
structure first, then by context/user hint; the LLM/verifier decides whether a
candidate is real. This avoids rules such as "only DASCTF/CTF2" that fail for
SXLAB, SXLAB1, SXLAC, or a user-specified prefix.
"""
from __future__ import annotations

import re

# Structural candidate: PREFIX{payload}. Deliberately brand-agnostic.
GENERIC_FLAG_RE = re.compile(
    r"(?<![A-Za-z0-9_])"
    r"([A-Za-z][A-Za-z0-9_]{1,31})\{([A-Za-z0-9_\-+=!@#$%^&*.]{4,128})\}",
)

_HINT_PREFIX_RE = re.compile(
    r"(?<![A-Za-z0-9_])([A-Za-z][A-Za-z0-9_]{1,31})\{",
)


def candidate_pattern(hint: str = "") -> re.Pattern[str]:
    """Prefer the prefix explicitly present in the user's hint, else generic."""
    if hint:
        m = _HINT_PREFIX_RE.search(hint)
        if m:
            prefix = re.escape(m.group(1))
            return re.compile(
                rf"(?<![A-Za-z0-9_])({prefix})\{{([A-Za-z0-9_\-+=!@#$%^&*.]{{4,128}})\}}",
                re.I,
            )
    return GENERIC_FLAG_RE


def extract_flags(text: str, hint: str = "") -> list[str]:
    """Return unique candidates in appearance order."""
    if not text:
        return []
    pat = candidate_pattern(hint)
    out: list[str] = []
    for m in pat.finditer(str(text)):
        value = m.group(0)
        if value not in out:
            out.append(value)
    # Always keep the generic scan as a fallback: the hint may be incomplete.
    for m in GENERIC_FLAG_RE.finditer(str(text)):
        value = m.group(0)
        if value not in out:
            out.append(value)
    return out


def has_flag_candidate(text: str, hint: str = "") -> bool:
    return bool(extract_flags(text, hint))
