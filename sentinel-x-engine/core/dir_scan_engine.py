"""
Sentinel-X 目录扫描引擎
递归扫描、自适应字典、相似度过滤、智能过滤、结果分类
支持 Swagger/OpenAPI 解析 + GraphQL 内省检测
"""

import asyncio
import hashlib
import json
import os
import random
import re
from typing import List, Dict, Any, Optional, Set, Tuple
from urllib.parse import urljoin, urlparse

import aiohttp
from bs4 import BeautifulSoup

from utils.logger import get_logger

logger = get_logger(__name__)


class DirScanEngine:
    """目录扫描引擎（支持 Swagger/OpenAPI + GraphQL）"""

    # 404 页面常见特征（用于过滤动态错误页）
    NOT_FOUND_PATTERNS = [
        r"404 not found", r"page not found", r"not found",
        r"无法找到", r"页面不存在", r"未找到",
        r"error 404", r"does not exist",
    ]

    # Swagger/OpenAPI 常见路径
    SWAGGER_PATHS = [
        "/swagger.json",
        "/swagger/v1/swagger.json",
        "/swagger/v2/swagger.json",
        "/v2/api-docs",
        "/v3/api-docs",
        "/api-docs",
        "/api-docs/v3",
        "/api-docs/swagger.json",
        "/openapi.json",
        "/openapi/openapi.json",
        "/swagger-ui.html",
        "/docs/swagger.json",
        "/api/swagger.json",
    ]

    # GraphQL 常见端点
    GRAPHQL_PATHS = [
        "/graphql",
        "/api/graphql",
        "/graphql/console",
        "/gql",
        "/query",
    ]

    def __init__(
        self,
        timeout: float = 10.0,
        max_concurrency: int = 300,
        max_depth: int = 3,
        user_agent: Optional[str] = None,
        proxy: Optional[str] = None,
        verify_ssl: bool = False,
        enable_api_doc_parsing: bool = True,
        max_api_routes: int = 500,
    ):
        self.timeout = timeout
        self.max_concurrency = max_concurrency
        self.max_depth = max_depth
        self.user_agent = user_agent or self._random_ua()
        self.proxy = proxy
        self.verify_ssl = verify_ssl
        self.enable_api_doc_parsing = enable_api_doc_parsing
        self.max_api_routes = max_api_routes
        self.session: Optional[aiohttp.ClientSession] = None
        self.visited: Set[str] = set()
        self.found: List[Dict[str, Any]] = []
        self.content_hashes: Dict[str, int] = {}

        # API 文档解析结果
        self.api_doc_results: Dict[str, Any] = {}
        self.graphql_schema: Optional[Dict[str, Any]] = None
        self.extracted_api_routes: List[Dict[str, Any]] = []

    # 自适应字典最大路径数：按权重排序后截断，剔除低价值冗余路径
    MAX_ADAPTIVE_PATHS = 600

    async def scan(
        self,
        target: str,
        base_dict: Optional[List[str]] = None,
        templates: Optional[Dict[str, List[str]]] = None,
        fingerprint: Optional[Dict[str, Any]] = None,
        filter_rules: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        target = target.rstrip("/")
        if not target.startswith(("http://", "https://")):
            target = f"http://{target}"

        connector = aiohttp.TCPConnector(ssl=self.verify_ssl, limit=self.max_concurrency)
        timeout_obj = aiohttp.ClientTimeout(total=self.timeout)

        self.session = aiohttp.ClientSession(
            timeout=timeout_obj,
            headers={"User-Agent": self.user_agent},
            connector=connector,
        )

        try:
            adaptive_dict, weight_info = await self._build_adaptive_dict(target, base_dict, templates, fingerprint)
            logger.info(f"自适应字典大小: {len(adaptive_dict)} "
                        f"(来源分布: {weight_info})")
            await self._recursive_scan(target, "", adaptive_dict, depth=0, filter_rules=filter_rules)

            # API 文档解析（独立步骤，不受递归深度限制）
            if self.enable_api_doc_parsing:
                await self._detect_api_docs(target)
                await self._detect_graphql(target)

        finally:
            await self.session.close()

        # 结果分类（包括 API 路由）
        self._classify_results()
        self._merge_api_routes()

        return {
            "target": target,
            "found_paths": self.found,
            "total_tested": len(self.visited),
            "depth": self.max_depth,
            "api_routes": self.extracted_api_routes,
            "graphql_schema": self.graphql_schema,
            "detail": f"发现 {len(self.found)} 个路径，{len(self.extracted_api_routes)} 个 API 路由",
        }

    # ========== Swagger / OpenAPI 检测 ==========

    async def _detect_api_docs(self, base_url: str):
        """检测并解析 Swagger/OpenAPI 文档"""
        for path in self.SWAGGER_PATHS:
            url = f"{base_url}{path}"
            try:
                async with self.session.get(url, proxy=self.proxy, allow_redirects=False) as resp:
                    if resp.status != 200:
                        continue

                    content_type = resp.headers.get("Content-Type", "").lower()
                    text = await resp.text(errors="ignore")

                    # 检测是否为 JSON 文档
                    if "json" in content_type or text.strip().startswith("{"):
                        parsed = self._parse_api_document(text, url)
                        if parsed:
                            self.api_doc_results[url] = parsed
                            self._extract_api_routes_from_doc(parsed, url)
                            logger.info(f"解析 API 文档成功: {url} ({len(parsed.get('paths', {}))} 个路径)")
                            break  # 找到一个有效文档后停止

                    # swagger-ui.html 中可能包含 swagger.json 的引用
                    if "swagger-ui" in text.lower() or "swagger ui" in text.lower():
                        extracted_url = self._extract_swagger_url_from_html(text, base_url)
                        if extracted_url:
                            await self._detect_api_docs_single(extracted_url)

            except Exception as e:
                logger.debug(f"检测 API 文档失败 {url}: {e}")

    async def _detect_api_docs_single(self, url: str):
        """检测单个 API 文档 URL"""
        try:
            async with self.session.get(url, proxy=self.proxy) as resp:
                if resp.status == 200:
                    text = await resp.text(errors="ignore")
                    parsed = self._parse_api_document(text, url)
                    if parsed:
                        self.api_doc_results[url] = parsed
                        self._extract_api_routes_from_doc(parsed, url)
        except Exception as e:
            logger.debug(f"检测 API 文档失败 {url}: {e}")

    def _extract_swagger_url_from_html(self, html: str, base_url: str) -> Optional[str]:
        """从 swagger-ui.html 中提取 swagger.json URL"""
        patterns = [
            r'url\s*:\s*["\']([^"\']+\.json)["\']',
            r'configUrl\s*:\s*["\']([^"\']+)["\']',
            r'["\'](/?[^\'"\s]+swagger\.json)["\']',
            r'["\'](/?[^\'"\s]+api-docs)["\']',
        ]
        for pattern in patterns:
            match = re.search(pattern, html, re.IGNORECASE)
            if match:
                path = match.group(1).strip()
                if path.startswith("http"):
                    return path
                return urljoin(base_url, path)
        return None

    def _parse_api_document(self, text: str, url: str) -> Optional[Dict[str, Any]]:
        """解析 API 文档（支持 Swagger v2 / OpenAPI v3）"""
        try:
            data = json.loads(text)

            # 检测版本
            swagger_version = data.get("swagger")
            openapi_version = data.get("openapi")

            if swagger_version:
                return self._parse_openapi_v2(data, url)
            elif openapi_version:
                return self._parse_openapi_v3(data, url)
            else:
                # 尝试自动检测
                return self._parse_openapi_auto(data, url)

        except json.JSONDecodeError:
            return None

    def _parse_openapi_v2(self, data: Dict, url: str) -> Dict[str, Any]:
        """解析 Swagger 2.0 文档"""
        info = data.get("info", {})
        base_path = data.get("basePath", "")
        paths = data.get("paths", {})
        definitions = data.get("definitions", {})

        result = {
            "version": "swagger/2.0",
            "info": info,
            "base_path": base_path,
            "paths": [],
            "definitions": list(definitions.keys()) if definitions else [],
            "source_url": url,
        }

        for path, path_item in paths.items():
            full_path = (base_path + path).replace("//", "/")
            methods = []
            parameters = []

            for method in ["get", "post", "put", "delete", "patch", "head", "options"]:
                if method in path_item:
                    operation = path_item[method]
                    methods.append(method.upper())

                    # 提取参数
                    op_params = operation.get("parameters", [])
                    for param in op_params:
                        param_info = {
                            "name": param.get("name", ""),
                            "in": param.get("in", "query"),
                            "required": param.get("required", False),
                            "type": param.get("type", "string"),
                        }
                        parameters.append(param_info)

                    # 提取安全要求
                    security = operation.get("security", [])

            result["paths"].append({
                "path": full_path,
                "methods": methods,
                "parameters": parameters[:20],
                "auth_required": bool(security),
                "summary": path_item.get("summary", ""),
            })

        return result

    def _parse_openapi_v3(self, data: Dict, url: str) -> Dict[str, Any]:
        """解析 OpenAPI 3.0 文档"""
        info = data.get("info", {})
        servers = data.get("servers", [])
        paths = data.get("paths", {})
        components = data.get("components", {})

        result = {
            "version": f"openapi/{data.get('openapi', '3.0')}",
            "info": info,
            "servers": servers,
            "paths": [],
            "source_url": url,
        }

        # 提取安全要求
        global_security = data.get("security", [])

        for path, path_item in paths.items():
            methods = []
            parameters = []

            for method in ["get", "post", "put", "delete", "patch", "head", "options"]:
                if method in path_item:
                    operation = path_item[method]
                    methods.append(method.upper())

                    # 提取参数
                    op_params = operation.get("parameters", [])
                    for param in op_params:
                        param_info = {
                            "name": param.get("name", ""),
                            "in": param.get("in", "query"),
                            "required": param.get("required", False),
                            "schema": param.get("schema", {}).get("type", "string"),
                        }
                        parameters.append(param_info)

                    # 提取请求体
                    if "requestBody" in operation:
                        content = operation["requestBody"].get("content", {})
                        for media_type, media_info in content.items():
                            parameters.append({
                                "name": "body",
                                "in": "body",
                                "media_type": media_type,
                                "schema": media_info.get("schema", {}).get("type", "object"),
                            })

                    # 安全要求
                    security = operation.get("security", global_security)

                    # 检测是否为敏感操作
                    tags = operation.get("tags", [])
                    operation_id = operation.get("operationId", "")

            result["paths"].append({
                "path": path,
                "methods": methods,
                "parameters": parameters[:20],
                "auth_required": bool(global_security or security),
                "summary": path_item.get("summary", ""),
                "tags": tags if "tags" in locals() else [],
                "operation_id": operation_id if "operation_id" in locals() else "",
            })

        return result

    def _parse_openapi_auto(self, data: Dict, url: str) -> Optional[Dict[str, Any]]:
        """自动检测 API 文档格式"""
        paths = data.get("paths")
        if paths and isinstance(paths, dict):
            # 尝试当作 OpenAPI 3 处理
            return self._parse_openapi_v3(data, url)
        return None

    def _extract_api_routes_from_doc(self, doc: Dict, url: str):
        """从解析的 API 文档中提取路由"""
        for path_info in doc.get("paths", []):
            route = {
                "path": path_info["path"],
                "methods": path_info.get("methods", []),
                "auth_required": path_info.get("auth_required", False),
                "parameters": path_info.get("parameters", []),
                "source": url,
                "doc_version": doc.get("version", "unknown"),
            }

            # 标记敏感路由
            if self._is_sensitive_route(path_info["path"]):
                route["sensitive"] = True
                route["priority"] = "high"

            self.extracted_api_routes.append(route)

            # 同时加入目录扫描结果
            path = path_info["path"].lstrip("/")
            if path and path not in self.visited:
                self.found.append({
                    "path": f"/{path}",
                    "url": urljoin(url, path),
                    "status_code": 200,
                    "content_length": 0,
                    "title": f"API: {path_info.get('summary', path)}",
                    "content_hash": hashlib.md5(f"api_{path}".encode()).hexdigest(),
                    "category": "API接口",
                    "api_methods": path_info.get("methods", []),
                    "auth_required": path_info.get("auth_required", False),
                    "priority": "high" if self._is_sensitive_route(path) else "normal",
                })

    def _is_sensitive_route(self, path: str) -> bool:
        """判断是否为敏感路由"""
        sensitive_keywords = [
            "admin", "manage", "system", "user", "account",
            "token", "auth", "login", "register", "password",
            "config", "setting", "secret", "key", "credential",
            "backup", "export", "import", "delete", "drop",
            "sudo", "root", "super", "internal", "private",
            "audit", "log", "debug", "trace", "metric",
        ]
        path_lower = path.lower()
        return any(kw in path_lower for kw in sensitive_keywords)

    # ========== GraphQL 检测 ==========

    async def _detect_graphql(self, base_url: str):
        """检测 GraphQL 端点并执行内省查询"""
        introspection_query = """
        query IntrospectionQuery {
            __schema {
                queryType { name }
                mutationType { name }
                types {
                    name
                    kind
                    fields {
                        name
                        type {
                            name
                            kind
                        }
                    }
                }
            }
        }
        """
        # 压缩查询
        compressed_query = " ".join(introspection_query.split())

        for path in self.GRAPHQL_PATHS:
            url = f"{base_url}{path}"

            # 先尝试 GET 请求
            result = await self._try_graphql_get(url, compressed_query)
            if result:
                self.graphql_schema = result
                self._extract_graphql_operations(result, url)
                logger.info(f"GraphQL 内省成功: {url}")
                return

            # GET 失败，尝试 POST
            result = await self._try_graphql_post(url, compressed_query)
            if result:
                self.graphql_schema = result
                self._extract_graphql_operations(result, url)
                logger.info(f"GraphQL 内省成功 (POST): {url}")
                return

    async def _try_graphql_get(self, url: str, query: str) -> Optional[Dict]:
        """尝试通过 GET 请求进行 GraphQL 内省"""
        try:
            async with self.session.get(
                url,
                params={"query": query},
                proxy=self.proxy
            ) as resp:
                if resp.status == 200:
                    data = await resp.json(content_type=None)
                    if "data" in data and "__schema" in data["data"]:
                        return data["data"]
        except Exception:
            pass
        return None

    async def _try_graphql_post(self, url: str, query: str) -> Optional[Dict]:
        """尝试通过 POST 请求进行 GraphQL 内省"""
        try:
            async with self.session.post(
                url,
                json={"query": query},
                headers={"Content-Type": "application/json"},
                proxy=self.proxy
            ) as resp:
                if resp.status == 200:
                    data = await resp.json(content_type=None)
                    if "data" in data and "__schema" in data["data"]:
                        return data["data"]
        except Exception:
            pass
        return None

    def _extract_graphql_operations(self, schema: Dict, url: str):
        """从 GraphQL schema 中提取操作"""
        query_type = schema.get("__schema", {}).get("queryType", {})
        mutation_type = schema.get("__schema", {}).get("mutationType", {})

        operations = []

        # 提取 Query 操作
        for type_info in schema.get("__schema", {}).get("types", []):
            if type_info.get("name") == query_type.get("name"):
                for field in type_info.get("fields", []):
                    operations.append({
                        "type": "query",
                        "name": field.get("name"),
                        "return_type": field.get("type", {}).get("name", "unknown"),
                        "sensitive": self._is_sensitive_graphql_operation(field.get("name", "")),
                    })

        # 提取 Mutation 操作
        for type_info in schema.get("__schema", {}).get("types", []):
            if type_info.get("name") == mutation_type.get("name"):
                for field in type_info.get("fields", []):
                    operations.append({
                        "type": "mutation",
                        "name": field.get("name"),
                        "return_type": field.get("type", {}).get("name", "unknown"),
                        "sensitive": self._is_sensitive_graphql_operation(field.get("name", "")),
                    })

        self.graphql_schema = {
            "url": url,
            "operations": operations,
            "operation_count": len(operations),
            "has_mutations": bool(mutation_type.get("name")),
        }

        # 提取敏感操作作为 API 路由
        for op in operations:
            if op.get("sensitive"):
                self.extracted_api_routes.append({
                    "path": f"/graphql/{op['type']}/{op['name']}",
                    "methods": ["POST"],
                    "auth_required": True,
                    "parameters": [],
                    "source": url,
                    "graphql": True,
                    "sensitive": True,
                    "priority": "high",
                })

    def _is_sensitive_graphql_operation(self, name: str) -> bool:
        """判断 GraphQL 操作是否敏感"""
        sensitive_keywords = [
            "admin", "user", "account", "token", "auth", "login",
            "password", "delete", "drop", "update", "create",
            "config", "secret", "key", "permission", "role",
            "super", "internal", "debug", "metric", "audit",
            "mutate", "modify", "change", "remove", "add",
        ]
        name_lower = name.lower()
        return any(kw in name_lower for kw in sensitive_keywords)

    # ========== 结果集成 ==========

    def _merge_api_routes(self):
        """将 API 路由合并到扫描结果"""
        # 已有的 API 路由已经在 _extract_api_routes_from_doc 中添加了
        # 这里确保所有 API 路由都已记录
        pass

    def _classify_results(self):
        """对发现的路径自动分类（增强版）"""
        for item in self.found:
            path = item.get("path", "").lower()

            # 优先使用已有的分类
            if "category" in item and item["category"]:
                continue

            # API 接口（已由 API 文档标记）
            if "api_methods" in item and item["api_methods"]:
                item["category"] = "API接口"
                continue

            if any(k in path for k in [".git", ".env", "backup", ".bak", "config", ".sql", "id_rsa", "credentials"]):
                item["category"] = "敏感文件"
            elif any(k in path for k in ["admin", "manager", "console", "login", "signin", "dashboard"]):
                item["category"] = "后台入口"
            elif "/api/" in path or "api/" in path or path.endswith("/api"):
                item["category"] = "API接口"
            elif "/swagger" in path or "/api-docs" in path or "openapi" in path:
                item["category"] = "API文档"
            elif "/graphql" in path or "/gql" in path:
                item["category"] = "GraphQL"
            elif any(k in path for k in ["upload", "file", "download", "media"]):
                item["category"] = "文件上传/下载"
            elif path.endswith("/") or "." not in path.split("/")[-1]:
                item["category"] = "目录"
            else:
                item["category"] = "其他"

        # 标记高优先级
        for item in self.found:
            if "priority" not in item:
                if item.get("category") in ["敏感文件", "后台入口", "API接口"]:
                    item["priority"] = "high"
                else:
                    item["priority"] = "normal"

    # ========== 以下为原有方法保持不变 ==========

    async def _build_adaptive_dict(
        self,
        target: str,
        base_dict: Optional[List[str]],
        templates: Optional[Dict[str, List[str]]],
        fingerprint: Optional[Dict[str, Any]],
    ):
        """站点上下文自适应智能字典生成算法"""
        weighted: Dict[str, int] = {}

        def add(path: str, weight: int) -> None:
            path = path.strip().strip("/")
            if not path or path.startswith("http"):
                return
            if path not in weighted or weight > weighted[path]:
                weighted[path] = weight

        # 1. 指纹驱动：CMS / 框架模板
        if fingerprint and templates:
            for tech in [fingerprint.get("cms"), fingerprint.get("framework")]:
                if tech and tech in templates:
                    for p in templates[tech]:
                        add(p, 90)

        # 2. 通用敏感路径
        if templates and "通用敏感" in templates:
            for p in templates["通用敏感"]:
                add(p, 85)

        # 3/4. 页面与 JS 路由提取
        extracted = await self._extract_from_page(target)
        for p in extracted:
            if any(seg in p for seg in ("api/", "/api", "v1/", "v2/", "admin", "internal", "debug", "swagger", "actuator")):
                add(p, 80)
            else:
                add(p, 60)

        # 5. 基础字典兜底
        if base_dict:
            for p in base_dict:
                add(p, 40)

        # 变体扩展
        variant_paths = {}
        for path, weight in list(weighted.items()):
            last_seg = path.split("/")[-1]
            if "." in last_seg and weight >= 60:
                for ext in (".bak", ".old", ".swp", "~", ".txt"):
                    variant = path + ext
                    if variant not in weighted:
                        variant_paths[variant] = weight - 10
        weighted.update(variant_paths)

        ordered = sorted(weighted.items(), key=lambda kv: kv[1], reverse=True)
        ordered = ordered[: self.MAX_ADAPTIVE_PATHS]

        source_stats = {
            "指纹驱动(>=90)": sum(1 for _, w in ordered if w >= 90),
            "高危内置(85-89)": sum(1 for _, w in ordered if 85 <= w < 90),
            "JS路由(80-84)": sum(1 for _, w in ordered if 80 <= w < 85),
            "页面提取(60-79)": sum(1 for _, w in ordered if 60 <= w < 80),
            "基础字典(<60)": sum(1 for _, w in ordered if w < 60),
        }
        return [p for p, _ in ordered], source_stats

    async def _extract_from_page(self, url: str) -> Set[str]:
        paths = set()
        try:
            async with self.session.get(url, proxy=self.proxy) as resp:
                if resp.status != 200:
                    return paths
                text = await resp.text()

            soup = BeautifulSoup(text, "lxml")
            for a in soup.find_all("a", href=True):
                href = a["href"]
                if href.startswith("/") or href.startswith("./"):
                    parsed = urlparse(urljoin(url, href))
                    if parsed.netloc == urlparse(url).netloc:
                        paths.add(parsed.path.strip("/"))
                elif href.startswith("http") and urlparse(href).netloc == urlparse(url).netloc:
                    paths.add(urlparse(href).path.strip("/"))
                else:
                    paths.add(href.strip("/"))

            js_files = [script.get("src") for script in soup.find_all("script", src=True)]
            for js in js_files:
                js_url = urljoin(url, js)
                js_paths = await self._extract_from_js(js_url)
                paths.update(js_paths)

            inline_scripts = soup.find_all("script", src=False)
            for script in inline_scripts:
                if script.string:
                    js_paths = self._extract_paths_from_js_code(script.string)
                    paths.update(js_paths)

        except Exception as e:
            logger.debug(f"提取页面路径失败: {e}")

        return paths

    async def _extract_from_js(self, js_url: str) -> Set[str]:
        try:
            async with self.session.get(js_url, proxy=self.proxy) as resp:
                if resp.status == 200:
                    js_code = await resp.text()
                    return self._extract_paths_from_js_code(js_code)
        except Exception:
            pass
        return set()

    def _extract_paths_from_js_code(self, js_code: str) -> Set[str]:
        patterns = [
            r'["\'](/[a-zA-Z0-9/_-]+)["\']',
            r'["\'](/api/[a-zA-Z0-9/_-]+)["\']',
            r'["\'](/v\d+/[a-zA-Z0-9/_-]+)["\']',
            r'["\'](/admin/[a-zA-Z0-9/_-]+)["\']',
        ]
        paths = set()
        for pattern in patterns:
            for match in re.findall(pattern, js_code):
                path = match.strip("/")
                if path:
                    paths.add(path)
        return paths

    async def _recursive_scan(
        self,
        base_url: str,
        current_path: str,
        wordlist: List[str],
        depth: int,
        filter_rules: Optional[Dict[str, Any]],
    ):
        if depth > self.max_depth:
            return

        targets = []
        for word in wordlist:
            if current_path:
                path = f"{current_path}/{word.strip('/')}"
            else:
                path = word.strip("/")
            if path not in self.visited:
                targets.append(path)

        if not targets:
            return

        sem = asyncio.Semaphore(self.max_concurrency)
        results = await asyncio.gather(*[
            self._probe_path(base_url, path, sem, filter_rules)
            for path in targets
        ])

        for path, resp_info in zip(targets, results):
            if resp_info is None:
                continue
            status = resp_info["status"]
            if self._is_interesting(status, resp_info, filter_rules):
                self.found.append(resp_info)
                if status in [200, 301, 302, 403] and self._looks_like_directory(path, resp_info):
                    await self._recursive_scan(base_url, path, wordlist, depth + 1, filter_rules)

    async def _probe_path(
        self,
        base_url: str,
        path: str,
        sem: asyncio.Semaphore,
        filter_rules: Optional[Dict[str, Any]],
    ) -> Optional[Dict[str, Any]]:
        async with sem:
            self.visited.add(path)
            url = f"{base_url}/{path}"
            try:
                async with self.session.get(url, proxy=self.proxy) as resp:
                    status = resp.status
                    content = await resp.read()
                    title = self._extract_title(content)
                    content_hash = hashlib.md5(content).hexdigest()
                    content_length = len(content)

                    resp_info = {
                        "path": f"/{path}",
                        "url": url,
                        "status_code": status,
                        "content_length": content_length,
                        "title": title,
                        "content_hash": content_hash,
                    }

                    if content_hash not in self.content_hashes:
                        self.content_hashes[content_hash] = 1
                    else:
                        self.content_hashes[content_hash] += 1

                    return resp_info
            except Exception:
                return None

    def _is_interesting(self, status: int, resp_info: Dict[str, Any], filter_rules: Optional[Dict[str, Any]]) -> bool:
        if filter_rules:
            allowed_status = filter_rules.get("status_codes", [200, 301, 302, 403, 500])
            if status not in allowed_status:
                return False
            min_len = filter_rules.get("min_length", 0)
            max_len = filter_rules.get("max_length", 10000000)
            if not (min_len <= resp_info["content_length"] <= max_len):
                return False
            keywords = filter_rules.get("keywords", [])
            if keywords:
                if not any(kw.lower() in (resp_info.get("title") or "").lower() for kw in keywords):
                    return False
            regex = filter_rules.get("regex")
            if regex:
                try:
                    if not re.search(regex, resp_info.get("title") or ""):
                        return False
                except re.error:
                    pass

        title_lower = (resp_info.get("title") or "").lower()
        for pattern in self.NOT_FOUND_PATTERNS:
            if re.search(pattern, title_lower):
                return False

        content_hash = resp_info["content_hash"]
        if self.content_hashes.get(content_hash, 0) > 3:
            return False

        return True

    def _looks_like_directory(self, path: str, resp_info: Dict[str, Any]) -> bool:
        if path.endswith("/"):
            return True
        if "." not in path.split("/")[-1] and resp_info["status_code"] in [200, 403]:
            return True
        return False

    def _extract_title(self, content: bytes) -> Optional[str]:
        try:
            text = content.decode("utf-8", errors="ignore")
            m = re.search(r"<title[^>]*>(.*?)</title>", text, re.IGNORECASE | re.DOTALL)
            if m:
                return m.group(1).strip()[:200]
        except Exception:
            pass
        return None

    def _random_ua(self) -> str:
        uas = [
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15",
            "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36",
        ]
        return random.choice(uas)