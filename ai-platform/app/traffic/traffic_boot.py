"""S5.5-01 · 流量录制代理的启停入口 —— ``app/main.py`` lifespan 只调这两支。

为什么单独一个模块：``traffic/`` 里四个子模块都是「零件」（CA、录制模型、代理、入图
提取），但**没有任何地方真的把代理起起来**，于是整包是死代码。``main.py`` 的 lifespan
里预留了两次调用（启动后 ``start_traffic_recorder``、关停前
``stop_traffic_recorder``），本文件就是它们唯一的实现：

* 开关：``AIAS_TRAFFIC_ENABLED=1`` 才起代理；未设置时 ``start`` 直接返回
  ``{"enabled": false}``，**不 bind 任何端口**（默认关，避免给每台机器塞一个代理）。
* 监听：``127.0.0.1`` + ``AIAS_TRAFFIC_PORT``（默认 ``0`` = 内核分配随机端口，
  返回值里的 ``port`` 就是真实端口）。
* 入图：``TrafficProxy(graph=...)`` 每次录制都会 ``traffic_extract.upsert_endpoint``
  把端点写进 ``AssetGraph``；``AIAS_TRAFFIC_ENRICH=1`` 时再挂上补全钩子，端点写图后
  立刻被 enrich 回填 ``last_seen`` / ``technologies``。
* 健壮性：任何异常都不许冒到启动流程 —— 统一折成返回里的 ``error`` 字段，半启动的
  监听/钩子就地回滚。

环境变量一览::

    AIAS_TRAFFIC_ENABLED=1       起录制代理（默认 0 = 关）
    AIAS_TRAFFIC_PORT=0          监听端口，0 = 随机（默认 0）
    AIAS_TRAFFIC_TASK_ID=1       录制归属的 task（录制按 task 隔离，必须 >0）
    AIAS_TRAFFIC_MITM=1          是否做 TLS MITM（默认 1）
    AIAS_TRAFFIC_ENRICH=1        端点写图后是否立刻补全（默认 0）
"""

from __future__ import annotations

import logging
import os
from typing import Any, Callable, Mapping

from app.runtime import asset_service
from app.traffic import traffic_extract
from app.traffic.traffic_ca import CertificateAuthority
from app.traffic.traffic_proxy import TrafficProxy
from app.traffic.traffic_record import TrafficStore

__all__ = [
    "ENABLED_ENV", "PORT_ENV", "TASK_ENV", "MITM_ENV", "ENRICH_ENV", "HOST",
    "DISABLED",
    "traffic_enabled", "traffic_port", "traffic_task_id", "traffic_mitm",
    "default_enrich_hook",
    "start_traffic_recorder", "stop_traffic_recorder", "traffic_status",
]

logger = logging.getLogger(__name__)

ENABLED_ENV = "AIAS_TRAFFIC_ENABLED"
PORT_ENV = "AIAS_TRAFFIC_PORT"
TASK_ENV = "AIAS_TRAFFIC_TASK_ID"
MITM_ENV = "AIAS_TRAFFIC_MITM"
ENRICH_ENV = "AIAS_TRAFFIC_ENRICH"
HOST = "127.0.0.1"

#: 未开启时的固定返回（测试与 lifespan 都按这个字面量断言）。
DISABLED: dict[str, Any] = {"enabled": False}

#: 当前运行中的录制器（``None`` = 没起）。
_recorder: dict[str, Any] | None = None


# --------------------------------------------------------------------- 环境读取
def _env_flag(name: str, default: bool = False) -> bool:
    """``1/true/yes/on`` 为真；未设置走 ``default``。"""
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def traffic_enabled() -> bool:
    """录制开关（默认关：``AIAS_TRAFFIC_ENABLED=1`` 才起代理）。"""
    return _env_flag(ENABLED_ENV, False)


def traffic_port() -> int:
    """监听端口：环境变量优先，非法值退回 0（随机）。"""
    raw = os.getenv(PORT_ENV, "0")
    try:
        return int(str(raw).strip() or 0)
    except (TypeError, ValueError):
        logger.warning("invalid %s=%r, fallback to 0 (random port)", PORT_ENV, raw)
        return 0


def traffic_task_id() -> int:
    """录制归属 task：必须正数，非法值退回 1（代理本身会再校验一次）。"""
    raw = os.getenv(TASK_ENV, "1")
    try:
        value = int(str(raw).strip() or 1)
    except (TypeError, ValueError):
        return 1
    return value if value > 0 else 1


def traffic_mitm() -> bool:
    """是否做 TLS MITM（默认开：明文 + CONNECT 两条路径都录制）。"""
    return _env_flag(MITM_ENV, True)


# --------------------------------------------------------------------- 补全钩子
def default_enrich_hook(graph: Any, asset_id: int) -> dict[str, Any]:
    """录制到端点后的真补全：走服务层的注入默认值（测试可换假 resolver/假 httpx）。"""
    return asset_service.enrich_asset_by_id(int(asset_id), graph=graph)


