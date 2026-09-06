from typing import Dict, Any, Optional

from core.base_plugin import BasePlugin
from core.vuln_engine.sql_injection_engine import SQLInjectionEngine
from utils.logger import get_logger

logger = get_logger(__name__)


class SQLInjectionPlugin(BasePlugin):
    plugin_name = "sql_injection"
    plugin_type = "vuln"
    plugin_version = "3.0.0"
    plugin_description = "SQL注入检测：多数据库、盲注、联合查询、堆叠注入、WAF绕过"

    async def run(self, target: str, options: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        options = options or {}
        engine = SQLInjectionEngine()
        result = await engine.scan(target, options)
        return result