"""
漏洞检测引擎基类
"""

from contextlib import asynccontextmanager
from typing import Dict, Any, Optional

import aiohttp


class BaseVulnEngine:
    """漏洞检测引擎基类"""

    def __init__(self):
        self.vuln_name = ""
        self.level = "中危"

    def build_result(
        self,
        target: str,
        evidence: Dict[str, Any],
        confidence: float,
        vuln_name: Optional[str] = None,
        level: Optional[str] = None,
        detail: str = "",
    ) -> Dict[str, Any]:
        """构建统一漏洞结果"""
        return {
            "vuln_name": vuln_name or self.vuln_name,
            "level": level or self.level,
            "target": target,
            "evidence": evidence,
            "confidence": confidence,
            "detail": detail,
        }

    @asynccontextmanager
    async def session_scope(
        self,
        options: Optional[Dict[str, Any]] = None,
        timeout_obj: Optional[aiohttp.ClientTimeout] = None,
        connector: Optional[aiohttp.TCPConnector] = None,
        headers: Optional[Dict[str, str]] = None,
    ):
        """
        统一的会话获取入口：
        - 顶层（AutoScanEngine）可通过 options["_shared_session"] 注入共享会话，
          同一目标上的多个漏洞引擎复用同一连接池，避免每个引擎各自建连的开销；
          共享会话由顶层创建并关闭，此处不设置会话级超时（请求超时由顶层 wait_for 兜底）。
        - 未注入共享会话时，行为与原来完全一致：独立创建、用完即关。
        """
        options = options or {}
        shared = options.get("_shared_session")
        if shared is not None and not shared.closed:
            yield shared
            return
        async with aiohttp.ClientSession(
            timeout=timeout_obj, connector=connector, headers=headers
        ) as session:
            yield session
