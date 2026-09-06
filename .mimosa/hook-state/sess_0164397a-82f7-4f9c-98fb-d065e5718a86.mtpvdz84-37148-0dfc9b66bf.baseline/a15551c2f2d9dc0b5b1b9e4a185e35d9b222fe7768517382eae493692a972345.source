import asyncio
import socket
from urllib.parse import urljoin, urlparse
from typing import List
import aiohttp
from bs4 import BeautifulSoup

from utils.logger import get_logger

logger = get_logger(__name__)


class ParamDiscovery:
    """自动发现目标站点中带参数的 URL，包括链接、表单和常见接口路径"""

    def __init__(self, timeout: float = 5.0, max_urls: int = 100):
        self.timeout = timeout
        # 待测 URL 数量上限，避免生成过多重复/低价值 URL 拖垮后续漏洞检测
        self.max_urls = max_urls
        # 常见参数，用于主动测试
        self.common_params = ["id=1", "page=1", "cat=1", "search=test", "q=test"]

    async def discover(self, base_url: str) -> List[str]:
        if not base_url.startswith(("http://", "https://")):
            base_url = f"http://{base_url}"

        # 1. 主动构造常见参数 URL（确保有参数可测）
        test_urls = set()
        for param in self.common_params:
            sep = '&' if '?' in base_url else '?'
            test_urls.add(f"{base_url}{sep}{param}")

        # 2. 获取首页 HTML，解析链接和表单
        connector = aiohttp.TCPConnector(
            resolver=aiohttp.ThreadedResolver(),
            family=socket.AF_INET,
            ssl=False
        )

        try:
            async with aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=self.timeout),
                connector=connector,
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
            ) as session:
                async with session.get(base_url) as resp:
                    if resp.status != 200:
                        return list(test_urls)
                    html = await resp.text(errors='ignore')
        except Exception as e:
            logger.warning(f"参数发现请求失败 {base_url}: {e}")
            return list(test_urls)

        soup = BeautifulSoup(html, 'lxml')
        discovered = set()

        # 从 <a> 链接提取（去除 fragment，避免同一 URL 因 #fragment 重复）
        for a in soup.find_all('a', href=True):
            href = a['href'].strip()
            full_url = urljoin(base_url, href).split('#', 1)[0]
            parsed = urlparse(full_url)
            if parsed.netloc == urlparse(base_url).netloc and parsed.query:
                discovered.add(full_url)

        # 从 GET 表单提取
        for form in soup.find_all('form'):
            method = form.get('method', 'get').lower()
            action = form.get('action', '')
            full_action = urljoin(base_url, action)
            if method == 'get':
                inputs = form.find_all('input')
                if inputs:
                    first_input = inputs[0].get('name')
                    if first_input:
                        sep = '&' if '?' in full_action else '?'
                        full_action += f"{sep}{first_input}=1"
                        parsed = urlparse(full_action)
                        if parsed.netloc == urlparse(base_url).netloc and parsed.query:
                            discovered.add(full_action)

        # 3. 合并、去重并限制数量
        all_urls = test_urls.union(discovered)
        limited = sorted(all_urls)[:self.max_urls]
        if len(all_urls) > self.max_urls:
            logger.info(f"参数发现完成，共 {len(all_urls)} 个待测 URL，截断为 {self.max_urls} 个")
        else:
            logger.info(f"参数发现完成，共 {len(all_urls)} 个待测 URL")
        return limited