"""任务模板（TaskTemplate）：参数 schema + 占位符渲染 + 版本号并发编辑。

语义基线是 ARTEX ``server/task_templates.go`` / ``db/task_templates.go``：

  * 名称做「空白折叠」规范化，唯一键是折叠后的小写（Go 侧的 ``nkey``），
    所以 ``"  扫描   模板 "`` 与 ``"扫描 模板"`` 是同一个模板；
  * 名称 ≤ 120 字符，描述 / goal ≤ 16000 字符，超限一律 INVALID_TEMPLATE；
  * PATCH 只改「提供了的字段」，至少要提供一个；整条更新在一个临界区里完成，
    并发改不同字段不会互相覆盖。ARTEX 用一条 CASE WHEN UPDATE 做到这点，
    这里用版本号 CAS：``expected_version`` 与当前版本不一致就 VERSION_CONFLICT，
    而不是静默丢更新；
  * 列表按 updated_at DESC、同刻按创建顺序倒序（最近维护的在前）；
  * 删除返回 bool，「本来就不存在」不是异常。

在 ARTEX 之上补了两件 AIAS 真正需要的事：

  1. **参数 schema**（键 / 类型 / 必填 / 默认值 / 枚举）——创建任务前先校验参数，
     非法参数在 HTTP 层就是 400，不会变成一个 goal 里带 ``{{target}}`` 的任务；
  2. **渲染**：``{{param}}`` 占位符替换，缺参数直接 MISSING_PARAM。
     这一点是刻意的：把未替换的占位符交给 planner 会让任务「看起来能跑」，
     实际目标为空，比早失败难查得多。

三个 taskmeta 模块（templates / categories / metadata）各自定义异常与错误码，
错误码字符串全局唯一，HTTP 层按 ``code`` 映射状态码，避免互相 import 成环。
"""
from __future__ import annotations

import copy
import json
import re
import threading
import time
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Any, Callable, Mapping

# ------------------------------------------------------------------ 上限常量
#: 模板名上限（对齐 ARTEX MaxTaskTemplateNameRunes）
MAX_TEMPLATE_NAME_RUNES = 120
#: 描述 / goal 上限（对齐 ARTEX MaxTaskTemplateTextRunes）
MAX_TEMPLATE_TEXT_RUNES = 16000
#: 一次请求正文上限（对齐 ARTEX maxTaskTemplateRequestBytes = 512 KiB）
MAX_TEMPLATE_REQUEST_BYTES = 512 << 10
#: 一个模板最多声明多少个参数（防止 schema 本身变成拒绝服务面）
MAX_TEMPLATE_PARAMS = 64
#: 单个字符串参数上限
MAX_PARAM_STRING_RUNES = 4000
#: 字符串列表参数最多几项
MAX_PARAM_LIST_ITEMS = 200
#: 列表接口单页上限
MAX_TEMPLATE_LIST_LIMIT = 500

#: 「这个字段没提供」哨兵：与「提供了 None（显式清空）」严格区分。
_UNSET = object()

#: ``{{ name }}`` / ``{{target.url}}``；名字只允许标识符与 ``.-``，避免把
#: goal 里正常的 JSON/代码片段误判成占位符。
_PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_.\-]*)\s*\}\}")


# ------------------------------------------------------------------ 错误码
class TemplateErrorCode(str, Enum):
    """模板层错误码。字符串稳定，HTTP 层与前端都按它分支。"""

    TEMPLATE_NOT_FOUND = "TEMPLATE_NOT_FOUND"
    TEMPLATE_NAME_CONFLICT = "TEMPLATE_NAME_CONFLICT"
    INVALID_TEMPLATE = "INVALID_TEMPLATE"
    INVALID_PARAM = "INVALID_PARAM"
    MISSING_PARAM = "MISSING_PARAM"
    VERSION_CONFLICT = "VERSION_CONFLICT"
    CATEGORY_NOT_FOUND = "CATEGORY_NOT_FOUND"
    PAYLOAD_TOO_LARGE = "PAYLOAD_TOO_LARGE"


