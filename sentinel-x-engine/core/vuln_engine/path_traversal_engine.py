"""
Sentinel-X 路径穿越检测引擎（v6）
支持：Linux/Windows 双平台，16+ 种编码绕过，payload 库驱动
防误报：基线对比 + 404过滤 + 响应长度异常检测
"""

import re
import urllib.parse
from typing import Dict, Any, Optional, List

import aiohttp

from core.payload_transformer import PayloadLibrary, PayloadTransformer
from core.vuln_engine.base_engine import BaseVulnEngine
from utils.logger import get_logger

logger = get_logger(__name__)


class PathTraversalEngine(BaseVulnEngine):
    """路径穿越检测引擎"""

    def __init__(self):
        super().__init__()
        self.vuln_name = "路径穿越"
        self.level = "高危"
        self.transformer = PayloadTransformer()

        # 文件内容特征（Linux/Windows）
        self.signatures = {
            "linux": [
                r"root:.*:0:0:",           # /etc/passwd
                r"daemon:.*:1:1:",
                r"bin:.*:2:2:",
                r"^root:[^:]+:",           # /etc/shadow
                r"localhost\s+localhost",  # /etc/hosts
                r"PATH=",                  # /proc/self/environ
                r"USER=",
                r"HOME=",
                r"XDG_",
            ],
            "windows": [
                r"\[fonts\]",              # win.ini
                r"\[extensions\]",
                r"for 16-bit app support",
                r"\[mail\]",
                r"\[mci extensions\]",
                r"\[drivers\]",
            ]
        }

        # 404 页面特征
        self._404_patterns = [
            r"404 not found",
            r"page not found",
            r"找不到页面",
            r"不存在",
            r"not found",
            r"error 404",
        ]

    async def scan(self, target: str, options: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """
        执行路径穿越扫描
        options:
          - timeout: 请求超时
          - user_agent: UA
          - cookies: dict
          - headers: dict
          - follow_redirects: bool
          - max_variants: 每个payload生成变体数
          - platform: 指定平台 (linux/windows/both)，默认 both
        """
        options = options or {}
        timeout = options.get("timeout", 10)
        user_agent = options.get("user_agent", "Mozilla/5.0")
        follow_redirects = options.get("follow_redirects", True)
        max_variants = options.get("max_variants", 8)
        platform_filter = options.get("platform", "both")

        params = self._extract_params(target)
        if not params:
            return self.build_result(target, None, 0, detail="未发现可测试参数")

        headers = {"User-Agent": user_agent}
        if options.get("cookies"):
            headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in options["cookies"].items())
        if options.get("headers"):
            headers.update(options["headers"])

        timeout_obj = aiohttp.ClientTimeout(total=timeout)
        connector = aiohttp.TCPConnector(ssl=options.get("verify_ssl", False))

        async with self.session_scope(options, timeout_obj=timeout_obj,
                                       connector=connector, headers=headers) as session:
            baseline_text, baseline_status = await self._fetch(session, target, follow_redirects)
            if baseline_text is None:
                return self.build_result(target, None, 0, detail="无法获取基线响应")

            all_payloads = PayloadLibrary.payloads("path_traversal")
            if not all_payloads:
                logger.warning("未找到 path_traversal payload，使用备用列表")
                all_payloads = self._fallback_payloads()

            for param, value in params.items():
                for item in all_payloads:
                    raw_payload = item["payload"]
                    item_platform = item.get("platform", "both")

                    if platform_filter != "both" and platform_filter != item_platform:
                        continue

                    variants = self.transformer.generate_variants(raw_payload, max_variants=max_variants)
                    if raw_payload not in variants:
                        variants.insert(0, raw_payload)

                    for variant in variants:
                        test_url = self._replace_param(target, param, value + variant)
                        resp_text, status = await self._fetch(session, test_url, follow_redirects)
                        if resp_text is None:
                            continue

                        if self._is_404(resp_text, status):
                            continue

                        if not self._is_length_plausible(baseline_text, resp_text):
                            continue

                        detected_platform = self._contains_signature(resp_text)
                        if detected_platform:
                            if not self._contains_signature(baseline_text):
                                evidence = {
                                    "param": param,
                                    "payload": variant,
                                    "original_payload": raw_payload,
                                    "platform": detected_platform,
                                    "response_snippet": resp_text[:500],
                                }
                                return self.build_result(
                                    target, evidence, 0.9,
                                    detail=f"路径穿越成功（{detected_platform} 特征匹配）"
                                )

        return self.build_result(target, None, 0, detail="未发现路径穿越")

    def _fallback_payloads(self) -> List[Dict]:
        """备用 payload"""
        return [
            {"payload": "../../etc/passwd", "platform": "linux"},
            {"payload": "../../../etc/passwd", "platform": "linux"},
            {"payload": "..\\..\\windows\\win.ini", "platform": "windows"},
            {"payload": "..\\..\\..\\windows\\win.ini", "platform": "windows"},
        ]

    def _contains_signature(self, text: str) -> Optional[str]:
        if not text:
            return None
        for pat in self.signatures["linux"]:
            if re.search(pat, text, re.IGNORECASE):
                return "linux"
        for pat in self.signatures["windows"]:
            if re.search(pat, text, re.IGNORECASE):
                return "windows"
        return None

    def _is_404(self, text: str, status: int) -> bool:
        if status == 404:
            return True
        for p in self._404_patterns:
            if re.search(p, text, re.IGNORECASE):
                return True
        return False

    def _is_length_plausible(self, baseline: str, response: str) -> bool:
        """
        响应长度异常检测
        - 响应为空则跳过
        - 若包含特征，直接放行（短文件如 win.ini 也能通过）
        - 太短且无特征则跳过
        - 过长（> 基线10倍）且无特征则跳过
        """
        if not response:
            return False
        if self._contains_signature(response):
            return True
        if len(response) < 5:
            return False
        baseline_len = max(len(baseline), 50)
        if len(response) > baseline_len * 10:
            return False
        return True

    # ---------- 工具方法 ----------
    async def _fetch(self, session, url, follow_redirects):
        try:
            async with session.get(url, allow_redirects=follow_redirects) as resp:
                return await resp.text(errors='ignore'), resp.status
        except Exception:
            return None, 0

    def _extract_params(self, url):
        parsed = urllib.parse.urlparse(url)
        params = urllib.parse.parse_qs(parsed.query)
        return {k: v[0] if isinstance(v, list) else v for k, v in params.items()}

    def _replace_param(self, url, param, value):
        parsed = urllib.parse.urlparse(url)
        params = urllib.parse.parse_qs(parsed.query)
        params[param] = [value]
        new_query = urllib.parse.urlencode(params, doseq=True)
        return urllib.parse.urlunparse(parsed._replace(query=new_query))