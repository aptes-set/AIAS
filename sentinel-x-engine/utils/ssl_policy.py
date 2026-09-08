"""SSL/TLS 安全策略统一入口。

默认安全模式（严格校验证书）。仅当环境变量 ALLOW_INSECURE_SSL=true 时
才允许降级为不校验模式，并在首次降级时记录 warning 审计日志。

背景：扫描器面对大量自签名/内网目标，历史上各模块自行关闭证书校验；
现统一收敛到本模块，安全默认 + 显式 opt-in + 可审计。
"""
import os
import ssl

from utils.logger import get_logger

logger = get_logger(__name__)

_warned = False


def insecure_ssl_allowed() -> bool:
    """是否允许关闭证书校验（默认 False，安全模式）。"""
    return os.getenv("ALLOW_INSECURE_SSL", "false").strip().lower() in ("1", "true", "yes")


def build_ssl_context():
    """构建 SSL 上下文。

    - 默认：ssl.create_default_context()（严格校验）；
    - ALLOW_INSECURE_SSL=true：降级为不校验，并记录 warning（仅首次，避免刷日志）。
    """
    global _warned
    if insecure_ssl_allowed():
        if not _warned:
            logger.warning(
                "ALLOW_INSECURE_SSL=true：SSL/TLS 证书校验已关闭，"
                "仅限授权测试环境使用，生产环境必须保持默认关闭"
            )
            _warned = True
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx
    return ssl.create_default_context()
