from dataclasses import dataclass, field
from typing import Dict


@dataclass
class AuthContext:
    """认证上下文：携带 Cookie / Header，在注入点交付漏洞引擎前统一合并"""
    cookies: Dict[str, str] = field(default_factory=dict)
    headers: Dict[str, str] = field(default_factory=dict)  # Authorization, X-Token 等

    def cookies_to_header(self) -> Dict[str, str]:
        """将 cookies dict 转为 Cookie header 字符串"""
        if not self.cookies:
            return {}
        return {"Cookie": "; ".join(f"{k}={v}" for k, v in self.cookies.items())}

    def merge_into(self, injection_point) -> "InjectionPoint":
        """
        将认证信息合并到注入点的 headers 中。
        优先级：injection_point.headers > AuthContext.headers > AuthContext.cookies
        Cookie 字段特殊处理：多来源 Cookie 用分号拼接而非覆盖。
        """
        merged: Dict[str, str] = {}

        # 1. 先放入 cookies 转换的 Cookie header
        merged.update(self.cookies_to_header())

        # 2. 再合并 AuthContext.headers，Cookie 字段拼接而非覆盖
        for k, v in self.headers.items():
            if k == "Cookie" and "Cookie" in merged:
                merged["Cookie"] = f"{merged['Cookie']}; {v}"
            else:
                merged[k] = v

        # 3. 最后合并注入点自身 headers（最高优先级，直接覆盖）
        merged.update(injection_point.headers)

        injection_point.headers = merged
        return injection_point
