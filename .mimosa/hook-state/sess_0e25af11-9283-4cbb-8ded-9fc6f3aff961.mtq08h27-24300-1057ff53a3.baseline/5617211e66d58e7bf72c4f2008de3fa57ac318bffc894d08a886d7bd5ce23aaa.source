"""
Sentinel-X 授权渗透测试引擎（非 AI 基础能力）

面向"已获书面授权"的目标，验证登录态下的安全边界：

  - 双模式会话建立：
      manual：用户直接提供 Token / Cookie（Authorization: Bearer 或 Cookie 头）；
      auto  ：提供登录 URL + 表单字段名 + 凭据，引擎自动提交表单登录并接管 Cookie。

  - 会话维持：请求遇到 401/403 或被重定向到登录页时自动重新登录（auto 模式），
    manual 模式下标记会话失效并停止注入凭证，避免无效请求刷屏。

  - 探测能力：
      1. 越权访问（水平）：对发现的资源型 URL 中的 ID 参数/路径做相邻值替换，
         若替换后仍返回 200 且与"匿名会话"响应存在实质差异，判定可疑越权；
      2. 越权访问（垂直）：普通用户会话访问管理接口（/admin/*、/api/admin/* 等），
         若返回 200 且内容为真实管理页面（非登录页/SPA 兜底），标记可疑垂直越权；
      3. 私密信息泄露：携带会话访问常见敏感入口（/api/user/me 等），
         若匿名会话同样能拿到相同敏感数据 -> 判定未授权访问；
      4. 后台入口暴露：登录态可访问的管理路径在匿名态同样可访问 -> 未授权后台。

AI 五维分析自动执行（options 开关控制，默认全部开启）：
  - enable_dev_mindset        开发者思维匹配（模块一）→ evidence.dev_mindset_result
  - enable_ai_dataflow        数据流捕获 + AI 推理 + 黑盒测试（模块三）
                              → evidence.dataflow_findings / evidence.ai_test_results
  - enable_psychology_profile 开发者心理学画像（模块四）→ evidence.psychology_profile，
                              并用于黑盒测试建议的优先级重排
  - enable_assess_authz       越权判定 AI 复核（assess-authz）→ evidence.ai_assessment
  - enable_fuse_evidence      收尾多源证据融合（fuse-evidence）→ evidence.ai_fusion
五维结果由后端 VulnerabilityServiceImpl 按键名映射落库 vuln_evidence
（AI_DEV_MINDSET / AI_PSYCHOLOGY_PROFILE / AI_DATAFLOW_FINDING / AI_BLACKBOX_TEST / AI_FUSION）。

自动登录限制：登录页含验证码/动态 token（CSRF 一次性令牌等）特征时，
不支持自动登录，记录"不支持"日志并跳过，避免无限重试。

所有结论附原始请求/响应证据，confidence 分级输出，供前端溯源展示。
"""

import asyncio
import re
import uuid as uuid_lib
from difflib import SequenceMatcher
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlparse, parse_qs, urlencode, urlunparse

import aiohttp

from core import ai_assist
from core.ai_blackbox import execute_blackbox_tests, run_ai_blackbox_flow
from yarl import URL as yarl_url

from core.vuln_engine.base_engine import BaseVulnEngine
from utils.logger import get_logger

logger = get_logger(__name__)

ID_PATTERN = re.compile(r"\b(\d{1,10})\b")
UUID_PATTERN = re.compile(
    r"\b([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})\b"
)
# 常见登录判定关键字：响应中出现即认为会话被拦截
LOGIN_PAGE_HINTS = ("login", "signin", "unauthorized", "请登录", "403")
# SPA 兜底路由判定：替换 ID 的响应与"必然不存在"基线响应相似度超过该阈值 => SPA catch-all，非真实资源
DEFAULT_SIMILARITY_THRESHOLD = 0.92
# 有意义的响应体最小长度：过短的 200 响应不参与判定
MIN_MEANINGFUL_BODY = 50
# 路径尾部资源 ID（数字）检测：AI 黑盒测试 URL 构造用
_PATH_ID_RE = re.compile(r"/\d{1,10}(/?(?:[?#]|$))")
# 自动登录不支持的特征：验证码 / 动态 token（一次输错即永久跳过，避免无限重试）
CAPTCHA_HINTS = ("captcha", "vercode", "verify_code", "geetest", "recaptcha",
                 "验证码", "滑动验证", "人机验证", "csrf_token", "csrfmiddlewaretoken")
# 垂直越权探测的常见管理入口（普通用户令牌不应访问成功的路径）
ADMIN_PROBE_PATHS = [
    "/admin", "/admin/", "/admin/index", "/admin/dashboard", "/admin/users",
    "/admin/settings", "/api/admin", "/api/admin/users", "/api/admin/config",
    "/api/admin/dashboard", "/manage", "/console", "/system/users",
]
# 管理页面内容特征：命中越多越可能是真实管理后台而非兜底页
ADMIN_PAGE_HINTS = ("admin", "管理", "后台", "用户管理", "dashboard", "system", "role", "权限")


