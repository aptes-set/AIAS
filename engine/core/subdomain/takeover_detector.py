"""
Sentinel-X 子域名接管检测器
支持 10+ 种第三方服务的 CNAME 识别和接管检测
"""

import asyncio
import re
from typing import List, Dict, Any, Optional

import aiohttp
import dns.asyncresolver

from utils.logger import get_logger

logger = get_logger(__name__)

# ============ 第三方服务指纹库（10+ 种） ============
SERVICE_FINGERPRINTS = {
    "GitHub Pages": {
        "patterns": [r"\.github\.io$"],
        "status_codes": [404],
        "body_keywords": [
            "There isn't a GitHub Pages site here",
            "GitHub Pages site"
        ],
        "confidence": 0.85
    },
    "Amazon S3": {
        "patterns": [
            r"\.s3\.amazonaws\.com$",
            r"\.s3-website-.*\.amazonaws\.com$"
        ],
        "status_codes": [404],
        "body_keywords": [
            "NoSuchBucket",
            "The specified bucket does not exist",
            "BucketNotFound"
        ],
        "confidence": 0.9
    },
    "Heroku": {
        "patterns": [r"\.herokuapp\.com$"],
        "status_codes": [404],
        "body_keywords": [
            "No such app",
            "Heroku | No such app",
            "There is no app configured at that hostname"
        ],
        "confidence": 0.85
    },
    "Azure": {
        "patterns": [
            r"\.azurewebsites\.net$",
            r"\.cloudapp\.azure\.com$"
        ],
        "status_codes": [404],
        "body_keywords": [
            "404 Web Site not found",
            "The resource you are looking for has been removed"
        ],
        "confidence": 0.8
    },
    "Google Cloud": {
        "patterns": [r"\.appspot\.com$"],
        "status_codes": [404],
        "body_keywords": [
            "404 Not Found",
            "Error: Not Found"
        ],
        "confidence": 0.7
    },
    "Cloudflare": {
        "patterns": [r"\.cloudflare\.com$"],
        "status_codes": [404],
        "body_keywords": [
            "Cloudflare",
            "Error 404"
        ],
        "confidence": 0.6
    },
    "Fastly": {
        "patterns": [r"\.fastly\.net$"],
        "status_codes": [404],
        "body_keywords": [
            "Fastly error: unknown domain",
            "Fastly"
        ],
        "confidence": 0.8
    },
    "Shopify": {
        "patterns": [r"\.myshopify\.com$"],
        "status_codes": [404],
        "body_keywords": [
            "Sorry, this shop is currently unavailable",
            "Shopify"
        ],
        "confidence": 0.85
    },
    "Read the Docs": {
        "patterns": [r"\.readthedocs\.io$"],
        "status_codes": [404],
        "body_keywords": [
            "404 - Page Not Found",
            "The page you were looking for does not exist"
        ],
        "confidence": 0.8
    },
    "Pantheon": {
        "patterns": [r"\.pantheon\.io$"],
        "status_codes": [404],
        "body_keywords": [
            "404 - Page not found"
        ],
        "confidence": 0.7
    },
    "Tumblr": {
        "patterns": [r"\.tumblr\.com$"],
        "status_codes": [404],
        "body_keywords": [
            "Page not found",
            "Tumblr"
        ],
        "confidence": 0.7
    },
    "AWS CloudFront": {
        "patterns": [r"\.cloudfront\.net$"],
        "status_codes": [403, 404],
        "body_keywords": [
            "The request could not be satisfied",
            "CloudFront"
        ],
        "confidence": 0.7
    },
    "WordPress.com": {
        "patterns": [r"\.wordpress\.com$"],
        "status_codes": [404],
        "body_keywords": [
            "Sorry, no posts matched your criteria",
            "WordPress"
        ],
        "confidence": 0.6
    },
    "Ghost": {
        "patterns": [r"\.ghost\.io$"],
        "status_codes": [404],
        "body_keywords": [
            "Ghost",
            "Not found"
        ],
        "confidence": 0.6
    },
    "Firebase": {
        "patterns": [
            r"\.firebaseapp\.com$",
            r"\.web\.app$"
        ],
        "status_codes": [404],
        "body_keywords": [
            "Not Found",
            "Firebase"
        ],
        "confidence": 0.7
    },
    "Vercel": {
        "patterns": [r"\.vercel\.app$"],
        "status_codes": [404],
        "body_keywords": [
            "The requested URL was not found",
            "Vercel"
        ],
        "confidence": 0.7
    },
    "Netlify": {
        "patterns": [
            r"\.netlify\.app$",
            r"\.netlify\.com$"
        ],
        "status_codes": [404],
        "body_keywords": [
            "Page not found",
            "Netlify"
        ],
        "confidence": 0.7
    },
    "Surge": {
        "patterns": [r"\.surge\.sh$"],
        "status_codes": [404],
        "body_keywords": [
            "Surge",
            "Page not found"
        ],
        "confidence": 0.7
    },
    "GitLab Pages": {
        "patterns": [r"\.gitlab\.io$"],
        "status_codes": [404],
        "body_keywords": [
            "There isn't a GitLab Pages site",
            "GitLab Pages"
        ],
        "confidence": 0.8
    },
    "Zendesk": {
        "patterns": [r"\.zendesk\.com$"],
        "status_codes": [404],
        "body_keywords": [
            "Not found",
            "Zendesk"
        ],
        "confidence": 0.7
    },
}


