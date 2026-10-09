from typing import Dict, Any, Optional

from core.base_plugin import BasePlugin
from core.fingerprint_engine import FingerprintEngine
from utils.logger import get_logger

logger = get_logger(__name__)


class WebFingerprintPlugin(BasePlugin):
    plugin_name = "web_fingerprint"
    plugin_type = "web"
    plugin_version = "3.0.0"
    plugin_description = "多维度Web指纹识别：千级规则库，支持CMS/框架/服务器/语言"

    async def run(self, target: str, options: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        options = options or {}
        rules_file = options.get("rules_file", "data/fingerprints.json")
        timeout = options.get("timeout", 10)

        engine = FingerprintEngine(rules_file=rules_file, timeout=timeout)
        result = await engine.identify(target, options)
        return result