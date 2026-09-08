# plugins/api_route_plugin.py
import asyncio
import re
import json
import aiohttp
from urllib.parse import urljoin
from core.base_plugin import BasePlugin
from utils.logger import get_logger

logger = get_logger(__name__)


class ApiRoutePlugin(BasePlugin):
    plugin_name = "api_route"
    plugin_type = "web"
    plugin_version = "3.0.0"
    plugin_description = "接口路由深度探测：融合页面/JS/Swagger/GraphQL/SourceMap多源提取，并智能分类"

    # API路径正则（增强）
    API_PATTERNS = [
        r'["\'](/api/[a-zA-Z0-9/_.-]+)["\']',
        r'["\'](/v[0-9]+/[a-zA-Z0-9/_.-]+)["\']',
        r'["\'](/rest/[a-zA-Z0-9/_.-]+)["\']',
        r'["\'](/admin/[a-zA-Z0-9/_.-]+)["\']',
        r'["\'](/internal/[a-zA-Z0-9/_.-]+)["\']',
        r'["\'](/graphql)["\']',
        r'["\'](/[a-zA-Z0-9_-]+/[a-zA-Z0-9/_.-]*)["\']',  # 通用路径
    ]

    # Swagger/OpenAPI 常见路径
    SWAGGER_PATHS = [
        "/swagger-ui.html",
        "/swagger-ui/index.html",
        "/swagger/index.html",
        "/v2/api-docs",
        "/v3/api-docs",
        "/api-docs",
        "/openapi.json",
        "/swagger.json",
        "/swagger/v1/swagger.json",
    ]

    # GraphQL 常见端点
    GRAPHQL_PATHS = [
        "/graphql",
        "/graphiql",
        "/gql",
        "/v1/graphql",
        "/api/graphql",
        "/query",
    ]

    async def run(self, target, options=None):
        options = options or {}
        timeout = options.get("timeout", 10)
        max_concurrency = options.get("max_concurrency", 50)
        return await self._scan_async(target, timeout, max_concurrency)

    async def _scan_async(self, target, timeout, max_concurrency):
        target = target.rstrip("/") if target.startswith(("http://", "https://")) else f"http://{target}".rstrip("/")
        headers = {"User-Agent": "Mozilla/5.0"}
        routes = {}
        js_files = []  # 修复：提前初始化，避免异常时未定义
        client_timeout = aiohttp.ClientTimeout(total=timeout)

        async def classify_route(path):
            """根据路径关键词分类"""
            if re.search(r'/admin/|/manage/|/internal/|/actuator/|/console/', path, re.IGNORECASE):
                return "管理接口"
            elif re.search(r'/auth/|/login/|/user/|/account/|/profile/|/secure/|/session/|/token/', path, re.IGNORECASE):
                return "需要认证"
            else:
                return "公开"

        async def add_route(path, source):
            if not path.startswith('/'):
                path = '/' + path
            if path in routes:
                routes[path]['sources'].add(source)
            else:
                routes[path] = {
                    'path': path,
                    'classification': await classify_route(path),
                    'sources': {source}
                }

        try:
            async with aiohttp.ClientSession(headers=headers, timeout=client_timeout) as session:
                # 1. 从主页提取
                async with session.get(target) as resp:
                    if resp.status == 200:
                        page_text = await resp.text(errors='ignore')
                        for pattern in self.API_PATTERNS:
                            matches = re.findall(pattern, page_text, re.IGNORECASE)
                            for m in matches:
                                await add_route(m, 'page')

                        # 提取JS文件
                        js_files = re.findall(r'<script[^>]+src=["\']([^"\']+\.(?:js|mjs))["\']', page_text, re.IGNORECASE)
                        # 提取sourceMappingURL注释（在JS中）
                        # 但此处先下载JS文件再处理

                # 2. 并发下载JS文件并提取路由、source map
                sem = asyncio.Semaphore(max_concurrency)

                async def process_js(js_path):
                    async with sem:
                        js_url = urljoin(target + '/', js_path)
                        try:
                            async with session.get(js_url) as js_resp:
                                if js_resp.status != 200:
                                    return
                                js_text = await js_resp.text(errors='ignore')
                                # 提取JS中的API
                                for pattern in self.API_PATTERNS:
                                    matches = re.findall(pattern, js_text, re.IGNORECASE)
                                    for m in matches:
                                        await add_route(m, 'js')
                                # 查找sourceMappingURL
                                map_match = re.search(r'//[#@]\s*sourceMappingURL=([^\s]+)', js_text)
                                if map_match:
                                    map_url = urljoin(js_url, map_match.group(1).strip())
                                    await process_source_map(map_url, session, sem)
                        except Exception:
                            pass

                async def process_source_map(map_url, session, sem):
                    async with sem:
                        try:
                            async with session.get(map_url) as map_resp:
                                if map_resp.status != 200:
                                    return
                                map_text = await map_resp.text(errors='ignore')
                                # 尝试解析JSON
                                try:
                                    map_data = json.loads(map_text)
                                    sources = map_data.get('sources', [])
                                    for src in sources:
                                        # 从源文件路径中提取可能的路由（简单正则）
                                        src_path = src.lstrip('webpack://').lstrip('./')
                                        if re.match(r'^src/(api|pages|routes)/', src_path):
                                            # 提取类似 /api/xxx 的片段
                                            route_matches = re.findall(r'["\'](/[a-zA-Z0-9/_.-]+)["\']', src_path)
                                            for rm in route_matches:
                                                await add_route(rm, 'sourcemap')
                                        else:
                                            # 也可从路径中提取含有api的片段
                                            if 'api' in src_path:
                                                parts = src_path.split('/')
                                                if 'api' in parts:
                                                    idx = parts.index('api')
                                                    route = '/' + '/'.join(parts[idx:])
                                                    await add_route(route, 'sourcemap')
                                except json.JSONDecodeError:
                                    # 如果不是JSON，直接正则提取
                                    for pattern in self.API_PATTERNS:
                                        matches = re.findall(pattern, map_text, re.IGNORECASE)
                                        for m in matches:
                                            await add_route(m, 'sourcemap')
                        except Exception:
                            pass

                # 执行JS处理
                await asyncio.gather(*[process_js(js) for js in js_files[:30]])

                # 3. Swagger/OpenAPI 解析
                for swagger_path in self.SWAGGER_PATHS:
                    swagger_url = target + swagger_path
                    try:
                        async with session.get(swagger_url) as swagger_resp:
                            if swagger_resp.status == 200:
                                content_type = swagger_resp.headers.get('Content-Type', '')
                                if 'json' in content_type or swagger_path.endswith('.json') or swagger_path.endswith('api-docs'):
                                    data = await swagger_resp.json(content_type=None)
                                    paths = data.get('paths', {})
                                    for path in paths.keys():
                                        await add_route(path, 'swagger')
                                else:
                                    text = await swagger_resp.text(errors='ignore')
                                    # 尝试从HTML中解析出api-docs链接
                                    if 'swagger' in text.lower():
                                        # 尝试查找json链接
                                        json_links = re.findall(r'url:\s*["\']([^"\']+\.json)["\']', text)
                                        for link in json_links:
                                            abs_link = urljoin(swagger_url, link)
                                            async with session.get(abs_link) as inner_resp:
                                                if inner_resp.status == 200:
                                                    try:
                                                        inner_data = await inner_resp.json()
                                                        paths = inner_data.get('paths', {})
                                                        for path in paths.keys():
                                                            await add_route(path, 'swagger')
                                                    except:
                                                        pass
                    except Exception:
                        continue

                # 4. GraphQL 端点检测
                introspection_query = """
                {
                  __schema {
                    queryType { name }
                    mutationType { name }
                    types { name }
                  }
                }
                """
                for gql_path in self.GRAPHQL_PATHS:
                    gql_url = target + gql_path
                    try:
                        async with session.post(gql_url, json={'query': introspection_query}, headers={'Content-Type': 'application/json'}) as gql_resp:
                            if gql_resp.status == 200:
                                data = await gql_resp.json(content_type=None)
                                if 'data' in data and '__schema' in data['data']:
                                    await add_route(gql_path, 'graphql')
                                    # 可以继续提取GraphQL schema中的字段作为潜在路由？此处简化为标记端点
                    except Exception:
                        continue

        except Exception as e:
            logger.error(f"接口路由探测失败: {e}")

        # 转换routes为列表
        route_list = []
        for path, info in routes.items():
            route_list.append({
                "path": path,
                "classification": info['classification'],
                "sources": list(info['sources'])
            })

        return {
            "target": target,
            "found_routes": route_list,
            "total_found": len(route_list),
            "detail": f"发现 {len(route_list)} 个API路由（来源: {len(set(s for r in route_list for s in r['sources']))}种）"
        }