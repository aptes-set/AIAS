"""
Sentinel-X 信息泄露检测引擎（v6）
对标 nuclei 水平，支持：
- Git/SVN 泄露检测（含递归子目录）
- 云服务凭证（AWS/阿里云/腾讯云/GCP）
- JS Source Map 分析
- 敏感文件检测（100+ 文件）
- 内部数据检测（IPv4/IPv6/邮箱/手机/身份证/银行卡/JWT）
- 结果按类别分组输出
"""

import asyncio
import base64
import json
import re
import urllib.parse
from typing import Dict, Any, Optional, List, Set, Tuple

import aiohttp

from core.vuln_engine.base_engine import BaseVulnEngine
from utils.logger import get_logger

logger = get_logger(__name__)


class InfoLeakEngine(BaseVulnEngine):
    """信息泄露检测引擎"""

    def __init__(self):
        super().__init__()
        self.vuln_name = "信息泄露"
        self.level = "中危"

        # ---------- 云服务凭证正则 ----------
        self.cloud_patterns = {
            "aws_access_key": r"AKIA[0-9A-Z]{16}",
            "aws_secret_key": r"(?i)(?:aws_secret_access_key|AWS_SECRET_ACCESS_KEY)\s*[:=]\s*['\"]?([A-Za-z0-9/+=]{40})['\"]?",
            "aliyun_access_key": r"LTAI[0-9A-Za-z]{12,20}",
            "aliyun_secret_key": r"(?i)(?:aliyun_secret|ALIYUN_SECRET)\s*[:=]\s*['\"]?([A-Za-z0-9/+=]{30,40})['\"]?",
            "tencent_access_key": r"AKID[0-9A-Za-z]{13,20}",
            "tencent_secret_key": r"(?i)(?:tencent_secret|TENCENT_SECRET)\s*[:=]\s*['\"]?([A-Za-z0-9/+=]{30,40})['\"]?",
            "gcp_api_key": r"GOOG[0-9A-Z]{10,30}",
            "gcp_private_key": r"(?i)(?:private_key|PRIVATE_KEY)\s*[:=]\s*['\"]?-----BEGIN PRIVATE KEY-----",
            "github_token": r"(?:ghp|gho|ghu|ghs)_[A-Za-z0-9]{36,40}",
            "gitlab_token": r"glpat-[A-Za-z0-9\-_]{20,30}",
            "slack_token": r"xox[baprs]-[0-9A-Za-z\-]{10,50}",
            "dockerhub_token": r"dckr_pat_[A-Za-z0-9\-_]{20,40}",
            "generic_api_key": r"(?i)(?:api[_-]?key|apikey|api_secret|secret_key|access_token|app_key)\s*[:=]\s*['\"]?([A-Za-z0-9+/=_-]{16,64})['\"]?",
        }

        # ---------- 内部数据正则 ----------
        self.internal_patterns = {
            "emails": r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}",
            "phones": r"1[3-9]\d{9}",
            "ipv4": r"\b(10\.\d{1,3}\.\d{1,3}\.\d{1,3}|172\.(1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}|192\.168\.\d{1,3}\.\d{1,3})\b",
            "ipv6": r"\b(?:[0-9a-fA-F]{1,4}:){7}[0-9a-fA-F]{1,4}\b|\b(?:[0-9a-fA-F]{1,4}:){1,7}:[0-9a-fA-F]{1,4}\b",
            "id_card": r"\b[1-9]\d{5}(18|19|20)\d{2}(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])\d{3}[0-9Xx]\b",
            "bank_card": r"\b[1-9]\d{11,18}\b",
            "jwt": r"\beyJ[a-zA-Z0-9_-]+\.[a-zA-Z0-9_-]+\.[a-zA-Z0-9_-]+\b",
        }

        # ---------- 敏感文件路径列表 ----------
        self.sensitive_files = [
            # 环境配置
            "/.env", "/.env.local", "/.env.production", "/.env.staging", "/.env.dev",
            "/.env.example", "/.env.bak", "/.env.save", "/env.txt",
            # Git
            "/.git/config", "/.git/HEAD", "/.git/index", "/.git/logs/HEAD",
            "/.git/refs/heads/main", "/.git/refs/heads/master",
            # SVN
            "/.svn/entries", "/.svn/wc.db", "/.svn/text-base",
            # 备份文件
            "/backup.zip", "/backup.tar.gz", "/backup.7z", "/backup.rar",
            "/backup.sql", "/db.sql", "/database.sql", "/dump.sql", "/backup.sql.gz",
            "/data.sql", "/mysql.sql", "/postgres.sql",
            # 配置备份
            "/config.php.bak", "/config.php~", "/config.php.save", "/config.php.old",
            "/config.ini.bak", "/settings.py.bak", "/application.properties.bak",
            "/web.config", "/web.config.bak", "/web.config.old",
            "/.htaccess", "/.htaccess.bak", "/.htpasswd",
            # 系统文件
            "/.DS_Store", "/.bash_history", "/.zsh_history", "/.mysql_history",
            "/id_rsa", "/id_rsa.pub", "/id_dsa", "/id_ecdsa",
            "/.ssh/id_rsa", "/.ssh/id_rsa.pub", "/.ssh/authorized_keys",
            "/phpinfo.php", "/info.php", "/test.php",
            # CI/CD
            "/.gitlab-ci.yml", "/.github/workflows/ci.yml", "/.circleci/config.yml",
            "/.travis.yml", "/Jenkinsfile", "/azure-pipelines.yml",
            # Docker
            "/Dockerfile", "/docker-compose.yml", "/docker-compose.yaml",
            "/.dockerignore",
            # 云凭证文件
            "/.aws/credentials", "/.aliyun/credentials.json", "/.tencent/credentials",
            "/gcloud/credentials.json", "/.config/gcloud/credentials.db",
            # 其他敏感
            "/robots.txt", "/sitemap.xml", "/crossdomain.xml", "/clientaccesspolicy.xml",
            "/.htpasswd", "/.pgpass", "/.my.cnf", "/.netrc",
            "/wp-config.php", "/wp-config.php.save", "/wp-config.php~",
            "/config/database.yml", "/config/secrets.yml", "/config/application.yml",
            "/settings.py", "/local_settings.py", "/prod_settings.py",
            "/application.properties", "/application-dev.properties",
            "/log4j.properties", "/log4j2.xml",
        ]

        # ---------- Git/SVN 特征验证 ----------
        self.git_patterns = [r"\[core\]", r"repositoryformatversion", r"\[remote", r"\[branch"]
        self.svn_patterns = [r"dir", r"file", r"\"entries\"", r"svn"]

        # ---------- 404 特征 ----------
        self._404_patterns = [
            r"404 not found", r"page not found", r"找不到页面",
            r"not found", r"error 404", r"404 error"
        ]

    async def scan(self, target: str, options: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """
        执行信息泄露扫描
        options:
          - timeout: 请求超时
          - user_agent: UA
          - cookies: dict
          - headers: dict
          - follow_redirects: bool
          - max_depth: Git/SVN 递归深度（默认3）
          - verify_ssl: 是否验证SSL
        """
        options = options or {}
        timeout = options.get("timeout", 10)
        user_agent = options.get("user_agent", "Mozilla/5.0")
        follow_redirects = options.get("follow_redirects", True)
        verify_ssl = options.get("verify_ssl", False)
        max_depth = options.get("max_depth", 3)

        target = target if target.startswith(("http://", "https://")) else f"http://{target}"
        headers = {"User-Agent": user_agent}
        if options.get("cookies"):
            headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in options["cookies"].items())
        if options.get("headers"):
            headers.update(options["headers"])

        results = {
            "git_leak": [],
            "svn_leak": [],
            "cloud_credentials": [],
            "source_map": [],
            "sensitive_files": [],
            "internal_data": []
        }

        timeout_obj = aiohttp.ClientTimeout(total=timeout)
        connector = aiohttp.TCPConnector(ssl=verify_ssl)

        async with self.session_scope(options, timeout_obj=timeout_obj,
                                       connector=connector, headers=headers) as session:
            # 1. 获取首页内容
            try:
                async with session.get(target, allow_redirects=follow_redirects) as resp:
                    text = await resp.text(errors='ignore')
                    self._extract_internal_data(text, results["internal_data"])
                    self._extract_cloud_credentials(text, results["cloud_credentials"])
            except Exception as e:
                logger.debug(f"首页请求失败: {e}")

            # 2. Git/SVN 泄露检测（含递归子目录）
            await self._detect_git_svn(session, target, results, max_depth)

            # 3. 敏感文件检测
            await self._detect_sensitive_files(session, target, results)

            # 4. JS Source Map 分析
            await self._detect_source_map(session, target, results)

            # 5. 更多内部数据（爬取页面）
            # 对于敏感文件中的内容，提取内部数据
            for file_info in results["sensitive_files"]:
                if "content" in file_info:
                    self._extract_internal_data(file_info["content"], results["internal_data"])
                    self._extract_cloud_credentials(file_info["content"], results["cloud_credentials"])

            # 去重
            for key in results:
                if isinstance(results[key], list):
                    results[key] = self._deduplicate_list(results[key])

            # 统计是否有发现
            total_found = sum(len(v) for v in results.values())
            if total_found > 0:
                return self.build_result(
                    target,
                    {"categories": results, "total": total_found},
                    0.8,
                    detail=f"发现 {total_found} 项信息泄露（{len([k for k,v in results.items() if v])} 类）"
                )

        return self.build_result(target, None, 0, detail="未发现信息泄露")

    # ========== Git/SVN 检测 ==========

    async def _detect_git_svn(self, session, target: str, results: Dict, depth: int):
        """检测 Git/SVN 泄露（支持递归子目录）"""
        base_url = target.rstrip("/")

        # Git 检测路径
        git_paths = [
            "/.git/config",
            "/.git/HEAD",
            "/.git/index",
            "/.git/refs/heads/master",
            "/.git/refs/heads/main",
            "/.git/logs/HEAD",
        ]
        # SVN 检测路径
        svn_paths = [
            "/.svn/entries",
            "/.svn/wc.db",
            "/.svn/text-base",
        ]

        # 检测 Git
        for path in git_paths:
            url = base_url + path
            content, status = await self._fetch(session, url)
            if content and self._is_git_content(content):
                results["git_leak"].append({
                    "url": url,
                    "path": path,
                    "evidence": content[:500]
                })
                break  # 找到一个即可

        # 检测 SVN
        for path in svn_paths:
            url = base_url + path
            content, status = await self._fetch(session, url)
            if content and self._is_svn_content(content):
                results["svn_leak"].append({
                    "url": url,
                    "path": path,
                    "evidence": content[:500]
                })
                break  # 找到一个即可

        # 递归检测子目录（depth > 1 时）
        if depth > 1:
            # 常见的子目录前缀
            subdirs = ["/admin", "/api", "/app", "/src", "/public", "/static", "/assets"]
            for sub in subdirs:
                await self._detect_git_svn(session, base_url + sub, results, depth - 1)

    def _is_git_content(self, content: str) -> bool:
        if not content:
            return False
        content_lower = content.lower()
        return any(p in content_lower for p in self.git_patterns)

    def _is_svn_content(self, content: str) -> bool:
        if not content:
            return False
        content_lower = content.lower()
        return any(p in content_lower for p in self.svn_patterns)

    # ========== 敏感文件检测 ==========

    async def _detect_sensitive_files(self, session, target: str, results: Dict):
        """检测敏感文件"""
        base_url = target.rstrip("/")
        for path in self.sensitive_files:
            url = base_url + path
            content, status = await self._fetch(session, url)
            if content is None:
                continue
            if self._is_404(content, status):
                continue

            # 验证文件内容是否为真正的敏感文件
            file_type = self._validate_sensitive_file(path, content)
            if file_type:
                results["sensitive_files"].append({
                    "url": url,
                    "path": path,
                    "type": file_type,
                    "content": content[:1000],  # 截断存储
                    "evidence": content[:300],
                    "size": len(content)
                })

    def _validate_sensitive_file(self, path: str, content: str) -> Optional[str]:
        """验证敏感文件内容，返回文件类型"""
        content_lower = content.lower()

        # .env 文件验证
        if ".env" in path:
            if "=" in content and any(k in content_lower for k in ["app_", "database", "secret", "key", "password", "url"]):
                return "env_file"

        # Git 文件验证
        if ".git" in path:
            if self._is_git_content(content):
                return "git_file"

        # SVN 文件验证
        if ".svn" in path:
            if self._is_svn_content(content):
                return "svn_file"

        # 备份文件验证
        if any(ext in path for ext in [".sql", "backup", "dump", ".zip", ".tar", ".7z", ".rar"]):
            if any(k in content_lower for k in ["create table", "insert into", "values (", "database", "mysql"]):
                return "backup_file"
            if len(content) > 500:
                return "backup_file"

        # 配置文件验证
        if "config" in path.lower() or "web.config" in path:
            if "<?php" in content_lower or "<configuration" in content_lower or "jdbc:" in content_lower:
                return "config_file"

        # SSH 密钥验证
        if "id_rsa" in path or "id_dsa" in path:
            if "begin rsa private key" in content_lower or "ssh-rsa" in content_lower:
                return "ssh_key"
            if "begin dsa private key" in content_lower:
                return "ssh_key"

        # PHP info
        if "phpinfo" in path:
            if "phpinfo()" in content_lower or "php version" in content_lower:
                return "phpinfo"

        # .htaccess
        if ".htaccess" in path:
            if any(k in content_lower for k in ["rewriteengine", "order allow", "deny from", "require"]):
                return "htaccess"

        # Docker
        if "dockerfile" in path.lower() or "docker-compose" in path.lower():
            if any(k in content_lower for k in ["from ", "run ", "cmd ", "copy ", "volume", "environment"]):
                return "docker_file"

        # CI/CD
        if any(k in path.lower() for k in [".gitlab-ci", ".github/workflows", ".circleci", ".travis", "jenkinsfile"]):
            if any(k in content_lower for k in ["stages:", "jobs:", "steps:", "script:", "image:"]):
                return "ci_cd_file"

        # 云凭证文件
        if ".aws/credentials" in path.lower() or ".aliyun" in path.lower():
            if "[" in content and "aws" in content_lower or "aliyun" in content_lower:
                return "cloud_credential_file"

        # 通用：内容长度适中且有文本特征
        if len(content) > 50 and len(content) < 50000:
            return "other_sensitive"

        return None

    # ========== JS Source Map 分析 ==========

    async def _detect_source_map(self, session, target: str, results: Dict):
        """检测并解析 JS Source Map"""
        base_url = target.rstrip("/")

        # Source map 常见路径
        source_map_paths = [
            "/sourcemap.js.map",
            "/app.js.map",
            "/main.js.map",
            "/bundle.js.map",
            "/vendor.js.map",
            "/static/js/*.js.map",
            "/assets/*.js.map",
        ]

        for path in source_map_paths:
            if "*" in path:
                # 对于通配符，尝试常见文件名
                common_names = ["app", "main", "bundle", "vendor", "index", "runtime"]
                for name in common_names:
                    url = base_url + path.replace("*", name)
                    content, status = await self._fetch(session, url)
                    if content and self._is_source_map(content):
                        self._parse_source_map(content, results)
                        break
            else:
                url = base_url + path
                content, status = await self._fetch(session, url)
                if content and self._is_source_map(content):
                    self._parse_source_map(content, results)

    def _is_source_map(self, content: str) -> bool:
        if not content:
            return False
        content = content.strip()
        if content.startswith("{"):
            try:
                data = json.loads(content)
                return "sources" in data and "mappings" in data
            except:
                pass
        return "sourceMappingURL" in content or '"sources"' in content

    def _parse_source_map(self, content: str, results: Dict):
        """解析 Source Map 并提取敏感信息"""
        try:
            data = json.loads(content)
            sources = data.get("sources", [])
            source_content = data.get("sourcesContent", [])

            found = {
                "sources": sources[:50],  # 最多50个
                "source_count": len(sources),
                "sensitive_hits": []
            }

            # 检测源码中的敏感信息
            sensitive_keywords = ["secret", "key", "token", "password", "api", "admin", "private", "auth", "credential"]
            for src in sources[:20]:  # 限制检测数量
                src_lower = src.lower()
                hits = [kw for kw in sensitive_keywords if kw in src_lower]
                if hits:
                    found["sensitive_hits"].append({"file": src, "keywords": hits})

            # 检测 sourceContent 中的敏感数据
            for i, content_text in enumerate(source_content[:10]):
                if content_text:
                    for pattern_name, pattern in self.internal_patterns.items():
                        matches = re.findall(pattern, content_text, re.IGNORECASE)
                        if matches:
                            found["sensitive_hits"].append({
                                "file": sources[i] if i < len(sources) else f"source_{i}",
                                "matched": pattern_name,
                                "sample": matches[:3]
                            })

            if found["sensitive_hits"] or found["sources"]:
                found["source_count"] = len(sources)
                results["source_map"].append({
                    "type": "source_map",
                    "details": found
                })
        except Exception as e:
            logger.debug(f"Source Map 解析失败: {e}")

    # ========== 内部数据提取 ==========

    def _extract_internal_data(self, text: str, results: List):
        """提取内部数据（IP/邮箱/手机/身份证/银行卡/JWT）"""
        if not text:
            return
        for key, pattern in self.internal_patterns.items():
            matches = list(set(re.findall(pattern, text, re.IGNORECASE)))
            if matches:
                results.append({
                    "type": key,
                    "matches": matches[:20],
                    "count": len(matches)
                })

    # ========== 云凭证提取 ==========

    def _extract_cloud_credentials(self, text: str, results: List):
        """提取云服务凭证"""
        if not text:
            return
        for key, pattern in self.cloud_patterns.items():
            matches = list(set(re.findall(pattern, text, re.IGNORECASE)))
            if matches:
                results.append({
                    "type": key,
                    "matches": matches[:10],
                    "count": len(matches)
                })

    # ========== 工具方法 ==========

    async def _fetch(self, session, url: str) -> Tuple[Optional[str], int]:
        """发起HTTP请求，返回 (content, status)"""
        try:
            async with session.get(url, allow_redirects=True) as resp:
                content = await resp.text(errors='ignore')
                return content, resp.status
        except Exception:
            return None, 0

    def _is_404(self, content: str, status: int) -> bool:
        """判断是否为404页面"""
        if status == 404:
            return True
        if content:
            for p in self._404_patterns:
                if re.search(p, content, re.IGNORECASE):
                    return True
        return False

    def _deduplicate_list(self, items: List) -> List:
        """去重列表"""
        seen = set()
        result = []
        for item in items:
            if isinstance(item, dict):
                key = str(item)
            else:
                key = str(item)
            if key not in seen:
                seen.add(key)
                result.append(item)
        return result