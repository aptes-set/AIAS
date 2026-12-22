"""任务模板验收测试：CRUD / 参数 schema / 渲染 / 版本 CAS / 序列化往返 / HTTP / 接线。

测试原则（和 tests/test_notify.py 一致）：

1. **断言错误码**而不是断言中文文案——文案会改，错误码是契约；
2. **不睡眠**：模板的 updated_at 全部用注入时钟，排序断言不靠真实时间；
3. **并发用真线程**：CAS 的价值就是「两个编辑只有一个成功」，
   顺序调用两次只能证明版本号会变，不能证明竞争被拦住；
4. HTTP 用例真的起 FastAPI + TestClient，并且**真的穿过** taskmeta 的 CRUD，
   不是 mock 掉 service 只测路由签名；最后一条用例直接打
   ``POST /api/v1/runtime/tasks``，证明 runtime 那边的接线是真的。
"""
from __future__ import annotations

import importlib
import json
import sys
import threading
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.taskmeta import task_service  # noqa: E402
from app.taskmeta.task_service import TaskMetaService  # noqa: E402
from app.taskmeta.task_templates import (  # noqa: E402
    MAX_TEMPLATE_NAME_RUNES,
    MAX_TEMPLATE_TEXT_RUNES,
    ParamSchema,
    TaskTemplate,
    TaskTemplatePatch,
    TaskTemplateRepository,
    TemplateError,
    TemplateErrorCode,
    render_text,
    template_placeholders,
)


# ------------------------------------------------------------------ 夹具 / 小工具
def _repo(clock=None) -> TaskTemplateRepository:
    return TaskTemplateRepository(clock=clock or (lambda: 100.0))


def _payload(**overrides):
    payload = {
        "name": "Web 认证面",
        "description": "先跑认证面基线",
        "goal": "对 {{target}} 做认证面基线，深度 {{depth}}",
        "params": {
            "target": {"type": "string"},
            "depth": {"type": "integer", "required": False, "default": 2},
        },
        "metadata": {"roi": "high"},
    }
    payload.update(overrides)
    return payload


def _create(repo: TaskTemplateRepository, **overrides) -> TaskTemplate:
    return repo.create(_payload(**overrides))


def _code(exc: TemplateError) -> str:
    return exc.code.value


# ------------------------------------------------------------------ CRUD / 唯一性
def test_create_normalizes_whitespace_and_rejects_duplicate_name_ignoring_case():
    repo = _repo()
    created = _create(repo, name="  Web \t 认证面   ")
    assert created.name == "Web 认证面"
    assert created.version == 1
    assert repo.count() == 1

    # 大小写 + 空白折叠后同名 → 冲突（对齐 ARTEX 的 nkey 唯一索引）
    with pytest.raises(TemplateError) as info:
        _create(repo, name="web 认证面")
    assert _code(info.value) == TemplateErrorCode.TEMPLATE_NAME_CONFLICT.value

    with pytest.raises(TemplateError) as info:
        repo.create(_payload(name="", goal="x"))
    assert _code(info.value) == TemplateErrorCode.INVALID_TEMPLATE.value


def test_list_orders_by_updated_at_desc_then_creation_order():
    stamps = iter([10.0, 11.0, 12.0, 13.0, 14.0, 15.0])
    repo = _repo(clock=lambda: next(stamps))
    first = _create(repo, name="一")
    second = _create(repo, name="二")
    third = _create(repo, name="三")
    assert [row.template_id for row in repo.list()] == [
        third.template_id, second.template_id, first.template_id,
    ]

    # 编辑第一个 → 它跳到最前面（updated_at DESC）
    repo.update(first.template_id, TaskTemplatePatch(goal="新目标"), expected_version=1)
    assert repo.list()[0].template_id == first.template_id


def test_get_and_delete_are_idempotent_for_missing_rows():
    repo = _repo()
    created = _create(repo)
    assert repo.get(created.template_id) is not None
    assert repo.delete(created.template_id) is True
    assert repo.delete(created.template_id) is False
    assert repo.get(created.template_id) is None
    with pytest.raises(TemplateError) as info:
        repo.require(created.template_id)
    assert _code(info.value) == TemplateErrorCode.TEMPLATE_NOT_FOUND.value


def test_returned_entities_are_snapshots_not_live_rows():
    repo = _repo()
    created = _create(repo)
    created.metadata["roi"] = "mutated-in-caller"
    assert repo.require(created.template_id).metadata == {"roi": "high"}


