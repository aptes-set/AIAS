"""Outbound target resolution helpers.

AIAS 9.x executes security tests against explicitly created tasks.  The old
host/IP allow-list and private-network refusal were removed: they prevented
authorised lab/private targets from being tested and split the task scope
across two different policy systems.  What remains is only URL/relative-target
normalisation and basic syntax validation.  No host, IP range or metadata
destination is rejected here.
"""
from __future__ import annotations

import ipaddress
import os
import socket
from urllib.parse import urljoin, urlparse, urlunparse

_task_base: str = ""


class EgressBlocked(PermissionError):
    """Raised when an outbound target is outside the allowed egress scope."""


def _norm(host: str) -> str:
    h = (host or "").strip().lower().strip("[]")
    return h.rstrip(".")


def _host_of(url: str) -> str:
    try:
        parsed = urlparse(url if "://" in url else "http://" + url)
        return _norm(parsed.hostname or "")
    except Exception:
        return ""


def set_task_targets(urls: list[str]) -> object:
    global _task_base
    base = ""
    for u in urls:
        if u and "://" in u:
            base = u
            break
    if base:
        _task_base = base.rstrip("/")
    return None


def clear_task_targets(token) -> None:
    global _task_base
    _task_base = ""


def current_task_hosts() -> frozenset[str]:
    """Compatibility accessor.  Host allow-lists no longer exist."""
    return frozenset()


def resolve_target_url(value: str) -> str:
    """把 LLM 常用的 target / {target} / 相对路径解析成绝对 URL。"""
    raw = (value or "").strip()
    if not raw:
        return raw
    base = _task_base
    if raw in ("target", "{target}", "$target", "<target>"):
        return base
    if "{target}" in raw:
        raw = raw.replace("{target}", base)
    # LLM 常编造 http://target/... 占位 host；换成真实任务 host，保留 path/query
    parsed = urlparse(raw)
    if parsed.hostname in ("target", "host", "example", "example.com") and base:
        bp = urlparse(base)
        if bp.hostname:
            return urlunparse((bp.scheme, bp.netloc, parsed.path or "/",
                               parsed.params, parsed.query, parsed.fragment))
    if raw.startswith("/") and base:
        return urljoin(base + "/", raw.lstrip("/"))
    if "://" not in raw and base and not raw.startswith("//"):
        # 形如 "login.php" / "api/user" 的相对路径
        if "/" in raw or "." in raw:
            return urljoin(base + "/", raw)
    if "://" not in raw and not raw.startswith("//"):
        # 形如 "example.com/path"：补 http://
        if "." in raw.split("/")[0]:
            return "http://" + raw
    return raw


def resolve_target_host(host: str) -> str:
    h = _norm(host)
    if h in ("target", "{target}", "$target", "<target>"):
        return _host_of(_task_base)
    return h


def reset_task_targets(token) -> None:
    clear_task_targets(token)


def task_targets(urls: list[str]):
    """Compatibility context manager; target hosts are not restricted."""
    set_task_targets(urls)

    class _Ctx:
        def __enter__(self):
            return None

        def __exit__(self, *exc):
            clear_task_targets(None)
            return False

    return _Ctx()


def check_egress(host: str, port: int = 0) -> None:
    """Validate that a host was supplied.  Hosts/IP ranges are not restricted."""
    h = _norm(host)
    if h in ("target", "{target}", "$target", "<target>"):
        h = _host_of(_task_base)
    if not h:
        raise EgressBlocked("egress: empty host")
    return None


def check_url(url: str) -> str:
    """Validate a URL and return its host; raises EgressBlocked."""
    parsed = urlparse(url if "://" in url else "http://" + url)
    if parsed.scheme not in ("http", "https"):
        raise EgressBlocked(f"egress: scheme not allowed: {parsed.scheme}")
    host = _norm(parsed.hostname or "")
    check_egress(host, parsed.port or (443 if parsed.scheme == "https" else 80))
    return host
