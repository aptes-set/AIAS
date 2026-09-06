from typing import Dict, Any, Optional

from core.base_plugin import BasePlugin
from core.vuln_engine.file_include_engine import FileInclusionEngine
from utils.logger import get_logger

logger = get_logger(__name__)


class FileInclusionPlugin(BasePlugin):
    plugin_name = "file_inclusion"
    plugin_type = "vuln"
    plugin_version = "3.0.0"
    plugin_description = "文件包含检测：LFI/RFI/日志包含"

    async def run(self, target: str, options: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        options = options or {}
        engine = FileInclusionEngine()
        result = await engine.scan(target, options)
        return result