"""任务元数据验收测试：schema / 浅合并 / 覆盖保护 / 继承链 / ARTEX 名字与置顶不变量。

三类断言：

1. **schema 是白名单**：未知键、类型错、必填缺失都要给出各自的错误码，
   而不是一句笼统的「参数错误」；
2. **合并可解释**：每个键都要能回答「这个值来自哪一层」，被压下去的覆盖要留痕；
   受保护的键被低优先级层改动要直接报错（授权范围不能被模板悄悄改掉）；
3. **ARTEX 的三条不变量**：改名 trim/上限、重复置顶不刷新时间、取消置顶清空时间。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.taskmeta.task_metadata import (  # noqa: E402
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
    apply_pin,
    apply_task_metadata,
    merge_metadata,
    normalize_task_name,
    sort_tasks,
)
from app.taskmeta.task_service import TaskMetaService  # noqa: E402


def _code(exc: MetadataError) -> str:
    return exc.code.value


def _schema(**kwargs) -> MetadataSchema:
    return MetadataSchema.from_dict(kwargs or {
        "fields": {
            "roi": {"type": "string", "required": True},
            "depth": {"type": "integer", "default": 2},
            "scope": {"type": "string", "overridable": False},
        },
    })


# ------------------------------------------------------------------ schema
def test_schema_accepts_declared_keys_and_fills_defaults():
    schema = _schema()
    assert schema.validate({"roi": "high"}, fill_defaults=True) == {
        "roi": "high", "depth": 2}
    # partial 只校验给了的键（PATCH 用）
    assert schema.validate({"depth": 3}, partial=True) == {"depth": 3}
    assert schema.defaults() == {"depth": 2}
    assert schema.protected_keys == frozenset({"scope"})


@pytest.mark.parametrize(
    "values,code",
    [
        ({}, MetadataErrorCode.METADATA_REQUIRED_MISSING.value),
        ({"roi": 5}, MetadataErrorCode.METADATA_TYPE_MISMATCH.value),
        ({"roi": "high", "unknown": 1}, MetadataErrorCode.UNKNOWN_METADATA_KEY.value),
        ({"roi": "high", "depth": True}, MetadataErrorCode.METADATA_TYPE_MISMATCH.value),
    ],
    ids=["required-missing", "type-mismatch", "unknown-key", "bool-not-int"],
)
def test_schema_validation_error_codes(values, code):
    with pytest.raises(MetadataError) as info:
        _schema().validate(values)
    assert _code(info.value) == code


def test_schema_roundtrip_and_invalid_schema_declarations():
    schema = _schema()
    assert MetadataSchema.from_dict(schema.to_dict()).to_dict() == schema.to_dict()

    with pytest.raises(MetadataError) as info:
        MetadataSchema.from_dict({"fields": {"x": {"type": "dict"}}})
    assert _code(info.value) == MetadataErrorCode.INVALID_SCHEMA.value

    with pytest.raises(MetadataError) as info:
        MetadataSchema.from_dict({"fields": {"x": {"type": "string", "default": 1}}})
    assert _code(info.value) == MetadataErrorCode.INVALID_SCHEMA.value


def test_unknown_keys_are_allowed_when_schema_says_so():
    schema = MetadataSchema.from_dict({"allow_unknown": True})
    assert schema.validate({"anything": [1, 2]}) == {"anything": [1, 2]}


# ------------------------------------------------------------------ 合并
def test_shallow_merge_keeps_higher_precedence_and_records_override():
    result = merge_metadata([
        MetadataLayer(SOURCE_TASK, {"roi": "critical", "nested": {"a": 1}}),
        MetadataLayer(SOURCE_TEMPLATE, {"roi": "high", "nested": {"b": 2}}),
        MetadataLayer(SOURCE_CATEGORY, {"owner": "sec"}),
    ])
    # 浅合并：nested 被整块替换，不做深合并
    assert result.values == {"roi": "critical", "nested": {"a": 1}, "owner": "sec"}
    assert result.source_of("roi") == SOURCE_TASK
    assert result.source_of("nested") == SOURCE_TASK
    assert result.source_of("owner") == SOURCE_CATEGORY
    overridden = {item.key: item for item in result.overrides}
    assert overridden["roi"].kept_source == SOURCE_TASK
    assert overridden["roi"].dropped_source == SOURCE_TEMPLATE
    assert overridden["roi"].dropped_value == "high"
    # 同值不算覆盖，不留噪音
    same = merge_metadata([
        MetadataLayer(SOURCE_TASK, {"roi": "high"}),
        MetadataLayer(SOURCE_TEMPLATE, {"roi": "high"}),
    ])
    assert same.overrides == ()


def test_protected_field_rejects_lower_precedence_overwrite():
    schema = _schema()
    with pytest.raises(MetadataError) as info:
        merge_metadata(
            [MetadataLayer(SOURCE_TASK, {"scope": "app.example", "roi": "high"}),
             MetadataLayer(SOURCE_TEMPLATE, {"scope": "*.example"})],
            schema=schema,
        )
    assert _code(info.value) == MetadataErrorCode.METADATA_OVERRIDE_FORBIDDEN.value

    # 显式允许时保留高优先级值，但要留痕
    allowed = merge_metadata(
        [MetadataLayer(SOURCE_TASK, {"scope": "app.example", "roi": "high"}),
         MetadataLayer(SOURCE_TEMPLATE, {"scope": "*.example"})],
        schema=schema, allow_protected_overwrite=True,
    )
    assert allowed.values["scope"] == "app.example"
    assert allowed.overrides[0].key == "scope"


def test_schema_defaults_are_labelled_and_required_is_enforced():
    schema = _schema()
    result = merge_metadata(
        [MetadataLayer(SOURCE_TASK, {"roi": "high", "scope": "app.example"})],
        schema=schema,
    )
    assert result.values["depth"] == 2
    assert result.source_of("depth") == SOURCE_DEFAULTS

    with pytest.raises(MetadataError) as info:
        merge_metadata([MetadataLayer(SOURCE_TASK, {})], schema=schema)
    assert _code(info.value) == MetadataErrorCode.METADATA_REQUIRED_MISSING.value


def test_metadata_size_limits():
    too_many = {f"k{index}": index for index in range(MAX_METADATA_KEYS + 1)}
    with pytest.raises(MetadataError) as info:
        merge_metadata([MetadataLayer(SOURCE_TASK, too_many)])
    assert _code(info.value) == MetadataErrorCode.METADATA_TOO_LARGE.value

    too_long = {"k": "x" * (MAX_METADATA_STRING_RUNES + 1)}
    schema = MetadataSchema.from_dict({"fields": {"k": {"type": "string"}}})
    with pytest.raises(MetadataError) as info:
        merge_metadata([MetadataLayer(SOURCE_TASK, too_long)], schema=schema)
    assert _code(info.value) == MetadataErrorCode.METADATA_TOO_LARGE.value


# ------------------------------------------------------------------ 继承链
def test_resolver_labels_every_layer():
    resolver = MetadataResolver()
    result = resolver.resolve(task={"a": 1}, template={"b": 2}, category={"c": 3})
    assert result.values == {"a": 1, "b": 2, "c": 3}
    assert result.sources == {"a": SOURCE_TASK, "b": SOURCE_TEMPLATE,
                              "c": SOURCE_CATEGORY}


def test_service_inherits_template_and_category_metadata_with_task_override():
    """组合层：任务 > 模板 > 分类；来源标签一路带到建任务结果里。"""
    drafts = []
    service = TaskMetaService(task_factory=lambda draft: drafts.append(draft)
                              or {"task_id": "T-7"})
    category = service.create_category({
        "name": "数据安全", "metadata": {"roi": "low", "tenant": "acme"}})
    service.create_template({
        "name": "继承模板", "description": "d", "goal": "扫描 {{target}}",
        "params": {"target": {"type": "string"}},
        "metadata": {"roi": "medium", "owner": "sec"},
    })
    result = service.create_task_from_template(
        "tpl-0001", {"target": "https://a.example"},
        category_id=category.category_id, metadata={"owner": "me"})

    assert drafts[0].metadata == {"roi": "medium", "owner": "me", "tenant": "acme"}
    assert result.metadata.source_of("roi") == SOURCE_TEMPLATE
    assert result.metadata.source_of("owner") == SOURCE_TASK
    assert result.metadata.source_of("tenant") == SOURCE_CATEGORY
    # 模板的 medium 压掉了分类的 low，但记录在 overrides 里
    assert any(item.key == "roi" and item.dropped_value == "low"
               for item in result.metadata.overrides)


def test_service_schema_enforces_whitelist_for_created_tasks():
    service = TaskMetaService(task_factory=lambda draft: {"task_id": "T-8"})
    service.set_metadata_schema(MetadataSchema.from_dict({
        "fields": {"roi": {"type": "string", "required": True}}}))
    with pytest.raises(MetadataError) as info:
        service.create_task(url="https://a.example", metadata={"nope": 1})
    assert _code(info.value) == MetadataErrorCode.UNKNOWN_METADATA_KEY.value


# ------------------------------------------------------------------ 任务名 / 置顶
def test_normalize_task_name_trims_and_enforces_limit():
    assert normalize_task_name("  例行扫描  ") == "例行扫描"
    with pytest.raises(MetadataError) as info:
        normalize_task_name("   ")
    assert _code(info.value) == MetadataErrorCode.INVALID_METADATA.value
    with pytest.raises(MetadataError) as info:
        normalize_task_name("名" * (MAX_TASK_NAME_RUNES + 1))
    assert _code(info.value) == MetadataErrorCode.INVALID_METADATA.value


def test_apply_pin_preserves_first_pin_time_and_clears_on_unpin():
    record = {"task_id": "T-1", "name": "任务", "pinned": False, "pinned_at": None}
    first = apply_pin(record, True, now=100.0)
    assert first["pinned"] is True and first["pinned_at"] == 100.0

    # 重复置顶不刷新时间（ARTEX 的断言）
    second = apply_pin(first, True, now=200.0)
    assert second["pinned_at"] == 100.0

    unpinned = apply_pin(second, False, now=300.0)
    assert unpinned["pinned"] is False and unpinned["pinned_at"] is None

    with pytest.raises(MetadataError) as info:
        apply_task_metadata(record)
    assert _code(info.value) == MetadataErrorCode.INVALID_METADATA.value

    renamed = apply_task_metadata(record, name="  新名字 ", pinned=True, now=10.0)
    assert renamed["name"] == "新名字" and renamed["pinned_at"] == 10.0


def test_sort_tasks_pins_newest_first_then_creation_time():
    tasks = [
        {"task_id": "old-pin", "pinned": True, "pinned_at": 100.0, "created_at": 1.0},
        {"task_id": "new-pin", "pinned": True, "pinned_at": 200.0, "created_at": 2.0},
        {"task_id": "plain-new", "pinned": False, "pinned_at": None, "created_at": 9.0},
        {"task_id": "plain-old", "pinned": False, "pinned_at": None, "created_at": 3.0},
    ]
    assert [task["task_id"] for task in sort_tasks(tasks)] == [
        "new-pin", "old-pin", "plain-new", "plain-old"]


def test_field_spec_rejects_reserved_type_and_coerces_lists():
    spec = FieldSpec.from_dict("tags", {"type": "string_list"})
    assert spec.coerce(["a", "b"]) == ["a", "b"]
    with pytest.raises(MetadataError) as info:
        spec.coerce("a,b")
    assert _code(info.value) == MetadataErrorCode.METADATA_TYPE_MISMATCH.value
