"""Sentinel-X AI 中台服务入口。

模块一（基础框架）：FastAPI 应用工厂 + 路由注册。
后续模块（知识库检索 / JS 业务逻辑分析 / RAG 问答）以独立 router 挂载，互不耦合。
"""
import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """启动预热（模块八）：容器编排场景下 Qdrant 与本服务同时启动，
    QDRANT_URL 已配置时对向量库做有限重试等待，避免首发请求竞态降级内存索引；
    超时仍不可达则按既定降级策略继续启动（不阻断服务）。"""
    if settings.qdrant_url:
        from app.kb import vector_store as vs

        for attempt in range(10):
            store = vs.get_vector_store()
            if type(store).__name__ == "QdrantStore":
                logger.info("Qdrant 就绪（尝试 %d 次）", attempt + 1)
                break
            # 降级结果会被 get_vector_store 缓存，重试前必须清除
            vs.reset_vector_store_cache()
            await asyncio.sleep(2)
        else:
            logger.warning("Qdrant 在启动窗口内未就绪，向量检索降级为进程内索引；恢复后需重启服务或重新触发首次检索")
    yield


def create_app() -> FastAPI:
    app = FastAPI(
        title="Sentinel-X AI Platform",
        version="1.0.0",
        description="Sentinel-X V3.0 AI 智能分析中台（知识库检索 / 业务逻辑漏洞分析 / 密码学审计 / RAG 问答 / 研判）",
        lifespan=lifespan,
    )

    # Prometheus 监控（生产化）：请求量/延迟/错误率/LLM 调用统计，/metrics 仅供内网抓取
    from app.metrics import metrics_endpoint, metrics_middleware

    app.middleware("http")(metrics_middleware)
    app.get("/metrics", include_in_schema=False)(metrics_endpoint)

    # CORS：供前端直连调试使用；生产建议统一走后端代理（/api/ai/**），不暴露本服务
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
        allow_methods=["GET", "POST"],
        allow_headers=["Authorization", "Content-Type"],
    )

    _register_routers(app)
    return app


def _register_routers(app: FastAPI) -> None:
    # 延迟导入，避免模块级循环依赖
    from app.routers import (analyze, batch, chat, contribution, dataflow,
                             dev_mindset, expert_signal, health, intel,
                             psychology, search)

    app.include_router(health.router)
    app.include_router(search.router)
    app.include_router(analyze.router)
    app.include_router(chat.router)
    app.include_router(batch.router)
    app.include_router(intel.router)
    # 五维一体研判体系（模块一/二/三/四/五）
    app.include_router(dev_mindset.router)      # 开发者思维匹配
    app.include_router(expert_signal.router)    # 人工研判信号化
    app.include_router(dataflow.router)         # 黑盒数据流追踪
    app.include_router(psychology.router)       # 心理学研判模型
    app.include_router(contribution.router)     # 自进化知识库


app = create_app()
