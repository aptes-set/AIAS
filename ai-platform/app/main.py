"""
Sentinel-X AI Platform V4

FastAPI 服务入口。

负责:

- 生命周期管理
- AI组件初始化
- Router注册
- Metrics
- CORS
- 降级启动

AI服务异常不会阻断主平台。
"""

import asyncio
import logging

from app.security.redact import install_logging_filter

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware


from app.config import settings
from app.cache import init_cache

logger = logging.getLogger(__name__)

# strong reference: a bare create_task() can be garbage-collected
_cleanup_task = None
_runtime_worker = None
#: WIRING（S5.5-01）：流量录制代理的启动状态（None = 未启动 / 关闭）。
_traffic_recorder = None


async def _init_ai_components():
    """
    V4 AI组件初始化。

    所有组件失败均允许降级启动。
    """

    # 初始化缓存（放在最前面，确保基础组件可用）
    await init_cache()

    # Legacy TaskRegistry is no longer the runtime source of truth.
    # P2 backend TaskRuntime owns task state; P3/P4 use app.runtime.

    # P4-4：ToolForge 注册表（按代码哈希校验后恢复临时工具）
    try:
        from app.forge import get_forge
        loaded = await get_forge().load()
        logger.info("ToolForge 注册表已加载 loaded=%s", loaded.get("loaded", 0))
    except Exception:
        logger.exception("ToolForge 初始化失败")

    # Qdrant
    if settings.qdrant_url:

        try:

            from app.kb import vector_store as vs


            for attempt in range(10):

                store = vs.get_vector_store()


                if type(store).__name__ == "QdrantStore":

                    logger.info(
                        "Qdrant ready attempt=%s",
                        attempt + 1
                    )

                    break


                vs.reset_vector_store_cache()

                await asyncio.sleep(2)


            else:

                logger.warning(
                    "Qdrant unavailable, fallback local index"
                )


        except Exception:

            logger.exception(
                "Qdrant init failed"
            )


    # LLM

    try:

        from app import llm

        logger.info(
            "LLM client initialized (health check deferred)"
        )


    except Exception as e:

        logger.warning(
            f"LLM module import failed (non-blocking): {e}"
        )



async def _shutdown_ai_components():

    """
    V4关闭处理
    """

    # Legacy TaskRegistry no longer initialized; backend TaskRuntime is canonical.

    try:

        from app.cache import close_cache

        await close_cache()


    except Exception:

        pass



@asynccontextmanager
async def lifespan(app: FastAPI):

    global _runtime_worker
    install_logging_filter()
    # A9-03：进程内日志 ring/SSE sink（与终端输出的既有 handler 并存）。
    from app.logsink import install_log_sink
    install_log_sink()
    logger.info(
        "Starting Sentinel-X AI Platform V4..."
    )


    await _init_ai_components()

    try:
        from app.runtime.worker import RuntimeWorker, enabled as runtime_worker_enabled
        if runtime_worker_enabled():
            _runtime_worker = RuntimeWorker()
            _runtime_worker.start()
    except Exception:
        logger.exception("ReasoningRuntime worker start failed")


    # P6：OOB DNS 回连监听（默认 5353；失败只告警，不阻塞 AI 服务启动）
    try:
        from app.oob.dns_server import ensure_dns_server
        dns_state = await ensure_dns_server()
        logger.info("OOB dns: %s", dns_state)
    except Exception:
        logger.exception("OOB dns server start failed")


    # WIRING（S5.5-01）：流量录制代理。默认关（AIAS_TRAFFIC_ENABLED=1 才起），
    # 起不来只告警——录流量是增益，不是启动前置条件。
    global _traffic_recorder
    try:
        from app.traffic.traffic_boot import start_traffic_recorder
        _traffic_recorder = await start_traffic_recorder()
        logger.info("traffic recorder: %s", _traffic_recorder)
    except Exception:
        logger.exception("traffic recorder start failed")


    logger.info(
        "Sentinel-X AI Platform V4 Ready"
    )


    yield


    # WIRING（S5.5-01）：先停录制代理，再停 worker——录制要在上游还在时收尾。
    if _traffic_recorder:
        try:
            from app.traffic.traffic_boot import stop_traffic_recorder
            await stop_traffic_recorder()
        except Exception:
            logger.exception("traffic recorder stop failed")
        _traffic_recorder = None


    await _shutdown_ai_components()

    if _runtime_worker is not None:
        await _runtime_worker.stop()
        _runtime_worker = None


    logger.info(
        "Sentinel-X AI Platform stopped"
    )



