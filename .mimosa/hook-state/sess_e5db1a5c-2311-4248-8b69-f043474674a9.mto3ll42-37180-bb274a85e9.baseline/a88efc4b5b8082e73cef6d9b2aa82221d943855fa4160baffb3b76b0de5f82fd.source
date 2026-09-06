import asyncio
from typing import Dict, Any, Optional

from core.base_plugin import BasePlugin
from core.auto_scan_engine import AutoScanEngine
from config import Config
from utils.logger import get_logger

logger = get_logger(__name__)


class AutoScanAssetPlugin(BasePlugin):
    plugin_name = "auto_scan_asset"
    plugin_type = "orchestration"
    plugin_version = "3.0.0"
    plugin_description = "智能资产扫描：子域名→端口→指纹→漏洞，支持断点续扫"

    async def run(self, target: str, options: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        options = options or {}
        config = Config()
        engine = AutoScanEngine(config)
        try:
            result = await engine.scan(target, options)
        except asyncio.CancelledError:
            # 协程被外部取消（如整体超时强制取消），返回引擎已收集的部分结果
            result = engine.get_partial_result()
            if result is None:
                result = {
                    "target": target,
                    "completed": False,
                    "cancel_reason": "扫描协程被取消，未产生部分结果",
                    "subdomains": [],
                    "assets": [],
                    "evidence_graph": [],
                }
        return result