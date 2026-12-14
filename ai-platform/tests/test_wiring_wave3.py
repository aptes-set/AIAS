"""第三波接线（WIRING）验证：7 个新路由必须真的挂在**生产入口**上，且请求真的穿过实现层。

判据不是「某文件里写了 include_router」，而是三件事：

1. `app.main._register_routers(app)` 之后，OpenAPI 里出现每个模块的代表路径。FastAPI 只有在
   `include_router` 真的执行过之后才会把路径写进 schema，所以这一条比 grep 文本强。
2. 用 `TestClient` 对路径发**真实请求**，并且探针数据要能查回来：写进去的工区文件、
   注册的自定义工具（还要真的跑一次、真的被记用量）、建的触发器、建的模板——常量路由过不了这关。
3. 反向对照：删掉/注销之后再查，结果真的少一条。

依赖注入一律走各 router 自带的 env/`reset_*`（生产入口也是这么惰性建单例的），
存储全部指向 `tmp_path`，绝不写仓库 `data/`。
"""
from __future__ import annotations

import json
import sys
import uuid
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent))


# --------------------------------------------------------------------- 工具
def _production_app() -> FastAPI:
    """走生产入口的真实注册函数（不是自己 include_router）。"""
    from app.main import _register_routers

    app = FastAPI()
    _register_routers(app)
    return app


def _first_id(payload, keys=("id", "trigger_id", "template_id", "category_id",
                             "retest_id", "archive_id", "name")) -> str:
    """在任意层级的响应 JSON 里找第一个 id 类字段（各 router 的包壳不同）。"""
    if isinstance(payload, dict):
        for key in keys:
            value = payload.get(key)
            if isinstance(value, (str, int)) and str(value):
                return str(value)
        for value in payload.values():
            found = _first_id(value, keys)
            if found:
                return found
    elif isinstance(payload, list):
        for item in payload:
            found = _first_id(item, keys)
            if found:
                return found
    return ""


def _text(response) -> str:
    """整份响应当文本用：只关心「探针值有没有出现在返回里」。"""
    return json.dumps(response.json(), ensure_ascii=False)


# ------------------------------------------------------------------ 1. 挂载
WAVE3_PATHS = {
    # S8-04 归档
    "/archive/export", "/archive/import", "/archive/list", "/archive/restore",
    # S8-05 复测
    "/retest", "/retest/active", "/retest/finding/{finding_id}",
    # S8-06 工作区 / 触发器 / skill 包
    "/workspace/{task_id}/files", "/workspace/{task_id}/files/{path}",
    "/triggers", "/triggers/due", "/triggers/{trigger_id}/fire",
    "/skills", "/skills/install", "/skills/{name}/visibility",
    # A2 模板 / 分类 / 元数据
    "/task-templates", "/task-templates/{template_id}/instantiate",
    "/task-categories", "/task-categories/tree", "/task-metadata/schema",
    # S8-08 自定义工具 / 用量
    "/custom-tools", "/custom-tools/{name}/run", "/tool-usage", "/tool-usage/{name}",
}


def test_wave3_routers_mounted_on_production_entry():
    """7 个新路由都在生产 app 的 OpenAPI 里——一条没挂上就红。"""
    paths = set(_production_app().openapi().get("paths", {}))
    missing = sorted(WAVE3_PATHS - paths)
    assert missing == [], f"未挂到生产入口: {missing}"


# ------------------------------------------------------ 2. 工作区（真读写）
def test_workspace_write_list_delete_through_http(tmp_path, monkeypatch):
    monkeypatch.setenv("AIAS_WORKSPACE_DIR", str(tmp_path / "ws"))
    from app.routers import workspace_api

    workspace_api.reset_store()
    client = TestClient(_production_app())

    put = client.put("/workspace/T-wire/files/seed.txt", json={"content": "hello-wire"})
    assert put.status_code == 200, put.text

    listed = client.get("/workspace/T-wire/files")
    assert listed.status_code == 200, listed.text
    assert "seed.txt" in _text(listed)
    assert "hello-wire" in _text(client.get("/workspace/T-wire/files/seed.txt"))

    gone = client.delete("/workspace/T-wire/files/seed.txt")
    assert gone.status_code == 200, gone.text
    assert "seed.txt" not in _text(client.get("/workspace/T-wire/files")), "删完还查得到 = 假路由"
    workspace_api.reset_store()


