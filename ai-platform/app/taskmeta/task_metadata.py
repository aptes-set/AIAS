"""任务元数据（TaskMetadata）：schema、合并策略、继承链、校验与错误码。

ARTEX 的「任务元数据」很小：``server/task_metadata.go`` 只允许改 ``name`` /
``pinned``，落库是 ``db.TaskPatch``；真正有意思的是三条不变量：

  * 改名要 trim + 非空 + ≤200 字符（``maxTaskNameRunes``）；
  * 重复「置顶」不能刷新 ``pinned_at``（置顶顺序代表用户的操作顺序，重放不该乱序）；
  * 取消置顶要把 ``pinned_at`` 清成 NULL，而不是留一个旧值。

AIAS 的任务需要携带更多结构化信息（目标环境、ROI 等级、报告口径……），所以本模块
在 ARTEX 三条不变量之上定义了完整的元数据层：

  * **schema**：键白名单 + 类型 + 必填 + 默认值 + 枚举 + 是否允许被低优先级层覆盖；
  * **合并**：层与层之间是浅合并（``{"a": {"b": 1}}`` 与 ``{"a": {"c": 2}}`` 合并成
    ``{"a": {"c": 2}}``，不做深合并——深合并会让「谁改了什么」无法解释）；
  * **覆盖保护**：优先级高的层写下的值，低优先级层不能悄悄改掉，
    受保护键（``overridable=False``）被改直接 METADATA_OVERRIDE_FORBIDDEN；
  * **继承链**：任务 → 模板 → 分类 → schema 默认值，每一层的来源都记在
    ``MergeResult.sources`` 里（对应 ARTEX ``task_resolution.go`` 的 source 标签）。

优先级约定：**先出现的层优先**（task 最高），与「任务上的显式设置最贴近用户意图」
一致；``MetadataResolver.resolve`` 就是按这个顺序拼层的唯一入口。
"""
from __future__ import annotations

import copy
import json
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Iterable, Mapping, Sequence

#: 一个任务最多带多少个元数据键
MAX_METADATA_KEYS = 64
#: 单个字符串值上限
MAX_METADATA_STRING_RUNES = 4000
#: 列表值最多几项
MAX_METADATA_LIST_ITEMS = 200
#: 一份元数据序列化后的字节上限（对齐 ARTEX maxTaskMetadataRequestSize = 16 KiB）
MAX_METADATA_BYTES = 16 << 10
#: 任务名上限（对齐 ARTEX maxTaskNameRunes）
MAX_TASK_NAME_RUNES = 200

#: 「这个字段没提供」哨兵。与 ``None``（显式清空）严格区分。
_UNSET = object()

#: 继承链上各层的默认来源名（出现在 ``MergeResult.sources`` 里）。
SOURCE_TASK = "task"
SOURCE_TEMPLATE = "template"
SOURCE_CATEGORY = "category"
SOURCE_DEFAULTS = "defaults"


# ------------------------------------------------------------------ 错误码
class MetadataErrorCode(str, Enum):
    """元数据层错误码。"""

    INVALID_METADATA = "INVALID_METADATA"
    INVALID_SCHEMA = "INVALID_SCHEMA"
    UNKNOWN_METADATA_KEY = "UNKNOWN_METADATA_KEY"
    METADATA_TYPE_MISMATCH = "METADATA_TYPE_MISMATCH"
    METADATA_REQUIRED_MISSING = "METADATA_REQUIRED_MISSING"
    METADATA_OVERRIDE_FORBIDDEN = "METADATA_OVERRIDE_FORBIDDEN"
    METADATA_TOO_LARGE = "METADATA_TOO_LARGE"


class MetadataError(Exception):
    """元数据层唯一异常类型。"""

    def __init__(self, code: MetadataErrorCode | str, detail: str = "") -> None:
        self.code = MetadataErrorCode(code)
        self.detail = str(detail)
        text = f"{self.code.value}: {self.detail}" if self.detail else self.code.value
        super().__init__(text)

    def to_dict(self) -> dict[str, str]:
        return {"code": self.code.value, "detail": self.detail}


# ------------------------------------------------------------------ 类型 / 字段
class MetadataType(str, Enum):
    """元数据字段类型。与模板参数一样不做隐式转换。"""

    STRING = "string"
    INTEGER = "integer"
    NUMBER = "number"
    BOOLEAN = "boolean"
    STRING_LIST = "string_list"


