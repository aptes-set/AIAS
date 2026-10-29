"""协议探测统一返回结构（CP-3 三闸门 G1）。"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any


@dataclass
class ProbeResult:
    protocol: str
    host: str
    port: int
    reachable: bool = False
    vulnerable: bool = False
    # detect: 只判端口/服务；detect_auth: 含认证探测；detect_only: 明确"只能检测不能利用"
    capability: str = "detect_only"
    evidence: dict[str, Any] = field(default_factory=dict)
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def make_result(protocol: str, host: str, port: int, **kwargs: Any) -> ProbeResult:
    return ProbeResult(protocol=protocol, host=host, port=port, **kwargs)