def create_app() -> FastAPI:


    app = FastAPI(

        title="Sentinel-X AI Platform",

        version="4.0.0",

        description="""

Sentinel-X V4 AI Security Intelligence Platform

能力:

- Knowledge Hybrid Retrieval
- RAG Security Assistant
- JS Business Logic Analysis
- Crypto Audit
- Vulnerability Reasoning
- Evidence Fusion
- Developer Mindset Analysis
- Dataflow Intelligence
- Self Evolution Knowledge Base

""",

        lifespan=lifespan

    )


    # Metrics

    try:

        from app.metrics import (
            metrics_endpoint,
            metrics_middleware
        )


        app.middleware(
            "http"
        )(metrics_middleware)


        app.get(
            "/metrics",
            include_in_schema=False
        )(metrics_endpoint)


    except Exception:

        logger.warning(
            "Metrics disabled"
        )


    # CORS

    app.add_middleware(

        CORSMiddleware,

        allow_origins=getattr(

            settings,

            "cors_origins",

            [
                "http://localhost:5173",
                "http://127.0.0.1:5173"
            ]

        ),

        allow_methods=[
            "GET",
            "POST"
        ],

        allow_headers=[
            "Authorization",
            "Content-Type"
        ]

    )


    # P14 多租户：X-Tenant / X-Roles → RetrievalActor（必须在鉴权内层之前注册，
    # 使 token 校验成为最外层——未过鉴权的请求连租户上下文都不该建立）
    try:
        from app.tenant import tenant_middleware
        app.middleware("http")(tenant_middleware)
    except Exception:
        logger.warning("tenant middleware disabled")


    # 内网鉴权（AI_REQUIRE_INTERNAL_TOKEN=1 时生效；默认关闭以兼容离线单测）
    try:
        from app.internal_auth import internal_token_middleware
        app.middleware("http")(internal_token_middleware)
    except Exception:
        logger.warning("internal auth middleware disabled")

    _register_routers(app)


    return app




