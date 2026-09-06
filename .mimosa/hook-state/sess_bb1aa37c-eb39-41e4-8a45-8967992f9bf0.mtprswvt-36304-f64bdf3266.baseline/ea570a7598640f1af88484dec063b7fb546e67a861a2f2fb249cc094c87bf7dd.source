from typing import Dict, Any, Optional

from core.base_plugin import BasePlugin
from core.vuln_engine.unauthorized_engine import UnauthorizedEngine
from utils.logger import get_logger

logger = get_logger(__name__)


class UnauthorizedAccessPlugin(BasePlugin):
    plugin_name = "unauthorized_access"
    plugin_type = "vuln"
    plugin_version = "3.0.0"
    plugin_description = "未授权访问检测：20+服务，支持自定义JSON规则"

    async def run(self, target: str, options: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        options = options or {}
        engine = UnauthorizedEngine()
        result = await engine.scan(target, options)
        return result