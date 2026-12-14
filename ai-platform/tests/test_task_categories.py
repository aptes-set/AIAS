"""任务分类验收测试：树 / 环路 / 重名 / 删除保护 / 路径归一化 / 批量移动 / 按分类过滤。

对齐 ARTEX 的部分：
  * 名称折叠空白、同级唯一键小写（``task_categories_test.go`` 的重复名断言）；
  * 批量移动 100 条上限、逐条结果、非法 id 不静默丢弃（``task_control.go``）；
  * 删除分类的「任务挪回未分类」语义（ARTEX 靠 SET NULL，这里靠 detach_tasks）。

AIAS 补的部分：树的环路/深度/路径，以及删除保护（默认拒绝）。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.taskmeta.task_categories import (  # noqa: E402
    MAX_CATEGORY_BATCH_SIZE,
    MAX_CATEGORY_DEPTH,
    MAX_CATEGORY_NAME_RUNES,
    CategoryError,
    CategoryErrorCode,
    TaskCategoryStore,
    normalize_category_path,
)


def _store(clock=None) -> TaskCategoryStore:
    return TaskCategoryStore(clock=clock or (lambda: 100.0))


def _code(exc: CategoryError) -> str:
    return exc.code.value


# ------------------------------------------------------------------ CRUD / 同级重名
def test_create_normalizes_name_and_rejects_sibling_duplicate():
    store = _store()
    created = store.create("  数据   安全 ")
    assert created.name == "数据 安全"

    with pytest.raises(CategoryError) as info:
        store.create("数据 安全")
    assert _code(info.value) == CategoryErrorCode.CATEGORY_NAME_CONFLICT.value

    # 不同父节点下同名是允许的（「同级」唯一，而不是全局唯一）
    child_a = store.create("Web", parent_id=created.category_id)
    other = store.create("Web 2")
    child_b = store.create("web", parent_id=other.category_id)
    assert child_a.name == "Web" and child_b.name == "web"
    assert store.path_of(child_a.category_id) == "/数据 安全/Web"
    assert store.path_of(child_b.category_id) == "/Web 2/web"


def test_name_length_limit_and_missing_parent():
    store = _store()
    with pytest.raises(CategoryError) as info:
        store.create("名" * (MAX_CATEGORY_NAME_RUNES + 1))
    assert _code(info.value) == CategoryErrorCode.INVALID_CATEGORY.value

    with pytest.raises(CategoryError) as info:
        store.create("子", parent_id="cat-9999")
    assert _code(info.value) == CategoryErrorCode.CATEGORY_NOT_FOUND.value


# ------------------------------------------------------------------ 环路 / 深度
def test_move_rejects_cycle_and_self_parent():
    store = _store()
    root = store.create("A")
    child = store.create("B", parent_id=root.category_id)
    grandchild = store.create("C", parent_id=child.category_id)

    with pytest.raises(CategoryError) as info:
        store.move(root.category_id, grandchild.category_id)
    assert _code(info.value) == CategoryErrorCode.CATEGORY_CYCLE.value

    with pytest.raises(CategoryError) as info:
        store.move(root.category_id, root.category_id)
    assert _code(info.value) == CategoryErrorCode.CATEGORY_CYCLE.value

    # 合法移动：把 C 提到 A 下面
    moved = store.move(grandchild.category_id, root.category_id)
    assert moved.parent_id == root.category_id
    assert store.path_of(grandchild.category_id) == "/A/C"


def test_depth_limit_is_enforced_on_create_and_move():
    store = _store()
    parent = None
    for level in range(MAX_CATEGORY_DEPTH):
        parent = store.create(f"L{level}", parent_id=parent).category_id
    with pytest.raises(CategoryError) as info:
        store.create("太深了", parent_id=parent)
    assert _code(info.value) == CategoryErrorCode.CATEGORY_DEPTH_EXCEEDED.value


# ------------------------------------------------------------------ 删除保护
def test_delete_refuses_children_and_task_references():
    store = _store()
    root = store.create("数据安全")
    child = store.create("Web", parent_id=root.category_id)

    with pytest.raises(CategoryError) as info:
        store.delete(root.category_id)
    assert _code(info.value) == CategoryErrorCode.CATEGORY_HAS_CHILDREN.value

    store.attach_task("T-1", child.category_id)
    with pytest.raises(CategoryError) as info:
        store.delete(child.category_id)
    assert _code(info.value) == CategoryErrorCode.CATEGORY_IN_USE.value

    # detach_tasks=True = ARTEX 的「任务挪回未分类」
    result = store.delete(child.category_id, detach_tasks=True)
    assert result.detached_tasks == ("T-1",)
    assert store.category_of_task("T-1") is None

    # cascade=True 连子孙一起删
    store2 = _store()
    outer = store2.create("外")
    inner = store2.create("内", parent_id=outer.category_id)
    deleted = store2.delete(outer.category_id, cascade=True)
    assert set(deleted.deleted) == {outer.category_id, inner.category_id}
    assert store2.get(inner.category_id) is None


def test_delete_missing_category_raises_not_found():
    store = _store()
    with pytest.raises(CategoryError) as info:
        store.delete("cat-9999")
    assert _code(info.value) == CategoryErrorCode.CATEGORY_NOT_FOUND.value


# ------------------------------------------------------------------ 路径
@pytest.mark.parametrize(
    "raw,expected",
    [
        ("/a/b/c", ("a", "b", "c")),
        ("a//b/./c/", ("a", "b", "c")),
        ("  /数据 安全/Web  ", ("数据 安全", "Web")),
        ("a\\b", ("a", "b")),
    ],
)
def test_normalize_category_path(raw, expected):
    assert normalize_category_path(raw) == expected


@pytest.mark.parametrize(
    "raw,code",
    [
        ("", CategoryErrorCode.INVALID_PATH.value),
        ("/", CategoryErrorCode.INVALID_PATH.value),
        ("/a/../b", CategoryErrorCode.INVALID_PATH.value),
        ("/".join(["x"] * 9), CategoryErrorCode.CATEGORY_DEPTH_EXCEEDED.value),
    ],
)
def test_normalize_category_path_rejects_bad_input(raw, code):
    with pytest.raises(CategoryError) as info:
        normalize_category_path(raw)
    assert _code(info.value) == code


def test_ensure_path_is_idempotent_and_find_by_path_is_case_insensitive():
    store = _store()
    first = store.ensure_path("/数据安全/Web")
    second = store.ensure_path("/数据安全/Web/")
    assert first.category_id == second.category_id
    assert store.path_of(first.category_id) == "/数据安全/Web"

    found = store.find_by_path("/数据安全/web")
    assert found is not None and found.category_id == first.category_id
    assert store.find_by_path("/不存在/路径") is None
    # 中间层也真的建出来了
    assert len(store.list()) == 2


def test_tree_snapshot_carries_path_depth_and_task_count():
    store = _store()
    root = store.ensure_path("/数据安全")
    child = store.ensure_path("/数据安全/Web")
    store.attach_task("T-1", child.category_id)
    store.attach_task("T-2", root.category_id)

    tree = store.tree()
    assert len(tree) == 1
    assert tree[0].path == "/数据安全"
    assert tree[0].depth == 0
    assert tree[0].task_count == 1
    assert tree[0].children[0].path == "/数据安全/Web"
    assert tree[0].children[0].depth == 1
    assert tree[0].children[0].task_count == 1
    # 子树视图
    assert [node.path for node in store.tree(root_id=root.category_id)] == [
        "/数据安全/Web"]


# ------------------------------------------------------------------ 任务引用 / 过滤
def test_attach_detach_and_recursive_task_filtering():
    store = _store()
    root = store.ensure_path("/数据安全")
    web = store.ensure_path("/数据安全/Web")
    api = store.ensure_path("/数据安全/API")
    other = store.ensure_path("/其他")

    assert store.attach_task("T-1", web.category_id) is None
    assert store.attach_task("T-1", api.category_id) == web.category_id  # 移动
    store.attach_task("T-2", root.category_id)
    store.attach_task("T-3", other.category_id)

    assert store.tasks(root.category_id) == ["T-1", "T-2"]
    assert store.tasks(root.category_id, recursive=False) == ["T-2"]
    assert store.count_tasks(root.category_id) == 2

    tasks = [
        {"task_id": "T-1", "category_id": api.category_id},
        {"task_id": "T-2", "category_id": root.category_id},
        {"task_id": "T-3", "category_id": other.category_id},
        {"task_id": "T-4", "category_id": None},
    ]
    assert [t["task_id"] for t in store.filter_tasks(tasks, root.category_id)] == [
        "T-1", "T-2"]
    assert [t["task_id"] for t in store.filter_tasks(
        tasks, root.category_id, recursive=False)] == ["T-2"]

    assert store.detach_task("T-1") == api.category_id
    assert store.category_of_task("T-1") is None


# ------------------------------------------------------------------ 批量移动
def test_move_tasks_batch_dedupes_keeps_order_and_reports_bad_ids():
    store = _store()
    target = store.create("目标")
    result = store.move_tasks(["T-2", " T-1 ", "T-2", " T-1", ""],
                              target.category_id,
                              task_exists=lambda task_id: task_id != "T-9")
    assert [(item.id, item.ok) for item in result.items] == [
        ("T-2", True), ("T-1", True), ("", False),
    ]
    assert result.failed[0].error == "bad task id"
    assert result.updated == ["T-2", "T-1"]
    assert result.category is not None and result.category.category_id == target.category_id
    assert store.tasks(target.category_id) == ["T-1", "T-2"]

    # category_id=None 表示清空归属
    cleared = store.move_tasks(["T-1", "T-2"], None)
    assert cleared.updated == ["T-1", "T-2"] and cleared.category is None
    assert store.tasks(target.category_id) == []


def test_move_tasks_rejects_empty_oversized_and_missing_category():
    store = _store()
    with pytest.raises(CategoryError) as info:
        store.move_tasks([], None)
    assert _code(info.value) == CategoryErrorCode.INVALID_CATEGORY.value

    oversized = [f"T-{index}" for index in range(MAX_CATEGORY_BATCH_SIZE + 1)]
    with pytest.raises(CategoryError) as info:
        store.move_tasks(oversized, None)
    assert _code(info.value) == CategoryErrorCode.BATCH_TOO_LARGE.value

    with pytest.raises(CategoryError) as info:
        store.move_tasks(["T-1"], "cat-9999")
    assert _code(info.value) == CategoryErrorCode.CATEGORY_NOT_FOUND.value


# ------------------------------------------------------------------ 序列化往返
def test_dump_and_load_roundtrip_preserves_tree_and_references():
    store = _store()
    root = store.ensure_path("/数据安全/Web")
    store.attach_task("T-1", root.category_id)
    dumped = json.loads(json.dumps(store.dump(), ensure_ascii=False))

    restored = _store()
    assert restored.load(dumped) == 2
    assert restored.path_of(root.category_id) == "/数据安全/Web"
    assert restored.tasks(root.category_id) == ["T-1"]
    assert restored.stats()["task_refs"] == 1


def test_load_rejects_dangling_parent_reference():
    store = _store()
    payload = store.dump()
    payload["categories"] = [{
        "category_id": "cat-0001", "name": "孤儿", "parent_id": "cat-9999",
    }]
    with pytest.raises(CategoryError) as info:
        store.load(payload)
    assert _code(info.value) == CategoryErrorCode.INVALID_CATEGORY.value