def _register_routers(app: FastAPI):


    from app.routers import (

        health,

        search,

        analyze,

        chat,

        batch,

        intel,

        dev_mindset,

        expert_signal,

        dataflow,

        psychology,

        contribution,

        models,
        cve,
        ai_security,
        intent,
        research,
        knowledge,
        plan,
        domains,
        ctf,
        runtime,
        auth,

    )


    routers = [

        health,

        search,

        analyze,

        chat,

        batch,

        intel,

        dev_mindset,

        expert_signal,

        dataflow,

        psychology,

        contribution,

        models,
        cve,
        ai_security,
        intent,
        research,
        knowledge,
        plan,
        domains,
        ctf,
        runtime,
        auth,

    ]


    for router in routers:

        app.include_router(router)

    # P5/P6 新增路由（报告/PDF、OOB）。单独 try：并行开发时少一个模块不应拖垮整个服务。
    for _module_path in ("app.routers.report_internal", "app.oob.routers",
                         # WIRING：接线后新增的四个平台路由（S8-01 / S8-02 / S7-01 / S5.5-02）
                         "app.routers.notify_api", "app.routers.update_api",
                         "app.routers.sidequestion_api", "app.routers.assets"):

        try:

            _module = __import__(_module_path, fromlist=["router"])

            app.include_router(_module.router)

            logger.info("router mounted: %s", _module_path)

        except Exception:

            logger.exception("router not mounted: %s", _module_path)

    # 第二批（2026-12-14 第三波）：S8-04 归档 / S8-05 复测 / S8-06 工作区·触发器·skill 包 /
    # A2 任务模板·分类·元数据 / S8-08 自定义工具。同样逐模块 try，缺一个不拖垮服务。
    for _module_path in ("app.routers.archive_api", "app.routers.retest_api",
                         "app.routers.workspace_api", "app.routers.trigger_api",
                         "app.routers.skillpkg_api", "app.routers.taskmeta_api",
                         "app.routers.customtool_api"):

        try:

            _module = __import__(_module_path, fromlist=["router"])

            app.include_router(_module.router)

            logger.info("router mounted: %s", _module_path)

        except Exception:

            logger.exception("router not mounted: %s", _module_path)

    # 第三批（2026-12-14 B1）：db 其余表三块——company 归并 / auth_session 会话保险箱 /
    # 扫描结果（findings + 复测 + 证据绑定 + 资产树）。同样逐模块 try：
    # 这三块的库是 sqlite（`AIAS_DB_PATH`），没配库时用进程内内存库，不该拖垮别的路由。
    for _module_path in ("app.routers.company_api", "app.routers.findings_api",
                         "app.routers.auth_session_api"):

        try:

            _module = __import__(_module_path, fromlist=["router"])

            app.include_router(_module.router)

            logger.info("router mounted: %s", _module_path)

        except Exception:

            logger.exception("router not mounted: %s", _module_path)

    # 第四批（2026-12-14 A4 接线）：资产级 / 意图级人工干预的 HTTP 面。
    for _module_path in ("app.routers.asset_intercept_api",
                         "app.routers.intent_intervention_api"):

        try:

            _module = __import__(_module_path, fromlist=["router"])

            app.include_router(_module.router)

            logger.info("router mounted: %s", _module_path)

        except Exception:

            logger.exception("router not mounted: %s", _module_path)

    # 第五批（2026-12-14 A9 接线）：ScopeSentry 数据源同步（status / datasource /
    # projects / tasks / sync）。数据源是外部 MCP，没配 url 时各路由按 400 回，
    # 挂载本身不该失败——同样单独 try。
    for _module_path in ("app.routers.scopesentry_api",):

        try:

            _module = __import__(_module_path, fromlist=["router"])

            app.include_router(_module.router)

            logger.info("router mounted: %s", _module_path)

        except Exception:

            logger.exception("router not mounted: %s", _module_path)

    # 第六批（2026-12-14 A2 接线）：会话线程 / 消息历史 / 回答回合
    # （ARTEX conversations.go）。store 默认 data/conversations.json，文件不存在按空库
    # 启动，写盘走原子替换；这层挂载失败不该把整个服务拖下水，同样单独 try。
    for _module_path in ("app.routers.conversations_api",):

        try:

            _module = __import__(_module_path, fromlist=["router"])

            app.include_router(_module.router)

            logger.info("router mounted: %s", _module_path)

        except Exception:

            logger.exception("router not mounted: %s", _module_path)

    # 第七批（2026-12-14 A1-05）：agent / LLM profile / 工具 / MCP 管理面
    # （ARTEX server_mgmt.go）。registry 默认 data/agent_registry.json；管理面挂了
    # 不能拖垮推理服务，同样单独 try。
    for _module_path in ("app.routers.agent_admin_api",):

        try:

            _module = __import__(_module_path, fromlist=["router"])

            app.include_router(_module.router)

            logger.info("router mounted: %s", _module_path)

        except Exception:

            logger.exception("router not mounted: %s", _module_path)

    # 第八批（2026-12-14 A9-03）：/api/v1/logs 与 SSE 流；A9-05 commands/usage 同批
    for _module_path in ("app.routers.observability_api", "app.routers.usage_api",
                         "app.routers.mcp_tools_api", "app.routers.traffic_api",
                         "app.routers.intercept_api", "app.routers.approval_api",
                         "app.routers.intercept_gate_api", "app.routers.b1_tables_api",
                         "app.routers.intercept_rules_api"):

        try:

            _module = __import__(_module_path, fromlist=["router"])

            app.include_router(_module.router)

            logger.info("router mounted: %s", _module_path)

        except Exception:

            logger.exception("router not mounted: %s", _module_path)


app = create_app()