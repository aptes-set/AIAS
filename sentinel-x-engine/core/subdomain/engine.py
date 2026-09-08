import asyncio
import time
from typing import List, Dict, Any, Optional

from core.subdomain.active_bruteforcer import ActiveBruteforcer
from core.subdomain.dns_utils import DnsUtils
from core.subdomain.takeover_detector import TakeoverDetector  # 新增导入
from utils.async_utils import cancel_and_wait
from utils.logger import get_logger

logger = get_logger(__name__)


class SubdomainScanEngine:
    def __init__(
        self,
        max_concurrency: int = 2000,
        timeout: float = 0.8,
        process_count: Optional[int] = None,
        enable_takeover: bool = True,           # 新增：启用接管检测
        takeover_timeout: float = 5.0,          # 接管检测超时
    ):
        self.dns_utils = DnsUtils(timeout=timeout)
        self.bruteforcer = ActiveBruteforcer(max_concurrency=max_concurrency, process_count=process_count)
        self.timeout = timeout
        self.enable_takeover = enable_takeover
        self.takeover_timeout = takeover_timeout

    async def scan(
        self,
        domain: str,
        dict_file: str = "subdomain_dict.txt",
        enable_passive: bool = False,   # 关闭被动收集，避免 SSL 超时
        enable_bruteforce: bool = True,
        enable_axfr: bool = False,      # 关闭 AXFR
        enable_takeover: Optional[bool] = None,  # 可覆盖默认
        api_keys: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        start_time = time.time()
        domain = domain.lower().strip().rstrip(".")

        has_wildcard, wildcard_ips = await self.dns_utils.detect_wildcard(domain)

        all_results = []

        # 被动收集已禁用

        if enable_axfr:
            logger.info("尝试 AXFR")
            axfr_subdomains = await self.dns_utils.try_axfr(domain)
            for sub in axfr_subdomains:
                all_results.append({"domain": sub, "ip": None, "sources": ["axfr"]})
            logger.info(f"AXFR 完成: {len(axfr_subdomains)} 个")

        if enable_bruteforce:
            logger.info("开始字典爆破")
            brute_results = await self.bruteforcer.brute_force(
                domain, dict_file, wildcard_ips if has_wildcard else None
            )
            all_results.extend(brute_results)
            logger.info(f"字典爆破完成: {len(brute_results)} 个")

        final_results = await self._deduplicate(all_results, domain)

        # ========== 新增：接管检测 ==========
        takeover_results = []
        if self.enable_takeover if enable_takeover is None else enable_takeover:
            logger.info("开始子域名接管检测")
            subdomains = [item["domain"] for item in final_results]
            if subdomains:
                async with TakeoverDetector(timeout=self.takeover_timeout) as detector:
                    takeover_results = await detector.scan_domains(subdomains)
                # 将接管结果附加到对应的子域名记录
                takeover_dict = {r["subdomain"]: r for r in takeover_results}
                for item in final_results:
                    if item["domain"] in takeover_dict:
                        item["takeover"] = takeover_dict[item["domain"]]
                logger.info(f"接管检测完成: 发现 {len(takeover_results)} 个可接管子域名")
            else:
                logger.info("无子域名可检测接管")

        elapsed = time.time() - start_time

        return {
            "target": domain,
            "subdomains": final_results,
            "total_tested": self._load_dict_count(dict_file) if enable_bruteforce else 0,
            "total_found": len(final_results),
            "has_wildcard": has_wildcard,
            "wildcard_ips": list(wildcard_ips) if has_wildcard else [],
            "passive_sources_used": self._get_used_sources(all_results),
            "takeover_results": takeover_results,          # 新增
            "takeover_count": len(takeover_results),      # 新增
            "elapsed_seconds": round(elapsed, 2),
            "detail": f"发现 {len(final_results)} 个子域名，其中 {len(takeover_results)} 个可接管"
        }

    async def _deduplicate(self, results: List[Dict[str, Any]], domain: str) -> List[Dict[str, Any]]:
        domain_map = {}
        for item in results:
            sub = item["domain"].lower().strip()
            if not sub or not sub.endswith("." + domain):
                continue
            if sub not in domain_map:
                domain_map[sub] = {
                    "domain": sub,
                    "ip": item.get("ip"),
                    "sources": list(item.get("sources", []))
                }
            else:
                if item.get("ip") and not domain_map[sub]["ip"]:
                    domain_map[sub]["ip"] = item["ip"]
                for src in item.get("sources", []):
                    if src not in domain_map[sub]["sources"]:
                        domain_map[sub]["sources"].append(src)

        sem = asyncio.Semaphore(500)

        async def fill_one(sub):
            if not sub["ip"]:
                async with sem:
                    ips = await self.dns_utils.resolve_a(sub["domain"])
                    if ips:
                        sub["ip"] = ips[0]

        tasks = [asyncio.create_task(fill_one(sub)) for sub in domain_map.values() if not sub["ip"]]
        if tasks:
            try:
                await asyncio.gather(*tasks)
            except BaseException:
                await cancel_and_wait(tasks)
                raise

        return sorted(domain_map.values(), key=lambda x: x["domain"])

    def _load_dict_count(self, dict_file: str) -> int:
        try:
            with open(dict_file, "r", encoding="utf-8") as f:
                return sum(1 for line in f if line.strip() and not line.startswith("#"))
        except:
            return 0

    def _get_used_sources(self, results: List[Dict[str, Any]]) -> List[str]:
        sources = set()
        for item in results:
            sources.update(item.get("sources", []))
        return sorted(sources)