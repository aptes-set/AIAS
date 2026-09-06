"""健康检查：容器编排与网关探活使用，不依赖任何外部组件。"""
from fastapi import APIRouter

router = APIRouter()


@router.get("/health")
def health() -> dict:
    # 保持极简：仅表明进程存活；Qdrant/Redis/LLM 依赖由各模块内部按需降级
    return {"status": "ok"}
