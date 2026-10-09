import asyncio
import json
import re
import random
from typing import List, Dict, Any, Optional

import aiohttp

from utils.logger import get_logger
from utils.ssl_policy import build_ssl_context
from utils.url_guard import UrlBlockedError, validate_outbound_url

logger = get_logger(__name__)

# 被动收集固定使用的第三方 OSINT 数据源主机（出站请求主机白名单）
OSINT_ALLOWED_HOSTS = frozenset({
    "crt.sh",
    "api.certspotter.com",
    "www.bing.com",
    "www.baidu.com",
    "api.securitytrails.com",
})

# 目标域名合法性（防止外部输入破坏 URL 结构，如 @ 诱导主机切换 / 路径穿越）
_DOMAIN_RE = re.compile(r"^[A-Za-z0-9_.-]{1,253}$")


def _validate_domain(domain: str) -> str:
    domain = (domain or "").strip().lower().rstrip(".")
    if not _DOMAIN_RE.fullmatch(domain):
        raise UrlBlockedError(f"非法目标域名: {domain!r}")
    return domain


class PassiveCollector:
    def __init__(self, timeout: float = 10.0, api_keys: Optional[Dict[str, str]] = None):
        self.timeout = timeout
        self.api_keys = api_keys or {}

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        pass

    async def _get(self, url: str, headers: Optional[Dict[str, str]] = None) -> Optional[bytes]:
        try:
            # 出站请求安全校验：协议 / 主机白名单 / 解析 IP 边界（防 SSRF），失败直接拒绝请求
            validate_outbound_url(url, allowed_hosts=OSINT_ALLOWED_HOSTS)
            ssl_ctx = build_ssl_context()
            connector = aiohttp.TCPConnector(ssl=ssl_ctx)
            timeout_conf = aiohttp.ClientTimeout(total=self.timeout)
            async with aiohttp.ClientSession(connector=connector, timeout=timeout_conf) as session:
                async with session.get(url, headers=headers or {"User-Agent": self._random_ua()}) as resp:
                    if resp.status != 200:
                        return None
                    return await resp.read()
        except UrlBlockedError as e:
            logger.warning(f"出站请求被安全策略拒绝: {e}")
            return None
        except Exception as e:
            logger.warning(f"请求失败 {url}: {type(e).__name__}: {e}")
            return None

    async def collect(self, domain: str) -> List[Dict[str, Any]]:
        domain = _validate_domain(domain)
        results = []
        ct_results = await self._collect_ct_multi(domain)
        results.extend(ct_results)
        search_results = await self._collect_search_engines(domain)
        results.extend(search_results)
        history_results = await self._collect_dns_history(domain)
        results.extend(history_results)
        return results

    async def _collect_ct_multi(self, domain: str) -> List[Dict[str, Any]]:
        ct_sources = [
            ("crt.sh", f"https://crt.sh/?q=%25.{domain}&output=json"),
            ("certspotter", f"https://api.certspotter.com/v1/issuances?domain={domain}&include_subdomains=true&expand=dns_names"),
        ]
        results = []
        for source_name, url in ct_sources:
            content = await self._get(url)
            if content is None:
                continue
            try:
                if source_name == "crt.sh":
                    data = json.loads(content.decode('utf-8', errors='ignore'))
                    subdomains = set()
                    for entry in data:
                        name_value = entry.get("name_value", "")
                        for name in name_value.split("\n"):
                            name = name.strip().lower()
                            if name.startswith("*."):
                                name = name[2:]
                            if name.endswith("." + domain):
                                subdomains.add(name)
                    for sub in subdomains:
                        results.append({"domain": sub, "ip": None, "sources": ["ct"]})
                else:
                    data = json.loads(content.decode('utf-8', errors='ignore'))
                    for item in data:
                        dns_names = item.get("dns_names", [])
                        for name in dns_names:
                            name = name.strip().lower()
                            if name.startswith("*."):
                                name = name[2:]
                            if name.endswith("." + domain):
                                results.append({"domain": name, "ip": None, "sources": ["ct"]})
            except Exception as e:
                logger.warning(f"解析CT源 {source_name} 失败: {e}")
        return results

    async def _collect_search_engines(self, domain: str) -> List[Dict[str, Any]]:
        engines = [
            ("bing", "https://www.bing.com/search?q=site%3A{}&count=50&first={}"),
            ("baidu", "https://www.baidu.com/s?wd=site%3A{}&rn=50&pn={}"),
        ]
        results = []
        pattern = re.compile(rf"([a-zA-Z0-9-]+\.{re.escape(domain)})")
        for engine_name, url_template in engines:
            for page in range(3):
                first = page * 50
                pn = page * 50
                url = url_template.format(domain, first) if engine_name == "bing" else url_template.format(domain, pn)
                headers = {"User-Agent": self._random_ua()}
                content = await self._get(url, headers)
                if content is None:
                    break
                text = content.decode('utf-8', errors='ignore')
                matches = pattern.findall(text)
                for match in matches:
                    results.append({"domain": match.lower(), "ip": None, "sources": [engine_name]})
                await asyncio.sleep(1.5)
        return results

    async def _collect_dns_history(self, domain: str) -> List[Dict[str, Any]]:
        api_key = self.api_keys.get("securitytrails")
        if not api_key:
            return []
        url = f"https://api.securitytrails.com/v1/domain/{domain}/subdomains"
        headers = {"APIKEY": api_key, "Accept": "application/json"}
        content = await self._get(url, headers)
        if content is None:
            return []
        try:
            data = json.loads(content.decode('utf-8', errors='ignore'))
            subdomains = data.get("subdomains", [])
            results = []
            for sub in subdomains:
                full = f"{sub}.{domain}"
                results.append({"domain": full, "ip": None, "sources": ["history"]})
            return results
        except Exception as e:
            logger.warning(f"DNS历史收集解析失败: {e}")
            return []

    def _random_ua(self) -> str:
        uas = [
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15",
            "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36",
        ]
        return random.choice(uas)