@dataclass(frozen=True)
class FieldSpec:
    """一个元数据字段的声明。

    ``overridable=False`` 是「定了就不许低优先级层改」的强字段，典型是
    ``scope``（授权范围）与 ``tenant``：模板不该能改掉任务上写死的范围。
    """

    name: str
    type: MetadataType = MetadataType.STRING
    required: bool = False
    default: Any = _UNSET
    choices: tuple[str, ...] = ()
    overridable: bool = True
    description: str = ""

    @property
    def has_default(self) -> bool:
        return self.default is not _UNSET

    def coerce(self, value: Any) -> Any:
        where = f"元数据 {self.name}"
        if self.type is MetadataType.STRING:
            if not isinstance(value, str):
                raise MetadataError(MetadataErrorCode.METADATA_TYPE_MISMATCH,
                                    f"{where} 必须是字符串")
            if len(value) > MAX_METADATA_STRING_RUNES:
                raise MetadataError(MetadataErrorCode.METADATA_TOO_LARGE,
                                    f"{where} 超过 {MAX_METADATA_STRING_RUNES} 个字符")
            return value
        if self.type is MetadataType.INTEGER:
            if isinstance(value, bool) or not isinstance(value, int):
                raise MetadataError(MetadataErrorCode.METADATA_TYPE_MISMATCH,
                                    f"{where} 必须是整数")
            return int(value)
        if self.type is MetadataType.NUMBER:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise MetadataError(MetadataErrorCode.METADATA_TYPE_MISMATCH,
                                    f"{where} 必须是数字")
            return float(value)
        if self.type is MetadataType.BOOLEAN:
            if not isinstance(value, bool):
                raise MetadataError(MetadataErrorCode.METADATA_TYPE_MISMATCH,
                                    f"{where} 必须是布尔值")
            return value
        # STRING_LIST
        if not isinstance(value, (list, tuple)):
            raise MetadataError(MetadataErrorCode.METADATA_TYPE_MISMATCH,
                                f"{where} 必须是字符串数组")
        if len(value) > MAX_METADATA_LIST_ITEMS:
            raise MetadataError(MetadataErrorCode.METADATA_TOO_LARGE,
                                f"{where} 最多 {MAX_METADATA_LIST_ITEMS} 项")
        out: list[str] = []
        for item in value:
            if not isinstance(item, str):
                raise MetadataError(MetadataErrorCode.METADATA_TYPE_MISMATCH,
                                    f"{where} 的元素必须是字符串")
            out.append(item)
        return out

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "type": self.type.value,
            "required": self.required,
            "overridable": self.overridable,
        }
        if self.description:
            out["description"] = self.description
        if self.choices:
            out["choices"] = list(self.choices)
        if self.has_default:
            out["default"] = copy.deepcopy(self.default)
        return out

    @classmethod
    def from_dict(cls, name: str, data: Mapping[str, Any] | None = None) -> "FieldSpec":
        raw = dict(data or {})
        key = str(name or "").strip()
        if not key:
            raise MetadataError(MetadataErrorCode.INVALID_SCHEMA, "字段名不能为空")
        try:
            kind = MetadataType(str(raw.get("type", MetadataType.STRING.value)))
        except ValueError as exc:
            raise MetadataError(MetadataErrorCode.INVALID_SCHEMA,
                                f"字段 {key} 的类型未知：{raw.get('type')!r}") from exc
        choices = raw.get("choices") or ()
        if isinstance(choices, str):
            choices = (choices,)
        if not isinstance(choices, (list, tuple)) or any(
                not isinstance(item, str) for item in choices):
            raise MetadataError(MetadataErrorCode.INVALID_SCHEMA,
                                f"字段 {key} 的 choices 必须是字符串数组")
        spec = cls(
            name=key,
            type=kind,
            required=bool(raw.get("required", False)),
            default=(raw["default"] if "default" in raw else _UNSET),
            choices=tuple(choices),
            overridable=bool(raw.get("overridable", True)),
            description=str(raw.get("description") or ""),
        )
        if spec.has_default:
            try:
                spec.coerce(spec.default)
            except MetadataError as exc:
                # 定义期的类型问题属于「schema 写错了」，统一成 INVALID_SCHEMA
                raise MetadataError(
                    MetadataErrorCode.INVALID_SCHEMA,
                    f"字段 {key} 的默认值不合法：{exc.detail}",
                ) from exc
        return spec


