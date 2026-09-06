import asyncio
import socket
import random
import string
import time
from collections import OrderedDict
from typing import List, Optional, Set, Tuple

from utils.logger import get_logger

logger = get_logger(__name__)


class LRUCache:
    def __init__(self, max_size: int = 10000):
        self.max_size = max_size
        self.cache = OrderedDict()

    def get(self, key):
        if key in self.cache:
            value = self.cache.pop(key)
            self.cache[key] = value
            return value
        return None

    def put(self, key, value):
        if key in self.cache:
            self.cache.pop(key)
        elif len(self.cache) >= self.max_size:
            self.cache.popitem(last=False)
        self.cache[key] = value


class DnsUtils:
    def __init__(self, timeout: float = 2.0, cache_max_size: int = 10000):
        self.timeout = timeout
        self.cache = LRUCache(max_size=cache_max_size)
        self.cache_ttl = 300
        self._cache_lock = asyncio.Lock()

    async def resolve_a(self, domain: str, retry: int = 0) -> Optional[List[str]]:
        """解析 A 记录，返回 IPv4 地址列表"""
        async with self._cache_lock:
            cached = self.cache.get(domain)
            if cached and cached["expire"] > time.time():
                return cached["ips"]

        for _ in range(retry + 1):
            try:
                infos = await asyncio.to_thread(
                    socket.getaddrinfo, domain, 0, socket.AF_INET, socket.SOCK_STREAM
                )
                ips = [info[4][0] for info in infos if ':' not in info[4][0]]
                if ips:
                    async with self._cache_lock:
                        self.cache.put(domain, {"ips": ips, "expire": time.time() + self.cache_ttl})
                    return ips
            except Exception as e:
                logger.debug(f"解析 {domain} 失败: {e}")
                return None
        return None

    async def detect_wildcard(self, domain: str) -> Tuple[bool, Set[str]]:
        wildcard_ips = set()
        for _ in range(3):
            rand = "".join(random.choices(string.ascii_lowercase + string.digits, k=8))
            test = f"{rand}.{domain}"
            ips = await self.resolve_a(test)
            if ips:
                wildcard_ips.update(ips)
        return bool(wildcard_ips), wildcard_ips

    async def try_axfr(self, domain: str) -> List[str]:
        return []