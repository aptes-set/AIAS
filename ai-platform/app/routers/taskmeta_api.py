"""任务模板 / 分类 / 元数据的 HTTP 面（A2 接线）。

路由（挂在 runtime 路由下，实际路径前缀为 ``/api/v1/runtime``）::

    GET    /task-templates                      模板列表（可按分类/关键字过滤）
    POST   /task-templates                      建模板（参数 schema 一起建）
    GET    /task-templates/{template_id}        单个模板
    PATCH  /task-templates/{template_id}        编辑（必须带 expected_version）
    DELETE /task-templates/{template_id}        删除
    POST   /task-templates/{template_id}/instantiate   渲染（不建任务）
    GET    /task-categories                     分类列表（树/单层/全部）
    GET    /task-categories/tree                整棵树
    GET    /task-categories/path                按路径查（``?path=/a/b``）
    POST   /task-categories                     建分类
    POST   /task-categories/ensure-path         按路径幂等创建
    GET    /task-categories/{category_id}       单个分类
    PATCH  /task-categories/{category_id}       改名/换父/改元数据
    DELETE /task-categories/{category_id}       删除（默认受保护）
    GET    /task-categories/{category_id}/tasks 该分类下的任务 id
    GET    /task-metadata/schema                元数据 schema
    PUT    /task-metadata/schema                换 schema
    POST   /task-metadata/validate              校验一份元数据

错误约定：三个实体模块的异常都带稳定 ``code``，这里用一张表把它映射成
HTTP 状态码，响应体固定 ``{"detail": {"code": ..., "detail": ...}}``。
这样前端不需要解析中文文案，日志也不需要猜状态码含义。
"""
from __future__ import annotations

from contextlib import contextmanager
from typing import Any, Iterator

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.taskmeta.task_categories import (
    MAX_CATEGORY_LIST_LIMIT,
    CategoryError,
    CategoryErrorCode,
)
from app.taskmeta.task_metadata import (
    MetadataError,
    MetadataErrorCode,
    MetadataSchema,
)
from app.taskmeta.task_service import (
    ServiceError,
    ServiceErrorCode,
    TaskMetaService,
    get_service,
)
from app.taskmeta.task_templates import (
    MAX_TEMPLATE_LIST_LIMIT,
    TemplateError,
    TemplateErrorCode,
)

router = APIRouter(tags=["taskmeta"])

#: 错误码 → HTTP 状态码。四个枚举拼一张表：错误码字符串全局唯一。
_STATUS_BY_CODE: dict[str, int] = {}


def _register(table: dict[str, int], codes: Any, status: int) -> None:
    for code in codes:
        value = code.value if hasattr(code, "value") else str(code)
        if value in table and table[value] != status:
            raise RuntimeError(f"taskmeta 错误码状态冲突：{value}")
        table[value] = status


_register(_STATUS_BY_CODE, TemplateErrorCode, 400)
_register(_STATUS_BY_CODE, CategoryErrorCode, 400)
_register(_STATUS_BY_CODE, MetadataErrorCode, 400)
_register(_STATUS_BY_CODE, ServiceErrorCode, 400)
# 逐个覆盖成更精确的状态码（未列出的保持 400）。
_STATUS_BY_CODE.update({
    TemplateErrorCode.TEMPLATE_NOT_FOUND.value: 404,
    TemplateErrorCode.TEMPLATE_NAME_CONFLICT.value: 409,
    TemplateErrorCode.VERSION_CONFLICT.value: 409,
    TemplateErrorCode.CATEGORY_NOT_FOUND.value: 404,
    TemplateErrorCode.PAYLOAD_TOO_LARGE.value: 413,
    CategoryErrorCode.CATEGORY_NOT_FOUND.value: 404,
    CategoryErrorCode.CATEGORY_NAME_CONFLICT.value: 409,
    CategoryErrorCode.CATEGORY_HAS_CHILDREN.value: 409,
    CategoryErrorCode.CATEGORY_IN_USE.value: 409,
    CategoryErrorCode.CATEGORY_CYCLE.value: 409,
    CategoryErrorCode.CATEGORY_DEPTH_EXCEEDED.value: 400,
    CategoryErrorCode.INVALID_PATH.value: 400,
    CategoryErrorCode.BATCH_TOO_LARGE.value: 413,
    CategoryErrorCode.TASK_NOT_FOUND.value: 404,
    MetadataErrorCode.UNKNOWN_METADATA_KEY.value: 400,
    MetadataErrorCode.METADATA_TYPE_MISMATCH.value: 400,
    MetadataErrorCode.METADATA_REQUIRED_MISSING.value: 400,
    MetadataErrorCode.METADATA_OVERRIDE_FORBIDDEN.value: 409,
    MetadataErrorCode.METADATA_TOO_LARGE.value: 413,
    ServiceErrorCode.TASK_FACTORY_UNAVAILABLE.value: 503,
    ServiceErrorCode.TASK_FACTORY_FAILED.value: 500,
})


