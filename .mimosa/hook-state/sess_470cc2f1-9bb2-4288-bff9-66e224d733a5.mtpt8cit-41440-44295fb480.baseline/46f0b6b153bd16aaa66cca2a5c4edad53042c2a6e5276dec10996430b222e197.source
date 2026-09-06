import json
import os
from typing import List, Dict, Any, Optional

from core.base_plugin import BasePlugin
from core.dir_scan_engine import DirScanEngine
from utils.logger import get_logger

logger = get_logger(__name__)


class DirScanPlugin(BasePlugin):
    plugin_name = "dir_scan"
    plugin_type = "web"
    plugin_version = "3.0.0"
    plugin_description = "目录扫描：递归+自适应字典+相似度过滤+智能过滤"

    # 内置默认字典（当外部字典文件不存在时使用）
    DEFAULT_DICT = [
        "admin", "login", "wp-admin", "administrator", "api", "upload", "uploads",
        "images", "css", "js", "static", "assets", "backup", "backups", "db",
        "database", "config", "configuration", "test", "tests", "dev", "debug",
        "console", "manager", "manage", "phpmyadmin", "pma", "mysql", "sql",
        "robots.txt", "favicon.ico", "index.php", "index.html", "index.jsp",
        "info.php", "phpinfo.php", ".git", ".env", ".svn", ".htaccess", "readme",
        "README", "license", "LICENSE", "tmp", "temp", "logs", "log", "error_log",
        "server-status", "server-info", "actuator", "metrics", "health", "swagger-ui.html",
        "druid", "nacos", "console", "actuator/env", "actuator/health"
    ]

    async def run(self, target: str, options: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        options = options or {}
        dict_file = self._resolve_path(options.get("dict", "dir_dict.txt"))
        timeout = options.get("timeout", 10)
        # Windows 下文件描述符有限，默认并发收敛到 300（引擎侧同样有默认上限）
        max_concurrency = options.get("max_concurrency", 300)
        max_depth = options.get("max_depth", 3)
        verify_ssl = options.get("verify_ssl", False)
        user_agent = options.get("user_agent")
        proxy = options.get("proxy")
        templates_file = self._resolve_path(options.get("templates_file", "data/dir_templates.json"))
        filter_rules = options.get("filter_rules")

        # 加载基础字典
        base_dict = self._load_dict(dict_file)

        # 加载路径模板
        templates = self._load_templates(templates_file)

        # 如果提供了指纹信息，则传入
        fingerprint = options.get("fingerprint")

        engine = DirScanEngine(
            timeout=timeout,
            max_concurrency=max_concurrency,
            max_depth=max_depth,
            user_agent=user_agent,
            proxy=proxy,
            verify_ssl=verify_ssl,
        )

        result = await engine.scan(
            target=target,
            base_dict=base_dict,
            templates=templates,
            fingerprint=fingerprint,
            filter_rules=filter_rules,
        )
        return result

    def _resolve_path(self, path: str) -> str:
        """将相对路径解析到项目根目录，避免依赖进程工作目录（Windows 兼容）"""
        if os.path.isabs(path):
            return path
        project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        resolved = os.path.join(project_root, path)
        if not os.path.exists(resolved):
            # 兼容以当前工作目录为基准的旧用法
            cwd_path = os.path.abspath(path)
            if os.path.exists(cwd_path):
                return cwd_path
        return resolved

    def _load_dict(self, dict_file: str) -> List[str]:
        try:
            with open(dict_file, "r", encoding="utf-8") as f:
                lines = [line.strip() for line in f if line.strip() and not line.startswith("#")]
                if lines:
                    return lines
                else:
                    logger.warning(f"字典文件为空: {dict_file}，使用内置默认字典")
                    return self.DEFAULT_DICT
        except FileNotFoundError:
            logger.warning(f"字典文件不存在: {dict_file}，使用内置默认字典")
            return self.DEFAULT_DICT
        except Exception as e:
            logger.error(f"读取字典文件失败: {e}，使用内置默认字典")
            return self.DEFAULT_DICT

    def _load_templates(self, templates_file: str) -> Dict[str, List[str]]:
        try:
            with open(templates_file, "r", encoding="utf-8") as f:
                data = json.load(f)
                return {k: v for k, v in data.items() if isinstance(v, list)}
        except FileNotFoundError:
            logger.warning(f"模板文件不存在: {templates_file}")
            return {}
        except Exception as e:
            logger.error(f"加载模板失败: {e}")
            return {}