# --------------------------------------------- 3. 自定义工具（注册→执行→用量）
def test_custom_tool_register_run_usage_through_http(tmp_path, monkeypatch):
    monkeypatch.setenv("AIAS_CUSTOM_TOOL_DB", str(tmp_path / "tools.db"))
    monkeypatch.setenv("AIAS_TOOL_USAGE_DB", str(tmp_path / "usage.db"))
    from app.routers import customtool_api

    customtool_api.configure()
    client = TestClient(_production_app())

    created = client.post("/custom-tools", json={
        "name": "wire_echo",
        "kind": "command",
        "description": "接线验证用",
        "exec": {"command": [sys.executable, "-c", "print('wire-ok')"]},
    })
    assert created.status_code in (200, 201), created.text
    assert "wire_echo" in _text(client.get("/custom-tools"))

    ran = client.post("/custom-tools/wire_echo/run", json={"args": {}, "task_id": "T-wire"})
    assert ran.status_code == 200, ran.text
    assert "wire-ok" in _text(ran), "命令没真跑：输出里没有探针串"

    usage = client.get("/tool-usage/wire_echo")
    assert usage.status_code == 200, usage.text
    assert "wire_echo" in _text(usage), "用量没记上：执行路径没接到 tool_usage_record"

    assert client.delete("/custom-tools/wire_echo").status_code in (200, 204)
    assert "wire_echo" not in _text(client.get("/custom-tools")), "注销后还在 = 没真删"
    customtool_api.configure()


# ------------------------------------------------- 4. 触发器（建→列→手动触发）
def test_trigger_create_list_fire_through_http(tmp_path, monkeypatch):
    monkeypatch.setenv("AIAS_TRIGGER_DB", str(tmp_path / "triggers.db"))
    monkeypatch.setenv("AIAS_AGENT_TASK_DIR", str(tmp_path / "tasks"))
    from app.routers import trigger_api

    trigger_api.reset_service()
    client = TestClient(_production_app())

    created = client.post("/triggers", json={"name": "wire-trig", "kind": "manual"})
    assert created.status_code in (200, 201), created.text
    trigger_id = _first_id(created.json())
    assert trigger_id, f"建触发器没拿到 id: {created.text}"

    listed = client.get("/triggers")
    assert listed.status_code == 200, listed.text
    assert "wire-trig" in _text(listed)

    fired = client.post(f"/triggers/{trigger_id}/fire", json={"reason": "接线验证"})
    assert fired.status_code == 200, fired.text
    trigger_api.reset_service()


# ------------------------------------------- 5. 任务模板（建→列→渲染/实例化）
def test_task_template_create_instantiate_through_http(tmp_path):
    from app.routers import taskmeta_api

    client = TestClient(_production_app())
    name = f"wire-tpl-{uuid.uuid4().hex[:8]}"
    created = client.post("/task-templates", json={
        "name": name,
        "description": "接线验证用模板",
        "goal": "扫 {{url}}",
        "params": {"url": {"required": True}},
    })
    assert created.status_code in (200, 201), created.text
    template_id = _first_id(created.json())
    assert template_id, f"建模板没拿到 id: {created.text}"

    assert name in _text(client.get("/task-templates"))
    rendered = client.post(f"/task-templates/{template_id}/instantiate",
                           json={"params": {"url": "http://127.0.0.1:1/"}})
    assert rendered.status_code == 200, rendered.text
    assert "127.0.0.1" in _text(rendered), "渲染没吃到参数 = 没真走模板引擎"


# ------------------------------------- 6. 只需可用的读端点（归档 / 复测 / skill）
def test_readonly_endpoints_are_live(tmp_path, monkeypatch):
    monkeypatch.setenv("AIAS_ARCHIVE_DIR", str(tmp_path / "archives"))
    monkeypatch.setenv("AIAS_ARCHIVE_DB", str(tmp_path / "archive.db"))
    monkeypatch.setenv("AIAS_ARCHIVE_TASKS_DIR", str(tmp_path / "tasks"))
    monkeypatch.setenv("AIAS_SKILL_DIR", str(tmp_path / "skills"))
    monkeypatch.setenv("AIAS_SKILL_USAGE_DB", str(tmp_path / "skill_usage.db"))
    from app.routers import archive_api, retest_api, skillpkg_api

    archive_api.reset_service()
    skillpkg_api.reset_service()
    client = TestClient(_production_app())

    for path in ("/archive/list", "/retest/active", "/skills", "/skills/usage",
                 "/task-categories", "/task-metadata/schema", "/tool-usage"):
        response = client.get(path)
        assert response.status_code == 200, f"{path} -> {response.status_code}: {response.text}"

    archive_api.reset_service()
    skillpkg_api.reset_service()


def test_wave3_operations_are_not_mounted_twice():
    """同一路径重复挂载会在 OpenAPI 里出现 duplicate operationId —— 接线只该有一次。

    注意：本仓库 FastAPI(0.141) 把 `include_router` 包成不带 `.path` 的包装对象，
    所以 `app.routes` 里数不到路径，必须从 OpenAPI 的 operationId 反查。
    """
    spec = _production_app().openapi().get("paths", {})
    seen: dict[str, str] = {}
    for path in sorted(WAVE3_PATHS):
        for method, operation in spec.get(path, {}).items():
            op_id = str(operation.get("operationId") or "")
            if not op_id:
                continue
            where = f"{method.upper()} {path}"
            assert op_id not in seen, (
                f"operationId 重复：{op_id} 同时出现在 {seen.get(op_id)} 与 {where}")
            seen[op_id] = where
    assert seen, "第三波路由一条 operationId 都没取到"