def http_status_for(exc: BaseException) -> int:
    """按异常 ``code`` 查状态码；查不到按 400（请求问题）兜底。"""
    code = getattr(exc, "code", "")
    value = getattr(code, "value", code)
    return _STATUS_BY_CODE.get(str(value), 400)


@contextmanager
def _boundary() -> Iterator[None]:
    """把实体异常翻译成 HTTPException，响应体保留 code。"""
    try:
        yield
    except (TemplateError, CategoryError, MetadataError, ServiceError) as exc:
        raise HTTPException(
            status_code=http_status_for(exc),
            detail=exc.to_dict(),
        ) from exc


def _service() -> TaskMetaService:
    return get_service()


# ------------------------------------------------------------------ 请求模型
class TemplateIn(BaseModel):
    """建模板。``params`` 用裸 dict 保持「没写 default」与「default=null」的区别。"""

    name: str = Field(..., max_length=4096)
    description: str = ""
    goal: str = ""
    category_id: str | None = None
    params: dict[str, dict[str, Any]] = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict)


class TemplatePatchIn(BaseModel):
    """改模板。``expected_version`` 必填——没有它就没有并发语义。"""

    expected_version: int = Field(..., ge=1)
    name: str | None = None
    description: str | None = None
    goal: str | None = None
    category_id: str | None = None
    params: dict[str, dict[str, Any]] | None = None
    metadata: dict[str, Any] | None = None


class InstantiateIn(BaseModel):
    """渲染模板（不建任务）。``category_id`` 只做引用检查，不落库。"""

    params: dict[str, Any] = Field(default_factory=dict)
    category_id: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    name: str = ""


class CategoryIn(BaseModel):
    name: str = ""
    parent_id: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class CategoryPatchIn(BaseModel):
    name: str | None = None
    parent_id: str | None = None
    metadata: dict[str, Any] | None = None


class EnsurePathIn(BaseModel):
    path: str = ""
    metadata: dict[str, Any] = Field(default_factory=dict)


class SchemaIn(BaseModel):
    fields: dict[str, dict[str, Any]] = Field(default_factory=dict)
    allow_unknown: bool = False


class ValidateIn(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)
    partial: bool = False


# ------------------------------------------------------------------ 模板路由
@router.get("/task-templates", summary="模板列表（最近维护的在前）")
def list_templates(category_id: str | None = None, query: str = "",
                   limit: int = Query(100, ge=1, le=MAX_TEMPLATE_LIST_LIMIT)
                   ) -> dict[str, Any]:
    with _boundary():
        rows = _service().list_templates(category_id=category_id, query=query,
                                         limit=limit)
        return {"templates": [row.to_dict() for row in rows], "count": len(rows)}


@router.post("/task-templates", status_code=201, summary="建模板")
def create_template(body: TemplateIn) -> dict[str, Any]:
    with _boundary():
        template = _service().create_template(body.model_dump())
        return template.to_dict()


@router.get("/task-templates/{template_id}", summary="单个模板")
def get_template(template_id: str) -> dict[str, Any]:
    with _boundary():
        return _service().require_template(template_id).to_dict()


@router.patch("/task-templates/{template_id}",
              summary="编辑模板（expected_version CAS）")
def patch_template(template_id: str, body: TemplatePatchIn) -> dict[str, Any]:
    payload = body.model_dump(exclude_unset=True)
    expected = int(payload.pop("expected_version"))
    with _boundary():
        template = _service().update_template(template_id, payload,
                                              expected_version=expected)
        return template.to_dict()


@router.delete("/task-templates/{template_id}", summary="删除模板")
def delete_template(template_id: str) -> dict[str, Any]:
    with _boundary():
        if not _service().delete_template(template_id):
            raise TemplateError(TemplateErrorCode.TEMPLATE_NOT_FOUND,
                                f"task template not found: {template_id}")
        return {"deleted": template_id}


@router.post("/task-templates/{template_id}/instantiate",
             summary="渲染模板（缺参数/类型错直接 400）")
def instantiate_template(template_id: str, body: InstantiateIn) -> dict[str, Any]:
    with _boundary():
        service = _service()
        template = service.require_template(template_id)
        rendered = service.instantiate_template(template_id, body.params)
        category_id = body.category_id if body.category_id else rendered.category_id
        if category_id:
            service.categories.require(str(category_id))  # 提前暴露坏分类引用
        return {
            "template": template.to_dict(),
            "rendered": rendered.to_dict(),
            "metadata_sources": {},  # 渲染阶段还没合并元数据，保持字段形状稳定
        }


