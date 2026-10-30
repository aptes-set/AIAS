"""CP-9.3 专家策略元数据：规则层 / 信号层 / 分支权重。

这是**只读**的可视化数据源：前端用它渲染"专家策略"面板，
让用户理解"为什么这条信号被分到某个 family、权重多少、下一步生成什么分支"。
真实规划仍由 planning.plan 的确定性规则执行，本模块不参与执行。
"""

from __future__ import annotations

from typing import Any

# family 元数据：weight 越大越优先（与 planning.family_for 的优先级一致）
FAMILIES: list[dict[str, Any]] = [
    {
        "name": "idor", "group": "authz", "label": "越权 / IDOR", "weight": 1.0,
        "keywords": ["id=", "user_id", "account_id", "order_id", "uid=", "objectId"],
        "description": "资源归属校验缺失，双账号对比验证。",
    },
    {
        "name": "jwt", "group": "authz", "label": "JWT 缺陷", "weight": 0.98,
        "keywords": ["eyJ", "authorization: bearer", "alg=", "jwt", "kid"],
        "description": "alg=none / 弱密钥 / RS→HS / kid / jku。",
    },
    {
        "name": "oauth", "group": "authz", "label": "OAuth 流程", "weight": 0.95,
        "keywords": ["redirect_uri", "response_type", "client_id", "state=", "scope="],
        "description": "redirect_uri 校验、state 缺失、同意页绕过。",
    },
    {
        "name": "graphql", "group": "authz", "label": "GraphQL", "weight": 0.9,
        "keywords": ["/graphql", "__schema", "query {", "mutation", "introspection"],
        "description": "内省开启、字段级越权、批量查询。",
    },
    {
        "name": "upload", "group": "web", "label": "文件上传", "weight": 0.85,
        "keywords": ["multipart/form-data", "filename=", "upload", "Content-Type: image/"],
        "description": "扩展名/MIME/魔术字节、多态文件、落地路径。",
    },
    {
        "name": "lfi", "group": "web", "label": "文件包含 / 路径穿越", "weight": 0.82,
        "keywords": ["../", "path=", "file=", "include=", "page=", "%2e%2e"],
        "description": "query/form/header/cookie/path 五种注入点。",
    },
    {
        "name": "deser", "group": "web", "label": "反序列化", "weight": 0.8,
        "keywords": ["rO0AB", "aced0005", "pickle", "ysoserial", "viewstate"],
        "description": "Java/PHP/Python/.NET 差分与安全探针。",
    },
    {
        "name": "business", "group": "business", "label": "业务逻辑", "weight": 0.6,
        "keywords": ["order", "pay", "amount", "stock", "coupon", "退款", "支付", "库存"],
        "description": "状态空间 / TDG / 规则倒推 / 真并发。",
    },
]

LAYERS: list[dict[str, Any]] = [
    {
        "name": "规则层", "key": "rules", "weight": 0.5,
        "items": [
            "family_for(signal)：authz → web → business 顺序匹配",
            "关键词命中即确定性生成分支（不调用 LLM）",
            "未命中才回落 LLM 规划",
        ],
    },
    {
        "name": "信号层", "key": "signals", "weight": 0.3,
        "items": [
            "HTTP 方法 / 参数名 / 认证头",
            "响应差异（状态码、长度、关键字）",
            "页面内容与 JS 中的接口线索",
        ],
    },
    {
        "name": "分支层", "key": "branches", "weight": 0.2,
        "items": [
            "Branch.steps：完整请求序列",
            "Branch.judge：机械判定规格",
            "同组 steps 真并发（group）",
        ],
    },
]


def build_strategy() -> dict[str, Any]:
    """返回前端可直接渲染的策略快照。"""
    families = sorted(FAMILIES, key=lambda f: -f["weight"])
    return {
        "version": "6.0",
        "families": families,
        "layers": LAYERS,
        "ranking": ["authz", "web", "business"],
        "weights": {f["name"]: f["weight"] for f in families},
        "note": "只读可视化；实际规划由确定性规则执行，LLM 仅兜底。",
    }
