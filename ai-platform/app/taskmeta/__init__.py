"""taskmeta：任务模板 / 任务分类 / 任务元数据（A2 任务执行组的补齐件）。

ARTEX 把这三件事分别放在 ``server/task_templates.go``、``task_categories.go``、
``task_metadata.go``（外加 ``db/`` 里的落库实现）。AIAS 的对应实现是这样的：

    task_templates   模板实体 + 参数 schema + 占位符渲染 + 版本 CAS + 仓库
    task_categories  分类树 + 环路/重名/删除保护 + 路径归一化 + 按分类过滤任务
    task_metadata    schema（白名单/类型/必填/默认值）+ 合并与覆盖保护 + 继承链
    task_service     组合层：create_task_from_template(渲染→分类→元数据→工厂)
    routers.taskmeta_api  HTTP 面（/task-templates、/task-categories、/task-metadata）

最短用法::

    from app.taskmeta import TaskMetaService

    created = []
    service = TaskMetaService(
        task_factory=lambda draft: created.append(draft) or {"task_id": "T-1"})
    service.create_template({
        "name": "Web 认证面",
        "description": "先跑认证面基线",
        "goal": "对 {{target}} 做认证面基线，深度 {{depth}}",
        "params": {"target": {"type": "string"},
                   "depth": {"type": "integer", "required": False, "default": 2}},
    })
    service.ensure_category_path("/数据安全/Web")
    result = service.create_task_from_template(
        "tpl-0001", {"target": "https://app.example.com"},
        category_id="cat-0002", metadata={"roi": "high"})
    print(result.to_dict())

错误码：三个实体模块各自定义 ``*ErrorCode`` 枚举（字符串全局唯一），
HTTP 层用 ``routers.taskmeta_api.http_status_for`` 统一映射状态码。
"""

from app.taskmeta.task_categories import (
    MAX_CATEGORY_BATCH_SIZE,
    MAX_CATEGORY_DEPTH,
    MAX_CATEGORY_NAME_RUNES,
    BatchItem,
    BatchResult,
    CategoryDeleteResult,
    CategoryError,
    CategoryErrorCode,
    CategoryNode,
    TaskCategory,
    TaskCategoryStore,
    category_nkey,
    format_category_path,
    normalize_category_name,
    normalize_category_path,
)
from app.taskmeta.task_metadata import (
    MAX_METADATA_BYTES,
    MAX_METADATA_KEYS,
    MAX_METADATA_STRING_RUNES,
    MAX_TASK_NAME_RUNES,
    SOURCE_CATEGORY,
    SOURCE_DEFAULTS,
    SOURCE_TASK,
    SOURCE_TEMPLATE,
    FieldSpec,
    MetadataError,
    MetadataErrorCode,
    MetadataLayer,
    MetadataResolver,
    MetadataSchema,
    MetadataType,
    MergeResult,
    Override,
    apply_pin,
    apply_task_metadata,
    merge_metadata,
    normalize_task_name,
    sort_tasks,
    task_order_key,
)
from app.taskmeta.task_service import (
    ServiceError,
    ServiceErrorCode,
    TaskCreationDraft,
    TaskCreationResult,
    TaskMetaService,
    configure,
    default_task_factory,
    get_service,
    reset_service,
)
from app.taskmeta.task_templates import (
    MAX_PARAM_LIST_ITEMS,
    MAX_PARAM_STRING_RUNES,
    MAX_TEMPLATE_LIST_LIMIT,
    MAX_TEMPLATE_NAME_RUNES,
    MAX_TEMPLATE_PARAMS,
    MAX_TEMPLATE_TEXT_RUNES,
    ParamSchema,
    ParamSpec,
    ParamType,
    RenderedTemplate,
    TaskTemplate,
    TaskTemplateInput,
    TaskTemplatePatch,
    TaskTemplateRepository,
    TemplateError,
    TemplateErrorCode,
    normalize_template_name,
    normalize_template_text,
    render_text,
    template_placeholders,
)

__all__ = [
    # 模板
    "MAX_PARAM_LIST_ITEMS",
    "MAX_PARAM_STRING_RUNES",
    "MAX_TEMPLATE_LIST_LIMIT",
    "MAX_TEMPLATE_NAME_RUNES",
    "MAX_TEMPLATE_PARAMS",
    "MAX_TEMPLATE_TEXT_RUNES",
    "ParamSchema",
    "ParamSpec",
    "ParamType",
    "RenderedTemplate",
    "TaskTemplate",
    "TaskTemplateInput",
    "TaskTemplatePatch",
    "TaskTemplateRepository",
    "TemplateError",
    "TemplateErrorCode",
    "normalize_template_name",
    "normalize_template_text",
    "render_text",
    "template_placeholders",
    # 分类
    "MAX_CATEGORY_BATCH_SIZE",
    "MAX_CATEGORY_DEPTH",
    "MAX_CATEGORY_NAME_RUNES",
    "BatchItem",
    "BatchResult",
    "CategoryDeleteResult",
    "CategoryError",
    "CategoryErrorCode",
    "CategoryNode",
    "TaskCategory",
    "TaskCategoryStore",
    "category_nkey",
    "format_category_path",
    "normalize_category_name",
    "normalize_category_path",
    # 元数据
    "MAX_METADATA_BYTES",
    "MAX_METADATA_KEYS",
    "MAX_METADATA_STRING_RUNES",
    "MAX_TASK_NAME_RUNES",
    "SOURCE_CATEGORY",
    "SOURCE_DEFAULTS",
    "SOURCE_TASK",
    "SOURCE_TEMPLATE",
    "FieldSpec",
    "MetadataError",
    "MetadataErrorCode",
    "MetadataLayer",
    "MetadataResolver",
    "MetadataSchema",
    "MetadataType",
    "MergeResult",
    "Override",
    "apply_pin",
    "apply_task_metadata",
    "merge_metadata",
    "normalize_task_name",
    "sort_tasks",
    "task_order_key",
    # 组合层
    "ServiceError",
    "ServiceErrorCode",
    "TaskCreationDraft",
    "TaskCreationResult",
    "TaskMetaService",
    "configure",
    "default_task_factory",
    "get_service",
    "reset_service",
]
