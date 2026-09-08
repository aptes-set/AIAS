from typing import Dict, Any, Optional

from core.base_plugin import BasePlugin
from core.vuln_engine.weak_password_engine import WeakPasswordEngine
from utils.logger import get_logger

logger = get_logger(__name__)


class WeakPasswordPlugin(BasePlugin):
    plugin_name = "weak_password"
    plugin_type = "vuln"
    plugin_version = "3.0.0"
    plugin_description = "弱口令检测：Redis/MongoDB/FTP，支持自定义字典"

    async def run(self, target: str, options: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        options = options or {}
        engine = WeakPasswordEngine()
        result = await engine.scan(target, options)
        return result