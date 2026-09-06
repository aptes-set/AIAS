"""
Sentinel-X CMS 漏洞模板执行器
根据识别到的 CMS 加载对应漏洞模板，执行检测并返回统一结果
模板格式为 JSON，支持外部扩展
"""

import asyncio
import json
import os
import re
from typing import Dict, Any, Optional, List

import aiohttp

from core.vuln_engine.base_engine import BaseVulnEngine
from utils.logger import get_logger

logger = get_logger(__name__)


class CmsVulnTemplateEngine(BaseVulnEngine):
    """CMS 漏洞模板执行引擎"""

    def __init__(self, templates_file: str = "data/cms_vuln_templates.json", timeout: float = 10.0):
        super().__init__()
        self.vuln_name = "CMS漏洞"
        self.level = "高危"
        self.timeout = timeout
        self.templates = self._load_templates(templates_file)

    def _load_templates(self, templates_file: str) -> List[Dict[str, Any]]:
        """加载 CMS 漏洞模板，并过滤非法正则"""
        if not os.path.exists(templates_file):
            logger.warning(f"CMS漏洞模板文件不存在: {templates_file}")
            return []
        try:
            with open(templates_file, "r", encoding="utf-8") as f:
                data = json.load(f)
                raw_templates = data.get("templates", [])
        except Exception as e:
            logger.error(f"加载CMS漏洞模板失败: {e}")
            return []

        valid_templates = []
        for template in raw_templates:
            # 验证模板中的 pattern 是否为合法正则
            match_conf = template.get("match", {})
            pattern = match_conf.get("pattern")
            if pattern is not None:
                try:
                    re.compile(pattern)
                except re.error as e:
                    logger.warning(f"跳过模板 '{template.get('name')}'：正则表达式非法: {e}")
                    continue
            valid_templates.append(template)

        logger.info(f"成功加载 {len(valid_templates)} 条 CMS 漏洞模板")
        return valid_templates

    async def scan(self, target: str, cms: str, options: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
        """
        执行指定 CMS 的漏洞模板检测
        """
        options = options or {}
        timeout = options.get("timeout", self.timeout)
        verify_ssl = options.get("verify_ssl", False)
        user_agent = options.get("user_agent", "Mozilla/5.0")

        # 过滤出该 CMS 对应的模板
        relevant_templates = [t for t in self.templates if t.get("cms") == cms]
        if not relevant_templates:
            logger.debug(f"没有 CMS '{cms}' 的漏洞模板")
            return []

        results = []
        async with self.session_scope(
            options,
            timeout_obj=aiohttp.ClientTimeout(total=timeout),
            headers={"User-Agent": user_agent},
        ) as session:
            for template in relevant_templates:
                vuln = await self._execute_template(session, target, template, verify_ssl)
                if vuln:
                    results.append(vuln)

        return results

    async def _execute_template(
        self,
        session: aiohttp.ClientSession,
        target: str,
        template: Dict[str, Any],
        verify_ssl: bool,
    ) -> Optional[Dict[str, Any]]:
        """
        执行单个漏洞模板
        """
        request_conf = template.get("request", {})
        method = request_conf.get("method", "GET").upper()
        path = request_conf.get("path", "/")
        headers = request_conf.get("headers", {})
        body = request_conf.get("body")
        match_conf = template.get("match", {})

        url = target.rstrip("/") + path

        try:
            if method == "GET":
                async with session.get(url, headers=headers, ssl=verify_ssl) as resp:
                    status = resp.status
                    content = await resp.text(errors='ignore')
            elif method == "POST":
                async with session.post(url, headers=headers, data=body, ssl=verify_ssl) as resp:
                    status = resp.status
                    content = await resp.text(errors='ignore')
            else:
                logger.warning(f"不支持的HTTP方法: {method}")
                return None

            # 匹配判断（内部已捕获正则异常）
            if self._match_result(status, content, match_conf):
                confidence = template.get("confidence", 0.8)
                evidence = {
                    "template": template.get("name"),
                    "cms": template.get("cms"),
                    "request": f"{method} {path}",
                    "status_code": status,
                    "response_snippet": content[:500],
                }
                return self.build_result(
                    target=url,
                    evidence=evidence,
                    confidence=confidence,
                    vuln_name=template.get("name"),
                    level=template.get("level", self.level),
                    detail=template.get("detail", "CMS漏洞模板匹配成功"),
                )
        except Exception as e:
            logger.debug(f"执行模板 {template.get('name')} 失败: {e}")

        return None

    def _match_result(self, status: int, content: str, match_conf: Dict[str, Any]) -> bool:
        """
        根据匹配配置判断是否命中
        对正则匹配增加异常保护，防止非法正则导致崩溃
        """
        match_type = match_conf.get("type", "status")
        if match_type == "status":
            expected = match_conf.get("status", 200)
            return status == expected
        elif match_type == "regex":
            pattern = match_conf.get("pattern", "")
            if pattern:
                try:
                    return re.search(pattern, content, re.IGNORECASE) is not None
                except re.error:
                    # 正则非法，视为不匹配
                    return False
        elif match_type == "contains":
            keyword = match_conf.get("keyword", "")
            return keyword.lower() in content.lower()
        elif match_type == "all":
            # 组合条件：同时满足 status 和 regex/contains
            if "status" in match_conf and status != match_conf["status"]:
                return False
            if "pattern" in match_conf:
                try:
                    if not re.search(match_conf["pattern"], content, re.IGNORECASE):
                        return False
                except re.error:
                    return False
            if "keyword" in match_conf:
                if match_conf["keyword"].lower() not in content.lower():
                    return False
            return True
        return False