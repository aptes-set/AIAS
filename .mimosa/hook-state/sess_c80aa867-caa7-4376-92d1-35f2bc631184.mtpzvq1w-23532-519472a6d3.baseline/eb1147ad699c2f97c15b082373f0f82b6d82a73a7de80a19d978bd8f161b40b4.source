from typing import Dict, Any, Optional

from core.base_plugin import BasePlugin
from core.subdomain.engine import SubdomainScanEngine
from utils.logger import get_logger

logger = get_logger(__name__)


class SubdomainScanPlugin(BasePlugin):
    plugin_name = "subdomain_scan"
    plugin_type = "domain"
    plugin_version = "3.0.0"
    plugin_description = "高性能子域名扫描：字典爆破+证书透明度+搜索引擎+AXFR，支持泛解析过滤"

    async def run(self, target: str, options: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        options = options or {}
        dict_file = options.get("dict", "subdomain_dict.txt")
        timeout = options.get("timeout", 2.0)
        max_concurrency = options.get("max_concurrency", 2000)
        enable_passive = options.get("enable_passive", True)
        enable_bruteforce = options.get("enable_bruteforce", True)
        enable_axfr = options.get("enable_axfr", True)

        # 处理目标：去除 http/https 和路径
        target = target.lower().strip().rstrip(".")
        if target.startswith("http://") or target.startswith("https://"):
            from urllib.parse import urlparse
            parsed = urlparse(target)
            target = parsed.netloc
        if "/" in target:
            target = target.split("/")[0]

        engine = SubdomainScanEngine(max_concurrency=max_concurrency, timeout=timeout)
        result = await engine.scan(
            domain=target,
            dict_file=dict_file,
            enable_passive=enable_passive,
            enable_bruteforce=enable_bruteforce,
            enable_axfr=enable_axfr,
        )

        return result