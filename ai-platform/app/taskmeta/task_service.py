"""组合层：把「模板渲染 → 分类挂载 → 元数据合并 → 建任务」串成一条真实调用链。

职责边界：

  * ``task_templates`` / ``task_categories`` / ``task_metadata`` 三个模块各自只懂
    自己的实体，互相不 import；谁先谁后、错了怎么退，都在这一层决定；
  * 建任务**只通过注入的** ``task_factory``——本模块不认识 TaskRegistry，
    也不认识 HTTP。默认工厂在模块底部，惰性 import ``app.agent.task_registry``；
  * 建任务失败必须整体失败：模板渲染、分类解析、元数据校验全在调用工厂**之前**
    完成，工厂拿到的一定是已经校验过的草稿（等价 ARTEX「先校验再落库」）；
  * 分类引用只在任务真的建出来之后才挂上去——否则会留下指向不存在任务的引用，
    删除保护会因此误报。

失败语义：
  * 模板/分类/元数据问题各自抛各自模块的异常（错误码由它们定义）；
  * 任务工厂不可用 → TASK_FACTORY_UNAVAILABLE（HTTP 503，不是 500：
    这是「依赖没搭好」，不是「请求错了」）；
  * 工厂内部炸了 → TASK_FACTORY_FAILED（HTTP 500），保留原始异常链。
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Mapping, Sequence

from app.taskmeta.task_categories import (
    BatchResult,
    CategoryDeleteResult,
    CategoryNode,
    TaskCategory,
    TaskCategoryStore,
)
from app.taskmeta.task_metadata import (
    MetadataResolver,
    MetadataSchema,
    MergeResult,
    normalize_task_name,
)
from app.taskmeta.task_templates import (
    RenderedTemplate,
    TaskTemplate,
    TaskTemplateInput,
    TaskTemplatePatch,
    TaskTemplateRepository,
)


class ServiceErrorCode(str, Enum):
    """组合层错误码（三个实体模块之外的那部分）。"""

    TASK_FACTORY_UNAVAILABLE = "TASK_FACTORY_UNAVAILABLE"
    TASK_FACTORY_FAILED = "TASK_FACTORY_FAILED"
    INVALID_TASK_REQUEST = "INVALID_TASK_REQUEST"


class ServiceError(Exception):
    """组合层唯一异常类型。"""

    def __init__(self, code: ServiceErrorCode | str, detail: str = "") -> None:
        self.code = ServiceErrorCode(code)
        self.detail = str(detail)
        text = f"{self.code.value}: {self.detail}" if self.detail else self.code.value
        super().__init__(text)

    def to_dict(self) -> dict[str, str]:
        return {"code": self.code.value, "detail": self.detail}


# ------------------------------------------------------------------ 草稿 / 结果
@dataclass(frozen=True)
class TaskCreationDraft:
    """交给 ``task_factory`` 的最终草稿：所有字段都已校验/规范化。"""

    name: str
    goal: str = ""
    description: str = ""
    category_id: str | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)
    template_id: str | None = None
    template_version: int = 0
    params: Mapping[str, Any] = field(default_factory=dict)
    user_id: int = 0
    url: str = ""
    hint: str = ""
    mode: str = "auto"

    def as_task_fields(self) -> dict[str, Any]:
        """给「老式」工厂用：TaskRegistry.create_task 只认识这四个字段。"""
        return {
            "user_id": int(self.user_id),
            "url": str(self.url),
            "hint": str(self.hint),
            "mode": str(self.mode),
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "goal": self.goal,
            "description": self.description,
            "category_id": self.category_id,
            "metadata": dict(self.metadata),
            "template_id": self.template_id,
            "template_version": self.template_version,
            "params": dict(self.params),
            "user_id": int(self.user_id),
            "url": self.url,
            "hint": self.hint,
            "mode": self.mode,
        }


@dataclass
class TaskCreationResult:
    """一次建任务的全部证据：草稿、任务引用、模板/分类快照、元数据来源。"""

    task: Any
    draft: TaskCreationDraft
    metadata: MergeResult
    template: TaskTemplate | None = None
    category: TaskCategory | None = None
    category_path: str = ""

    @property
    def task_ref(self) -> str:
        """任务 id。工厂可以返回对象（``task_id``）或字典（``task_id``/``id``）。"""
        if self.task is None:
            return ""
        ref = getattr(self.task, "task_id", None)
        if ref:
            return str(ref)
        if isinstance(self.task, Mapping):
            ref = self.task.get("task_id") or self.task.get("id")
            if ref:
                return str(ref)
        return ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_ref,
            "draft": self.draft.to_dict(),
            "template": None if self.template is None else {
                "template_id": self.template.template_id,
                "name": self.template.name,
                "version": self.template.version,
            },
            "category": None if self.category is None else {
                "category_id": self.category.category_id,
                "name": self.category.name,
                "path": self.category_path,
            },
            "metadata": self.metadata.to_dict(),
        }


# ------------------------------------------------------------------ 服务
class TaskMetaService:
    """模板 / 分类 / 元数据 三件事的 facade + 建任务组合。

    三个仓库都可以注入（测试用独立实例，生产用进程级单例）；
    ``task_factory`` 是唯一与「任务落库」耦合的点。
    """

    def __init__(self, *,
                 templates: TaskTemplateRepository | None = None,
                 categories: TaskCategoryStore | None = None,
                 metadata_schema: MetadataSchema | None = None,
                 task_factory: Callable[[TaskCreationDraft], Any] | None = None,
                 allow_protected_overwrite: bool = False,
                 clock: Callable[[], float] | None = None) -> None:
        self.templates = templates or TaskTemplateRepository(clock=clock)
        self.categories = categories or TaskCategoryStore(clock=clock)
        # 默认放行未知键：没配 schema 的部署仍然能带 metadata 建任务（向后兼容）。
        self.metadata_schema = metadata_schema or MetadataSchema(allow_unknown=True)
        self.allow_protected_overwrite = bool(allow_protected_overwrite)
        self.task_factory = task_factory or default_task_factory
        self._resolver = MetadataResolver(
            self.metadata_schema,
            allow_protected_overwrite=self.allow_protected_overwrite,
        )
        self._clock = clock

    # ---------------------------------------------------------------- 模板 facade
    def create_template(self, payload: Mapping[str, Any]) -> TaskTemplate:
        return self.templates.create(TaskTemplateInput.from_dict(payload))

    def get_template(self, template_id: str) -> TaskTemplate | None:
        return self.templates.get(template_id)

    def require_template(self, template_id: str) -> TaskTemplate:
        return self.templates.require(template_id)

    def list_templates(self, *, category_id: str | None = None, query: str = "",
                       limit: int = 100) -> list[TaskTemplate]:
        return self.templates.list(category_id=category_id, query=query, limit=limit)

    def update_template(self, template_id: str, payload: Mapping[str, Any], *,
                        expected_version: int) -> TaskTemplate:
        return self.templates.update(
            template_id, TaskTemplatePatch.from_dict(payload),
            expected_version=expected_version,
        )

    def replace_template(self, template_id: str, payload: Mapping[str, Any], *,
                         expected_version: int) -> TaskTemplate:
        return self.templates.replace(
            template_id, TaskTemplateInput.from_dict(payload),
            expected_version=expected_version,
        )

    def delete_template(self, template_id: str) -> bool:
        return self.templates.delete(template_id)

    def instantiate_template(self, template_id: str,
                             params: Mapping[str, Any] | None = None) -> RenderedTemplate:
        return self.templates.instantiate(template_id, params or {})

    # ---------------------------------------------------------------- 分类 facade
    def create_category(self, payload: Mapping[str, Any]) -> TaskCategory:
        raw = dict(payload or {})
        return self.categories.create(
            raw.get("name"),
            parent_id=(str(raw["parent_id"]) if raw.get("parent_id") else None),
            metadata=raw.get("metadata") or None,
        )

    def get_category(self, category_id: str) -> TaskCategory | None:
        return self.categories.get(category_id)

    def list_categories(self, *, parent_id: str | None = None,
                        roots_only: bool = False,
                        limit: int = 100) -> list[TaskCategory]:
        if roots_only:
            return self.categories.list(parent_id=None, limit=limit)
        if parent_id is None:
            return self.categories.list(limit=limit)
        return self.categories.list(parent_id=parent_id, limit=limit)

    def find_category_by_path(self, path: str) -> TaskCategory | None:
        return self.categories.find_by_path(path)

    def update_category(self, category_id: str,
                        payload: Mapping[str, Any]) -> TaskCategory:
        return self.categories.update(category_id, dict(payload or {}))

    def delete_category(self, category_id: str, *, cascade: bool = False,
                        detach_tasks: bool = False) -> CategoryDeleteResult:
        return self.categories.delete(category_id, cascade=cascade,
                                      detach_tasks=detach_tasks)

    def category_tree(self, *, root_id: str | None = None) -> list[CategoryNode]:
        return self.categories.tree(root_id=root_id)

    def ensure_category_path(self, path: str) -> TaskCategory:
        return self.categories.ensure_path(path)

    def category_path(self, category_id: str) -> str:
        return self.categories.path_of(category_id)

    def category_tasks(self, category_id: str, *, recursive: bool = True) -> list[str]:
        return self.categories.tasks(category_id, recursive=recursive)

    def filter_tasks(self, tasks: Sequence[Mapping[str, Any]], category_id: str, *,
                     recursive: bool = True) -> list[Mapping[str, Any]]:
        return self.categories.filter_tasks(tasks, category_id, recursive=recursive)

    def move_tasks(self, task_ids: Sequence[str], category_id: str | None, *,
                   task_exists: Callable[[str], bool] | None = None) -> BatchResult:
        return self.categories.move_tasks(task_ids, category_id,
                                          task_exists=task_exists)

    # ---------------------------------------------------------------- 元数据 facade
    def get_metadata_schema(self) -> MetadataSchema:
        return self.metadata_schema

    def set_metadata_schema(self,
                            payload: Mapping[str, Any] | MetadataSchema) -> MetadataSchema:
        """换 schema 会影响之后的建任务校验；已建任务上的元数据不动。"""
        schema = (payload if isinstance(payload, MetadataSchema)
                  else MetadataSchema.from_dict(payload))
        self.metadata_schema = schema
        self._resolver = MetadataResolver(
            schema, allow_protected_overwrite=self.allow_protected_overwrite)
        return schema

    def validate_metadata(self, values: Mapping[str, Any], *,
                          partial: bool = False) -> dict[str, Any]:
        return self.metadata_schema.validate(values, partial=partial)

    # ---------------------------------------------------------------- 建任务
    def create_task_from_template(self, template_id: str,
                                  params: Mapping[str, Any] | None = None, *,
                                  category_id: str | None = None,
                                  metadata: Mapping[str, Any] | None = None,
                                  name: str = "", user_id: int = 0, url: str = "",
                                  hint: str = "", mode: str = "auto"
                                  ) -> TaskCreationResult:
        """模板建任务：渲染 → 分类 → 元数据 → 工厂。任何一步失败都不建任务。"""
        template = self.templates.require(template_id)
        rendered = template.render(params or {})
        category = self._resolve_category(
            category_id if category_id is not None else rendered.category_id)
        merged = self._resolver.resolve(
            task=metadata or {},
            template=rendered.metadata,
            category=(category.metadata if category is not None else None),
        )
        draft = TaskCreationDraft(
            name=normalize_task_name(name or rendered.name or url or "未命名任务"),
            goal=rendered.goal,
            description=rendered.description,
            category_id=(None if category is None else category.category_id),
            metadata=merged.values,
            template_id=template.template_id,
            template_version=template.version,
            params=dict(rendered.params),
            user_id=int(user_id),
            url=str(url),
            hint=str(hint),
            mode=str(mode),
        )
        return self._build(draft, merged, template=template, category=category)

    def create_task(self, *, name: str = "", category_id: str | None = None,
                    metadata: Mapping[str, Any] | None = None, user_id: int = 0,
                    url: str = "", hint: str = "", mode: str = "auto"
                    ) -> TaskCreationResult:
        """不带模板建任务（等价于原路径）：只做分类挂载 + 元数据校验。"""
        category = self._resolve_category(category_id)
        merged = self._resolver.resolve(
            task=metadata or {},
            category=(category.metadata if category is not None else None),
        )
        draft = TaskCreationDraft(
            name=normalize_task_name(name or url or "未命名任务"),
            category_id=(None if category is None else category.category_id),
            metadata=merged.values,
            user_id=int(user_id),
            url=str(url),
            hint=str(hint),
            mode=str(mode),
        )
        return self._build(draft, merged, template=None, category=category)

    # ---------------------------------------------------------------- 内部
    def _resolve_category(self, category_id: str | None) -> TaskCategory | None:
        if not category_id:
            return None
        return self.categories.require(str(category_id))

    def _build(self, draft: TaskCreationDraft, merged: MergeResult, *,
               template: TaskTemplate | None,
               category: TaskCategory | None) -> TaskCreationResult:
        """调工厂 + 挂分类引用。工厂是唯一副作用点，失败就不留任何引用。"""
        try:
            task = self.task_factory(draft)
        except ServiceError:
            raise
        except Exception as exc:  # noqa: BLE001 - 组合层是边界，统一成稳定错误码
            raise ServiceError(ServiceErrorCode.TASK_FACTORY_FAILED,
                               f"任务工厂执行失败：{exc}") from exc
        result = TaskCreationResult(task=task, draft=draft, metadata=merged,
                                    template=template, category=category)
        if category is not None:
            ref = result.task_ref
            if ref:
                self.categories.attach_task(ref, category.category_id)
                result.category_path = self.categories.path_of(category.category_id)
        return result

    def stats(self) -> dict[str, Any]:
        return {
            "templates": self.templates.count(),
            "categories": self.categories.stats(),
            "metadata_schema_fields": len(self.metadata_schema.fields),
            "metadata_allow_unknown": self.metadata_schema.allow_unknown,
        }


# ------------------------------------------------------------------ 默认单例
def default_task_factory(draft: TaskCreationDraft) -> Any:
    """默认工厂：惰性 import TaskRegistry，把草稿落成 ``AgentTask``。

    Registry 未初始化时抛 TASK_FACTORY_UNAVAILABLE（HTTP 503），
    而不是让 RuntimeError 冒到 FastAPI 变成 500 的一坨堆栈。
    """
    try:
        from app.agent.task_registry import get_registry
    except Exception as exc:  # noqa: BLE001 - 依赖不可用是 503，不是请求错误
        raise ServiceError(ServiceErrorCode.TASK_FACTORY_UNAVAILABLE,
                           f"任务注册表导入失败：{exc}") from exc
    try:
        registry = get_registry()
    except Exception as exc:  # noqa: BLE001
        raise ServiceError(ServiceErrorCode.TASK_FACTORY_UNAVAILABLE,
                           f"任务注册表未初始化：{exc}") from exc
    return registry.create_task(draft.user_id, draft.url, draft.hint, draft.mode)


_LOCK = threading.RLock()
_DEFAULT: TaskMetaService | None = None


def configure(*, service: TaskMetaService | None = None,
              templates: TaskTemplateRepository | None = None,
              categories: TaskCategoryStore | None = None,
              metadata_schema: MetadataSchema | None = None,
              task_factory: Callable[[TaskCreationDraft], Any] | None = None
              ) -> TaskMetaService:
    """换掉进程级默认服务（测试/灰度）。给 ``service`` 时其余参数被忽略。"""
    global _DEFAULT
    with _LOCK:
        if service is not None:
            _DEFAULT = service
        else:
            _DEFAULT = TaskMetaService(
                templates=templates,
                categories=categories,
                metadata_schema=metadata_schema,
                task_factory=task_factory,
            )
        return _DEFAULT


def get_service() -> TaskMetaService:
    """取当前服务（惰性建：内存仓库 + 默认工厂）。"""
    global _DEFAULT
    with _LOCK:
        if _DEFAULT is None:
            _DEFAULT = TaskMetaService()
        return _DEFAULT


def reset_service() -> None:
    """丢弃当前服务（下一个请求重新惰性建）。"""
    global _DEFAULT
    with _LOCK:
        _DEFAULT = None


__all__ = [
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
