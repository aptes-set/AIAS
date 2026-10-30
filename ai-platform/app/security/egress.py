"""Outbound egress policy for tool-driven HTTP/TCP.

Threat model: a prompt-injected agent (or a malicious target page) must not be
able to turn the scanner into an SSRF proxy into the platform's own network
(MySQL/Redis/RabbitMQ/Qdrant/backend, cloud metadata, loopback admin ports).

Rules
-----
1. cloud metadata endpoints are **always** blocked;
2. loopback/private/link-local targets are blocked unless:
   - the host is the current task's explicit target (``set_task_targets``), or
   - ``ALLOW_INTERNAL_TARGETS=1`` is set for a single-tenant lab;
3. single-label hostnames (Docker Compose service names) count as internal;
4. public hosts are allowed, but DNS results are checked for private IPs;
5. redirects are followed manually so every hop is re-checked (no 302→metadata).

This is intentionally conservative; the pentest target itself is always allowed
via the task context, so normal authorized testing still works.
"""
from __future__ import annotations

import ipaddress
import os
import socket
from contextlib import contextmanager
from contextvars import ContextVar
from urllib.parse import urljoin, urlparse, urlunparse

METADATA_HOSTS = {
    "169.254.169.254", "metadata.google.internal", "metadata",
    "100.100.100.200", "fd00:ec2::254",
}
METADATA_IPS = {
    ipaddress.ip_address("169.254.169.254"),
    ipaddress.ip_address("100.100.100.200"),
    ipaddress.ip_address("fd00:ec2::254"),
}

_task_hosts: ContextVar[frozenset[str]] = ContextVar("egress_task_hosts", default=frozenset())
_task_base: ContextVar[str] = ContextVar("egress_task_base", default="")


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
    hosts = frozenset(h for h in (_host_of(u) for u in urls) if h)
    # 记录第一个完整 URL 作为基址，供 LLM 输出 "target" / "/path" 时解析
    base = ""
    for u in urls:
        if u and "://" in u:
            base = u
            break
    if base:
        _task_base.set(base.rstrip("/"))
    return _task_hosts.set(hosts)


def clear_task_targets(token) -> None:
    """恢复 set_task_targets 之前的允许集合（任务结束/链结束用）。"""
    try:
        _task_hosts.reset(token)
    except Exception:  # noqa: BLE001  token 不匹配时忽略（不致命）
        pass


def current_task_hosts() -> frozenset[str]:
    """当前任务已登记的目标主机（供沙箱 egress 白名单复用）。

    注意：不能叫 ``task_targets``——那个名字已经是"临时设置目标"的上下文管理器。
    """
    return _task_hosts.get()


def resolve_target_url(value: str) -> str:
    """把 LLM 常用的 target / {target} / 相对路径解析成绝对 URL。"""
    raw = (value or "").strip()
    if not raw:
        return raw
    base = _task_base.get()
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
        return _host_of(_task_base.get())
    return h


def reset_task_targets(token) -> None:
    if token is not None:
        _task_hosts.reset(token)


@contextmanager
def task_targets(urls: list[str]):
    token = set_task_targets(urls)
    try:
        yield
    finally:
        reset_task_targets(token)


def _allow_internal() -> bool:
    return os.getenv("ALLOW_INTERNAL_TARGETS", "0") == "1"


def _is_private_ip(ip: ipaddress._BaseAddress) -> bool:
    return bool(
        ip.is_private or ip.is_loopback or ip.is_link_local
        or ip.is_multicast or ip.is_unspecified or ip.is_reserved
    )


def _resolve_ips(host: str, port: int) -> list[ipaddress._BaseAddress]:
    try:
        infos = socket.getaddrinfo(host, port or 80, proto=socket.IPPROTO_TCP)
    except OSError:
        return []
    ips = []
    for info in infos:
        try:
            ips.append(ipaddress.ip_address(info[4][0]))
        except ValueError:
            continue
    return ips


def check_egress(host: str, port: int = 0) -> None:
    """Raise ``EgressBlocked`` if the host is not allowed. No network on success."""
    h = _norm(host)
    if h in ("target", "{target}", "$target", "<target>"):
        h = _host_of(_task_base.get())
    if not h:
        raise EgressBlocked("egress: empty host")
    if h in METADATA_HOSTS:
        raise EgressBlocked(f"egress: cloud metadata host blocked: {h}")

    allowed = _task_hosts.get()
    if h in allowed:
        # even for the task target, metadata is never allowed
        return

    # literal IP?
    try:
        ip = ipaddress.ip_address(h)
    except ValueError:
        ip = None

    if ip is not None:
        if ip in METADATA_IPS:
            raise EgressBlocked(f"egress: cloud metadata address blocked: {ip}")
        if _is_private_ip(ip):
            if _allow_internal():
                return
            raise EgressBlocked(f"egress: private address blocked: {ip} (set task target or ALLOW_INTERNAL_TARGETS=1)")
        return

    # hostname: single-label Docker service or private DNS result
    if "." not in h and ":" not in h:
        if _allow_internal():
            return
        raise EgressBlocked(f"egress: internal service name blocked: {h}")

    for ip in _resolve_ips(h, port):
        if ip in METADATA_IPS:
            raise EgressBlocked(f"egress: {h} resolves to cloud metadata {ip}")
        if _is_private_ip(ip) and not _allow_internal():
            raise EgressBlocked(f"egress: {h} resolves to private {ip}")


def check_url(url: str) -> str:
    """Validate a URL and return its host; raises EgressBlocked."""
    parsed = urlparse(url if "://" in url else "http://" + url)
    if parsed.scheme not in ("http", "https"):
        raise EgressBlocked(f"egress: scheme not allowed: {parsed.scheme}")
    host = _norm(parsed.hostname or "")
    check_egress(host, parsed.port or (443 if parsed.scheme == "https" else 80))
    return host
