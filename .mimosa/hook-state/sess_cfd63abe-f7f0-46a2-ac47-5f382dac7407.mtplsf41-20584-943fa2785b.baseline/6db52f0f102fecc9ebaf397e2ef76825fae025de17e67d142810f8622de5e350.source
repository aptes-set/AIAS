from typing import Dict, Any, Optional

from core.base_plugin import BasePlugin
from core.pentest_engine import AuthorizedPentestEngine
from utils.logger import get_logger

logger = get_logger(__name__)


class AuthorizedPentestPlugin(BasePlugin):
    """
    授权渗透测试插件（非 AI 基础能力）。

    options 支持：
      - token / cookie：manual 模式凭证（二选一或同时提供）
      - login_url / username / password / username_field / password_field：auto 模式表单登录
      - probe_paths：附加探测路径列表
      - timeout：单请求超时（秒）
    仅在获得目标系统书面授权的情况下使用。
    """
    plugin_name = "authorized_pentest"
    plugin_type = "vuln"
    plugin_version = "1.0.0"
    plugin_description = "授权渗透测试：双模式会话建立/维持 + 水平越权/未授权访问探测"

    async def run(self, target: str, options: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        options = options or {}
        engine = AuthorizedPentestEngine()
        result = await engine.scan(target, options)
        return result
