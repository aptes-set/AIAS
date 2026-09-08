"""
Sentinel-X 文件包含检测引擎（v6）
支持：本地文件包含(LFI)、远程文件包含(RFI)、日志包含、伪协议(php://filter/data://expect等)
集成 payload 库 (file_inclusion_payloads.json) 与 PayloadTransformer 变形器
防误报：基线对比 + 特征验证
"""

import asyncio
import base64
import re
import urllib.parse
from typing import Dict, Any, Optional, List, Tuple

import aiohttp

from core.payload_transformer import PayloadLibrary, PayloadTransformer
from core.vuln_engine.base_engine import BaseVulnEngine
from utils.logger import get_logger

logger = get_logger(__name__)


class FileInclusionEngine(BaseVulnEngine):
    """文件包含检测引擎（v6 - payload 库驱动）"""

    def __init__(self):
        super().__init__()
        self.vuln_name = "文件包含"
        self.level = "高危"
        self.transformer = PayloadTransformer()

        # 文件内容特征（用于 LFI 和伪协议）
        self.lfi_signatures = {
            "linux": [
                r"root:.*:0:0:",          # /etc/passwd
                r"daemon:.*:1:1:",
                r"bin:.*:2:2:",
                r"^root:[^:]+:",          # shadow 可能
                r"localhost\s+localhost", # /etc/hosts
                r"PATH=",                 # /proc/self/environ
                r"USER=",
            ],
            "windows": [
                r"\[fonts\]",             # win.ini
                r"\[extensions\]",
                r"for 16-bit app support",
                r"\[mail\]",
            ],
            "generic": [
                r"\[extensions\]",
                r"\[fonts\]",
            ]
        }

        # RFI 远程脚本特征
        self.rfi_signatures = [
            r"<\?php",
            r"shell",
            r"eval\s*\(",
            r"system\s*\(",
            r"passthru\s*\(",
            r"exec\s*\(",
        ]

        # 日志包含响应特征（日志中可能包含 PHP 代码执行痕迹）
        self.log_signatures = [
            r"PHP\s+(?:Warning|Error|Notice)",
            r"<\?php",
            r"eval\s*\(",
        ]

    async def scan(self, target: str, options: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """
        执行文件包含扫描
        options:
          - timeout: 请求超时（秒）
          - user_agent: UA
          - cookies: dict
          - headers: dict
          - follow_redirects: bool
          - max_variants: int (每个payload生成变体数)
        """
        options = options or {}
        timeout = options.get("timeout", 10)
        user_agent = options.get("user_agent", "Mozilla/5.0")
        follow_redirects = options.get("follow_redirects", True)
        max_variants = options.get("max_variants", 8)

        # 提取参数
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
            # 获取基线响应（用于对比）
            baseline_text, baseline_status = await self._fetch(session, target, follow_redirects)
            if baseline_text is None:
                return self.build_result(target, None, 0, detail="无法获取基线响应")

            for param, value in params.items():
                # 1) LFI 检测（包含普通 LFI 和部分伪协议）
                result = await self._test_lfi(session, target, param, value,
                                              follow_redirects, baseline_text, max_variants)
                if result:
                    return result

                # 2) 伪协议检测（专门处理 wrapper 类型）
                result = await self._test_wrappers(session, target, param, value,
                                                   follow_redirects, baseline_text, max_variants)
                if result:
                    return result

                # 3) RFI 检测
                result = await self._test_rfi(session, target, param, value,
                                              follow_redirects, baseline_text, max_variants)
                if result:
                    return result

                # 4) 日志包含检测
                result = await self._test_log_inclusion(session, target, param, value,
                                                        follow_redirects, baseline_text, max_variants)
                if result:
                    return result

        return self.build_result(target, None, 0, detail="未发现文件包含")

    # ---------- LFI 检测 ----------
    async def _test_lfi(self, session, target, param, value, follow_redirects,
                        baseline_text, max_variants) -> Optional[Dict]:
        """检测本地文件包含（包含普通 lfi 类型）"""
        lfi_payloads = PayloadLibrary.payloads("file_inclusion", type_filter="lfi")
        if not lfi_payloads:
            logger.warning("未找到 lfi 类型 payload，跳过 LFI 检测")
            return None

        for item in lfi_payloads:
            raw_payload = item["payload"]
            # 生成变体（使用变形器）
            variants = self.transformer.generate_variants(raw_payload, max_variants=max_variants)
            # 确保原始 payload 在第一位
            if raw_payload not in variants:
                variants.insert(0, raw_payload)
            for variant in variants:
                test_url = self._replace_param(target, param, value + variant)
                resp_text, status = await self._fetch(session, test_url, follow_redirects)
                if resp_text is None:
                    continue
                # 检查是否包含特征（Linux/Windows/通用）
                if self._contains_lfi_signature(resp_text):
                    # 额外验证：确保基线中不存在该特征（防误报）
                    if not self._contains_lfi_signature(baseline_text):
                        evidence = {
                            "param": param,
                            "payload": variant,
                            "original_payload": raw_payload,
                            "type": "LFI",
                            "response_snippet": resp_text[:500],
                        }
                        return self.build_result(target, evidence, 0.9, detail="本地文件包含（特征匹配）")
        return None

    def _contains_lfi_signature(self, text: str) -> bool:
        """检查响应文本是否包含 LFI 特征"""
        if not text:
            return False
        for patterns in self.lfi_signatures.values():
            for pat in patterns:
                if re.search(pat, text, re.IGNORECASE):
                    return True
        return False

    # ---------- 伪协议检测 ----------
    async def _test_wrappers(self, session, target, param, value, follow_redirects,
                             baseline_text, max_variants) -> Optional[Dict]:
        """检测 PHP 伪协议（wrapper 类型）"""
        wrapper_items = PayloadLibrary.payloads("file_inclusion", type_filter="wrapper")
        if not wrapper_items:
            return None

        for item in wrapper_items:
            raw_payload = item["payload"]
            variants = self.transformer.generate_variants(raw_payload, max_variants=max_variants)
            if raw_payload not in variants:
                variants.insert(0, raw_payload)
            for variant in variants:
                test_url = self._replace_param(target, param, value + variant)
                resp_text, status = await self._fetch(session, test_url, follow_redirects)
                if resp_text is None:
                    continue
                # 特殊处理 php://filter 返回 base64 编码内容
                decoded = self._decode_filter_response(variant, resp_text)
                if decoded and self._contains_lfi_signature(decoded):
                    if not self._contains_lfi_signature(baseline_text):
                        evidence = {
                            "param": param,
                            "payload": variant,
                            "original_payload": raw_payload,
                            "type": "Wrapper (php://filter)",
                            "response_snippet": decoded[:500],
                        }
                        return self.build_result(target, evidence, 0.85, detail="伪协议读取文件成功")
                # 对于 data:// 或 expect:// 可能直接回显内容
                if "data://" in variant and self._contains_lfi_signature(resp_text):
                    if not self._contains_lfi_signature(baseline_text):
                        evidence = {
                            "param": param,
                            "payload": variant,
                            "original_payload": raw_payload,
                            "type": "Wrapper (data://)",
                            "response_snippet": resp_text[:500],
                        }
                        return self.build_result(target, evidence, 0.8, detail="data:// 伪协议执行")
                # 通用检查：如果响应中有明显文件内容特征且基线没有
                if self._contains_lfi_signature(resp_text):
                    if not self._contains_lfi_signature(baseline_text):
                        evidence = {
                            "param": param,
                            "payload": variant,
                            "original_payload": raw_payload,
                            "type": "Wrapper (generic)",
                            "response_snippet": resp_text[:500],
                        }
                        return self.build_result(target, evidence, 0.8, detail="伪协议包含成功")
        return None

    @staticmethod
    def _decode_filter_response(payload: str, resp_text: str) -> Optional[str]:
        """尝试解码 php://filter/read=convert.base64-encode 返回的内容"""
        if "php://filter" not in payload or "base64-encode" not in payload:
            return None
        # 尝试 base64 解码（移除换行/空白）
        cleaned = re.sub(r'\s', '', resp_text)
        try:
            decoded = base64.b64decode(cleaned, validate=True).decode('utf-8', errors='ignore')
            return decoded
        except Exception:
            return None

    # ---------- RFI 检测 ----------
    async def _test_rfi(self, session, target, param, value, follow_redirects,
                        baseline_text, max_variants) -> Optional[Dict]:
        """检测远程文件包含"""
        rfi_items = PayloadLibrary.payloads("file_inclusion", type_filter="rfi")
        if not rfi_items:
            return None

        for item in rfi_items:
            raw_payload = item["payload"]
            variants = self.transformer.generate_variants(raw_payload, max_variants=max_variants)
            if raw_payload not in variants:
                variants.insert(0, raw_payload)
            for variant in variants:
                test_url = self._replace_param(target, param, value + variant)
                resp_text, status = await self._fetch(session, test_url, follow_redirects)
                if resp_text is None:
                    continue
                if self._contains_rfi_signature(resp_text):
                    # 基线中不应该有这些特征
                    if not self._contains_rfi_signature(baseline_text):
                        evidence = {
                            "param": param,
                            "payload": variant,
                            "original_payload": raw_payload,
                            "type": "RFI",
                            "response_snippet": resp_text[:500],
                        }
                        return self.build_result(target, evidence, 0.85, detail="远程文件包含（脚本执行特征）")
        return None

    def _contains_rfi_signature(self, text: str) -> bool:
        if not text:
            return False
        for pat in self.rfi_signatures:
            if re.search(pat, text, re.IGNORECASE):
                return True
        return False

    # ---------- 日志包含检测 ----------
    async def _test_log_inclusion(self, session, target, param, value, follow_redirects,
                                  baseline_text, max_variants) -> Optional[Dict]:
        """检测日志文件包含"""
        log_items = PayloadLibrary.payloads("file_inclusion", type_filter="log_inclusion")
        if not log_items:
            return None

        for item in log_items:
            raw_payload = item["payload"]
            variants = self.transformer.generate_variants(raw_payload, max_variants=max_variants)
            if raw_payload not in variants:
                variants.insert(0, raw_payload)
            for variant in variants:
                test_url = self._replace_param(target, param, value + variant)
                resp_text, status = await self._fetch(session, test_url, follow_redirects)
                if resp_text is None:
                    continue
                # 日志包含可能回显 PHP 错误/代码
                if self._contains_log_signature(resp_text):
                    if not self._contains_log_signature(baseline_text):
                        evidence = {
                            "param": param,
                            "payload": variant,
                            "original_payload": raw_payload,
                            "type": "Log Inclusion",
                            "response_snippet": resp_text[:500],
                        }
                        return self.build_result(target, evidence, 0.75, detail="日志文件包含（回显 PHP 痕迹）")
        return None

    def _contains_log_signature(self, text: str) -> bool:
        if not text:
            return False
        for pat in self.log_signatures:
            if re.search(pat, text, re.IGNORECASE):
                return True
        return False

    # ---------- 基础工具 ----------
    async def _fetch(self, session, url, follow_redirects):
        try:
            async with session.get(url, allow_redirects=follow_redirects) as resp:
                return await resp.text(errors='ignore'), resp.status
        except Exception as e:
            logger.debug(f"请求失败: {url} - {e}")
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