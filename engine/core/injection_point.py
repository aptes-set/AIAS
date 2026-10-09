from dataclasses import dataclass, field
from typing import Dict, Optional


@dataclass
class InjectionPoint:
    """漏洞检测注入点：统一描述一个可测试的请求入口"""
    url: str                                  # 完整 URL（含 query）
    method: str = "GET"                       # GET / POST / PUT
    content_type: Optional[str] = None        # "application/json" / "application/x-www-form-urlencoded" / None
    query_params: Dict[str, str] = field(default_factory=dict)   # URL query 参数
    body_params: Dict[str, str] = field(default_factory=dict)    # Body 参数（form 或 JSON 解析后）
    body_raw: str = ""                        # 原始 body（JSON 字符串），用于参数替换
    headers: Dict[str, str] = field(default_factory=dict)        # 额外 headers（含 Cookie/Authorization）
    source: str = "unknown"                   # "html" / "js_regex" / "api_dict" / "spa_xhr" / "manual" / "legacy_url"

    @classmethod
    def from_url(cls, url: str, headers: Optional[Dict[str, str]] = None) -> "InjectionPoint":
        """向后兼容：将纯 URL 字符串包装为 GET 注入点"""
        from urllib.parse import urlparse, parse_qs
        parsed = urlparse(url)
        qp = {k: v[0] if isinstance(v, list) else v
              for k, v in parse_qs(parsed.query).items()}
        return cls(
            url=url,
            method="GET",
            content_type=None,
            query_params=qp,
            body_params={},
            body_raw="",
            headers=headers or {},
            source="legacy_url",
        )

    def dedup_key(self) -> tuple:
        """去重键：(method, url, body_params keys)"""
        return (
            self.method.upper(),
            self.url.split("?")[0],  # 去掉 query string，避免同 URL 不同参数顺序被判为重复
            tuple(sorted(self.body_params.keys())),
        )