class AuthorizedPentestEngine(BaseVulnEngine):
    """授权渗透测试引擎：会话维持 + 越权/泄露探测"""

    def __init__(self):
        super().__init__()
        self.vuln_name = "越权访问"
        self.level = "高危"
        # 自动登录是否因验证码/动态 token 被判定为不支持（跳过后续重试）
        self._auto_login_unsupported = False
        # AI 授权研判开关（scan 每次 reset，默认开启；供 _compare_access 读取）
        self._enable_assess_authz = True

        self.sensitive_paths = [
            "/api/user/me", "/api/user/info", "/api/users", "/api/admin",
            "/admin", "/admin/index", "/api/config", "/api/logs",
            "/api/v1/me", "/user/profile", "/api/order/list",
        ]

    async def scan(self, target: str, options: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        options = options or {}
        base_url = self._normalize_base_url(target)
        timeout = options.get("timeout", 10)

        findings: List[Dict[str, Any]] = []
        # ===== AI 五维分析开关（默认全部开启，前端任务创建表单可逐项关闭）=====
        enable_dev_mindset = bool(options.get("enable_dev_mindset", True))
        enable_ai_dataflow = bool(options.get("enable_ai_dataflow", True))
        enable_psychology_profile = bool(options.get("enable_psychology_profile", True))
        enable_fuse_evidence = bool(options.get("enable_fuse_evidence", True))
        # assess-authz 在 _compare_access 内调用，经实例状态传递开关（每次 scan 重置）
        self._enable_assess_authz = bool(options.get("enable_assess_authz", True))
        # 五维分析结果统一汇总：scan 结束后写入主发现 evidence，
        # 由后端按 evidence 键名映射落库 vuln_evidence（AI_DEV_MINDSET 等类型）
        ai_summary: Dict[str, Any] = {}

        # ===== 1. 建立主会话（授权态）与匿名会话（对照态）=====
        try:
            session, session_info = await self._create_authorized_session(base_url, options, timeout)
        except Exception as e:
            return self.build_result(
                base_url,
                {"error": f"授权会话建立失败: {e}"},
                0,
                detail="授权会话建立失败，未执行渗透探测",
            )
        try:
            async with aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=timeout),
                connector=aiohttp.TCPConnector(ssl=False),
            ) as anon_session:
                # ===== 2. 发现登录态可访问的资源 URL =====
                crawl_urls = await self._discover_urls(session, base_url, options, timeout)

                # ===== 2.5 AI 五维分析：开发者思维匹配 + 心理学画像（模块一/四）=====
                # 两者互相独立、可并行；画像结果同时用于黑盒测试建议的优先级重排
                if enable_dev_mindset or enable_psychology_profile:
                    page_context = await self._collect_page_context(session, base_url, crawl_urls, timeout)
                    if enable_dev_mindset:
                        await self._run_dev_mindset_analysis(page_context, ai_summary)
                    if enable_psychology_profile:
                        await self._run_psychology_analysis(page_context, ai_summary)

                # ===== 3. 越权（水平）探测 =====
                idor = await self._check_idor(session, anon_session, session_info, crawl_urls, options, timeout)
                findings.extend(idor)

                # ===== 4. 越权（垂直）探测：普通用户访问管理接口 =====
                if options.get("enable_vertical_check", True):
                    vertical = await self._check_vertical(session, anon_session, session_info,
                                                          base_url, options, timeout)
                    findings.extend(vertical)

                # ===== 5. 私密信息 / 后台未授权探测 =====
                leak = await self._check_sensitive(session, anon_session, session_info, base_url, timeout)
                findings.extend(leak)

                # ===== 6. AI 黑盒数据流追踪（模块三/四，默认开启）=====
                # 开关：enable_ai_dataflow（完整链路：捕获→关键词→图→AI 推理→黑盒验证），
                # 或直接注入 ai_test_suggestions（AI 中台 analyze-dataflow 的 risk_findings）。
                # 心理学画像（psychology_profile）用于测试动作优先级排序。
                if enable_ai_dataflow or options.get("ai_test_suggestions"):
                    flow_options = dict(options)
                    flow_options["enable_ai_dataflow"] = enable_ai_dataflow
                    profile = ai_summary.get("psychology_profile")
                    if profile:
                        flow_options["psychology_profile"] = profile
                    flow_result = await self._run_ai_blackbox_flow(
                        session, anon_session, session_info, base_url, flow_options, timeout)
                    findings.extend(flow_result.get("findings") or [])
                    if flow_result.get("dataflow_findings"):
                        ai_summary["dataflow_findings"] = {
                            "findings": flow_result["dataflow_findings"],
                            "keywords_count": len(flow_result.get("keywords") or []),
                            "capture_enabled": flow_result.get("capture_enabled"),
                            "note": "Playwright 捕获数据流 + AI 中台 analyze-dataflow 推理结果",
                        }
                    ai_summary["ai_test_results"] = {
                        "suggestions_total": flow_result.get("suggestions_total", 0),
                        "confirmed_findings": len(flow_result.get("findings") or []),
                        "findings": [
                            {
                                "url": f.get("target"),
                                "risk_type": (f.get("evidence") or {}).get("ai_blackbox", {}).get("risk_type"),
                                "param": (f.get("evidence") or {}).get("ai_blackbox", {}).get("param"),
                                "confidence": f.get("confidence"),
                            }
                            for f in (flow_result.get("findings") or [])
                        ],
                        "note": "AI 测试建议已自动落地为黑盒请求（四段对照 + assess-authz 复核）",
                    }
        finally:
            await session.close()

        # ===== 7. 收尾：主发现携带五维分析结果 =====
        if not findings:
            # 无漏洞发现时五维结果仍随任务 resultJson 保存（后端 confidence<=0 不入库漏洞），
            # 供 AI 助手"扫描任务分析历史"与后续人工研判引用
            if ai_summary:
                return self.build_result(
                    base_url, ai_summary, 0,
                    detail="未发现越权/未授权风险（AI 五维分析已完成，结果随任务保存）")
            return self.build_result(base_url, None, 0, detail="未发现越权/未授权风险")

        # ===== 8. AI 多源证据融合（fail-open）=====
        # 汇总本次渗透的多条发现（越权/泄露/未授权）交给 AI 中台加权融合，
        # 输出综合置信度与推理说明，附加到返回结果（取首条发现作为主结论载体）。
        primary = findings[0]
        if enable_fuse_evidence:
            fusion = await ai_assist.fuse_evidence([
                {
                    "type": (f.get("evidence") or {}).get("type", "pentest_finding"),
                    "data": f"{f.get('vuln_name', '')} {f.get('detail', '')}"[:400],
                    "confidence": float(f.get("confidence") or 0.5),
                }
                for f in findings
            ])
            if fusion and isinstance(primary.get("evidence"), dict):
                primary["evidence"]["ai_fusion"] = {
                    "fused_score": fusion.get("fused_score"),
                    "risk_level": fusion.get("risk_level"),
                    "reasoning": fusion.get("reasoning"),
                    "evidence_count": fusion.get("evidence_count"),
                    "model": fusion.get("model"),
                    "note": "AI 中台多源证据融合研判（本次渗透全部发现）",
                }
        # 五维分析结果写入主发现 evidence：后端 VulnerabilityServiceImpl 按键名映射
        # 落库 vuln_evidence（AI_DEV_MINDSET/AI_PSYCHOLOGY_PROFILE/AI_DATAFLOW_FINDING/
        # AI_BLACKBOX_TEST），漏洞详情各标签页优先展示自动结果
        if isinstance(primary.get("evidence"), dict):
            for key in ("dev_mindset_result", "psychology_profile",
                        "dataflow_findings", "ai_test_results"):
                if key in ai_summary:
                    primary["evidence"][key] = ai_summary[key]
        # 返回第一条（与弱口令引擎保持同一返回协议）
        return primary

    # ------------------------------------------------------------------
    # AI 五维分析（模块一/四自动执行）
    # ------------------------------------------------------------------

    async def _collect_page_context(self, session, base_url, crawl_urls, timeout) -> Dict[str, Any]:
        """收集目标页面上下文：主页响应（头/体）+ 发现的 JS 文件与 API 路径模式。

        供开发者思维匹配（代码特征/API 模式/框架痕迹）与心理学画像（代码片段）使用，
        单次请求 + 纯字符串解析，fail-open：主页获取失败时仅依赖已发现的 URL 列表。
        """
        home_headers: Dict[str, str] = {}
        home_body = ""
        try:
            async with session.get(base_url, ssl=False) as resp:
                home_headers = {k.lower(): v for k, v in resp.headers.items()}
                home_body = await resp.text(errors="ignore")
        except Exception as e:
            logger.debug(f"主页上下文获取失败（继续使用已发现 URL）: {e}")

        js_files = [u for u in crawl_urls if urlparse(u).path.lower().endswith(".js")]
        api_paths = sorted({urlparse(u).path for u in crawl_urls if "/api/" in urlparse(u).path})

        # 内联脚本片段：心理学画像的代码素材（上限 20 段 × 4000 字符）
        snippets = [
            s.strip()[:4000] for s in re.findall(r"<script[^>]*>(.*?)</script>", home_body, re.S | re.I)
            if len(s.strip()) > 50
        ][:20]

        framework_markers = ("vue", "react", "angular", "jquery", "layui", "element-ui",
                             "bootstrap", "next.js", "nuxt", "spring", "shiro", "thinkphp",
                             "django", "laravel", "express", "gin")
        framework_hints = set()
        for marker in framework_markers:
            if marker in home_body.lower() or any(marker in h for h in home_headers.values()):
                framework_hints.add(marker)
        for header in ("server", "x-powered-by"):
            if home_headers.get(header):
                framework_hints.add(home_headers[header].strip()[:60])

        return {
            "base_url": base_url,
            "crawl_urls": crawl_urls,
            "js_files": js_files[:50],
            "api_paths": api_paths[:50],
            "code_snippets": snippets,
            "framework_hints": sorted(framework_hints)[:30],
            "page_html": home_body[:100000],
        }

    async def _run_dev_mindset_analysis(self, page_context: Dict[str, Any],
                                        ai_summary: Dict[str, Any]) -> None:
        """开发者思维匹配（模块一）：代码特征 + API 模式 + 框架痕迹 → analyze-dev-mindset。"""
        try:
            js_files = page_context.get("js_files") or []
            api_paths = page_context.get("api_paths") or []
            framework_hints = page_context.get("framework_hints") or []
            # 代码特征：从 JS 文件与 API 路径模式归纳（供 AI 匹配开发者思维模式）
            code_features = []
            if js_files:
                code_features.append(f"前端包含 {len(js_files)} 个 JS 资源文件（SPA/富客户端特征）")
            if api_paths:
                code_features.append(f"发现 {len(api_paths)} 个 API 接口路径，资源 ID 直接暴露于 URL")
            code_features.extend(f"API 路径模式: {p}" for p in api_paths[:10])
            if not code_features and not framework_hints:
                return
            result = await ai_assist.analyze_dev_mindset(code_features, api_paths, framework_hints)
            if result:
                ai_summary["dev_mindset_result"] = result
                logger.info("AI 开发者思维匹配完成："
                            f"预判漏洞类型 {result.get('predicted_vuln_types')}")
        except Exception as e:
            # fail-open：开发者思维分析失败不影响扫描主流程
            logger.debug(f"开发者思维分析异常（已跳过）: {e}")

    async def _run_psychology_analysis(self, page_context: Dict[str, Any],
                                       ai_summary: Dict[str, Any]) -> None:
        """开发者心理学画像（模块四）：代码片段 → analyze-developer-psychology。

        画像结果用于黑盒测试建议的优先级重排（见 ai_blackbox.prioritize_by_psychology），
        并随扫描结果落库供前端"心理学画像"标签页优先展示。
        """
        try:
            snippets = page_context.get("code_snippets") or []
            if not snippets:
                logger.info("心理学画像：页面无内联脚本片段，跳过（可人工在面板补充分析）")
                return
            result = await ai_assist.analyze_developer_psychology(
                code_snippets=snippets,
                repo_metadata={
                    "target": page_context.get("base_url"),
                    "framework_hints": page_context.get("framework_hints") or [],
                    "snippet_count": len(snippets),
                })
            if result:
                ai_summary["psychology_profile"] = result
                logger.info("AI 开发者心理学画像完成，将用于测试优先级重排")
        except Exception as e:
            # fail-open：心理学画像失败不影响扫描主流程
            logger.debug(f"心理学画像分析异常（已跳过）: {e}")

    # ------------------------------------------------------------------
    # 会话建立与维持
    # ------------------------------------------------------------------

    async def _create_authorized_session(self, base_url, options, timeout) -> Tuple[aiohttp.ClientSession, Dict[str, Any]]:
        """
        返回 (已授权会话, 会话信息)。
        会话信息包含 mode(manual/auto)、凭证、以及 relogin 所需参数（auto 模式）。
        """
        connector = aiohttp.TCPConnector(ssl=False)
        session = aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=timeout),
            connector=connector,
        )
        token = options.get("token")
        cookie_str = options.get("cookie")
        login_url = options.get("login_url")
        username = options.get("username")
        password = options.get("password")
        username_field = options.get("username_field", "username")
        password_field = options.get("password_field", "password")

        info: Dict[str, Any] = {"mode": "manual", "token": token}

        headers = {}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        if cookie_str:
            self._inject_cookie_header(session, base_url, cookie_str)

        if not token and not cookie_str and login_url and username and password:
            # auto 模式：表单登录，成功后 Cookie 由 CookieJar 自动维持
            ok = await self._form_login(session, urljoin(base_url, login_url),
                                        username, password, username_field, password_field, timeout)
            if not ok:
                await session.close()
                raise RuntimeError(f"自动登录失败: {login_url}")
            info.update({"mode": "auto", "login_url": urljoin(base_url, login_url),
                         "username": username, "password": password,
                         "username_field": username_field, "password_field": password_field})
        elif token or cookie_str:
            # manual 模式下验证凭证有效性
            status, _ = await self._request(session, base_url, timeout)
            if status in (401, 403):
                logger.warning("提供的 Token/Cookie 似乎无效（首个请求即 401/403）")
        else:
            await session.close()
            raise RuntimeError("缺少授权凭证：请提供 token/cookie（manual）或 login_url+username+password（auto）")

        info["headers"] = headers
        return session, info

    @staticmethod
    def _inject_cookie_header(session: aiohttp.ClientSession, base_url: str, cookie_str: str) -> None:
        """把 'k1=v1; k2=v2' 形式的 Cookie 注入 CookieJar"""
        parsed = urlparse(base_url)
        origin = f"{parsed.scheme}://{parsed.netloc}"
        try:
            import http.cookies
            jar = session.cookie_jar
            simple = http.cookies.SimpleCookie()
            simple.load(cookie_str)
            for key, morsel in simple.items():
                jar.update_cookies({key: morsel.value}, yarl_url(origin))
        except Exception as e:
            logger.warning(f"Cookie 注入失败: {e}")

    async def _form_login(self, session, login_url, username, password, uf, pf, timeout) -> bool:
        # 先取登录页，识别验证码/动态 token 特征：命中即放弃自动登录并记录"不支持"，
        # 避免每次 401/403 都重试登录造成无限循环
        try:
            status, page = await self._request(session, login_url, timeout)
            page_body = (page.get("body", "") or "").lower()
            if any(h in page_body for h in CAPTCHA_HINTS):
                logger.warning(f"登录页含验证码/动态 token 特征（{login_url}），"
                               f"自动登录不支持，已跳过并记录日志；请改用 manual 模式提供 Token/Cookie")
                self._auto_login_unsupported = True
                return False
        except Exception as e:
            logger.debug(f"登录页预取失败（继续尝试提交表单）: {e}")

        try:
            async with session.post(login_url, data={uf: username, pf: password},
                                    allow_redirects=True, ssl=False) as resp:
                text = await resp.text(errors="ignore")
                # 登录成功判定：响应 2xx/3xx 且未停留在登录页；
                # 提交后响应出现验证码特征同样视为不支持（动态 token 场景）
                lowered = text.lower()[:2000]
                if any(h in lowered for h in CAPTCHA_HINTS):
                    logger.warning(f"登录响应含验证码/动态 token 特征，自动登录不支持，已跳过重试")
                    self._auto_login_unsupported = True
                    return False
                if resp.status < 400 and not any(h in lowered for h in ("login", "密码错误", "登录失败")):
                    return True
                return False
        except Exception as e:
            logger.warning(f"表单登录异常: {e}")
            return False

    async def _ensure_session(self, session, session_info, url, timeout) -> Tuple[int, Any]:
        """带会话维持的请求：401/403 时 auto 模式重登一次。

        每个会话最多重登一次（失败即标记 login_unsupported / relogin_failed），
        验证码/动态 token 场景直接跳过，避免对每个 URL 反复重试。
        """
        status, resp_info = await self._request(session, url, timeout)
        if (
            status in (401, 403)
            and session_info.get("mode") == "auto"
            and not self._auto_login_unsupported
            and not session_info.get("relogin_failed")
        ):
            ok = await self._form_login(
                session, session_info["login_url"], session_info["username"], session_info["password"],
                session_info.get("username_field", "username"), session_info.get("password_field", "password"),
                timeout,
            )
            if ok:
                status, resp_info = await self._request(session, url, timeout)
            else:
                session_info["relogin_failed"] = True
        return status, resp_info

    # ------------------------------------------------------------------
    # 请求与发现
    # ------------------------------------------------------------------

    async def _request(self, session, url, timeout, headers=None) -> Tuple[int, Dict[str, Any]]:
        try:
            async with session.get(url, headers=headers, allow_redirects=False, ssl=False) as resp:
                body = await resp.text(errors="ignore")
                return resp.status, {
                    "status": resp.status,
                    "headers": dict(resp.headers),
                    "body": body[:2000],
                    "length": len(body),
                }
        except Exception as e:
            return -1, {"error": str(e)}

    async def _discover_urls(self, session, base_url, options, timeout) -> List[str]:
        """从首页 HTML/JS 提取登录态可见的资源 URL（含 ID 的优先）"""
        urls: List[str] = []
        status, resp = await self._request(session, base_url, timeout)
        if status != 200:
            return urls
        body = resp.get("body", "")
        for match in re.findall(r'(?:href|src|action|url)\s*[=:]\s*["\']([^"\' ]+)["\']', body, re.I):
            if match.startswith("#") or match.startswith("javascript:"):
                continue
            full = urljoin(base_url, match)
            if urlparse(full).netloc == urlparse(base_url).netloc and full not in urls:
                urls.append(full)
        # 用户自定义探测路径
        for p in options.get("probe_paths", []) or []:
            full = urljoin(base_url, p)
            if full not in urls:
                urls.append(full)
        return urls[:100]

    # ------------------------------------------------------------------
    # 越权 / 泄露探测
    # ------------------------------------------------------------------

    async def _check_idor(self, session, anon_session, session_info, urls, options, timeout) -> List[Dict[str, Any]]:
        """
        水平越权探测（误报抑制增强版）：

        1. ID 形态支持：数字 ID 与 UUID 两种形态分别替换为相邻值/等价 UUID；
        2. SPA 基线去误报：先请求一个"必然不存在"的基线 ID，若替换目标的响应与基线
           高度相似（默认 > 0.92），判定为 SPA catch-all 兜底页，跳过报告；
        3. 置信度分级：匿名 401/403 + 授权 200 为高置信（0.85）；匿名 200 但内容
           与授权态不同为可疑（0.7）；响应体过短（< MIN_MEANINGFUL_BODY）不判定；
        4. 阈值可配：idor_min_confidence（默认 0.6）与 similarity_threshold 支持通过
           options 传入，证据中附带基线对比数据供人工复核。
        """
        findings = []
        sem = asyncio.Semaphore(4)
        similarity_threshold = float(options.get("similarity_threshold", DEFAULT_SIMILARITY_THRESHOLD))
        min_confidence = float(options.get("idor_min_confidence", 0.6))

        async def probe(url: str):
            async with sem:
                parsed = urlparse(url)
                qs = parse_qs(parsed.query)
                # 形态1：查询串中的 ID 参数（数字或 UUID）
                id_params = [
                    k for k, v in qs.items()
                    if v and (ID_PATTERN.fullmatch(v[0] or "") or UUID_PATTERN.fullmatch(v[0] or ""))
                ]
                if id_params:
                    for param in id_params:
                        original = qs[param][0]
                        shifted = self._shift_id(original)
                        if shifted is None:
                            continue
                        alt_qs = {k: v for k, v in qs.items()}
                        alt_qs[param] = [shifted]
                        alt_url = urlunparse(parsed._replace(query=urlencode(alt_qs, doseq=True)))
                        result = await self._compare_access(
                            session, anon_session, session_info, alt_url, timeout,
                            f"查询参数 {param}={original} -> {shifted}",
                            similarity_threshold, min_confidence,
                        )
                        if result:
                            findings.append(result)
                            return
                    return
                # 形态2：路径末尾的数字 ID 或 UUID（/api/order/123、/api/user/<uuid>）
                m = re.search(r"/(\d{1,10}|[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})(?:/?$|[/?#])", url)
                if m:
                    original = m.group(1)
                    shifted = self._shift_id(original)
                    if shifted is None:
                        return
                    alt_url = url[:m.start(1)] + shifted + url[m.end(1):]
                    result = await self._compare_access(
                        session, anon_session, session_info, alt_url, timeout,
                        f"路径 ID {original} -> {shifted}",
                        similarity_threshold, min_confidence,
                    )
                    if result:
                        findings.append(result)

        await asyncio.gather(*[probe(u) for u in urls], return_exceptions=True)
        return findings

    @staticmethod
    def _shift_id(original: str) -> Optional[str]:
        """
        生成"他人资源"替换 ID：
        数字 ID -> 相邻值（偶数+1/奇数-1，保持位数接近）；
        UUID   -> 同格式的确定性变体（uuid5 基于原值派生，保证可复现）。
        """
        if ID_PATTERN.fullmatch(original):
            num = int(original)
            shifted = num + 1 if num % 2 == 0 else num - 1
            return str(shifted)
        if UUID_PATTERN.fullmatch(original):
            return str(uuid_lib.uuid5(uuid_lib.NAMESPACE_URL, f"sentinel-idor-{original}"))
        return None

    @staticmethod
    def _similarity(a: str, b: str) -> float:
        """响应体相似度 [0,1]，用于 SPA 兜底页识别与内容差异量化"""
        if not a and not b:
            return 1.0
        if len(a) > 20000 or len(b) > 20000:
            a, b = a[:20000], b[:20000]
        return SequenceMatcher(None, a, b).ratio()

    async def _compare_access(
        self, session, anon_session, session_info, alt_url, timeout, desc,
        similarity_threshold: float, min_confidence: float,
    ) -> Optional[Dict[str, Any]]:
        """
        四段对照（替代旧三段对照）：
          1. 基线：授权态访问"必然不存在"的 ID —— 识别 SPA catch-all 兜底页；
          2. 授权态访问替换 ID（他人资源）；
          3. 匿名态访问替换 ID。
        判定与置信度：
          - 授权态 200 且与基线相似度 > threshold => SPA 兜底，跳过（消除最大误报源）；
          - 匿名 401/403 且授权 200 => 高置信越权（0.85）；
          - 匿名 200 但内容与授权态相似度 < threshold => 可疑越权（0.7）；
          - 匿名 200 且内容与授权态高度一致 => 公开资源，不报。
        """
        # 基线：把替换 ID 换成必然不存在的值（超长数字/新 UUID）
        baseline_url = self._build_baseline_url(alt_url)
        base_status, base_resp = await self._ensure_session(session, session_info, baseline_url, timeout)

        auth_status, auth_resp = await self._ensure_session(session, session_info, alt_url, timeout)
        if auth_status != 200 or len(auth_resp.get("body", "")) < MIN_MEANINGFUL_BODY:
            return None

        auth_body = auth_resp.get("body", "")
        # SPA 兜底页识别：与"必然不存在"基线高度相似 => 非真实资源
        if base_status == 200 and self._similarity(auth_body, base_resp.get("body", "")) > similarity_threshold:
            return None

        anon_status, anon_resp = await self._request(anon_session, alt_url, timeout)
        anon_body = anon_resp.get("body", "")

        if anon_status in (401, 403) or (300 <= anon_status < 400):
            confidence = 0.85
        elif anon_status == 200:
            sim = self._similarity(auth_body, anon_body)
            if sim > similarity_threshold:
                # 匿名态拿到几乎相同内容：属于未授权访问而非越权，由 sensitive 检测报告
                return None
            # 内容 + 长度双因子：长度差异过大说明两者本就是不同页面（如 SPA 不同路由
            # 渲染结果），误报概率高，降低置信度；长度接近但内容不同才更可疑
            auth_len, anon_len = max(len(auth_body), 1), max(len(anon_body), 1)
            length_similarity = min(auth_len, anon_len) / max(auth_len, anon_len)
            combined = 0.6 * sim + 0.4 * length_similarity
            if combined > similarity_threshold:
                return None
            confidence = 0.75 if length_similarity > 0.5 else 0.6
        else:
            return None

        if confidence < min_confidence:
            return None

        auth_len_out, anon_len_out = auth_resp.get("length"), anon_resp.get("length")
        length_similarity = (
            round(min(auth_len_out, anon_len_out) / max(auth_len_out, anon_len_out, 1), 3)
            if auth_len_out and anon_len_out else None
        )

        evidence = {
            "type": "horizontal_idor",
            "desc": desc,
            "confidence_level": "high" if confidence >= 0.8 else "suspicious",
            "authorized_response": {"status": auth_status, "length": auth_len_out,
                                    "snippet": auth_body[:300]},
            "anonymous_response": {"status": anon_status, "length": anon_len_out,
                                   "snippet": anon_body[:300]},
            "baseline_response": {"status": base_status, "length": base_resp.get("length"),
                                  "note": "必然不存在的ID，用于排除SPA兜底页误报"},
            "similarity": {
                "auth_vs_anonymous": round(self._similarity(auth_body, anon_body), 3),
                "length_similarity": length_similarity,
                "similarity_threshold": similarity_threshold,
                "note": "内容相似度与长度相似度结合判定，长度差异过大时下调置信度",
            },
            "review_hint": "置信度分级仅供筛查参考，确认越权请在业务侧以受控账号复核",
        }

        # ===== AI 辅助研判（授权渗透 AI 增强，fail-open）=====
        # 把授权态/匿名态响应交给 AI 中台复核：risk_type 判定 + 置信度交叉验证。
        # AI 判定存在风险时取两者较高置信度；AI 判 none 时保留规则结论并标注分歧，不自动丢弃。
        # 开关 enable_assess_authz 由 scan() 经实例状态传入（默认开启）。
        ai_result = None
        if getattr(self, "_enable_assess_authz", True):
            ai_result = await ai_assist.assess_authz(
                alt_url, "GET",
                {"status": auth_status, "body": auth_body},
                {"status": anon_status, "body": anon_body},
            )
        if ai_result:
            evidence["ai_assessment"] = {
                "risk_type": ai_result.get("risk_type"),
                "confidence": ai_result.get("confidence"),
                "explanation": ai_result.get("explanation"),
                "model": ai_result.get("model"),
                "note": "AI 中台复核结果（授权态 vs 匿名态响应对比）",
            }
            try:
                ai_conf = float(ai_result.get("confidence") or 0)
                if ai_result.get("risk_type") and ai_result["risk_type"] != "none" and ai_conf > confidence:
                    confidence = min(round(ai_conf, 4), 0.95)
            except (TypeError, ValueError):
                pass

        return self.build_result(
            alt_url,
            evidence,
            confidence,
            vuln_name="越权访问（水平）",
            level="高危",
            detail=f"使用授权会话访问他人资源成功（{desc}），疑似水平越权",
        )

    async def _check_vertical(self, session, anon_session, session_info, base_url,
                              options, timeout) -> List[Dict[str, Any]]:
        """
        垂直越权探测：用普通用户会话访问管理接口（/admin/*、/api/admin/* 等）。

        判定逻辑（降低误报优先）：
          1. 授权态（普通用户）必须返回 200 且响应体有意义（>= MIN_MEANINGFUL_BODY）；
          2. 响应体不能是登录页/无权限提示（LOGIN_PAGE_HINTS 命中即视为被拦截，跳过）；
          3. 匿名态对照：401/403/重定向 => 说明该接口有访问控制，而普通用户却拿到了
             内容 —— 可疑垂直越权；匿名态也 200 且内容相似 => 公开页面，跳过；
          4. 内容佐证：响应命中 ADMIN_PAGE_HINTS 越多越可能是真实管理后台，
             置信度随之提高（0.6 -> 0.8），全部为可疑级，需人工复核。
        """
        findings = []
        sem = asyncio.Semaphore(4)
        similarity_threshold = float(options.get("similarity_threshold", DEFAULT_SIMILARITY_THRESHOLD))
        # 允许用户通过 options["admin_probe_paths"] 追加自定义管理路径
        paths = list(ADMIN_PROBE_PATHS)
        for p in options.get("admin_probe_paths", []) or []:
            if p not in paths:
                paths.append(p)

        async def probe(path: str):
            async with sem:
                url = urljoin(base_url, path)
                auth_status, auth_resp = await self._ensure_session(session, session_info, url, timeout)
                if auth_status != 200:
                    return
                auth_body = auth_resp.get("body", "")
                if len(auth_body) < MIN_MEANINGFUL_BODY:
                    return
                # 被拦截（登录页/403 提示页）：访问控制生效，非越权
                if any(h in auth_body.lower() for h in LOGIN_PAGE_HINTS):
                    return

                anon_status, anon_resp = await self._request(anon_session, url, timeout)
                anon_body = anon_resp.get("body", "")
                if anon_status == 200:
                    # 匿名态与授权态内容高度一致 => 公开页面，不报（由未授权检测处理）
                    if self._similarity(auth_body, anon_body) > similarity_threshold:
                        return

                hint_hits = sum(1 for h in ADMIN_PAGE_HINTS if h in auth_body.lower())
                if hint_hits == 0:
                    # 无任何管理页面特征，内容佐证不足，跳过以降低误报
                    return
                confidence = min(0.6 + 0.05 * hint_hits, 0.8)
                if anon_status not in (401, 403) and not (300 <= anon_status < 400):
                    # 匿名态未明确拒绝（如同样 200 但内容不同），证据更弱
                    confidence = min(confidence, 0.65)

                findings.append(self.build_result(
                    url,
                    {
                        "type": "vertical_privilege_escalation",
                        "desc": f"普通用户会话访问管理接口 {path} 返回 200",
                        "confidence_level": "high" if confidence >= 0.8 else "suspicious",
                        "admin_hint_hits": hint_hits,
                        "authorized_response": {"status": auth_status, "length": auth_resp.get("length"),
                                                "snippet": auth_body[:300]},
                        "anonymous_response": {"status": anon_status, "length": anon_resp.get("length"),
                                               "snippet": anon_body[:300]},
                        "review_hint": "垂直越权结论需人工复核：请确认该账号角色确实不应访问该接口",
                    },
                    confidence,
                    vuln_name="越权访问（垂直）",
                    level="高危",
                    detail=f"普通用户令牌可访问管理接口 {path}，疑似垂直越权",
                ))

        await asyncio.gather(*[probe(p) for p in paths], return_exceptions=True)
        return findings

    @staticmethod
    def _build_baseline_url(alt_url: str) -> str:
        """把 URL 中的替换 ID 再换成必然不存在的值，作为 SPA 兜底页基线"""
        baseline = re.sub(
            r"/\d{1,10}(?=/?(?:[?#]|$))",
            "/999999999999",
            alt_url,
        )
        baseline = UUID_PATTERN.sub(lambda m: str(uuid_lib.uuid4()), baseline)
        parsed = urlparse(baseline)
        qs = parse_qs(parsed.query)
        if qs:
            new_qs = {
                k: ([str(int(v[0]) + 10 ** 9) if ID_PATTERN.fullmatch(v[0] or "") else str(uuid_lib.uuid4())] if v else v)
                for k, v in qs.items()
            }
            baseline = urlunparse(parsed._replace(query=urlencode(new_qs, doseq=True)))
        return baseline

    async def _run_ai_blackbox_flow(self, session, anon_session, session_info,
                                    base_url, options, timeout) -> Dict[str, Any]:
        """AI 黑盒数据流追踪完整链路（模块三 3.5 / 模块四 4.4），实现见 core/ai_blackbox.py。
        返回 {findings, dataflow_findings, keywords, suggestions_total, capture_enabled}"""
        return await run_ai_blackbox_flow(self, session, anon_session, session_info,
                                          base_url, options, timeout)

    async def ai_blackbox_test(self, session, anon_session, session_info, base_url,
                               suggestions: List[Dict[str, Any]], options: Dict[str, Any],
                               timeout: float) -> List[Dict[str, Any]]:
        """黑盒测试执行器（模块三 3.5）：AI 测试建议 → 替换 ID 请求 → 响应差异 → AI 复核。
        实现见 core/ai_blackbox.execute_blackbox_tests。"""
        return await execute_blackbox_tests(self, session, anon_session, session_info,
                                            base_url, suggestions, options, timeout)

    async def _check_sensitive(self, session, anon_session, session_info, base_url, timeout) -> List[Dict[str, Any]]:
        findings = []
        sem = asyncio.Semaphore(4)

        async def probe(path: str):
            async with sem:
                url = urljoin(base_url, path)
                auth_status, auth_resp = await self._ensure_session(session, session_info, url, timeout)
                if auth_status != 200:
                    return
                # 含敏感特征的响应才算有价值
                sensitive_hint = any(
                    k in auth_resp.get("body", "").lower()
                    for k in ("password", "token", "secret", "id_card", "phone", "email", "apikey")
                )
                if not sensitive_hint:
                    return
                anon_status, anon_resp = await self._request(anon_session, url, timeout)
                if anon_status == 200 and anon_resp.get("length") == auth_resp.get("length"):
                    findings.append(self.build_result(
                        url,
                        {
                            "type": "unauthorized_access",
                            "anonymous_response": {"status": anon_status, "length": anon_resp.get("length"),
                                                   "snippet": anon_resp.get("body", "")[:300]},
                            "authorized_response": {"status": auth_status, "length": auth_resp.get("length"),
                                                    "snippet": auth_resp.get("body", "")[:300]},
                        },
                        0.8,
                        vuln_name="未授权访问敏感信息",
                        level="高危",
                        detail=f"敏感接口 {path} 无需登录即可访问，存在私密信息泄露",
                    ))

        await asyncio.gather(*[probe(p) for p in self.sensitive_paths], return_exceptions=True)
        return findings

    @staticmethod
    def _normalize_base_url(target: str) -> str:
        t = target.strip().rstrip("/")
        if not t.startswith(("http://", "https://")):
            t = f"http://{t}"
        return t