# --------------------------------------------------------------------- 启动 / 停止
async def start_traffic_recorder(
    *,
    graph: Any = None,
    task_id: int | None = None,
    port: int | None = None,
    store: TrafficStore | None = None,
    ca: CertificateAuthority | None = None,
    mitm: bool | None = None,
    enrich_hook: Callable[[Any, int], Any] | None = None,
    config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """按环境变量起录制代理，返回状态字典（含**真实**监听端口）。

    未开开关返回 ``{"enabled": false}`` 且不 bind；
    已在跑则返回上次的状态（``reused: true``），不重复监听；
    任何异常都折进 ``error`` 字段并回滚半启动状态，**绝不向上抛**。
    """
    global _recorder
    if _recorder is not None:
        return {**dict(_recorder["info"]), "reused": True}
    if not traffic_enabled():
        return dict(DISABLED)

    proxy: TrafficProxy | None = None
    own_store = store is None
    own_ca = ca is None
    resolved_store = store
    resolved_ca = ca
    previous_hook: Any = None
    hook_set = False
    try:
        resolved_graph = graph if graph is not None else asset_service.get_asset_graph()
        resolved_task = int(task_id if task_id is not None else traffic_task_id())
        listen_port = int(port if port is not None else traffic_port())
        resolved_store = store if store is not None else TrafficStore()
        resolved_ca = ca if ca is not None else CertificateAuthority()

        overrides: dict[str, Any] = {"host": HOST, "port": listen_port,
                                     "mitm": traffic_mitm() if mitm is None else bool(mitm)}
        overrides.update(dict(config or {}))
        proxy = TrafficProxy(ca=resolved_ca, store=resolved_store, task_id=resolved_task,
                             graph=resolved_graph, **overrides)
        real_port = int(await proxy.start())

        hook = enrich_hook
        if hook is None and _env_flag(ENRICH_ENV, False):
            hook = default_enrich_hook
        if hook is not None:
            previous_hook = traffic_extract.set_enrich_hook(hook)
            hook_set = True

        info: dict[str, Any] = {
            "enabled": True,
            "host": HOST,
            "port": real_port,
            "url": proxy.url,
            "task_id": resolved_task,
            "mitm": bool(proxy.config.mitm),
            "ca_fingerprint": getattr(resolved_ca, "ca_fingerprint", ""),
            "ca_cert": str(getattr(resolved_ca, "ca_cert_path", "")),
            "enrich": hook is not None,
            "exchanges": resolved_store.count(resolved_task),
            "assets": len(resolved_graph),
        }
        _recorder = {
            "proxy": proxy, "store": resolved_store, "ca": resolved_ca,
            "graph": resolved_graph, "info": info, "hook": hook,
        }
        logger.info("traffic recorder listening on %s (task=%s mitm=%s)",
                    proxy.address, resolved_task, info["mitm"])
        return dict(info)
    except Exception as exc:  # noqa: BLE001 - 启动失败只报错，不抛
        if hook_set:
            traffic_extract.set_enrich_hook(previous_hook)
        if proxy is not None:
            try:
                await proxy.stop()
            except Exception:  # noqa: BLE001
                logger.debug("traffic recorder rollback stop failed", exc_info=True)
        if own_store and resolved_store is not None:
            try:
                resolved_store.close()
            except Exception:  # noqa: BLE001
                logger.debug("traffic store rollback close failed", exc_info=True)
        if own_ca and resolved_ca is not None:
            try:
                resolved_ca.cleanup()
            except Exception:  # noqa: BLE001
                logger.debug("traffic ca rollback cleanup failed", exc_info=True)
        _recorder = None
        message = f"{type(exc).__name__}: {exc}"
        logger.warning("traffic recorder not started: %s", message)
        return {"enabled": True, "error": message, "host": HOST, "port": 0}


async def stop_traffic_recorder() -> dict[str, Any]:
    """停录制代理：关监听、清钩子、收尾 store/CA，返回停止时的统计。"""
    global _recorder
    recorder, _recorder = _recorder, None
    if recorder is None:
        return {**dict(DISABLED), "stopped": False}

    info = dict(recorder["info"])
    errors: list[str] = []
    try:
        await recorder["proxy"].stop()
    except Exception as exc:  # noqa: BLE001 - 停止阶段的异常只记录
        errors.append(f"stop: {type(exc).__name__}: {exc}")
    if recorder.get("hook") is not None:
        traffic_extract.set_enrich_hook(None)
    try:
        info["exchanges"] = recorder["store"].count(info["task_id"])
        info["published"] = int(recorder["proxy"].stats.get("published", 0))
        info["endpoints"] = len(
            traffic_extract.endpoints_for_task(recorder["graph"], info["task_id"]))
    except Exception as exc:  # noqa: BLE001
        errors.append(f"stats: {type(exc).__name__}: {exc}")
    try:
        recorder["store"].close()
    except Exception as exc:  # noqa: BLE001
        errors.append(f"store: {type(exc).__name__}: {exc}")
    try:
        recorder["ca"].cleanup()
    except Exception as exc:  # noqa: BLE001
        errors.append(f"ca: {type(exc).__name__}: {exc}")

    info["stopped"] = True
    info["port"] = 0
    if errors:
        info["errors"] = errors
    logger.info("traffic recorder stopped: %s", {k: info.get(k) for k in
                                                 ("exchanges", "published", "endpoints")})
    return info


def get_active_traffic_store():
    """B3-01：当前录制器持有的 TrafficStore（未启动返回 None）。"""
    return _recorder["store"] if _recorder is not None else None


def traffic_status() -> dict[str, Any]:
    """当前录制器状态（健康检查/面板用，不改变任何状态）。"""
    if _recorder is None:
        return {**dict(DISABLED), "running": False, "config": {
            "enabled": traffic_enabled(), "port": traffic_port(),
            "task_id": traffic_task_id(), "mitm": traffic_mitm(),
            "enrich": _env_flag(ENRICH_ENV, False)}}
    return {**dict(_recorder["info"]), "running": True}