@dataclass(frozen=True)
class MetadataSchema:
    """元数据 schema：白名单 + 类型 + 必填 + 默认值。"""

    fields: tuple[FieldSpec, ...] = ()
    allow_unknown: bool = False

    def get(self, name: str) -> FieldSpec | None:
        for spec in self.fields:
            if spec.name == name:
                return spec
        return None

    @property
    def protected_keys(self) -> frozenset[str]:
        return frozenset(spec.name for spec in self.fields if not spec.overridable)

    def defaults(self) -> dict[str, Any]:
        return {spec.name: copy.deepcopy(spec.default)
                for spec in self.fields if spec.has_default}

    def validate(self, values: Mapping[str, Any] | None, *, partial: bool = False,
                 fill_defaults: bool = False) -> dict[str, Any]:
        """校验一份元数据。

        ``partial=True`` 只校验「给了的键」（PATCH 用）；``fill_defaults=True``
        把 schema 默认值补进结果（任务落库用）。
        """
        if values is None:
            incoming: dict[str, Any] = {}
        elif isinstance(values, Mapping):
            incoming = dict(values)
        else:
            raise MetadataError(MetadataErrorCode.INVALID_METADATA, "元数据必须是对象")
        known = {spec.name for spec in self.fields}
        unknown = sorted(set(incoming) - known)
        if unknown and not self.allow_unknown:
            raise MetadataError(MetadataErrorCode.UNKNOWN_METADATA_KEY,
                                f"未声明的元数据键：{', '.join(unknown)}")
        out: dict[str, Any] = {}
        for spec in self.fields:
            if spec.name in incoming:
                out[spec.name] = spec.coerce(incoming[spec.name])
            elif spec.has_default and fill_defaults:
                out[spec.name] = spec.coerce(spec.default)
            elif spec.required and not partial:
                raise MetadataError(MetadataErrorCode.METADATA_REQUIRED_MISSING,
                                    f"缺少必填元数据：{spec.name}")
        if self.allow_unknown:
            for key in unknown:
                out[key] = incoming[key]
        return out

    def to_dict(self) -> dict[str, Any]:
        return {
            "fields": {spec.name: spec.to_dict() for spec in self.fields},
            "allow_unknown": self.allow_unknown,
        }

    @classmethod
    def from_dict(cls, data: Any) -> "MetadataSchema":
        """接受 ``{"fields": {name: {...}}}``、``{name: {...}}``、``[{...}]``。"""
        if data is None:
            return cls()
        allow_unknown = False
        if isinstance(data, Mapping):
            allow_unknown = bool(data.get("allow_unknown", False))
            if "fields" in data:
                raw: Any = data.get("fields")
            else:
                # 允许 ``{"allow_unknown": true}`` 这种「只配置策略、不声明字段」的写法
                raw = {key: value for key, value in data.items()
                       if key != "allow_unknown"}
            if isinstance(raw, Mapping):
                items = list(raw.items())
            elif isinstance(raw, (list, tuple)):
                items = []
                for entry in raw:
                    if not isinstance(entry, Mapping) or not entry.get("name"):
                        raise MetadataError(MetadataErrorCode.INVALID_SCHEMA,
                                            "字段数组元素必须有 name")
                    items.append((str(entry["name"]), entry))
            else:
                raise MetadataError(MetadataErrorCode.INVALID_SCHEMA,
                                    "fields 必须是对象或数组")
        else:
            raise MetadataError(MetadataErrorCode.INVALID_SCHEMA, "schema 必须是对象")
        specs: list[FieldSpec] = []
        seen: set[str] = set()
        for name, spec_data in items:
            if name in seen:
                raise MetadataError(MetadataErrorCode.INVALID_SCHEMA,
                                    f"字段重复声明：{name}")
            seen.add(name)
            specs.append(FieldSpec.from_dict(name, spec_data))
        return cls(fields=tuple(specs), allow_unknown=allow_unknown)


# ------------------------------------------------------------------ 合并
@dataclass(frozen=True)
class MetadataLayer:
    """继承链上的一层。``source`` 是给人看的来源标签。"""

    source: str
    values: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"source": self.source, "values": copy.deepcopy(dict(self.values))}


@dataclass(frozen=True)
class Override:
    """一次被拦下的覆盖：谁想改、被谁挡住、原值/新值各是什么。"""

    key: str
    kept_source: str
    dropped_source: str
    kept_value: Any
    dropped_value: Any

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "kept_source": self.kept_source,
            "dropped_source": self.dropped_source,
            "kept_value": copy.deepcopy(self.kept_value),
            "dropped_value": copy.deepcopy(self.dropped_value),
        }


