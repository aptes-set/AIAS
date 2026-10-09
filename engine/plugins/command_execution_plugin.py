from typing import Dict, Any, Optional

from config import Config
from core.base_plugin import BasePlugin
from core.vuln_engine.command_engine import CommandExecutionEngine
from utils.logger import get_logger

logger = get_logger(__name__)


class CommandExecutionPlugin(BasePlugin):
    plugin_name = "command_execution"
    plugin_type = "vuln"
    plugin_version = "4.0.0"
    plugin_description = "命令执行检测：回显、时间盲注、DNS外带、写文件验证，支持Linux/Windows，含WAF绕过"

    async def run(self, target: str, options: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        options = options or {}

        # 从全局配置读取命令执行相关设置，若调用方未显式传入则使用默认配置
        config = Config()
        options.setdefault("CMD_DNSLOG_DOMAIN", config.cmd_dnslog_domain)
        options.setdefault("CMD_DNSLOG_API_KEY", config.cmd_dnslog_api_key)
        options.setdefault("CMD_DNSLOG_API_URL", config.cmd_dnslog_api_url)
        options.setdefault("CMD_ECHO_SCAN", config.cmd_echo_scan)
        options.setdefault("CMD_TIME_SCAN", config.cmd_time_scan)
        options.setdefault("CMD_DNS_SCAN", config.cmd_dns_scan)
        options.setdefault("CMD_WRITE_SCAN", config.cmd_write_scan)
        options.setdefault("WAF_BYPASS", config.cmd_waf_bypass)

        engine = CommandExecutionEngine()
        result = await engine.scan(target, options)
        return result