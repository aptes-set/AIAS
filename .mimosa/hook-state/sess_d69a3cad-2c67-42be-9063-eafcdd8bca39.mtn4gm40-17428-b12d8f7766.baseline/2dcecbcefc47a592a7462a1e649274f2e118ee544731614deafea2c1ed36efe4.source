import asyncio
import json
import re
import random
import ssl
from typing import List, Dict, Any, Optional
from urllib.request import Request, urlopen

from utils.logger import get_logger

logger = get_logger(__name__)

class PassiveCollector:
    def __init__(self, timeout: float = 10.0, api_keys: Optional[Dict[str, str]] = None):
        self.timeout = timeout
        self.api_keys = api_keys or {}

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        pass

    def _sync_get(self, url: str, headers: Optional[Dict[str, str]] = None) -> Optional[bytes]:
        try:
            req = Request(url, headers=headers or {"User-Agent": self._random_ua()})
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            with urlopen(req, timeout=self.timeout, context=ctx) as resp:
                if resp.status != 200:
                    return None
                return resp.read()
        except Exception as e:
            logger.warning(f"请求失败 {url}: {type(e).__name__}: {e}")
            return None

    async def collect(self, domain: str) -> List[Dict[str, Any]]:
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
            content = await asyncio.to_thread(self._sync_get, url)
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
                content = await asyncio.to_thread(self._sync_get, url, headers)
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
        content = await asyncio.to_thread(self._sync_get, url, headers)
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