class TemplateError(Exception):
    """模板层唯一异常类型。``code`` 稳定，``detail`` 给人看。"""

    def __init__(self, code: TemplateErrorCode | str, detail: str = "") -> None:
        self.code = TemplateErrorCode(code)
        self.detail = str(detail)
        text = f"{self.code.value}: {self.detail}" if self.detail else self.code.value
        super().__init__(text)

    def to_dict(self) -> dict[str, str]:
        """给 HTTP 层用的稳定形状：``{"code": ..., "detail": ...}``。"""
        return {"code": self.code.value, "detail": self.detail}


# ------------------------------------------------------------------ 参数 schema
class ParamType(str, Enum):
    """参数类型。刻意不做隐式转换：``"1"`` 不是 1，避免渲染结果不可复现。"""

    STRING = "string"
    INTEGER = "integer"
    NUMBER = "number"
    BOOLEAN = "boolean"
    STRING_LIST = "string_list"
    ENUM = "enum"


@dataclass(frozen=True)
class ParamSpec:
    """一个模板参数的声明。

    ``default`` 用哨兵而不是 ``None``：模板作者可以显式写 ``default: null``，
    那与「没写默认值」是两件事（前者会被当作已提供）。
    """

    name: str
    type: ParamType = ParamType.STRING
    required: bool = True
    default: Any = _UNSET
    description: str = ""
    choices: tuple[str, ...] = ()

    @property
    def has_default(self) -> bool:
        return self.default is not _UNSET

    def coerce(self, value: Any) -> Any:
        """按声明类型校验并返回规范化后的值；不合法抛 INVALID_PARAM。"""
        where = f"参数 {self.name}"
        if value is None:
            raise TemplateError(TemplateErrorCode.INVALID_PARAM, f"{where} 不能为 null")
        if self.type is ParamType.STRING:
            if not isinstance(value, str):
                raise TemplateError(TemplateErrorCode.INVALID_PARAM,
                                    f"{where} 必须是字符串")
            if len(value) > MAX_PARAM_STRING_RUNES:
                raise TemplateError(TemplateErrorCode.INVALID_PARAM,
                                    f"{where} 超过 {MAX_PARAM_STRING_RUNES} 个字符")
            return value
        if self.type is ParamType.INTEGER:
            # bool 是 int 的子类，必须先排除，否则 True 会被当成 1。
            if isinstance(value, bool) or not isinstance(value, int):
                raise TemplateError(TemplateErrorCode.INVALID_PARAM,
                                    f"{where} 必须是整数")
            return int(value)
        if self.type is ParamType.NUMBER:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise TemplateError(TemplateErrorCode.INVALID_PARAM,
                                    f"{where} 必须是数字")
            return float(value)
        if self.type is ParamType.BOOLEAN:
            if not isinstance(value, bool):
                raise TemplateError(TemplateErrorCode.INVALID_PARAM,
                                    f"{where} 必须是布尔值")
            return value
        if self.type is ParamType.STRING_LIST:
            if not isinstance(value, (list, tuple)):
                raise TemplateError(TemplateErrorCode.INVALID_PARAM,
                                    f"{where} 必须是字符串数组")
            if len(value) > MAX_PARAM_LIST_ITEMS:
                raise TemplateError(TemplateErrorCode.INVALID_PARAM,
                                    f"{where} 最多 {MAX_PARAM_LIST_ITEMS} 项")
            out: list[str] = []
            for item in value:
                if not isinstance(item, str):
                    raise TemplateError(TemplateErrorCode.INVALID_PARAM,
                                        f"{where} 的元素必须是字符串")
                if len(item) > MAX_PARAM_STRING_RUNES:
                    raise TemplateError(TemplateErrorCode.INVALID_PARAM,
                                        f"{where} 的元素超过 {MAX_PARAM_STRING_RUNES} 个字符")
                out.append(item)
            return out
        # ParamType.ENUM
        if not isinstance(value, str):
            raise TemplateError(TemplateErrorCode.INVALID_PARAM,
                                f"{where} 必须是字符串")
        if self.choices and value not in self.choices:
            raise TemplateError(
                TemplateErrorCode.INVALID_PARAM,
                f"{where} 只能是 {'/'.join(self.choices)} 之一，收到 {value!r}",
            )
        return value

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"type": self.type.value, "required": self.required}
        if self.description:
            out["description"] = self.description
        if self.choices:
            out["choices"] = list(self.choices)
        if self.has_default:
            out["default"] = copy.deepcopy(self.default)
        return out

    @classmethod
    def from_dict(cls, name: str, data: Mapping[str, Any] | None = None) -> "ParamSpec":
        raw = dict(data or {})
        key = str(name or "").strip()
        if not key or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.\-]*", key):
            raise TemplateError(TemplateErrorCode.INVALID_TEMPLATE,
                                f"参数名非法：{name!r}")
        try:
            kind = ParamType(str(raw.get("type", ParamType.STRING.value)))
        except ValueError as exc:
            raise TemplateError(TemplateErrorCode.INVALID_TEMPLATE,
                                f"参数 {key} 的类型未知：{raw.get('type')!r}") from exc
        choices = raw.get("choices") or ()
        if isinstance(choices, str):
            choices = (choices,)
        if not isinstance(choices, (list, tuple)) or any(
                not isinstance(item, str) for item in choices):
            raise TemplateError(TemplateErrorCode.INVALID_TEMPLATE,
                                f"参数 {key} 的 choices 必须是字符串数组")
        spec = cls(
            name=key,
            type=kind,
            required=bool(raw.get("required", True)),
            default=(raw["default"] if "default" in raw else _UNSET),
            description=str(raw.get("description") or ""),
            choices=tuple(choices),
        )
        if kind is ParamType.ENUM and not spec.choices:
            # 没给枚举值的 enum 参数永远不会通过校验，属于模板写错，创建时就拦。
            raise TemplateError(TemplateErrorCode.INVALID_TEMPLATE,
                                f"参数 {key} 是 enum 但没有 choices")
        if spec.has_default:
            try:
                spec.coerce(spec.default)  # 默认值自己也要合法
            except TemplateError as exc:
                # 定义期的类型问题属于「模板写错了」，不是「这次调用参数错了」
                raise TemplateError(
                    TemplateErrorCode.INVALID_TEMPLATE,
                    f"参数 {key} 的默认值不合法：{exc.detail}",
                ) from exc
        return spec


