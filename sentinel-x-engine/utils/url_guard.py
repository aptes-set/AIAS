"""服务端出站 URL 安全防护（SSRF / CWE-918）。

所有服务端主动发起、URL 含外部输入的 HTTP(S) 请求，必须在请求前经过
validate_outbound_url 校验：

- 仅允许 http / https 协议；
- 目标主机必须可解析，且解析出的全部 IP 均不属于环回 / 私有 /
  链路本地 / 保留 / 组播地址（防内网与云元数据探测）；
- 可选主机白名单（用于 crt.sh 等固定第三方 OSINT 数据源）。
"""
import ipaddress
import socket
from typing import Iterable, Optional
from urllib.parse import urlsplit

from utils.logger import get_logger

logger = get_logger(__name__)


class UrlBlockedError(ValueError):
    """URL 未通过出站安全校验。"""


def _is_blocked_ip(ip: ipaddress._BaseAddress) -> bool:
    return (
        ip.is_loopback
        or ip.is_private
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
    )


def validate_outbound_url(url: str, allowed_hosts: Optional[Iterable[str]] = None) -> str:
    """校验出站 URL 的协议、主机与解析后 IP 边界；不通过抛 UrlBlockedError。"""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise UrlBlockedError(f"仅允许 http/https 协议: {parts.scheme or '(空)'}")
    host = parts.hostname
    if not host:
        raise UrlBlockedError("URL 缺少目标主机")
    if allowed_hosts is not None:
        allowed = {h.lower() for h in allowed_hosts}
        if host.lower() not in allowed:
            raise UrlBlockedError(f"目标主机不在白名单: {host}")
    port = parts.port or (443 if parts.scheme == "https" else 80)
    try:
        infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    except OSError as e:
        raise UrlBlockedError(f"目标主机解析失败: {host}: {e.__class__.__name__}")
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0])
        except ValueError:
            continue
        if _is_blocked_ip(ip):
            raise UrlBlockedError(f"目标主机解析到受限地址: {host} -> {ip}")
    return url