# ------------------------------------------------------------------ 分类路由
@router.get("/task-categories", summary="分类列表（roots_only=根级）")
def list_categories(parent_id: str | None = None, roots_only: bool = False,
                    limit: int = Query(100, ge=1, le=MAX_CATEGORY_LIST_LIMIT)
                    ) -> dict[str, Any]:
    with _boundary():
        rows = _service().list_categories(parent_id=parent_id, roots_only=roots_only,
                                          limit=limit)
        return {"categories": [row.to_dict() for row in rows], "count": len(rows)}


@router.get("/task-categories/tree", summary="分类树")
def category_tree(root_id: str | None = None) -> dict[str, Any]:
    with _boundary():
        nodes = _service().category_tree(root_id=root_id)
        return {"tree": [node.to_dict() for node in nodes]}


@router.get("/task-categories/path", summary="按路径查分类（?path=/a/b）")
def category_by_path(path: str = "") -> dict[str, Any]:
    with _boundary():
        category = _service().find_category_by_path(path)
        if category is None:
            raise CategoryError(CategoryErrorCode.CATEGORY_NOT_FOUND,
                                f"分类路径不存在：{path}")
        return {"category": category.to_dict(),
                "path": _service().category_path(category.category_id)}


@router.post("/task-categories", status_code=201, summary="建分类")
def create_category(body: CategoryIn) -> dict[str, Any]:
    with _boundary():
        return _service().create_category(body.model_dump()).to_dict()


@router.post("/task-categories/ensure-path", status_code=201,
             summary="按路径幂等创建分类")
def ensure_category_path(body: EnsurePathIn) -> dict[str, Any]:
    with _boundary():
        category = _service().ensure_category_path(body.path)
        return {"category": category.to_dict(),
                "path": _service().category_path(category.category_id)}


@router.get("/task-categories/{category_id}", summary="单个分类")
def get_category(category_id: str) -> dict[str, Any]:
    with _boundary():
        category = _service().get_category(category_id)
        if category is None:
            raise CategoryError(CategoryErrorCode.CATEGORY_NOT_FOUND,
                                f"task category not found: {category_id}")
        return {"category": category.to_dict(),
                "path": _service().category_path(category.category_id)}


@router.patch("/task-categories/{category_id}", summary="改名/换父/改元数据")
def patch_category(category_id: str, body: CategoryPatchIn) -> dict[str, Any]:
    payload = body.model_dump(exclude_unset=True)
    with _boundary():
        category = _service().update_category(category_id, payload)
        return {"category": category.to_dict(),
                "path": _service().category_path(category.category_id)}


@router.delete("/task-categories/{category_id}",
               summary="删除分类（有子分类/任务引用默认拒绝）")
def delete_category(category_id: str, cascade: bool = False,
                    detach_tasks: bool = False) -> dict[str, Any]:
    with _boundary():
        result = _service().delete_category(category_id, cascade=cascade,
                                            detach_tasks=detach_tasks)
        return result.to_dict()


@router.get("/task-categories/{category_id}/tasks",
            summary="分类下的任务 id（递归含子孙）")
def category_tasks(category_id: str, recursive: bool = True) -> dict[str, Any]:
    with _boundary():
        tasks = _service().category_tasks(category_id, recursive=recursive)
        return {"category_id": category_id, "tasks": tasks, "count": len(tasks)}


# ------------------------------------------------------------------ 元数据路由
@router.get("/task-metadata/schema", summary="元数据 schema")
def get_metadata_schema() -> dict[str, Any]:
    with _boundary():
        return {"schema": _service().get_metadata_schema().to_dict()}


@router.put("/task-metadata/schema", summary="替换元数据 schema")
def put_metadata_schema(body: SchemaIn) -> dict[str, Any]:
    with _boundary():
        schema = _service().set_metadata_schema(MetadataSchema.from_dict(body.model_dump()))
        return {"schema": schema.to_dict()}


@router.post("/task-metadata/validate", summary="校验一份元数据")
def validate_metadata(body: ValidateIn) -> dict[str, Any]:
    with _boundary():
        values = _service().validate_metadata(body.values, partial=body.partial)
        return {"values": values, "keys": sorted(values)}


__all__ = [
    "router",
    "http_status_for",
    "TemplateIn",
    "TemplatePatchIn",
    "InstantiateIn",
    "CategoryIn",
    "CategoryPatchIn",
    "EnsurePathIn",
    "SchemaIn",
    "ValidateIn",
]
