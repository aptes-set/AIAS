import asyncio
import re
import aiohttp
from core.base_plugin import BasePlugin
from utils.async_utils import collect_as_completed
from utils.logger import get_logger

logger = get_logger(__name__)


class ConfigCheckPlugin(BasePlugin):
    plugin_name = "config_check"
    plugin_type = "web"
    plugin_version = "2.0.0"
    plugin_description = "配置风险深度核查：覆盖35项常见中间件/框架配置风险"

    # 配置检查项列表：path为URL路径，pattern为期望内容（正则或字符串），risk为风险描述，fix为修复建议，severity为严重程度
    CONFIG_CHECKS = [
        # ===== Spring Boot Actuator =====
        {"path": "/actuator", "pattern": r"\"_links\"|spring-boot|actuator", "risk": "Actuator端点暴露", "fix": "关闭或限制Actuator访问，仅允许内网访问", "severity": "高"},
        {"path": "/actuator/env", "pattern": r"propertySources|profiles", "risk": "环境变量泄露，可能包含数据库密码等敏感信息", "fix": "禁用敏感端点或配置Spring Security保护", "severity": "高"},
        {"path": "/actuator/health", "pattern": r"\"status\"", "risk": "健康检查端点暴露（泄露服务状态）", "fix": "限制访问或使用自定义健康检查", "severity": "低"},
        {"path": "/actuator/beans", "pattern": r"\"beans\"|bean", "risk": "Bean信息泄露", "fix": "禁用beans端点", "severity": "中"},
        {"path": "/actuator/heapdump", "pattern": r"heapdump|\.hprof", "risk": "堆转储泄露，可获取内存敏感数据", "fix": "禁用heapdump端点", "severity": "高"},
        {"path": "/actuator/threaddump", "pattern": r"threads|threadDump", "risk": "线程转储泄露", "fix": "禁用threaddump端点", "severity": "中"},
        {"path": "/actuator/loggers", "pattern": r"\"loggers\"|configuredLevel", "risk": "日志配置泄露", "fix": "禁用loggers端点", "severity": "中"},
        {"path": "/actuator/mappings", "pattern": r"\"mappings\"|dispatcherServlets", "risk": "请求映射泄露，可发现隐藏接口", "fix": "禁用mappings端点", "severity": "中"},
        {"path": "/actuator/metrics", "pattern": r"\"names\"|measurements", "risk": "指标信息泄露", "fix": "限制metrics端点访问", "severity": "低"},
        {"path": "/actuator/info", "pattern": r"\"build\"|version", "risk": "应用信息泄露", "fix": "限制info端点访问", "severity": "低"},
        {"path": "/actuator/configprops", "pattern": r"\"configprops\"|properties", "risk": "配置属性泄露", "fix": "禁用configprops端点", "severity": "高"},

        # ===== Druid 监控 =====
        {"path": "/druid/index.html", "pattern": r"druid|stat", "risk": "Druid监控页面未授权访问", "fix": "配置Druid登录认证或限制访问IP", "severity": "高"},
        {"path": "/druid/login.html", "pattern": r"druid|login", "risk": "Druid登录页面暴露", "fix": "限制访问或使用强口令", "severity": "中"},
        {"path": "/druid/sql.html", "pattern": r"sql|druid", "risk": "Druid SQL监控泄露", "fix": "关闭SQL监控或启用认证", "severity": "高"},

        # ===== Swagger/OpenAPI =====
        {"path": "/swagger-ui.html", "pattern": r"swagger|api", "risk": "Swagger UI暴露，接口文档可被利用", "fix": "生产环境禁用Swagger UI", "severity": "中"},
        {"path": "/swagger-ui/index.html", "pattern": r"swagger|api", "risk": "Swagger UI暴露", "fix": "禁用Swagger UI", "severity": "中"},
        {"path": "/swagger/index.html", "pattern": r"swagger|api", "risk": "Swagger UI暴露", "fix": "禁用Swagger UI", "severity": "中"},
        {"path": "/v2/api-docs", "pattern": r"swagger|\"paths\"", "risk": "OpenAPI v2文档泄露", "fix": "禁用api-docs端点", "severity": "高"},
        {"path": "/v3/api-docs", "pattern": r"openapi|\"paths\"", "risk": "OpenAPI v3文档泄露", "fix": "禁用api-docs端点", "severity": "高"},
        {"path": "/api-docs", "pattern": r"swagger|openapi", "risk": "API文档泄露", "fix": "限制api-docs访问", "severity": "高"},

        # ===== 调试模式 =====
        {"path": "/console?debug=true", "pattern": r"debug|traceback|exception", "risk": "应用处于调试模式，可能泄露堆栈信息", "fix": "关闭debug模式", "severity": "高"},
        {"path": "/debug", "pattern": r"debug|traceback|exception", "risk": "调试页面暴露", "fix": "移除调试端点", "severity": "高"},

        # ===== 错误页面信息泄露 =====
        {"path": "/error", "pattern": r"exception|stacktrace|traceback|debug", "risk": "错误页面泄露堆栈信息", "fix": "自定义错误页面，隐藏内部信息", "severity": "中"},
        {"path": "/errors", "pattern": r"exception|stacktrace|traceback", "risk": "错误页面泄露信息", "fix": "自定义错误页面", "severity": "中"},
        {"path": "/stacktrace", "pattern": r"exception|stacktrace", "risk": "堆栈信息泄露", "fix": "禁止访问堆栈信息", "severity": "高"},

        # ===== 目录遍历 =====
        {"path": "/../../../../etc/passwd", "pattern": r"root:|daemon:", "risk": "目录遍历漏洞（直接读取系统文件）", "fix": "修复路径解析漏洞，过滤../", "severity": "高"},
        {"path": "/..%2f..%2f..%2f..%2fetc%2fpasswd", "pattern": r"root:|daemon:", "risk": "目录遍历漏洞（编码绕过）", "fix": "修复路径解析漏洞", "severity": "高"},

        # ===== 默认页面 =====
        {"path": "/phpinfo.php", "pattern": r"phpinfo|PHP Version", "risk": "phpinfo页面暴露PHP配置", "fix": "删除phpinfo.php文件", "severity": "中"},
        {"path": "/info.php", "pattern": r"phpinfo|PHP Version", "risk": "phpinfo页面暴露", "fix": "删除info.php", "severity": "中"},
        {"path": "/test.php", "pattern": r"test|phpinfo", "risk": "测试文件残留", "fix": "移除测试文件", "severity": "低"},
        {"path": "/server-status", "pattern": r"Apache Server Status", "risk": "Apache服务器状态页暴露", "fix": "禁用mod_status或限制访问", "severity": "中"},
        {"path": "/server-info", "pattern": r"Apache Server Information", "risk": "Apache服务器信息页暴露", "fix": "禁用mod_info", "severity": "中"},

        # ===== 管理后台入口 =====
        {"path": "/admin", "pattern": r"login|admin", "risk": "管理后台入口暴露", "fix": "限制访问或使用强认证", "severity": "中"},
        {"path": "/administrator", "pattern": r"login|admin", "risk": "管理后台入口暴露", "fix": "限制访问", "severity": "中"},
        {"path": "/manage", "pattern": r"login|manage", "risk": "管理入口暴露", "fix": "限制访问", "severity": "中"},
        {"path": "/console", "pattern": r"login|console", "risk": "控制台入口暴露", "fix": "限制访问", "severity": "中"},
        {"path": "/wp-login.php", "pattern": r"wordpress|login", "risk": "WordPress登录入口暴露", "fix": "隐藏登录入口或启用双因素认证", "severity": "低"},

        # ===== 测试文件残留 =====
        {"path": "/test", "pattern": r"test|ok", "risk": "测试文件残留", "fix": "删除测试文件", "severity": "低"},
        {"path": "/debug/default/view", "pattern": r"debug|view", "risk": "调试视图残留", "fix": "移除调试视图", "severity": "中"},
        {"path": "/temp", "pattern": r"index|temp", "risk": "临时文件目录暴露", "fix": "移除临时目录", "severity": "低"},
        {"path": "/bak", "pattern": r"index|backup", "risk": "备份目录暴露", "fix": "移除备份目录或限制访问", "severity": "中"},
    ]

    async def run(self, target, options=None):
        options = options or {}
        timeout = options.get("timeout", 8)
        max_concurrency = options.get("max_concurrency", 20)
        return await self._scan_async(target, timeout, max_concurrency)

    async def _scan_async(self, target, timeout, max_concurrency):
        target = target.rstrip("/") if target.startswith(("http://", "https://")) else f"http://{target}".rstrip("/")
        sem = asyncio.Semaphore(max_concurrency)
        findings = []

        client_timeout = aiohttp.ClientTimeout(total=timeout)

        async def check(item):
            async with sem:
                url = target + item["path"]
                try:
                    async with aiohttp.ClientSession(timeout=client_timeout) as session:
                        async with session.get(url) as resp:
                            if resp.status == 200:
                                text = await resp.text(errors='ignore')
                                # 使用正则匹配特征
                                if re.search(item["pattern"], text, re.IGNORECASE):
                                    return {
                                        "path": item["path"],
                                        "url": url,
                                        "status_code": resp.status,
                                        "detail": item["risk"],
                                        "fix": item["fix"],
                                        "severity": item["severity"],
                                        "evidence": text[:200]  # 截取证据
                                    }
                except Exception:
                    pass
                return None

        tasks = [asyncio.create_task(check(item)) for item in self.CONFIG_CHECKS]
        results = await collect_as_completed(tasks)
        findings = [r for r in results if r]

        return {
            "target": target,
            "findings": findings,
            "total_tested": len(self.CONFIG_CHECKS),
            "detail": f"发现 {len(findings)} 个配置风险" if findings else "未发现配置风险"
        }