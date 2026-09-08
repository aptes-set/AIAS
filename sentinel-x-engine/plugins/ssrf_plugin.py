from typing import Dict, Any, Optional

from config import Config
from core.base_plugin import BasePlugin
from core.vuln_engine.ssrf_engine import SSRFEngine
from utils.logger import get_logger

logger = get_logger(__name__)


class SsrfPlugin(BasePlugin):
    plugin_name = "ssrf"
    plugin_type = "vuln"
    plugin_version = "4.0.0"
    plugin_description = "SSRF检测：内网探测、云元数据、协议走私、DNS回弹"

    async def run(self, target: str, options: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        options = options or {}

        # 从全局配置读取 SSRF 相关设置，若调用方未显式传入则使用默认配置
        config = Config()
        # 使用 setdefault 避免覆盖调用方已经提供的选项
        options.setdefault("SSRF_DNSLOG_DOMAIN", config.ssrf_dnslog_domain)
        options.setdefault("SSRF_DNSLOG_API_KEY", config.ssrf_dnslog_api_key)
        options.setdefault("SSRF_DNSLOG_API_URL", config.ssrf_dnslog_api_url)
        options.setdefault("SSRF_INTERNAL_SCAN", config.ssrf_internal_scan)
        options.setdefault("SSRF_METADATA_SCAN", config.ssrf_metadata_scan)
        options.setdefault("SSRF_PROTOCOL_SCAN", config.ssrf_protocol_scan)
        options.setdefault("SSRF_DNS_REBIND_SCAN", config.ssrf_dns_rebind_scan)

        engine = SSRFEngine()
        result = await engine.scan(target, options)
        return result