class TakeoverDetector:
    """
    子域名接管检测器
    1. 解析 CNAME
    2. 匹配第三方服务指纹
    3. 发送 HTTP 请求验证特征
    """

    def __init__(self, timeout: float = 5.0, user_agent: str = "Mozilla/5.0"):
        self.timeout = timeout
        self.user_agent = user_agent
        self.session: Optional[aiohttp.ClientSession] = None

    async def __aenter__(self):
        connector = aiohttp.TCPConnector(ssl=False)
        self.session = aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=self.timeout),
            headers={"User-Agent": self.user_agent},
            connector=connector
        )
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        if self.session:
            await self.session.close()

    def _match_service(self, cname: str) -> Optional[str]:
        """匹配 CNAME 对应的服务名称"""
        for name, fingerprint in SERVICE_FINGERPRINTS.items():
            for pattern in fingerprint["patterns"]:
                if re.search(pattern, cname, re.IGNORECASE):
                    return name
        return None

    async def resolve_cname(self, domain: str) -> Optional[str]:
        """
        解析 CNAME 记录
        返回目标域名（去除末尾点），若无 CNAME 返回 None
        """
        try:
            resolver = dns.asyncresolver.Resolver()
            resolver.timeout = self.timeout
            resolver.lifetime = self.timeout
            ans = await resolver.resolve(domain, 'CNAME')
            if ans:
                target = str(ans[0].target).rstrip('.')
                return target
        except Exception as e:
            logger.debug(f"CNAME 解析失败 {domain}: {e}")
        return None

    async def check_takeover(self, subdomain: str, cname: str) -> Optional[Dict[str, Any]]:
        """
        检测单个子域名是否可接管
        返回结果字典或 None
        """
        # 1. 匹配服务
        matched_service = self._match_service(cname)
        if not matched_service:
            logger.debug(f"未匹配到已知服务: {cname}")
            return None

        fingerprint = SERVICE_FINGERPRINTS[matched_service]

        # 2. 发送 HTTP 请求验证
        if self.session is None:
            # 如果 session 未创建（测试时可能发生），临时创建
            async with aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=self.timeout),
                headers={"User-Agent": self.user_agent}
            ) as tmp_session:
                return await self._do_check(subdomain, matched_service, fingerprint, tmp_session)
        else:
            return await self._do_check(subdomain, matched_service, fingerprint, self.session)

    async def _do_check(self, subdomain: str, service: str, fingerprint: Dict, session) -> Optional[Dict]:
        """执行实际的 HTTP 检查"""
        for scheme in ("https", "http"):
            url = f"{scheme}://{subdomain}"
            try:
                async with session.get(url, allow_redirects=True, ssl=False) as resp:
                    status = resp.status
                    body = await resp.text(errors="ignore", limit=10000)
                    return self._analyze_response(
                        subdomain, service, status, body, fingerprint
                    )
            except Exception:
                continue
        return None

    def _analyze_response(
        self,
        subdomain: str,
        service: str,
        status: int,
        body: str,
        fingerprint: Dict
    ) -> Optional[Dict[str, Any]]:
        """分析响应是否符合可接管特征"""
        # 检查状态码
        if status not in fingerprint.get("status_codes", []):
            return None

        # 检查 body 关键词
        keywords = fingerprint.get("body_keywords", [])
        if keywords:
            body_lower = body.lower()
            found = any(kw.lower() in body_lower for kw in keywords)
            if not found:
                return None

        # 符合条件，判定可接管
        evidence = f"HTTP {status}, response contains '{keywords[0] if keywords else 'error page'}'"
        confidence = fingerprint.get("confidence", 0.7)

        return {
            "subdomain": subdomain,
            "service": service,
            "takeover_possible": True,
            "evidence": evidence,
            "confidence": confidence
        }

    async def scan_domains(self, domains: List[str]) -> List[Dict[str, Any]]:
        """
        批量检测子域名接管
        返回所有可接管的检测结果列表
        """
        results = []
        for domain in domains:
            cname = await self.resolve_cname(domain)
            if cname:
                result = await self.check_takeover(domain, cname)
                if result:
                    results.append(result)
        return results

    # ========== 被动收集增强（可选） ==========

    async def passive_collect_crt(self, domain: str) -> List[str]:
        """
        从证书透明度日志（crt.sh）收集子域名
        """
        if self.session is None:
            return []
        try:
            url = f"https://crt.sh/?q=%.{domain}&output=json"
            async with self.session.get(url) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    subdomains = set()
                    for entry in data:
                        name = entry.get("name_value", "")
                        if name.endswith("." + domain):
                            name = name.replace("*.", "")
                            subdomains.add(name.lower())
                    return list(subdomains)
        except Exception as e:
            logger.debug(f"crt.sh 收集失败 {domain}: {e}")
        return []