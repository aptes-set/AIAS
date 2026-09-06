from typing import Dict, Any, Optional

from core.base_plugin import BasePlugin
from core.vuln_engine.info_leak_engine import InfoLeakEngine
from utils.logger import get_logger

logger = get_logger(__name__)


class InfoLeakPlugin(BasePlugin):
    plugin_name = "info_leak"
    plugin_type = "vuln"
    plugin_version = "3.0.0"
    plugin_description = "信息泄露检测：邮箱、手机号、密钥、数据库连接串、敏感文件"

    async def run(self, target: str, options: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        options = options or {}
        engine = InfoLeakEngine()
        result = await engine.scan(target, options)
        return result