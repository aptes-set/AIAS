"""WIRING（主会话接线）：`app/main.py` 的两处接线必须**真的发生**。

三件事，都是"调用发生了"而不是"文本里有 import"：
1. `_register_routers()` 真把 4 个新路由（notify / update / sidequestion / assets）挂到 app 上——
   断言方式是打开 OpenAPI，看路径真的存在（不是看 import 语句）。
2. `lifespan()` 起来时真调 `traffic_boot.start_traffic_recorder()`，关停时真调 `stop_traffic_recorder()`。
   用注入的假实现计数，并断言 lifespan 真的进到 yield 之后（关停分支）。
3. 未开启 `AIAS_TRAFFIC_ENABLED` 时 `traffic_boot.start_traffic_recorder()` 返回 `{"enabled": False}`
   且不监听端口——接线不等于"默认就把代理打开"。

注意：本文件只驱动真实入口（`_register_routers` / `lifespan` / `traffic_boot`），不 mock 掉被测对象本身。
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI

sys.path.insert(0, str(Path(__file__).resolve().parent))


def _paths_of(app: FastAPI) -> set[str]:
    """OpenAPI 里的真实路径集合（FastAPI 会把 include_router 包成 _IncludedRouter）。"""
    return set(app.openapi().get("paths", {}).keys())


# ---------------------------------------------------------------- 1. 路由挂载


def test_new_routers_are_mounted_with_real_paths():
    from app.main import _register_routers

    app = FastAPI()
    _register_routers(app)
    paths = _paths_of(app)

    expected = {
        "/notify/channels",
        "/notify/events",
        "/notify/deliver",
        "/notify/audit",
        "/update/check",
        "/update",
        "/update/rollback",
        "/tasks/{task_id}/side-questions",
        "/assets",
        "/assets/{asset_id}",
        "/assets/{asset_id}/enrich",
    }
    missing = sorted(expected - paths)
    assert not missing, f"未挂载的新路由: {missing}"


def test_mounting_is_idempotent_and_keeps_existing_routes():
    """再挂一次不报错，且既有业务路由（cve / runtime / auth）仍在。"""
    from app.main import _register_routers

    app = FastAPI()
    _register_routers(app)
    first = _paths_of(app)
    _register_routers(app)
    second = _paths_of(app)

    assert first == second
    assert any("/cve" in p for p in first)
    assert any("/health" in p for p in first)


# ---------------------------------------------------------------- 2. lifespan


class _Recorder:
    """记录 lifespan 生命周期里对流量录制代理的两次调用。"""

    def __init__(self) -> None:
        self.started = 0
        self.stopped = 0
        self.yielded = False

    async def start(self) -> dict:
        self.started += 1
        return {"enabled": True, "host": "127.0.0.1", "port": 0, "test": True}

    async def stop(self) -> dict:
        self.stopped += 1
        return {"enabled": False, "test": True}


async def _noop_async(*_a, **_kw):
    return None


def test_lifespan_starts_and_stops_traffic_recorder(monkeypatch):
    import app.main as main_mod
    import app.oob.dns_server as dns_mod
    import app.traffic.traffic_boot as boot_mod

    rec = _Recorder()
    monkeypatch.setattr(boot_mod, "start_traffic_recorder", rec.start)
    monkeypatch.setattr(boot_mod, "stop_traffic_recorder", rec.stop)
    monkeypatch.setattr(main_mod, "_init_ai_components", _noop_async)
    monkeypatch.setattr(main_mod, "_shutdown_ai_components", _noop_async)
    monkeypatch.setattr(main_mod, "install_logging_filter", lambda: None)
    monkeypatch.setattr(dns_mod, "ensure_dns_server", _noop_async)
    monkeypatch.setenv("RUNTIME_WORKER_ENABLED", "0")

    async def _run() -> None:
        async with main_mod.lifespan(FastAPI()):
            rec.yielded = True
            assert rec.started == 1, "lifespan 启动阶段没有调用 start_traffic_recorder"
            assert rec.stopped == 0, "yield 之前不该停"

    asyncio.run(_run())
    assert rec.yielded is True
    assert rec.stopped == 1, "lifespan 关停阶段没有调用 stop_traffic_recorder"
    assert main_mod._traffic_recorder is None, "关停后 _traffic_recorder 应回到 None"


# ---------------------------------------------------------------- 3. 开关语义


def test_traffic_boot_is_off_by_default(monkeypatch):
    """默认不监听：接线不等于默认开代理。"""
    import app.traffic.traffic_boot as boot_mod

    monkeypatch.delenv("AIAS_TRAFFIC_ENABLED", raising=False)
    state = asyncio.run(boot_mod.start_traffic_recorder())
    assert state.get("enabled") is False
    assert boot_mod._recorder is None


def test_traffic_boot_starts_when_enabled(monkeypatch):
    """开关打开时真监听 127.0.0.1（端口 0 由内核分配，随后能连上）。

    连接必须发生在**同一个事件循环**里：`asyncio.run` 返回后循环关闭，服务端会一起关掉。
    """
    import socket

    import app.traffic.traffic_boot as boot_mod

    monkeypatch.setenv("AIAS_TRAFFIC_ENABLED", "1")
    monkeypatch.setenv("AIAS_TRAFFIC_PORT", "0")

    async def _run() -> dict:
        state = await boot_mod.start_traffic_recorder()
        try:
            assert state.get("enabled") is True, state
            port = int(state["port"])
            assert port > 0
            with socket.create_connection(("127.0.0.1", port), timeout=3):
                pass
            return state
        finally:
            await boot_mod.stop_traffic_recorder()

    asyncio.run(_run())
    assert boot_mod._recorder is None
