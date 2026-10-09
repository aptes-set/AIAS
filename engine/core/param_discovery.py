import asyncio
import re
import socket
from urllib.parse import urljoin, urlparse
from typing import List, Optional
import aiohttp
from bs4 import BeautifulSoup

from utils.logger import get_logger

logger = get_logger(__name__)


class ParamDiscovery:
    """自动发现目标站点中带参数的 URL，包括链接、表单和常见接口路径"""
    # Stage 3 排除规则默认值
    _DEFAULT_EXCLUDE_PATH_SEGMENTS = ["/logout/", "/signout/", "/delete/", "/remove/", "/redirect/", "/proxy/"]
    _DEFAULT_EXCLUDE_PARAMS = ["action=delete", "op=remove", "cmd=delete", "do=logout"]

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

    # ---------------- Stage 3: InjectionPoint 发现 ----------------

    def _init_exclude_rules(self, exclude_paths, exclude_params, exclude_patterns):
        """初始化三层排除规则"""
        self._exclude_path_segments = exclude_paths if exclude_paths is not None else self._DEFAULT_EXCLUDE_PATH_SEGMENTS
        self._exclude_params = exclude_params if exclude_params is not None else self._DEFAULT_EXCLUDE_PARAMS
        self._exclude_patterns = [re.compile(p) for p in (exclude_patterns or [])]

    def _is_excluded(self, url: str) -> bool:
        """三层排除匹配：路径段 → query 参数 → 正则兜底"""
        parsed = urlparse(url)
        path = parsed.path
        query = parsed.query

        normalized_path = path if path.endswith("/") else path + "/"
        for seg in self._exclude_path_segments:
            if seg in normalized_path:
                return True

        for param in self._exclude_params:
            if param in query:
                return True

        for pattern in self._exclude_patterns:
            if pattern.search(url):
                return True

        return False

    async def discover_points(
        self, base_url: str,
        max_pages: int = 50,
        max_depth: int = 3,
        exclude_paths: Optional[List[str]] = None,
        exclude_params: Optional[List[str]] = None,
        exclude_patterns: Optional[List[str]] = None,
    ) -> List["InjectionPoint"]:
        """
        BFS 爬取同域页面，解析 <a> 链接和 <form> 表单，产出 InjectionPoint 列表。
        批 3.1：仅含 HTML 爬虫 + 表单解析；JS 正则与 HEAD 探测在后续批次补充。
        """
        from core.injection_point import InjectionPoint
        from urllib.parse import parse_qs
        from collections import deque

        if not base_url.startswith(("http://", "https://")):
            base_url = f"http://{base_url}"

        base_parsed = urlparse(base_url)
        base_netloc = base_parsed.netloc

        self._init_exclude_rules(exclude_paths, exclude_params, exclude_patterns)

        points: list = []
        visited: set = set()
        page_count = 0
        js_urls_seen: set = set()

        queue: deque = deque([(base_url, 0)])

        connector = aiohttp.TCPConnector(
            resolver=aiohttp.ThreadedResolver(),
            family=socket.AF_INET,
            ssl=False,
        )
        async with aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=self.timeout),
            connector=connector,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
        ) as session:

            while queue and page_count < max_pages:
                url, depth = queue.popleft()
                parsed = urlparse(url)

                if parsed.netloc != base_netloc:
                    continue
                if self._is_excluded(url):
                    continue

                visit_key = (parsed.netloc, parsed.path)
                if visit_key in visited:
                    continue
                visited.add(visit_key)
                page_count += 1

                try:
                    async with session.get(url, allow_redirects=True) as resp:
                        if resp.status != 200:
                            continue
                        html = await resp.text(errors="ignore")
                except Exception as e:
                    logger.debug(f"BFS 爬取失败 {url}: {e}")
                    continue

                soup = BeautifulSoup(html, "html.parser")

                # === <a href> → GET InjectionPoint + 入队 ===
                for a_tag in soup.find_all("a", href=True):
                    href = a_tag["href"].strip()
                    full_url = urljoin(url, href).split("#", 1)[0]
                    link_parsed = urlparse(full_url)

                    if link_parsed.netloc != base_netloc:
                        continue
                    if self._is_excluded(full_url):
                        continue

                    if depth + 1 <= max_depth:
                        link_visit_key = (link_parsed.netloc, link_parsed.path)
                        if link_visit_key not in visited:
                            queue.append((full_url, depth + 1))

                    if link_parsed.query:
                        qp = {k: v[0] if isinstance(v, list) else v
                              for k, v in parse_qs(link_parsed.query).items()}
                        points.append(InjectionPoint(
                            url=full_url, method="GET", content_type=None,
                            query_params=qp, body_params={}, body_raw="",
                            headers={"x-source-detail": "link"}, source="html",
                        ))

                # === <form> → GET/POST InjectionPoint ===
                for form in soup.find_all("form"):
                    method = form.get("method", "get").lower()
                    action = urljoin(url, form.get("action", "") or url)
                    form_parsed = urlparse(action)

                    if form_parsed.netloc != base_netloc:
                        continue
                    if self._is_excluded(action):
                        continue

                    inputs = {}
                    for inp in form.find_all("input"):
                        name = inp.get("name")
                        if name:
                            inputs[name] = "test"
                    for ta in form.find_all("textarea"):
                        name = ta.get("name")
                        if name:
                            inputs[name] = "test"
                    for sel in form.find_all("select"):
                        name = sel.get("name")
                        if name:
                            inputs[name] = "test"

                    if not inputs:
                        continue

                    if method == "get":
                        qs = "&".join(f"{k}=test" for k in inputs)
                        sep = "&" if "?" in action else "?"
                        full_action = f"{action}{sep}{qs}"
                        points.append(InjectionPoint(
                            url=full_action, method="GET", content_type=None,
                            query_params=dict(inputs), body_params={}, body_raw="",
                            headers={"x-source-detail": "form_get"}, source="html",
                        ))
                    else:
                        ct = form.get("enctype", "application/x-www-form-urlencoded")
                        points.append(InjectionPoint(
                            url=action, method="POST", content_type=ct,
                            query_params={}, body_params=dict(inputs), body_raw="",
                            headers={"x-source-detail": "form_post"}, source="html",
                        ))

                # === 收集同域 <script src> URL ===
                for script in soup.find_all("script", src=True):
                    js_url = urljoin(url, script["src"])
                    if urlparse(js_url).netloc == base_netloc:
                        js_urls_seen.add(js_url)


            # === JS 正则提取 + HEAD 探测（仍在 session 作用域内）===
            js_points: list = []
            if js_urls_seen:
                raw_api_paths: set = set()
                api_patterns = [
                    r'["\'](/(?:api|rest|v\d)/[^"\']+?)["\']',
                    r'fetch\s*\(\s*["\']([^"\']+)["\']',
                    r'\.(?:get|post|put|delete)\s*\(\s*["\']([^"\']+)["\']',
                ]

                sem_js = asyncio.Semaphore(10)

                async def fetch_and_extract(js_url: str):
                    async with sem_js:
                        try:
                            async with session.get(js_url) as resp:
                                if resp.status == 200:
                                    js_text = await resp.text(errors="ignore")
                                    for pat in api_patterns:
                                        for m in re.finditer(pat, js_text):
                                            raw_api_paths.add(m.group(1))
                        except Exception:
                            pass

                await asyncio.gather(*[fetch_and_extract(u) for u in js_urls_seen])

                if raw_api_paths:
                    sem_head = asyncio.Semaphore(10)

                    async def head_probe(path: str):
                        full_url = urljoin(base_url, path)
                        async with sem_head:
                            try:
                                async with session.head(full_url, allow_redirects=True) as resp:
                                    if resp.status != 404:
                                        return InjectionPoint(
                                            url=full_url, method="GET", content_type=None,
                                            query_params={}, body_params={}, body_raw="",
                                            headers={"x-source-detail": "script_src"},
                                            source="js_regex",
                                        )
                            except Exception:
                                pass
                        return None

                    results = await asyncio.gather(*[head_probe(p) for p in raw_api_paths])
                    js_points = [r for r in results if r is not None]

        # === 常见参数兜底 ===
        legacy_points = []
        for param in self.common_params:
            sep = "&" if "?" in base_url else "?"
            test_url = f"{base_url}{sep}{param}"
            k, v = param.split("=", 1)
            legacy_points.append(InjectionPoint(
                url=test_url, method="GET", content_type=None,
                query_params={k: v}, body_params={}, body_raw="",
                headers={"x-source-detail": "common_param"}, source="legacy_url",
            ))

        # === 合并、dedup_key 去重、按 source 优先级排序、截断 ===
        all_points = points + js_points + legacy_points

        seen_keys: set = set()
        deduped: list = []
        for pt in all_points:
            dk = pt.dedup_key()
            if dk not in seen_keys:
                seen_keys.add(dk)
                deduped.append(pt)

        _source_priority = {"html": 0, "js_regex": 1, "api_dict": 2, "legacy_url": 3}
        deduped.sort(key=lambda p: _source_priority.get(p.source, 99))

        limited = deduped[:self.max_urls]

        if len(deduped) > self.max_urls:
            logger.info(f"discover_points 完成: {len(deduped)} 个注入点, 截断为 {self.max_urls} 个")
        else:
            logger.info(f"discover_points 完成: {len(deduped)} 个注入点")

        return limited
