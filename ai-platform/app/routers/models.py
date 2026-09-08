"""GET /api/v1/models —— 多模型平台：Provider/模型目录（前端模型选择器数据源）。

登录态由网关侧（backend 代理）保证；本服务按配置返回各 Provider 的
可用状态（API Key 是否已注入），不暴露任何密钥内容。
"""
from fastapi import APIRouter

from app.providers.registry import list_provider_specs

router = APIRouter()


@router.get("/api/v1/models")
async def list_models() -> dict:
    specs = list_provider_specs()
    return {
        "models": [
            {
                "provider": spec["provider"],
                "display_name": spec["display_name"],
                "model": spec["default_model"],
                "supports_embedding": spec["supports_embedding"],
                # available 仅表示该 Provider 的凭据已配置（可调用）；
                # 前端可据此禁用未配置项，实际调用仍会被后端计费/限流校验
                "available": spec["available"],
            }
            for spec in specs
        ]
    }