@dataclass(frozen=True)
class ParamSchema:
    """模板参数集合。用 tuple 保存声明顺序，渲染/报错顺序因此稳定。"""

    specs: tuple[ParamSpec, ...] = ()

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(spec.name for spec in self.specs)

    def get(self, name: str) -> ParamSpec | None:
        for spec in self.specs:
            if spec.name == name:
                return spec
        return None

    def validate(self, values: Mapping[str, Any] | None, *,
                 allow_extra: bool = False) -> dict[str, Any]:
        """校验一次调用参数：必填缺失 → MISSING_PARAM，类型/多余键 → INVALID_PARAM。

        返回的字典按 schema 声明顺序排列（默认值已补齐），渲染因此可复现。
        """
        incoming = dict(values or {})
        if len(incoming) > MAX_TEMPLATE_PARAMS:
            raise TemplateError(TemplateErrorCode.INVALID_PARAM,
                                f"参数数量超过 {MAX_TEMPLATE_PARAMS}")
        known = set(self.names)
        extra = sorted(set(incoming) - known)
        if extra and not allow_extra:
            raise TemplateError(TemplateErrorCode.INVALID_PARAM,
                                f"模板未声明的参数：{', '.join(extra)}")
        out: dict[str, Any] = {}
        for spec in self.specs:
            if spec.name in incoming:
                out[spec.name] = spec.coerce(incoming[spec.name])
            elif spec.has_default:
                out[spec.name] = spec.coerce(spec.default)
            elif spec.required:
                raise TemplateError(TemplateErrorCode.MISSING_PARAM,
                                    f"缺少必填参数：{spec.name}")
        if allow_extra:
            for key in extra:
                out[key] = incoming[key]
        return out

    def to_dict(self) -> dict[str, Any]:
        return {"parameters": {spec.name: spec.to_dict() for spec in self.specs}}

    @classmethod
    def from_dict(cls, data: Any) -> "ParamSchema":
        """接受三种写法：``{name: {...}}``、``{"parameters": {...}}``、``[{...}]``。"""
        if data is None:
            return cls()
        if isinstance(data, Mapping):
            raw = data.get("parameters", data)
            if not isinstance(raw, Mapping):
                raise TemplateError(TemplateErrorCode.INVALID_TEMPLATE,
                                    "参数 schema 必须是对象")
            items = list(raw.items())
        elif isinstance(data, (list, tuple)):
            items = []
            for entry in data:
                if not isinstance(entry, Mapping) or not entry.get("name"):
                    raise TemplateError(TemplateErrorCode.INVALID_TEMPLATE,
                                        "参数 schema 数组元素必须有 name")
                items.append((str(entry["name"]), entry))
        else:
            raise TemplateError(TemplateErrorCode.INVALID_TEMPLATE,
                                "参数 schema 必须是对象或数组")
        if len(items) > MAX_TEMPLATE_PARAMS:
            raise TemplateError(TemplateErrorCode.INVALID_TEMPLATE,
                                f"参数数量超过 {MAX_TEMPLATE_PARAMS}")
        specs: list[ParamSpec] = []
        seen: set[str] = set()
        for name, spec_data in items:
            if name in seen:
                raise TemplateError(TemplateErrorCode.INVALID_TEMPLATE,
                                    f"参数重复声明：{name}")
            seen.add(name)
            specs.append(ParamSpec.from_dict(name, spec_data))
        return cls(specs=tuple(specs))


