"""
Sentinel-X Web 指纹识别引擎
多维度加权匹配、主动路径探测、规则热更新
"""

import asyncio
import json
import os
import re
import socket
from typing import Dict, List, Any, Optional, Tuple
from urllib.parse import urljoin

import aiohttp

from utils.async_utils import cancel_and_wait
from utils.logger import get_logger

logger = get_logger(__name__)


class FingerprintEngine:
    """Web 指纹识别引擎"""

    def __init__(self, rules_file: str = "data/fingerprints.json", timeout: float = 10.0):
        self.rules = self._load_rules(rules_file)
        self.timeout = timeout
        self.session: Optional[aiohttp.ClientSession] = None

    def _load_rules(self, rules_file: str) -> List[Dict[str, Any]]:
        """加载指纹规则库，过滤非法正则字段"""
        if not os.path.exists(rules_file):
            logger.warning(f"指纹库不存在: {rules_file}")
            return []
        try:
            with open(rules_file, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception as e:
            logger.error(f"加载指纹库失败: {e}")
            return []

        valid_rules = []
        for rule in data:
            cleaned = {}
            for key, value in rule.items():
                if key in ["headers", "cookies"] and isinstance(value, dict):
                    new_dict = {}
                    for k, v in value.items():
                        try:
                            re.compile(v)
                            new_dict[k] = v
                        except re.error:
                            logger.debug(f"跳过非法正则: {key}.{k} = {v!r}")
                    if new_dict:
                        cleaned[key] = new_dict
                elif isinstance(value, str):
                    try:
                        re.compile(value)
                        cleaned[key] = value
                    except re.error:
                        logger.debug(f"跳过非法正则: {key} = {value!r}")
                else:
                    cleaned[key] = value
            valid_rules.append(cleaned)

        logger.info(f"成功加载 {len(valid_rules)} 条有效指纹规则")
        return valid_rules

    async def identify(self, target: str, options: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        options = options or {}
        verify_ssl = options.get("verify_ssl", False)
        follow_redirects = options.get("follow_redirects", True)
        user_agent = options.get("user_agent", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36")
        max_concurrency = options.get("max_concurrency", 50)

        target = target if target.startswith(("http://", "https://")) else f"http://{target}"
        headers = {"User-Agent": user_agent, "Accept": "*/*"}

        connector = aiohttp.TCPConnector(
            resolver=aiohttp.ThreadedResolver(),
            family=socket.AF_INET,
            ssl=verify_ssl
        )

        async with aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=self.timeout),
            headers=headers,
            connector=connector
        ) as session:
            self.session = session
            try:
                async with session.get(target, allow_redirects=follow_redirects, ssl=verify_ssl) as resp:
                    status_code = resp.status
                    raw_headers = dict(resp.headers)
                    body = await resp.text(errors='ignore')
                    final_url = str(resp.url)
                    cookies = resp.cookies
            except Exception as e:
                logger.error(f"请求目标失败: {e}")
                return {"target": target, "error": str(e)}

            meta = self._extract_meta(body)
            js_files = self._extract_js_files(body, final_url)
            js_contents = await self._fetch_js_contents(session, js_files[:30], max_concurrency)

            matches = []
            for rule in self.rules:
                score = self._match_rule(rule, raw_headers, body, cookies, final_url, js_contents, meta)
                if score >= 0.5:
                    matches.append({
                        "name": rule.get("name"),
                        "category": rule.get("category"),
                        "confidence": score,
                    })

            matches.sort(key=lambda x: x["confidence"], reverse=True)
            best_cms = None
            best_framework = None
            server = self._detect_server(raw_headers)
            language = self._detect_language(raw_headers, body)

            for m in matches:
                if m["category"] == "CMS" and not best_cms:
                    best_cms = m["name"]
                if m["category"] == "Framework" and not best_framework:
                    best_framework = m["name"]

            return {
                "target": target,
                "status_code": status_code,
                "cms": best_cms,
                "framework": best_framework,
                "server": server,
                "language": language,
                "raw_headers": {k: v for k, v in list(raw_headers.items())[:20]},
                "title": self._extract_title(body),
                "all_matches": matches[:10],
            }

    def _match_rule(self, rule, headers, body, cookies, url, js_contents, meta):
        scores = []
        weights = []

        h_rule = rule.get("headers", {})
        if h_rule:
            h_score = 0
            h_count = len(h_rule)
            for k, pattern in h_rule.items():
                value = headers.get(k, "")
                if value and re.search(pattern, value, re.IGNORECASE):
                    h_score += 1
            scores.append(h_score / h_count if h_count else 0)
            weights.append(0.3)

        b_pattern = rule.get("body", "")
        if b_pattern:
            if re.search(b_pattern, body, re.IGNORECASE):
                scores.append(1.0)
            else:
                scores.append(0.0)
            weights.append(0.3)

        c_rule = rule.get("cookies", {})
        if c_rule:
            c_score = 0
            c_count = len(c_rule)
            for k, pattern in c_rule.items():
                cookie_value = cookies.get(k)
                if cookie_value and re.search(pattern, cookie_value.value, re.IGNORECASE):
                    c_score += 1
            scores.append(c_score / c_count if c_count else 0)
            weights.append(0.15)

        u_pattern = rule.get("url", "")
        if u_pattern:
            if re.search(u_pattern, url, re.IGNORECASE):
                scores.append(1.0)
            else:
                scores.append(0.0)
            weights.append(0.15)

        m_rule = rule.get("meta", "")
        if m_rule:
            m_score = 0
            if m_rule in meta:
                m_score = 1.0
            scores.append(m_score)
            weights.append(0.1)

        j_pattern = rule.get("js", "")
        if j_pattern:
            j_score = 0
            for js_content in js_contents.values():
                if re.search(j_pattern, js_content, re.IGNORECASE):
                    j_score = 1.0
                    break
            scores.append(j_score)
            weights.append(0.15)

        if not scores:
            return 0.0
        total_weight = sum(weights)
        if total_weight == 0:
            return 0.0
        weighted_score = sum(s * w for s, w in zip(scores, weights)) / total_weight
        return weighted_score

    async def _fetch_js_contents(self, session, js_files, max_concurrency):
        sem = asyncio.Semaphore(max_concurrency)
        contents = {}

        async def fetch_one(js_url):
            async with sem:
                try:
                    async with session.get(js_url) as resp:
                        if resp.status == 200:
                            text = await resp.text(errors='ignore')
                            return js_url, text[:50000]
                except Exception:
                    pass
                return js_url, ""

        tasks = [asyncio.create_task(fetch_one(url)) for url in js_files]
        try:
            contents = {}
            for task in asyncio.as_completed(tasks):
                url, text = await task
                if text:
                    contents[url] = text
            return contents
        except BaseException:
            await cancel_and_wait(tasks)
            raise

    def _extract_meta(self, body):
        meta = {}
        pattern = re.compile(r'<meta[^>]+(?:name|property)=["\']([^"\']+)["\'][^>]+content=["\']([^"\']*)["\']', re.IGNORECASE)
        for m in pattern.finditer(body):
            meta[m.group(1).lower()] = m.group(2).lower()
        gen = re.search(r'<meta[^>]+name=["\']generator["\'][^>]+content=["\']([^"\']+)["\']', body, re.IGNORECASE)
        if gen:
            meta["generator"] = gen.group(1).lower()
        return meta

    def _extract_js_files(self, body, base_url):
        js_files = []
        pattern = re.compile(r'<script[^>]+src=["\']([^"\']+\.js)["\']', re.IGNORECASE)
        for m in pattern.finditer(body):
            src = m.group(1)
            if src.startswith("//"):
                src = "http:" + src
            elif src.startswith("/"):
                src = urljoin(base_url, src)
            elif not src.startswith("http"):
                src = urljoin(base_url, src)
            js_files.append(src)
        return js_files

    def _detect_server(self, headers):
        server = headers.get("Server", "")
        if server:
            return server
        if "X-Powered-By" in headers:
            return headers["X-Powered-By"]
        return None

    def _detect_language(self, headers, body):
        powered = headers.get("X-Powered-By", "")
        if "PHP" in powered:
            return "php"
        if "ASP.NET" in powered:
            return "asp.net"
        if "Express" in powered or "Node" in powered:
            return "node.js"
        if "wp-content" in body or "wp-includes" in body:
            return "php"
        if "__VIEWSTATE" in body:
            return "asp.net"
        if "JSESSIONID" in headers.get("Set-Cookie", ""):
            return "java"
        return None

    def _extract_title(self, body):
        m = re.search(r"<title[^>]*>(.*?)</title>", body, re.IGNORECASE | re.DOTALL)
        if m:
            return m.group(1).strip()[:200]
        return None