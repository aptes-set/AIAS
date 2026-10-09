import aiohttp
import re
import datetime
from http.cookies import SimpleCookie
from email.utils import parsedate_to_datetime
from core.base_plugin import BasePlugin
from utils.logger import get_logger

logger = get_logger(__name__)


class CookieAuditPlugin(BasePlugin):
    plugin_name = "cookie_audit"
    plugin_type = "web"
    plugin_version = "2.0.0"
    plugin_description = "Cookie安全深度审计：覆盖8项安全属性，含风险评级与修复建议"

    # 敏感Cookie名称关键词（会话、认证、令牌等）
    SENSITIVE_COOKIE_PATTERNS = [
        "session", "sess", "sid", "token", "auth", "jwt", "csrf", "xsrf",
        "password", "pwd", "credential", "secret", "apikey", "access_token", "refresh_token"
    ]

    async def run(self, target, options=None):
        options = options or {}
        timeout = options.get("timeout", 10)
        return await self._scan_async(target, timeout)

    async def _scan_async(self, target, timeout):
        target = target if target.startswith(("http://", "https://")) else f"http://{target}"
        issues = []
        cookies_analysis = []

        client_timeout = aiohttp.ClientTimeout(total=timeout)
        try:
            async with aiohttp.ClientSession(timeout=client_timeout) as session:
                async with session.get(target) as resp:
                    set_cookie_headers = resp.headers.getall("Set-Cookie", [])
                    if not set_cookie_headers:
                        return {
                            "target": target,
                            "cookies_analysis": [],
                            "issues": [],
                            "total_issues": 0,
                            "detail": "响应未设置任何Cookie"
                        }

                    # 合并所有Set-Cookie头进行解析
                    combined = "\n".join(set_cookie_headers)
                    cookie_jar = SimpleCookie()
                    try:
                        cookie_jar.load(combined)
                    except Exception as e:
                        logger.warning(f"Cookie解析异常: {e}")
                        return {
                            "target": target,
                            "cookies_analysis": [],
                            "issues": [{"cookie": "ALL", "issue": "Cookie解析失败", "risk": "无法解析Set-Cookie头"}],
                            "total_issues": 1,
                            "detail": "Cookie解析异常"
                        }

                    for cookie_name, morsel in cookie_jar.items():
                        analysis = {
                            "name": cookie_name,
                            "value_preview": morsel.value[:20] if morsel.value else "",
                            "secure": morsel["secure"] if "secure" in morsel else False,
                            "httponly": morsel["httponly"] if "httponly" in morsel else False,
                            "samesite": morsel["samesite"] if "samesite" in morsel else None,
                            "path": morsel["path"] if "path" in morsel else "/",
                            "domain": morsel["domain"] if "domain" in morsel else "",
                            "expires": morsel["expires"] if "expires" in morsel else None,
                            "max_age": morsel["max-age"] if "max-age" in morsel else None,
                            "risk_level": "低",
                            "issues": [],
                            "recommendations": []
                        }

                        # 1. Secure标志
                        if not analysis["secure"]:
                            analysis["issues"].append("未设置Secure标志")
                            analysis["recommendations"].append("设置Secure标志，确保Cookie仅通过HTTPS传输")
                            analysis["risk_level"] = "中"

                        # 2. HttpOnly标志
                        if not analysis["httponly"]:
                            analysis["issues"].append("未设置HttpOnly标志")
                            analysis["recommendations"].append("设置HttpOnly标志，防止JavaScript访问Cookie")
                            analysis["risk_level"] = "中"

                        # 3. SameSite属性
                        if analysis["samesite"] is None:
                            analysis["issues"].append("未设置SameSite属性")
                            analysis["recommendations"].append("设置SameSite属性（Strict或Lax）以缓解CSRF攻击")
                            analysis["risk_level"] = "中"
                        elif analysis["samesite"].lower() == "none":
                            if not analysis["secure"]:
                                analysis["issues"].append("SameSite=None但未设置Secure标志")
                                analysis["recommendations"].append("SameSite=None时必须同时设置Secure标志，否则浏览器将拒绝")
                                analysis["risk_level"] = "高"
                        elif analysis["samesite"].lower() not in ("strict", "lax"):
                            analysis["issues"].append(f"SameSite值异常：{analysis['samesite']}")
                            analysis["recommendations"].append("SameSite应设置为Strict或Lax")
                            analysis["risk_level"] = "中"

                        # 4. Path属性过宽
                        if analysis["path"] in ("/", "") or (analysis["path"] and analysis["path"].endswith("/")):
                            analysis["issues"].append(f"Path属性过宽：{analysis['path']}")
                            analysis["recommendations"].append("将Path限制到实际需要的最小路径范围")
                            # 仅当当前风险等级为“低”时才更新（避免覆盖高风险）
                            if analysis["risk_level"] == "低":
                                analysis["risk_level"] = "低"

                        # 5. Domain属性过宽
                        if analysis["domain"]:
                            domain = analysis["domain"].lstrip(".")
                            if domain and (domain.count(".") <= 1 or domain.startswith(".")):
                                analysis["issues"].append(f"Domain属性过宽：{analysis['domain']}")
                                analysis["recommendations"].append("将Domain限制到具体主机名，避免子域继承Cookie")
                                if analysis["risk_level"] != "高":
                                    analysis["risk_level"] = "中"

                        # 6. 过期时间过长
                        if analysis["max_age"] and analysis["max_age"].isdigit():
                            max_age_seconds = int(analysis["max_age"])
                            if max_age_seconds > 31536000:  # 大于一年
                                analysis["issues"].append(f"Max-Age过长（{max_age_seconds}秒）")
                                analysis["recommendations"].append("缩短Cookie有效期，避免长期持久化")
                                if analysis["risk_level"] == "低":
                                    analysis["risk_level"] = "低"
                        elif analysis["expires"]:
                            try:
                                expire_dt = parsedate_to_datetime(analysis["expires"])
                                if expire_dt.tzinfo is None:
                                    expire_dt = expire_dt.replace(tzinfo=datetime.timezone.utc)
                                now = datetime.datetime.now(datetime.timezone.utc)
                                if (expire_dt - now).days > 365:
                                    analysis["issues"].append("Expires过期时间超过一年")
                                    analysis["recommendations"].append("缩短Cookie有效期")
                                    if analysis["risk_level"] == "低":
                                        analysis["risk_level"] = "低"
                            except:
                                pass

                        # 7. 敏感Cookie加密传输
                        if any(pat in cookie_name.lower() for pat in self.SENSITIVE_COOKIE_PATTERNS):
                            if not analysis["secure"]:
                                analysis["issues"].append("敏感Cookie未加密传输（无Secure标志）")
                                analysis["recommendations"].append("敏感Cookie必须设置Secure标志并通过HTTPS传输")
                                analysis["risk_level"] = "高"

                        # 汇总风险等级（确保至少有一个问题时的风险等级正确）
                        if analysis["issues"]:
                            if analysis["risk_level"] == "低":
                                analysis["risk_level"] = "低"

                        cookies_analysis.append(analysis)
                        for issue in analysis["issues"]:
                            issues.append({
                                "cookie": cookie_name,
                                "issue": issue,
                                "risk": analysis["risk_level"]
                            })

        except Exception as e:
            logger.error(f"Cookie安全审计失败: {e}")
            return {
                "target": target,
                "cookies_analysis": [],
                "issues": [],
                "total_issues": 0,
                "detail": f"Cookie审计异常: {str(e)}"
            }

        return {
            "target": target,
            "cookies_analysis": cookies_analysis,
            "issues": issues,
            "total_issues": len(issues),
            "detail": f"发现 {len(issues)} 个Cookie安全问题" if issues else "Cookie安全配置良好"
        }