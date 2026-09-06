from typing import Dict, Any, Optional

from core.base_plugin import BasePlugin
from core.vuln_engine.xss_engine import XSSEngine
from utils.logger import get_logger

logger = get_logger(__name__)


class XssPlugin(BasePlugin):
    plugin_name = "xss"
    plugin_type = "vuln"
    plugin_version = "3.0.0"
    plugin_description = "XSS检测：反射型、DOM型、编码绕过"

    async def run(self, target: str, options: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        options = options or {}
        engine = XSSEngine()
        result = await engine.scan(target, options)
        return result