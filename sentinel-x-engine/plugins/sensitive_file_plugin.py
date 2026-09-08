import asyncio
import re
import aiohttp
from core.base_plugin import BasePlugin
from utils.async_utils import collect_as_completed
from utils.logger import get_logger

logger = get_logger(__name__)


class SensitiveFilePlugin(BasePlugin):
    plugin_name = "sensitive_file"
    plugin_type = "web"
    plugin_version = "3.0.1"
    plugin_description = "敏感文件深度探测：覆盖120+常见敏感文件，含云凭证/Docker/CI-CD等"

    # 敏感文件列表：每个文件包含路径和验证函数（判断内容是否为真实敏感文件）
    # 注意：验证函数接收的 text 为已转为小写的内容
    SENSITIVE_FILES = [
        # ===== 版本控制 =====
        ("/.git/config", lambda text: "repositoryformatversion" in text or "[core]" in text),
        ("/.git/head", lambda text: "ref:" in text),  # 路径改为小写，避免大小写敏感服务器问题
        ("/.git/index", lambda text: "dirc" in text),
        ("/.git/logs/head", lambda text: True),
        ("/.svn/entries", lambda text: "dir" in text or "file" in text),
        ("/.svn/wc.db", lambda text: "sqlite format 3" in text),
        ("/.hg/hgrc", lambda text: "[paths]" in text),
        ("/.bzr/readme", lambda text: "bazaar" in text),
        ("/cvs/entries", lambda text: "/" in text),

        # ===== 通用配置文件 =====
        ("/.env", lambda text: "=" in text and ("app_" in text or "db_" in text or "database" in text or "secret" in text or "key" in text)),
        ("/.env.local", lambda text: "=" in text),
        ("/.env.production", lambda text: "=" in text),
        ("/.env.development", lambda text: "=" in text),
        ("/.env.example", lambda text: "=" in text),
        ("/config.php", lambda text: "<?php" in text or "db" in text or "password" in text),
        ("/config.js", lambda text: "{" in text and "}" in text and ("api" in text or "key" in text)),
        ("/config.json", lambda text: "{" in text and "}" in text and ("key" in text or "secret" in text)),
        ("/config.yml", lambda text: ":" in text and ("database" in text or "password" in text)),
        ("/config.yaml", lambda text: ":" in text and ("database" in text or "password" in text)),
        ("/application.properties", lambda text: "spring.datasource" in text or "server.port" in text),
        ("/application.yml", lambda text: "spring:" in text or "datasource:" in text),
        ("/application.yaml", lambda text: "spring:" in text or "datasource:" in text),
        ("/web.config", lambda text: "<configuration" in text or "connectionstring" in text),
        ("/.htaccess", lambda text: "rewrite" in text or "deny" in text or "allow" in text),
        ("/.htpasswd", lambda text: ":" in text and "$" in text),
        ("/settings.py", lambda text: "secret_key" in text or "databases" in text),
        ("/settings.php", lambda text: "<?php" in text or "db_" in text),
        ("/database.yml", lambda text: "adapter:" in text or "database:" in text),
        ("/database.json", lambda text: "{" in text and "password" in text),
        ("/credentials.json", lambda text: "{" in text and ("client_id" in text or "private_key" in text)),
        ("/secrets.json", lambda text: "{" in text and ("key" in text or "secret" in text)),

        # ===== 云凭证文件 =====
        ("/.aws/credentials", lambda text: "[default]" in text or "aws_access_key_id" in text),
        ("/.aws/config", lambda text: "[default]" in text or "region" in text),
        ("/.aliyun/credentials.json", lambda text: "accesskeyid" in text or "accesskeysecret" in text),
        ("/.alicloud/credentials", lambda text: "accesskeyid" in text or "accesskeysecret" in text),
        ("/.azure/credentials", lambda text: "client_id" in text or "subscription_id" in text),
        ("/.gcloud/credentials.json", lambda text: "client_id" in text or "private_key" in text),
        ("/.gcp/credentials.json", lambda text: "client_id" in text or "private_key" in text),
        ("/.oci/config", lambda text: "[default]" in text or "user=" in text),
        ("/.ossutilconfig", lambda text: "accesskeyid" in text or "accesskeysecret" in text),
        ("/.s3cfg", lambda text: "access_key" in text or "secret_key" in text),
        ("/.boto", lambda text: "aws_access_key_id" in text),
        ("/.config/gcloud/credentials.json", lambda text: "client_id" in text),
        ("/.config/gcloud/application_default_credentials.json", lambda text: "client_id" in text),
        ("/.config/aliyun/config.json", lambda text: "accesskeyid" in text),

        # ===== Docker 相关 =====
        ("/dockerfile", lambda text: "from " in text or "run " in text),          # 已改为小写
        ("/docker-compose.yml", lambda text: "version:" in text and "services:" in text),
        ("/docker-compose.yaml", lambda text: "version:" in text and "services:" in text),
        ("/.dockerignore", lambda text: True),
        ("/.docker/config.json", lambda text: "auths" in text or "credhelpers" in text),
        ("/dockerfile.dev", lambda text: "from " in text),                       # 已改为小写
        ("/dockerfile.prod", lambda text: "from " in text),                      # 已改为小写

        # ===== CI/CD 配置 =====
        ("/.gitlab-ci.yml", lambda text: "stages:" in text or "script:" in text),
        ("/.github/workflows/main.yml", lambda text: "on:" in text or "jobs:" in text),
        ("/.github/workflows/deploy.yml", lambda text: "on:" in text or "jobs:" in text),
        ("/.github/workflows/ci.yml", lambda text: "on:" in text or "jobs:" in text),
        ("/.github/workflows/release.yml", lambda text: "on:" in text or "jobs:" in text),
        ("/.travis.yml", lambda text: "language:" in text or "script:" in text),
        ("/.circleci/config.yml", lambda text: "version:" in text and "jobs:" in text),
        ("/jenkinsfile", lambda text: "pipeline" in text or "agent" in text),
        ("/.drone.yml", lambda text: "pipeline:" in text or "steps:" in text),
        ("/.buildkite/pipeline.yml", lambda text: "steps:" in text),

        # ===== 数据库备份/导出 =====
        ("/backup.sql", lambda text: "create table" in text or "insert into" in text),
        ("/db.sql", lambda text: "create table" in text or "insert into" in text),
        ("/database.sql", lambda text: "create table" in text or "insert into" in text),
        ("/dump.sql", lambda text: "create table" in text or "insert into" in text),
        ("/backup.zip", lambda text: True),
        ("/backup.tar.gz", lambda text: True),
        ("/backup.rar", lambda text: True),
        ("/backup.7z", lambda text: True),

        # ===== 密钥文件 =====
        ("/id_rsa", lambda text: "begin rsa private key" in text or "begin openssh private key" in text),
        ("/id_rsa.pub", lambda text: "ssh-rsa" in text),
        ("/id_ed25519", lambda text: "begin openssh private key" in text),
        ("/id_ed25519.pub", lambda text: "ssh-ed25519" in text),
        ("/.ssh/id_rsa", lambda text: "begin rsa private key" in text),
        ("/.ssh/id_ed25519", lambda text: "begin openssh private key" in text),
        ("/.ssh/authorized_keys", lambda text: "ssh-rsa" in text or "ssh-ed25519" in text),
        ("/.ssh/known_hosts", lambda text: "ssh-rsa" in text or "ssh-ed25519" in text),
        ("/server.key", lambda text: "begin private key" in text),
        ("/server.crt", lambda text: "begin certificate" in text),
        ("/client.pem", lambda text: "begin certificate" in text or "begin private key" in text),

        # ===== 日志文件 =====
        ("/error.log", lambda text: "error" in text.lower() or "exception" in text.lower()),
        ("/access.log", lambda text: "get " in text or "post " in text),
        ("/debug.log", lambda text: "debug" in text.lower()),
        ("/application.log", lambda text: "info" in text or "error" in text),
        ("/logs/error.log", lambda text: "error" in text.lower()),
        ("/logs/access.log", lambda text: "get " in text),
        ("/log/error.log", lambda text: "error" in text.lower()),
        ("/log/access.log", lambda text: "get " in text),

        # ===== 备份文件 =====
        ("/index.php.bak", lambda text: "<?php" in text),
        ("/config.php.bak", lambda text: "<?php" in text),
        ("/index.html.bak", lambda text: "<html" in text),
        ("/app.js.bak", lambda text: "function" in text or "var " in text),
        ("/style.css.bak", lambda text: "{" in text),
        ("/.ds_store", lambda text: True),
        ("/thumbs.db", lambda text: True),

        # ===== 其他敏感文件 =====
        ("/phpinfo.php", lambda text: "phpinfo" in text or "php version" in text),
        ("/info.php", lambda text: "phpinfo" in text or "php version" in text),
        ("/test.php", lambda text: "<?php" in text),
        ("/robots.txt", lambda text: "user-agent" in text),
        ("/sitemap.xml", lambda text: "<urlset" in text),
        ("/crossdomain.xml", lambda text: "cross-domain-policy" in text),
        ("/.idea/workspace.xml", lambda text: "<?xml" in text and "project" in text),
        ("/.vscode/settings.json", lambda text: "{" in text),
        ("/package.json", lambda text: "\"name\"" in text and "\"version\"" in text),
        ("/composer.json", lambda text: "require" in text),
        ("/gemfile", lambda text: "source " in text),
        ("/requirements.txt", lambda text: "==" in text),
        ("/go.mod", lambda text: "module " in text),
        ("/pom.xml", lambda text: "<project" in text),
        ("/build.gradle", lambda text: "apply plugin" in text or "dependencies" in text),
    ]

    async def run(self, target, options=None):
        options = options or {}
        timeout = options.get("timeout", 8)
        max_concurrency = options.get("max_concurrency", 20)
        return await self._scan_async(target, timeout, max_concurrency)

    async def _scan_async(self, target, timeout, max_concurrency):
        target = target.rstrip("/") if target.startswith(("http://", "https://")) else f"http://{target}".rstrip("/")
        sem = asyncio.Semaphore(max_concurrency)
        found = []

        client_timeout = aiohttp.ClientTimeout(total=timeout)

        async def check(path, validate_func):
            async with sem:
                url = target + path
                try:
                    async with aiohttp.ClientSession(timeout=client_timeout) as session:
                        async with session.get(url) as resp:
                            if resp.status == 200:
                                content = await resp.read()
                                # 限制读取大小，避免过大文件
                                preview = content[:2000].decode(errors='ignore').lower()
                                if validate_func(preview) or len(content) > 5000:
                                    return {"path": path, "url": url, "size": len(content)}
                except Exception:
                    pass
                return None

        tasks = [asyncio.create_task(check(path, func)) for path, func in self.SENSITIVE_FILES]
        results = await collect_as_completed(tasks)
        found = [r for r in results if r]

        return {
            "target": target,
            "found_files": found,
            "total_tested": len(self.SENSITIVE_FILES),
            "detail": f"发现 {len(found)} 个敏感文件" if found else "未发现敏感文件"
        }