@dataclass(frozen=True)
class MergeResult:
    """合并结果：值 + 每个键的来源 + 被忽略的覆盖尝试。"""

    values: dict[str, Any] = field(default_factory=dict)
    sources: dict[str, str] = field(default_factory=dict)
    overrides: tuple[Override, ...] = ()

    def source_of(self, key: str) -> str:
        return self.sources.get(key, "")

    def to_dict(self) -> dict[str, Any]:
        return {
            "values": copy.deepcopy(self.values),
            "sources": dict(self.sources),
            "overrides": [item.to_dict() for item in self.overrides],
        }


def _check_metadata_size(values: Mapping[str, Any]) -> None:
    if len(values) > MAX_METADATA_KEYS:
        raise MetadataError(MetadataErrorCode.METADATA_TOO_LARGE,
                            f"元数据最多 {MAX_METADATA_KEYS} 个键")
    try:
        encoded = json.dumps(dict(values), ensure_ascii=False, default=str).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise MetadataError(MetadataErrorCode.INVALID_METADATA,
                            f"元数据无法序列化：{exc}") from exc
    if len(encoded) > MAX_METADATA_BYTES:
        raise MetadataError(MetadataErrorCode.METADATA_TOO_LARGE,
                            f"元数据超过 {MAX_METADATA_BYTES} 字节")


def _coerce_layers(layers: Iterable[MetadataLayer | Mapping[str, Any]]
                   ) -> list[MetadataLayer]:
    out: list[MetadataLayer] = []
    for index, layer in enumerate(layers):
        if isinstance(layer, MetadataLayer):
            out.append(layer)
            continue
        if not isinstance(layer, Mapping):
            raise MetadataError(MetadataErrorCode.INVALID_METADATA,
                                f"第 {index} 层不是对象")
        out.append(MetadataLayer(source=str(layer.get("source") or f"layer{index}"),
                                 values=layer.get("values") or {}))
    return out


def merge_metadata(layers: Sequence[MetadataLayer | Mapping[str, Any]], *,
                   schema: MetadataSchema | None = None,
                   allow_protected_overwrite: bool = False) -> MergeResult:
    """按「先出现者优先」做浅合并，并做 schema 校验与默认值补全。

    * 同值不算覆盖（不会在 ``overrides`` 里留噪音）；
    * 受保护字段被低优先级层改动 → METADATA_OVERRIDE_FORBIDDEN；
    * 普通字段被改动不报错，但**保留**高优先级层的值并记一条 ``Override``，
      这样「模板想改任务上的 ROI」这种冲突在结果里可见而不是静默。
    """
    parsed = _coerce_layers(layers)
    merged: dict[str, Any] = {}
    sources: dict[str, str] = {}
    overrides: list[Override] = []
    for layer in parsed:
        values = layer.values or {}
        if not isinstance(values, Mapping):
            raise MetadataError(MetadataErrorCode.INVALID_METADATA,
                                f"来源 {layer.source} 的元数据不是对象")
        for key, value in values.items():
            if key not in merged:
                merged[key] = copy.deepcopy(value)
                sources[key] = layer.source
                continue
            if merged[key] == value:
                continue
            spec = schema.get(key) if schema is not None else None
            if spec is not None and not spec.overridable and not allow_protected_overwrite:
                raise MetadataError(
                    MetadataErrorCode.METADATA_OVERRIDE_FORBIDDEN,
                    f"{layer.source} 不能覆盖受保护的元数据 {key}"
                    f"（已由 {sources[key]} 设定）",
                )
            overrides.append(Override(
                key=key,
                kept_source=sources[key],
                dropped_source=layer.source,
                kept_value=merged[key],
                dropped_value=copy.deepcopy(value),
            ))
    if schema is not None:
        # 类型 / 未知键 / 必填 统一交给 schema；默认值在最后补，来源标 defaults。
        checked = schema.validate(merged, partial=False, fill_defaults=False)
        for key, value in schema.defaults().items():
            if key not in checked:
                spec = schema.get(key)
                checked[key] = spec.coerce(value) if spec is not None else value
                sources[key] = SOURCE_DEFAULTS
        merged = checked
    _check_metadata_size(merged)
    return MergeResult(values=merged, sources=dict(sources),
                       overrides=tuple(overrides))