# ------------------------------------------------------------------ 版本 CAS
def test_patch_requires_at_least_one_field_and_checks_expected_version():
    repo = _repo()
    created = _create(repo)

    with pytest.raises(TemplateError) as info:
        repo.update(created.template_id, TaskTemplatePatch(), expected_version=1)
    assert _code(info.value) == TemplateErrorCode.INVALID_TEMPLATE.value

    updated = repo.update(created.template_id,
                          TaskTemplatePatch(goal="只改 goal"),
                          expected_version=1)
    assert updated.version == 2
    assert updated.description == created.description
    assert updated.goal == "只改 goal"

    with pytest.raises(TemplateError) as info:
        repo.update(created.template_id, TaskTemplatePatch(goal="过期编辑"),
                    expected_version=1)
    assert _code(info.value) == TemplateErrorCode.VERSION_CONFLICT.value


def test_concurrent_patches_with_same_version_only_one_wins():
    repo = _repo()
    created = _create(repo)
    barrier = threading.Barrier(2)
    outcomes: list[str] = []
    lock = threading.Lock()

    def writer(goal: str) -> None:
        barrier.wait(timeout=5)
        try:
            repo.update(created.template_id, TaskTemplatePatch(goal=goal),
                        expected_version=1)
            result = "ok"
        except TemplateError as exc:
            result = exc.code.value
        with lock:
            outcomes.append(result)

    threads = [threading.Thread(target=writer, args=(f"goal-{index}",))
               for index in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)

    assert sorted(outcomes) == ["VERSION_CONFLICT", "ok"]
    assert repo.require(created.template_id).version == 2


# ------------------------------------------------------------------ 参数 schema
@pytest.mark.parametrize(
    "params,code",
    [
        ({}, TemplateErrorCode.MISSING_PARAM.value),
        ({"target": 7}, TemplateErrorCode.INVALID_PARAM.value),
        ({"target": "x", "extra": 1}, TemplateErrorCode.INVALID_PARAM.value),
        ({"target": "x", "depth": True}, TemplateErrorCode.INVALID_PARAM.value),
        ({"target": "x", "depth": "2"}, TemplateErrorCode.INVALID_PARAM.value),
    ],
    ids=["missing-required", "wrong-string", "undeclared-key",
         "bool-is-not-int", "str-is-not-int"],
)
def test_param_schema_rejects_bad_values(params, code):
    repo = _repo()
    created = _create(repo)
    with pytest.raises(TemplateError) as info:
        created.render(params)
    assert _code(info.value) == code


def test_param_schema_applies_defaults_and_keeps_declared_order():
    schema = ParamSchema.from_dict({
        "target": {"type": "string"},
        "depth": {"type": "integer", "required": False, "default": 3},
        "actor": {"type": "enum", "required": False, "choices": ["anon", "user"]},
        "tags": {"type": "string_list", "required": False,
                 "default": ["web", "authz"]},
    })
    values = schema.validate({"target": "https://app.example", "actor": "user"})
    # 结果按 schema 声明顺序排列（target/depth/actor/tags），渲染文本因此稳定
    assert list(values) == ["target", "depth", "actor", "tags"]
    assert values["depth"] == 3
    assert values["tags"] == ["web", "authz"]

    with pytest.raises(TemplateError) as info:
        schema.validate({"target": "x", "actor": "root"})
    assert _code(info.value) == TemplateErrorCode.INVALID_PARAM.value


def test_param_schema_roundtrip_and_invalid_declarations():
    raw = {
        "target": {"type": "string", "description": "目标 URL"},
        "depth": {"type": "integer", "required": False, "default": 1},
    }
    schema = ParamSchema.from_dict(raw)
    assert ParamSchema.from_dict(schema.to_dict()).to_dict() == schema.to_dict()

    with pytest.raises(TemplateError) as info:
        ParamSchema.from_dict({"mode": {"type": "enum"}})
    assert _code(info.value) == TemplateErrorCode.INVALID_TEMPLATE.value

    with pytest.raises(TemplateError) as info:
        ParamSchema.from_dict({"bad name": {"type": "string"}})
    assert _code(info.value) == TemplateErrorCode.INVALID_TEMPLATE.value

    with pytest.raises(TemplateError) as info:
        ParamSchema.from_dict({"n": {"type": "string", "default": 5}})
    assert _code(info.value) == TemplateErrorCode.INVALID_TEMPLATE.value


