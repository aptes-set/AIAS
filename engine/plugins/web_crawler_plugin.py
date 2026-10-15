"""web_crawler 插件：安全爬虫。通过 PluginManager 自动加载。"""
from typing import Any, Dict, Optional
from core.base_plugin import BasePlugin
from core.sentinel_crawler import crawl
from utils.logger import get_logger

logger = get_logger(__name__)

class WebCrawlerPlugin(BasePlugin):
    plugin_name = "web_crawler"
    plugin_type = "web"
    plugin_version = "1.0.0"
    plugin_description = "安全爬虫：深度递归 + URL 去重 + JS/API/敏感路径发现"

    async def run(self, target: str, options: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        options = options or {}
        logger.info(f"web_crawler 启动: target={target}")
        kwargs = dict(
            seed_url=target,
            max_depth=int(options.get("max_depth", 3)),
            max_urls=int(options.get("max_urls", 500)),
            concurrency=int(options.get("concurrency", 20)),
            timeout=float(options.get("timeout", 10.0)),
            respect_robots=bool(options.get("respect_robots", True)),
            follow_external=bool(options.get("follow_external", False)),
            verify_ssl=bool(options.get("verify_ssl", False)),
            allow_internal=bool(options.get("allow_internal", False)),
            verbose=False,
        )
        if options.get("user_agent"):
            kwargs["user_agent"] = options["user_agent"]
        try:
            result = await crawl(**kwargs)
        except Exception as e:
            logger.error(f"web_crawler 执行失败: {e}", exc_info=True)
            return {
                "target": target,
                "error": f"{type(e).__name__}: {e}",
                "detail": "爬虫执行异常",
                "pages": [],
                "findings": [],
            }
        logger.info(
            f"web_crawler 完成: crawled={result.get('crawled_urls')} "
            f"api={result.get('findings_summary', {}).get('API', 0)} "
            f"sensitive={result.get('findings_summary', {}).get('SENSITIVE', 0)}"
        )
        return result
