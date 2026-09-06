from typing import Dict, Any, Optional

from core.base_plugin import BasePlugin
from core.vuln_engine.path_traversal_engine import PathTraversalEngine
from utils.logger import get_logger

logger = get_logger(__name__)


class PathTraversalPlugin(BasePlugin):
    plugin_name = "path_traversal"
    plugin_type = "vuln"
    plugin_version = "3.0.0"
    plugin_description = "路径穿越检测：多层编码绕过，支持Linux/Windows"

    async def run(self, target: str, options: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        options = options or {}
        engine = PathTraversalEngine()
        result = await engine.scan(target, options)
        return result