class MetadataResolver:
    """任务元数据继承链：任务 → 模板 → 分类 → schema 默认值。

    对应 ARTEX ``task_resolution.go`` 的「agent 绑定 → 任务链 → 全局」解析：
    每一层都带 source 标签，调用方因此能回答「这个值是哪来的」。
    """

    def __init__(self, schema: MetadataSchema | None = None, *,
                 allow_protected_overwrite: bool = False) -> None:
        # 没配 schema 时放行未知键（与 TaskMetaService 的默认一致）：
        # 解析链本身不该替部署决定「哪些键合法」。
        self.schema = schema or MetadataSchema(allow_unknown=True)
        self.allow_protected_overwrite = allow_protected_overwrite

    def layers(self, *, task: Mapping[str, Any] | None = None,
               template: Mapping[str, Any] | None = None,
               category: Mapping[str, Any] | None = None,
               extra: Sequence[MetadataLayer] = ()) -> list[MetadataLayer]:
        out = [
            MetadataLayer(SOURCE_TASK, task or {}),
            MetadataLayer(SOURCE_TEMPLATE, template or {}),
            MetadataLayer(SOURCE_CATEGORY, category or {}),
        ]
        out.extend(extra)
        return out

    def resolve(self, *, task: Mapping[str, Any] | None = None,
                template: Mapping[str, Any] | None = None,
                category: Mapping[str, Any] | None = None,
                extra: Sequence[MetadataLayer] = ()) -> MergeResult:
        return merge_metadata(
            self.layers(task=task, template=template, category=category, extra=extra),
            schema=self.schema,
            allow_protected_overwrite=self.allow_protected_overwrite,
        )


# ------------------------------------------------------------------ 任务名 / 置顶
def normalize_task_name(name: Any) -> str:
    """任务名：trim + 非空 + ≤200 字符（对齐 ARTEX updateTaskMetadata）。"""
    clean = str(name or "").strip()
    if not clean:
        raise MetadataError(MetadataErrorCode.INVALID_METADATA, "任务名称不能为空")
    if len(clean) > MAX_TASK_NAME_RUNES:
        raise MetadataError(
            MetadataErrorCode.INVALID_METADATA,
            f"任务名称最多 {MAX_TASK_NAME_RUNES} 个字符",
        )
    return clean


def apply_pin(record: Mapping[str, Any], pinned: bool, *, now: float | None = None
              ) -> dict[str, Any]:
    """置顶/取消置顶。

    重复置顶**保留**原 ``pinned_at``（ARTEX 的断言：重复 pin 不刷新置顶时间），
    取消置顶把 ``pinned_at`` 清空。返回值是副本，不改入参。
    """
    out = dict(record)
    out["pinned"] = bool(pinned)
    if pinned:
        if not out.get("pinned_at"):
            out["pinned_at"] = float(time.time() if now is None else now)
    else:
        out["pinned_at"] = None
    return out


def apply_task_metadata(record: Mapping[str, Any], *, name: Any = _UNSET,
                        pinned: Any = _UNSET, now: float | None = None
                        ) -> dict[str, Any]:
    """任务列表元数据的唯一写入口：至少给 ``name`` 或 ``pinned`` 之一。"""
    if name is _UNSET and pinned is _UNSET:
        raise MetadataError(MetadataErrorCode.INVALID_METADATA,
                            "至少需要提供 name 或 pinned")
    out = dict(record)
    if name is not _UNSET:
        out["name"] = normalize_task_name(name)
    if pinned is not _UNSET:
        out = apply_pin(out, bool(pinned), now=now)
    return out


def task_order_key(task: Mapping[str, Any]) -> tuple[int, float, float]:
    """排序键：置顶在前（按置顶时间倒序），未置顶按创建时间倒序。

    直接 ``sorted(tasks, key=task_order_key, reverse=True)`` 即可得到
    ARTEX ``ListTasks`` 的 pinned_at DESC NULLS LAST, created_at DESC。
    """
    pinned_at = task.get("pinned_at")
    created = float(task.get("created_at") or 0.0)
    return (1 if pinned_at else 0, float(pinned_at or 0.0), created)


def sort_tasks(tasks: Iterable[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """按置顶顺序排序（见 ``task_order_key``）。"""
    return sorted(tasks, key=task_order_key, reverse=True)


__all__ = [
    "MAX_METADATA_KEYS",
    "MAX_METADATA_STRING_RUNES",
    "MAX_METADATA_LIST_ITEMS",
    "MAX_METADATA_BYTES",
    "MAX_TASK_NAME_RUNES",
    "SOURCE_TASK",
    "SOURCE_TEMPLATE",
    "SOURCE_CATEGORY",
    "SOURCE_DEFAULTS",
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
]
