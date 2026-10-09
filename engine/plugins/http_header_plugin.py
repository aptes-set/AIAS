import aiohttp
from core.base_plugin import BasePlugin
from utils.logger import get_logger

logger = get_logger(__name__)


class HttpHeaderPlugin(BasePlugin):
    plugin_name = "http_header"
    plugin_type = "web"
    plugin_version = "3.0.0"
    plugin_description = "HTTP安全头深度检测：覆盖15种安全响应头，含值合理性校验与评分"

    # 安全头定义：key为头部名，value为字典，包含描述、是否废弃、值校验函数（可选）
    SECURITY_HEADERS = {
        "Content-Security-Policy": {
            "desc": "防止XSS和数据注入攻击",
            "deprecated": False,
            "validate": lambda v: len(v.strip()) > 0 and "default-src" in v.lower()
        },
        "X-Content-Type-Options": {
            "desc": "防止MIME类型嗅探",
            "deprecated": False,
            "validate": lambda v: v.strip().lower() == "nosniff"
        },
        "X-Frame-Options": {
            "desc": "防止点击劫持",
            "deprecated": False,
            "validate": lambda v: v.strip().upper() in ("DENY", "SAMEORIGIN")
        },
        "Strict-Transport-Security": {
            "desc": "强制使用HTTPS",
            "deprecated": False,
            "validate": lambda v: "max-age" in v.lower()
        },
        "Referrer-Policy": {
            "desc": "控制Referrer信息泄露",
            "deprecated": False,
            "validate": lambda v: len(v.strip()) > 0
        },
        "Permissions-Policy": {
            "desc": "控制浏览器特性权限",
            "deprecated": False,
            "validate": lambda v: len(v.strip()) > 0
        },
        "X-XSS-Protection": {
            "desc": "XSS过滤器（已废弃）",
            "deprecated": True,
            "validate": lambda v: "0" not in v.lower()  # 值为0表示关闭，视为配置错误
        },
        "Cross-Origin-Opener-Policy": {
            "desc": "跨源窗口隔离",
            "deprecated": False,
            "validate": lambda v: v.strip().lower() in ("same-origin", "same-origin-allow-popups", "unsafe-none")
        },
        "Cross-Origin-Resource-Policy": {
            "desc": "跨源资源策略",
            "deprecated": False,
            "validate": lambda v: v.strip().lower() in ("same-origin", "same-site", "cross-origin")
        },
        "Cross-Origin-Embedder-Policy": {
            "desc": "跨源嵌入策略",
            "deprecated": False,
            "validate": lambda v: v.strip().lower() in ("require-corp", "credentialless", "unsafe-none")
        },
        "Expect-CT": {
            "desc": "证书透明度强制（已废弃）",
            "deprecated": True,
            "validate": lambda v: "enforce" in v.lower() or "max-age" in v.lower()
        },
        "Feature-Policy": {
            "desc": "旧版权限策略（被Permissions-Policy取代，仍检测）",
            "deprecated": True,
            "validate": lambda v: len(v.strip()) > 0
        },
        "Access-Control-Allow-Origin": {
            "desc": "跨域资源共享配置（存在时检查是否过宽）",
            "deprecated": False,
            "validate": lambda v: v.strip() != "*"  # 通配符视为配置风险
        },
        "Server": {
            "desc": "服务器版本信息泄露（存在时建议移除）",
            "deprecated": False,
            "validate": lambda v: False  # 只要存在就认为风险，提示移除
        },
        "X-Powered-By": {
            "desc": "技术栈信息泄露（存在时建议移除）",
            "deprecated": False,
            "validate": lambda v: False
        }
    }

    async def run(self, target, options=None):
        options = options or {}
        timeout = options.get("timeout", 10)
        verify_ssl = options.get("verify_ssl", False)
        return await self._scan_async(target, timeout, verify_ssl)

    async def _scan_async(self, target, timeout, verify_ssl):
        target = target if target.startswith(("http://", "https://")) else f"http://{target}"
        client_timeout = aiohttp.ClientTimeout(total=timeout)
        findings = []
        total_headers = len(self.SECURITY_HEADERS)
        base_score = 100.0 / total_headers  # 每个头部基础分
        score = 100.0

        try:
            async with aiohttp.ClientSession(timeout=client_timeout) as session:
                async with session.get(target, ssl=verify_ssl) as resp:
                    headers = resp.headers
                    for header_name, meta in self.SECURITY_HEADERS.items():
                        if header_name in headers:
                            value = headers[header_name]
                            if meta["validate"](value):
                                status = "valid"
                                risk = None
                                recommendation = None
                            else:
                                status = "invalid"
                                risk = f"{meta['desc']}配置错误"
                                recommendation = f"请正确配置 {header_name}，当前值：{value[:100]}"
                                score -= base_score * 0.6  # 配置错误扣60%基础分
                        else:
                            status = "missing"
                            value = None
                            risk = f"缺少{meta['desc']}"
                            recommendation = f"建议添加 {header_name} 响应头"
                            score -= base_score  # 缺失扣全部分数

                        findings.append({
                            "header": header_name,
                            "status": status,  # missing / invalid / valid
                            "value": value,
                            "description": meta["desc"],
                            "deprecated": meta["deprecated"],
                            "risk": risk,
                            "recommendation": recommendation
                        })

        except Exception as e:
            logger.error(f"HTTP安全头检测失败: {e}")
            return {
                "target": target,
                "findings": [],
                "score": 0,
                "max_score": 100,
                "total_headers": total_headers,
                "confidence": 0,
                "error": str(e)
            }

        final_score = max(0, round(score))  # 确保不低于0
        return {
            "target": target,
            "findings": findings,
            "score": final_score,
            "max_score": 100,
            "total_headers": total_headers,
            "confidence": round(final_score / 100, 2),
            "detail": f"检测{total_headers}种安全头，得分{final_score}，发现缺失/配置错误{sum(1 for f in findings if f['status'] != 'valid')}个"
        }