def _stringify(value: Any) -> str:
    """占位符替换用的字符串化：布尔走 true/false，列表逗号连接，对象走 JSON。"""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return value
    if isinstance(value, (list, tuple)):
        return ",".join(_stringify(item) for item in value)
    if isinstance(value, (int, float)):
        return str(value)
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def template_placeholders(text: str) -> list[str]:
    """按出现顺序去重列出占位符名（给「模板声明了但没用」检查用）。"""
    seen: list[str] = []
    for match in _PLACEHOLDER.finditer(text or ""):
        name = match.group(1)
        if name not in seen:
            seen.append(name)
    return seen


def render_text(text: str, values: Mapping[str, Any], *, field_name: str = "文本") -> str:
    """把 ``{{param}}`` 换成参数值；缺参数 MISSING_PARAM，括号不配对 INVALID_TEMPLATE。"""
    raw = "" if text is None else str(text)
    missing: list[str] = []

    def _replace(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in values:
            if key not in missing:
                missing.append(key)
            return match.group(0)
        return _stringify(values[key])

    rendered = _PLACEHOLDER.sub(_replace, raw)
    if missing:
        raise TemplateError(
            TemplateErrorCode.MISSING_PARAM,
            f"{field_name} 缺少参数：{', '.join(missing)}",
        )
    # 替换完还剩裸 ``{{`` / ``}}``，说明模板本身写错了（例如 ``{{ target``）。
    if "{{" in rendered or "}}" in rendered:
        raise TemplateError(TemplateErrorCode.INVALID_TEMPLATE,
                            f"{field_name} 的占位符括号不配对")
    return rendered


# ------------------------------------------------------------------ 实体
@dataclass(frozen=True)
class RenderedTemplate:
    """渲染结果：交给任务创建层的「成品」，不再持有模板引用。"""

    template_id: str
    template_version: int
    name: str
    goal: str
    description: str
    category_id: str | None
    params: dict[str, Any]
    metadata: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "template_id": self.template_id,
            "template_version": self.template_version,
            "name": self.name,
            "goal": self.goal,
            "description": self.description,
            "category_id": self.category_id,
            "params": copy.deepcopy(self.params),
            "metadata": copy.deepcopy(self.metadata),
        }