# ------------------------------------------------------------------ 渲染
def test_render_replaces_placeholders_and_bool_uses_lowercase():
    text = "目标 {{target}}；深度 {{ depth }}；只读 {{readonly}}；标签 {{tags}}"
    rendered = render_text(text, {"target": "https://a.example", "depth": 2,
                                  "readonly": True, "tags": ["web", "authz"]})
    assert rendered == "目标 https://a.example；深度 2；只读 true；标签 web,authz"
    assert template_placeholders(text) == ["target", "depth", "readonly", "tags"]


def test_render_reports_missing_param_and_malformed_braces():
    with pytest.raises(TemplateError) as info:
        render_text("扫描 {{target}}", {})
    assert _code(info.value) == TemplateErrorCode.MISSING_PARAM.value
    assert "target" in info.value.detail

    with pytest.raises(TemplateError) as info:
        render_text("扫描 {{target", {"target": "x"})
    assert _code(info.value) == TemplateErrorCode.INVALID_TEMPLATE.value


def test_instantiate_returns_rendered_snapshot_with_version_and_metadata():
    repo = _repo()
    created = _create(repo)
    repo.update(created.template_id, TaskTemplatePatch(description="新描述"),
                expected_version=1)
    rendered = repo.instantiate(created.template_id, {"target": "https://a.example"})
    assert rendered.template_version == 2
    assert rendered.goal == "对 https://a.example 做认证面基线，深度 2"
    assert rendered.metadata == {"roi": "high"}
    assert rendered.params == {"target": "https://a.example", "depth": 2}


# ------------------------------------------------------------------ 长度上限
def test_name_and_text_limits_follow_artex_constants():
    repo = _repo()
    with pytest.raises(TemplateError) as info:
        repo.create(_payload(name="名" * (MAX_TEMPLATE_NAME_RUNES + 1)))
    assert _code(info.value) == TemplateErrorCode.INVALID_TEMPLATE.value

    with pytest.raises(TemplateError) as info:
        repo.create(_payload(goal="长" * (MAX_TEMPLATE_TEXT_RUNES + 1)))
    assert _code(info.value) == TemplateErrorCode.INVALID_TEMPLATE.value

    # 边界值本身是合法的
    created = repo.create(_payload(name="名" * MAX_TEMPLATE_NAME_RUNES))
    assert len(created.name) == MAX_TEMPLATE_NAME_RUNES


# ------------------------------------------------------------------ 序列化往返
def test_template_dict_roundtrip_preserves_every_field():
    repo = _repo()
    created = _create(repo)
    encoded = json.loads(json.dumps(created.to_dict(), ensure_ascii=False))
    decoded = TaskTemplate.decode(encoded)
    assert decoded.to_dict() == created.to_dict()
    assert decoded.render({"target": "https://a.example"}).goal == created.render(
        {"target": "https://a.example"}).goal


def test_repository_dump_and_load_restores_templates_and_sequence():
    repo = _repo()
    first = _create(repo, name="A")
    second = _create(repo, name="B")
    dumped = json.loads(json.dumps(repo.dump(), ensure_ascii=False))

    restored = _repo()
    assert restored.load(dumped) == 2
    assert restored.require(first.template_id).goal == first.goal
    assert restored.require(second.template_id).name == "B"
    # 序号从 dump 里恢复：新模板不会撞 id
    fresh = _create(restored, name="C")
    assert fresh.template_id not in {first.template_id, second.template_id}


def test_repository_load_rejects_duplicate_names():
    repo = _repo()
    payload = {"templates": [
        _create(repo, name="同名").to_dict(),
        _create(repo, name="异名").to_dict(),
    ]}
    payload["templates"][1]["name"] = "同名"
    with pytest.raises(TemplateError) as info:
        _repo().load(payload)
    assert _code(info.value) == TemplateErrorCode.TEMPLATE_NAME_CONFLICT.value


# ------------------------------------------------------------------ HTTP 面
@pytest.fixture()
def client():
    """每个用例一个干净 service + 一个只挂 taskmeta 路由的 app。"""
    service = TaskMetaService(task_factory=lambda draft: {"task_id": "T-1"})
    task_service.configure(service=service)
    taskmeta_api = importlib.import_module("app.routers.taskmeta_api")
    app = FastAPI()
    app.include_router(taskmeta_api.router)
    try:
        yield TestClient(app)
    finally:
        task_service.reset_service()


