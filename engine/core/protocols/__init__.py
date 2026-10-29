"""协议探测（CP-3）：纯 Python 标准库实现，不依赖 nmap/impacket/pysnmp。

设计约束（三闸门 G1）：
- 每个探测返回统一结构：{protocol, target, reachable, vulnerable, evidence, capability}
- 未实现的认证能力必须显式标 `capability: "detect_only"`，禁止静默返回 None
"""
from __future__ import annotations

from .base import ProbeResult

__all__ = ["ProbeResult"]