@dataclass
class TaskTemplate:
    """一个可复用的任务预设。``version`` 每次成功编辑 +1。"""

    template_id: str
    name: str
    description: str
    goal: str
    category_id: str | None = None
    schema: ParamSchema = field(default_factory=ParamSchema)
    metadata: dict[str, Any] = field(default_factory=dict)
    version: int = 1
    created_at: float = 0.0
    updated_at: float = 0.0

    @property
    def nkey(self) -> str:
        """唯一键：折叠空白 + 小写。与 ARTEX ``taskTemplateNKey`` 一致。"""
        return normalize_template_name(self.name).lower()

    def render(self, params: Mapping[str, Any] | None = None) -> RenderedTemplate:
        """校验参数并渲染 goal / description。"""
        values = self.schema.validate(params or {})
        return RenderedTemplate(
            template_id=self.template_id,
            template_version=self.version,
            name=self.name,
            goal=render_text(self.goal, values, field_name="goal"),
            description=render_text(self.description, values, field_name="description"),
            category_id=self.category_id,
            params=values,
            metadata=copy.deepcopy(self.metadata),
        )

    def to_dict(self) -> dict[str, Any]:
        """序列化：能被 JSON 原样存盘，``decode`` 之后与原件相等。"""
        return {
            "template_id": self.template_id,
            "name": self.name,
            "description": self.description,
            "goal": self.goal,
            "category_id": self.category_id,
            "params": self.schema.to_dict(),
            "metadata": copy.deepcopy(self.metadata),
            "version": self.version,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def decode(cls, data: Mapping[str, Any]) -> "TaskTemplate":
        """反序列化并重新走一遍校验（不信任落盘数据）。"""
        if not isinstance(data, Mapping):
            raise TemplateError(TemplateErrorCode.INVALID_TEMPLATE, "模板必须是对象")
        template = cls(
            template_id=str(data.get("template_id") or ""),
            name=normalize_template_name(str(data.get("name") or "")),
            description=normalize_template_text(data.get("description")),
            goal=normalize_template_text(data.get("goal")),
            category_id=(str(data["category_id"]) if data.get("category_id") else None),
            schema=ParamSchema.from_dict(data.get("params")),
            metadata=_metadata_copy(data.get("metadata")),
            version=int(data.get("version") or 1),
            created_at=float(data.get("created_at") or 0.0),
            updated_at=float(data.get("updated_at") or 0.0),
        )
        _validate_entity(template)
        return template


# ------------------------------------------------------------------ 规范化
def normalize_template_name(name: str) -> str:
    """折叠空白但保留大小写（ARTEX ``taskTemplateName``）。"""
    return " ".join(str(name or "").split())


def normalize_template_text(text: Any) -> str:
    """描述 / goal 只去首尾空白，内部换行是有意义的（planner 会读）。"""
    return str(text or "").strip()


def _metadata_copy(metadata: Any) -> dict[str, Any]:
    if metadata is None:
        return {}
    if not isinstance(metadata, Mapping):
        raise TemplateError(TemplateErrorCode.INVALID_TEMPLATE, "metadata 必须是对象")
    return copy.deepcopy(dict(metadata))


def _validate_entity(template: TaskTemplate) -> None:
    """实体级校验：名称/描述/goal 的必填与长度（对应 Go 的 normalize 分支）。"""
    if not template.template_id:
        raise TemplateError(TemplateErrorCode.INVALID_TEMPLATE, "template_id 不能为空")
    if not template.name:
        raise TemplateError(TemplateErrorCode.INVALID_TEMPLATE, "name 不能为空")
    if len(template.name) > MAX_TEMPLATE_NAME_RUNES:
        raise TemplateError(
            TemplateErrorCode.INVALID_TEMPLATE,
            f"name 最多 {MAX_TEMPLATE_NAME_RUNES} 个字符",
        )
    if not template.description:
        raise TemplateError(TemplateErrorCode.INVALID_TEMPLATE, "description 不能为空")
    if len(template.description) > MAX_TEMPLATE_TEXT_RUNES:
        raise TemplateError(
            TemplateErrorCode.INVALID_TEMPLATE,
            f"description 最多 {MAX_TEMPLATE_TEXT_RUNES} 个字符",
        )
    if not template.goal:
        raise TemplateError(TemplateErrorCode.INVALID_TEMPLATE, "goal 不能为空")
    if len(template.goal) > MAX_TEMPLATE_TEXT_RUNES:
        raise TemplateError(
            TemplateErrorCode.INVALID_TEMPLATE,
            f"goal 最多 {MAX_TEMPLATE_TEXT_RUNES} 个字符",
        )
    if template.version < 1:
        raise TemplateError(TemplateErrorCode.INVALID_TEMPLATE, "version 必须 ≥ 1")


# ------------------------------------------------------------------ 输入 / PATCH
@dataclass(frozen=True)
class TaskTemplateInput:
    """创建模板的入参（已规范化的值）。"""

    name: str = ""
    description: str = ""
    goal: str = ""
    category_id: str | None = None
    params: ParamSchema = field(default_factory=ParamSchema)
    metadata: Mapping[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any] | None) -> "TaskTemplateInput":
        raw = dict(payload or {})
        category = raw.get("category_id")
        return cls(
            name=normalize_template_name(str(raw.get("name") or "")),
            description=normalize_template_text(raw.get("description")),
            goal=normalize_template_text(raw.get("goal")),
            category_id=(str(category) if category else None),
            params=ParamSchema.from_dict(raw.get("params")),
            metadata=_metadata_copy(raw.get("metadata")),
        )