def _create_template_http(client: TestClient, name: str = "HTTP 模板") -> dict:
    response = client.post("/task-templates", json={
        "name": name,
        "description": "desc",
        "goal": "扫描 {{target}}",
        "params": {"target": {"type": "string"}},
        "metadata": {"roi": "medium"},
    })
    assert response.status_code == 201, response.text
    return response.json()


def test_http_template_crud_and_status_mapping(client: TestClient):
    template = _create_template_http(client)
    template_id = template["template_id"]

    listed = client.get("/task-templates")
    assert listed.status_code == 200
    assert listed.json()["count"] == 1

    # 重名 → 409 + 稳定错误码
    duplicate = client.post("/task-templates", json={
        "name": "http 模板", "description": "d", "goal": "g",
    })
    assert duplicate.status_code == 409
    assert duplicate.json()["detail"]["code"] == "TEMPLATE_NAME_CONFLICT"

    # 缺参数渲染 → 400
    missing = client.post(f"/task-templates/{template_id}/instantiate",
                          json={"params": {}})
    assert missing.status_code == 400
    assert missing.json()["detail"]["code"] == "MISSING_PARAM"

    # 版本过期 → 409
    stale = client.patch(f"/task-templates/{template_id}",
                         json={"expected_version": 9, "goal": "新目标"})
    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "VERSION_CONFLICT"

    patched = client.patch(f"/task-templates/{template_id}",
                           json={"expected_version": 1, "goal": "改为 {{target}}"})
    assert patched.status_code == 200
    assert patched.json()["version"] == 2

    deleted = client.delete(f"/task-templates/{template_id}")
    assert deleted.status_code == 200
    assert client.get(f"/task-templates/{template_id}").status_code == 404


# ------------------------------------------------------------------ runtime 接线
def test_runtime_create_task_really_uses_taskmeta(monkeypatch):
    """`POST /api/v1/runtime/tasks` 必须真穿过 taskmeta：渲染、分类、元数据、工厂。"""
    drafts = []
    service = TaskMetaService(task_factory=lambda draft: drafts.append(draft)
                              or {"task_id": "T-42"})
    task_service.configure(service=service)
    runtime = importlib.import_module("app.routers.runtime")
    app = FastAPI()
    app.include_router(runtime.router)
    client = TestClient(app)
    try:
        template = client.post("/api/v1/runtime/task-templates", json={
            "name": "接线模板",
            "description": "desc",
            "goal": "扫描 {{target}}",
            "params": {"target": {"type": "string"}},
            "metadata": {"roi": "high"},
        }).json()
        category = client.post("/api/v1/runtime/task-categories",
                               json={"name": "数据安全"}).json()
        category_id = category["category_id"]

        response = client.post("/api/v1/runtime/tasks", json={
            "url": "https://app.example",
            "template_id": template["template_id"],
            "params": {"target": "https://app.example"},
            "category_id": category_id,
            "metadata": {"actor": "anon"},
        })
        assert response.status_code == 201, response.text
        body = response.json()
        assert body["task_id"] == "T-42"
        assert body["template"]["template_id"] == template["template_id"]
        assert body["category"]["path"] == "/数据安全"
        assert body["metadata"]["sources"]["roi"] == "template"
        assert body["metadata"]["sources"]["actor"] == "task"
        assert len(drafts) == 1
        assert drafts[0].goal == "扫描 https://app.example"
        assert drafts[0].metadata == {"roi": "high", "actor": "anon"}
        # 分类引用真的挂上了（删除保护因此能看到这个任务）
        assert service.category_tasks(category_id) == ["T-42"]

        # 三个 taskmeta 字段一个都不传 → 老行为：直接建任务
        plain = client.post("/api/v1/runtime/tasks", json={"url": "https://b.example"})
        assert plain.status_code == 201
        assert plain.json()["template"] is None
        assert plain.json()["category"] is None

        # 模板不存在 → 404（错误码来自模板层，经 runtime 映射）
        missing = client.post("/api/v1/runtime/tasks", json={
            "url": "https://b.example", "template_id": "tpl-9999"})
        assert missing.status_code == 404
        assert missing.json()["detail"]["code"] == "TEMPLATE_NOT_FOUND"
    finally:
        task_service.reset_service()