@dataclass
class TaskTemplatePatch:
    """只改「提供了的字段」。``_UNSET`` = 没提供，``None`` = 显式清空。"""

    name: Any = _UNSET
    description: Any = _UNSET
    goal: Any = _UNSET
    category_id: Any = _UNSET
    params: Any = _UNSET
    metadata: Any = _UNSET

    @property
    def supplied(self) -> tuple[str, ...]:
        return tuple(
            name for name in ("name", "description", "goal", "category_id",
                              "params", "metadata")
            if getattr(self, name) is not _UNSET
        )

    def is_empty(self) -> bool:
        return not self.supplied

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any] | None) -> "TaskTemplatePatch":
        raw = dict(payload or {})
        patch = cls()
        if "name" in raw:
            patch.name = normalize_template_name(str(raw["name"] or ""))
        if "description" in raw:
            patch.description = normalize_template_text(raw["description"])
        if "goal" in raw:
            patch.goal = normalize_template_text(raw["goal"])
        if "category_id" in raw:
            category = raw["category_id"]
            patch.category_id = str(category) if category else None
        if "params" in raw:
            patch.params = ParamSchema.from_dict(raw["params"])
        if "metadata" in raw:
            patch.metadata = _metadata_copy(raw["metadata"])
        return patch


# ------------------------------------------------------------------ 仓库
class TaskTemplateRepository:
    """线程安全的模板仓库（进程内）。

    AIAS 的任务历史本来就落在 ``data/agent_tasks/*.json``，模板是低频写、
    高频读的小配置，进程内 + ``dump``/``load`` 足够；真要多实例共享时
    把这两个方法接到同一个 JSON 文件即可，接口不用变。
    """

    def __init__(self, *, clock: Callable[[], float] | None = None) -> None:
        self._lock = threading.RLock()
        self._items: dict[str, TaskTemplate] = {}
        self._order: dict[str, int] = {}
        self._seq = 0
        self._clock = clock or time.time

    # ---------------------------------------------------------------- 内部
    def _stamp(self, now: float | None) -> float:
        return float(self._clock() if now is None else now)

    def _next_id(self) -> str:
        self._seq += 1
        return f"tpl-{self._seq:04d}"

    def _conflict(self, nkey: str, *, skip_id: str | None = None) -> bool:
        for item in self._items.values():
            if item.template_id == skip_id:
                continue
            if item.nkey == nkey:
                return True
        return False

    # ---------------------------------------------------------------- CRUD
    def create(self, data: TaskTemplateInput | Mapping[str, Any], *,
               now: float | None = None) -> TaskTemplate:
        """建模板。重名（大小写/空白不敏感）→ TEMPLATE_NAME_CONFLICT。"""
        payload = data if isinstance(data, TaskTemplateInput) else TaskTemplateInput.from_dict(data)
        stamp = self._stamp(now)
        with self._lock:
            if self._conflict(payload.name.lower()):
                raise TemplateError(TemplateErrorCode.TEMPLATE_NAME_CONFLICT,
                                    f"模板名称已存在：{payload.name}")
            template = TaskTemplate(
                template_id=self._next_id(),
                name=payload.name,
                description=payload.description,
                goal=payload.goal,
                category_id=payload.category_id,
                schema=payload.params,
                metadata=dict(payload.metadata),
                version=1,
                created_at=stamp,
                updated_at=stamp,
            )
            _validate_entity(template)
            self._items[template.template_id] = template
            self._order[template.template_id] = self._seq
            return replace(template, metadata=copy.deepcopy(template.metadata))

    def get(self, template_id: str) -> TaskTemplate | None:
        with self._lock:
            item = self._items.get(str(template_id))
            return None if item is None else replace(
                item, metadata=copy.deepcopy(item.metadata))

    def require(self, template_id: str) -> TaskTemplate:
        item = self.get(template_id)
        if item is None:
            raise TemplateError(TemplateErrorCode.TEMPLATE_NOT_FOUND,
                                f"task template not found: {template_id}")
        return item

    def list(self, *, category_id: str | None = None, query: str = "",
             limit: int = 100) -> list[TaskTemplate]:
        """按 updated_at DESC、创建顺序 DESC 返回（ARTEX 的列表顺序）。"""
        needle = str(query or "").strip().lower()
        with self._lock:
            rows = [
                item for item in self._items.values()
                if (category_id is None or item.category_id == category_id)
                and (not needle or needle in item.name.lower()
                     or needle in item.goal.lower())
            ]
            rows.sort(key=lambda item: (item.updated_at, self._order[item.template_id]),
                      reverse=True)
            want = max(0, min(int(limit), MAX_TEMPLATE_LIST_LIMIT))
            return [replace(item, metadata=copy.deepcopy(item.metadata))
                    for item in rows[:want]]

    def update(self, template_id: str, patch: TaskTemplatePatch | Mapping[str, Any], *,
               expected_version: int, now: float | None = None) -> TaskTemplate:
        """CAS 编辑：版本不一致 → VERSION_CONFLICT，空 patch → INVALID_TEMPLATE。"""
        changes = patch if isinstance(patch, TaskTemplatePatch) else TaskTemplatePatch.from_dict(patch)
        if changes.is_empty():
            raise TemplateError(TemplateErrorCode.INVALID_TEMPLATE, "没有要修改的字段")
        stamp = self._stamp(now)
        with self._lock:
            current = self._items.get(str(template_id))
            if current is None:
                raise TemplateError(TemplateErrorCode.TEMPLATE_NOT_FOUND,
                                    f"task template not found: {template_id}")
            want = int(expected_version)
            if want != current.version:
                raise TemplateError(
                    TemplateErrorCode.VERSION_CONFLICT,
                    f"模板已被修改：期望 v{want}，当前 v{current.version}",
                )
            name = current.name if changes.name is _UNSET else str(changes.name)
            if self._conflict(normalize_template_name(name).lower(),
                              skip_id=current.template_id):
                raise TemplateError(TemplateErrorCode.TEMPLATE_NAME_CONFLICT,
                                    f"模板名称已存在：{name}")
            updated = replace(
                current,
                name=name,
                description=(current.description if changes.description is _UNSET
                             else str(changes.description)),
                goal=(current.goal if changes.goal is _UNSET else str(changes.goal)),
                category_id=(current.category_id if changes.category_id is _UNSET
                             else changes.category_id),
                schema=(current.schema if changes.params is _UNSET else changes.params),
                metadata=(copy.deepcopy(current.metadata) if changes.metadata is _UNSET
                          else dict(changes.metadata)),
                version=current.version + 1,
                updated_at=stamp,
            )
            _validate_entity(updated)
            self._items[updated.template_id] = updated
            return replace(updated, metadata=copy.deepcopy(updated.metadata))

    def replace(self, template_id: str, data: TaskTemplateInput | Mapping[str, Any], *,
                expected_version: int, now: float | None = None) -> TaskTemplate:
        """整条替换（PUT 语义）：等价于把全部字段塞进一个 PATCH。"""
        payload = data if isinstance(data, TaskTemplateInput) else TaskTemplateInput.from_dict(data)
        patch = TaskTemplatePatch(
            name=payload.name,
            description=payload.description,
            goal=payload.goal,
            category_id=payload.category_id,
            params=payload.params,
            metadata=dict(payload.metadata),
        )
        return self.update(template_id, patch, expected_version=expected_version, now=now)

    def delete(self, template_id: str) -> bool:
        """删除；返回是否真的删掉（重复删除返回 False，不是异常）。"""
        with self._lock:
            key = str(template_id)
            self._order.pop(key, None)
            return self._items.pop(key, None) is not None

    def instantiate(self, template_id: str,
                    params: Mapping[str, Any] | None = None) -> RenderedTemplate:
        """渲染模板；参数问题在渲染前就抛 MISSING_PARAM / INVALID_PARAM。"""
        return self.require(template_id).render(params or {})

    def count(self) -> int:
        with self._lock:
            return len(self._items)

    # ---------------------------------------------------------------- 落盘
    def dump(self) -> dict[str, Any]:
        """导出全部模板（JSON 友好）。与 ``load`` 成对，用于持久化/测试往返。"""
        with self._lock:
            return {
                "schema_version": 1,
                "sequence": self._seq,
                "templates": [item.to_dict() for item in self._items.values()],
            }

    def load(self, payload: Mapping[str, Any] | None) -> int:
        """导入模板（覆盖当前内容），返回导入条数。坏数据整批拒绝，不做半截导入。"""
        raw = dict(payload or {})
        rows = raw.get("templates") or []
        if not isinstance(rows, (list, tuple)):
            raise TemplateError(TemplateErrorCode.INVALID_TEMPLATE,
                                "templates 必须是数组")
        decoded: list[TaskTemplate] = []
        seen: set[str] = set()
        for row in rows:
            item = TaskTemplate.decode(row)
            if item.nkey in seen:
                raise TemplateError(TemplateErrorCode.TEMPLATE_NAME_CONFLICT,
                                    f"导入数据里模板重名：{item.name}")
            seen.add(item.nkey)
            decoded.append(item)
        with self._lock:
            self._items = {item.template_id: item for item in decoded}
            self._order = {item.template_id: index
                           for index, item in enumerate(decoded, start=1)}
            self._seq = int(raw.get("sequence") or len(decoded))
            return len(decoded)


__all__ = [
    "MAX_TEMPLATE_NAME_RUNES",
    "MAX_TEMPLATE_TEXT_RUNES",
    "MAX_TEMPLATE_REQUEST_BYTES",
    "MAX_TEMPLATE_PARAMS",
    "MAX_PARAM_STRING_RUNES",
    "MAX_PARAM_LIST_ITEMS",
    "MAX_TEMPLATE_LIST_LIMIT",
    "ParamType",
    "ParamSpec",
    "ParamSchema",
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
]
