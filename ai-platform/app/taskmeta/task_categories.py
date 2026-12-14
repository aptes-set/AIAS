"""任务分类（TaskCategory）：父子树 + 删除保护 + 路径归一化 + 按分类过滤任务。

ARTEX 的分类是**扁平标签**（``db/task_categories.go``：name/nkey/task_count，
删除分类靠 ``ON DELETE SET NULL`` 把任务挪回未分类）。AIAS 的卡片要的是树，
所以这里保留 ARTEX 的语义内核，再把「树」这件事补上：

  * 名称折叠空白 + 小写 ``nkey`` 做同级唯一键（``"数据 安全"`` 与 ``"数据   安全"`` 同名）；
  * 名称 ≤ 80 字符（对齐 ``MaxTaskCategoryNameRunes``）；
  * 有子分类 → CATEGORY_HAS_CHILDREN；有任务引用 → CATEGORY_IN_USE。
    ARTEX 允许直接删并清空任务归属，这里默认拒绝（删除是破坏性操作，要先显式
    ``cascade`` / ``detach_tasks``），两个开关合起来就是 ARTEX 的原行为；
  * 环路拒绝：不能把节点挂到自己的子孙下面，也不能挂到自己下面
    （ARTEX 扁平没有这个问题，树必须自己拦）；
  * 路径归一化：``/数据安全/Web`` → ``("数据安全","Web")``，多余斜杠、``.``、
    ``..``、空段一律处理或拒绝，保证同一个位置只有一种写法；
  * 批量移动任务沿用 ``server/task_control.go`` 的 ``normalizeBatchTaskIDs``：
    去空白、去重、保留调用方顺序，非法 id 也留在返回里（不能静默丢掉）。

和 templates 模块一样，异常与错误码在本模块内自洽，不反向依赖别的 taskmeta 模块。
"""
from __future__ import annotations

import copy
import threading
import time
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Any, Callable, Iterable, Mapping, Sequence

#: 分类名上限（对齐 ARTEX MaxTaskCategoryNameRunes）
MAX_CATEGORY_NAME_RUNES = 80
#: 树的层数上限：一层根 + 7 层子节点。深度超过它说明有人在拿分类当目录树用。
MAX_CATEGORY_DEPTH = 8
#: 一次批量移动任务的上限（对齐 ARTEX MaxTaskCategoryBatchSize）
MAX_CATEGORY_BATCH_SIZE = 100
#: 列表接口单页上限
MAX_CATEGORY_LIST_LIMIT = 500
#: 路径单段数上限
MAX_CATEGORY_PATH_SEGMENTS = 16

_UNSET = object()


# ------------------------------------------------------------------ 错误码
class CategoryErrorCode(str, Enum):
    """分类层错误码。"""

    CATEGORY_NOT_FOUND = "CATEGORY_NOT_FOUND"
    CATEGORY_NAME_CONFLICT = "CATEGORY_NAME_CONFLICT"
    INVALID_CATEGORY = "INVALID_CATEGORY"
    CATEGORY_HAS_CHILDREN = "CATEGORY_HAS_CHILDREN"
    CATEGORY_IN_USE = "CATEGORY_IN_USE"
    CATEGORY_CYCLE = "CATEGORY_CYCLE"
    CATEGORY_DEPTH_EXCEEDED = "CATEGORY_DEPTH_EXCEEDED"
    INVALID_PATH = "INVALID_PATH"
    BATCH_TOO_LARGE = "BATCH_TOO_LARGE"
    TASK_NOT_FOUND = "TASK_NOT_FOUND"


class CategoryError(Exception):
    """分类层唯一异常类型。"""

    def __init__(self, code: CategoryErrorCode | str, detail: str = "") -> None:
        self.code = CategoryErrorCode(code)
        self.detail = str(detail)
        text = f"{self.code.value}: {self.detail}" if self.detail else self.code.value
        super().__init__(text)

    def to_dict(self) -> dict[str, str]:
        return {"code": self.code.value, "detail": self.detail}


# ------------------------------------------------------------------ 名称 / 路径
def normalize_category_name(name: Any) -> str:
    """折叠空白但保留大小写（ARTEX ``normalizeTaskCategoryName``）。"""
    return " ".join(str(name or "").split())


def category_nkey(name: Any) -> str:
    """同级唯一键：折叠后小写。"""
    return normalize_category_name(name).lower()


def _check_name(name: str) -> str:
    if not name:
        raise CategoryError(CategoryErrorCode.INVALID_CATEGORY, "分类名称不能为空")
    if len(name) > MAX_CATEGORY_NAME_RUNES:
        raise CategoryError(
            CategoryErrorCode.INVALID_CATEGORY,
            f"分类名称最多 {MAX_CATEGORY_NAME_RUNES} 个字符",
        )
    return name


def normalize_category_path(raw: Any) -> tuple[str, ...]:
    """把 ``/a//b/./c/`` 归一化成 ``("a","b","c")``。

    规则：
      * 前导斜杠可有可无，出现在中间的空段（连续斜杠）被折叠掉；
      * ``.`` 忽略（等价于「本层」），``..`` 拒绝——路径用于定位，不做相对解析；
      * 每段都走名称校验（非空、≤80 字符），段数 ≤ 16。
    """
    text = str(raw or "").strip()
    if not text:
        raise CategoryError(CategoryErrorCode.INVALID_PATH, "分类路径不能为空")
    segments: list[str] = []
    for piece in text.replace("\\", "/").split("/"):
        piece = piece.strip()
        if not piece or piece == ".":
            continue
        if piece == "..":
            raise CategoryError(CategoryErrorCode.INVALID_PATH,
                                "分类路径不支持 .. 相对段")
        segments.append(_check_name(piece))
    if not segments:
        raise CategoryError(CategoryErrorCode.INVALID_PATH, "分类路径没有有效层级")
    if len(segments) > MAX_CATEGORY_PATH_SEGMENTS:
        raise CategoryError(
            CategoryErrorCode.INVALID_PATH,
            f"分类路径最多 {MAX_CATEGORY_PATH_SEGMENTS} 段",
        )
    if len(segments) > MAX_CATEGORY_DEPTH:
        raise CategoryError(
            CategoryErrorCode.CATEGORY_DEPTH_EXCEEDED,
            f"分类最多 {MAX_CATEGORY_DEPTH} 层",
        )
    return tuple(segments)


def format_category_path(segments: Iterable[str]) -> str:
    """``("a","b")`` → ``"/a/b"``；空 → ``"/"``（根）。"""
    parts = [str(part) for part in segments if str(part)]
    return "/" + "/".join(parts) if parts else "/"


# ------------------------------------------------------------------ 实体
@dataclass
class TaskCategory:
    """一个分类节点。``parent_id=None`` 表示根级。"""

    category_id: str
    name: str
    parent_id: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    created_at: float = 0.0
    updated_at: float = 0.0

    @property
    def nkey(self) -> str:
        return category_nkey(self.name)

    def to_dict(self) -> dict[str, Any]:
        return {
            "category_id": self.category_id,
            "name": self.name,
            "parent_id": self.parent_id,
            "metadata": copy.deepcopy(self.metadata),
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def decode(cls, data: Mapping[str, Any]) -> "TaskCategory":
        if not isinstance(data, Mapping):
            raise CategoryError(CategoryErrorCode.INVALID_CATEGORY, "分类必须是对象")
        category_id = str(data.get("category_id") or "")
        if not category_id:
            raise CategoryError(CategoryErrorCode.INVALID_CATEGORY,
                                "category_id 不能为空")
        metadata = data.get("metadata") or {}
        if not isinstance(metadata, Mapping):
            raise CategoryError(CategoryErrorCode.INVALID_CATEGORY,
                                "metadata 必须是对象")
        return cls(
            category_id=category_id,
            name=_check_name(normalize_category_name(data.get("name"))),
            parent_id=(str(data["parent_id"]) if data.get("parent_id") else None),
            metadata=copy.deepcopy(dict(metadata)),
            created_at=float(data.get("created_at") or 0.0),
            updated_at=float(data.get("updated_at") or 0.0),
        )


@dataclass(frozen=True)
class CategoryNode:
    """树节点（渲染用快照）。``task_count`` 含子孙，便于一眼看出哪里挂着任务。"""

    category_id: str
    name: str
    path: str
    depth: int
    task_count: int
    children: tuple["CategoryNode", ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "category_id": self.category_id,
            "name": self.name,
            "path": self.path,
            "depth": self.depth,
            "task_count": self.task_count,
            "children": [child.to_dict() for child in self.children],
        }


@dataclass(frozen=True)
class BatchItem:
    """批量操作的单条结果（对齐 ARTEX ``batchCategoryItem``）。"""

    id: str
    ok: bool
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"id": self.id, "ok": self.ok}
        if self.error:
            out["error"] = self.error
        return out


@dataclass
class BatchResult:
    """批量移动结果：逐条状态 + 移动后的分类快照。"""

    items: list[BatchItem] = field(default_factory=list)
    category: TaskCategory | None = None
    updated: list[str] = field(default_factory=list)

    @property
    def ok_ids(self) -> list[str]:
        return [item.id for item in self.items if item.ok]

    @property
    def failed(self) -> list[BatchItem]:
        return [item for item in self.items if not item.ok]

    def to_dict(self) -> dict[str, Any]:
        return {
            "items": [item.to_dict() for item in self.items],
            "category": None if self.category is None else self.category.to_dict(),
            "updated": list(self.updated),
        }


@dataclass(frozen=True)
class CategoryDeleteResult:
    """删除结果：删了哪些节点、哪些任务被挪回未分类。"""

    category_id: str
    deleted: tuple[str, ...] = ()
    detached_tasks: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "deleted": list(self.deleted),
            "detached_tasks": list(self.detached_tasks),
        }


# ------------------------------------------------------------------ 仓库
class TaskCategoryStore:
    """线程安全的分类树 + 「任务 → 分类」引用表。

    引用表是删除保护与 ``task_count`` 的唯一来源；它不认识任务本体，
    所以批量移动时可以用 ``task_exists`` 回调让调用方（任务仓库）判定存在性。
    """

    def __init__(self, *, clock: Callable[[], float] | None = None) -> None:
        self._lock = threading.RLock()
        self._items: dict[str, TaskCategory] = {}
        self._tasks: dict[str, set[str]] = {}
        self._seq = 0
        self._clock = clock or time.time

    # ---------------------------------------------------------------- 内部
    def _stamp(self, now: float | None) -> float:
        return float(self._clock() if now is None else now)

    def _next_id(self) -> str:
        self._seq += 1
        return f"cat-{self._seq:04d}"

    def _sibling_conflict(self, name: str, parent_id: str | None,
                          *, skip_id: str | None = None) -> bool:
        key = category_nkey(name)
        for item in self._items.values():
            if item.category_id == skip_id:
                continue
            if item.parent_id == parent_id and item.nkey == key:
                return True
        return False

    def _children_of(self, category_id: str | None) -> list[TaskCategory]:
        rows = [item for item in self._items.values() if item.parent_id == category_id]
        rows.sort(key=lambda item: (item.nkey, item.category_id))
        return rows

    def _subtree(self, category_id: str) -> list[TaskCategory]:
        """先序遍历整棵子树（含自己）。"""
        out: list[TaskCategory] = []
        stack = [category_id]
        while stack:
            current = stack.pop()
            item = self._items.get(current)
            if item is None:
                continue
            out.append(item)
            stack.extend(child.category_id for child in self._children_of(current))
        return out

    def _depth_of(self, category_id: str | None) -> int:
        """1-based 深度：根级分类 = 1，``None`` = 0。"""
        depth = 0
        current = category_id
        guard = 0
        while current:
            item = self._items.get(current)
            if item is None or guard > MAX_CATEGORY_DEPTH + 1:
                break
            depth += 1
            current = item.parent_id
            guard += 1
        return depth

    def _ancestors(self, category_id: str) -> list[TaskCategory]:
        """从根到父的顺序返回祖先（不含自己）。"""
        chain: list[TaskCategory] = []
        item = self._items.get(category_id)
        while item is not None and item.parent_id:
            parent = self._items.get(item.parent_id)
            if parent is None:
                break
            chain.append(parent)
            item = parent
        chain.reverse()
        return chain

    def _refs(self, category_ids: Iterable[str]) -> set[str]:
        out: set[str] = set()
        for category_id in category_ids:
            out.update(self._tasks.get(category_id, ()))
        return out

    def _copy(self, item: TaskCategory) -> TaskCategory:
        return replace(item, metadata=copy.deepcopy(item.metadata))

    # ---------------------------------------------------------------- CRUD
    def create(self, name: Any, *, parent_id: str | None = None,
               metadata: Mapping[str, Any] | None = None,
               now: float | None = None) -> TaskCategory:
        """建分类。父分类必须存在；同级重名 → CATEGORY_NAME_CONFLICT。"""
        clean = _check_name(normalize_category_name(name))
        stamp = self._stamp(now)
        with self._lock:
            if parent_id is not None and parent_id not in self._items:
                raise CategoryError(CategoryErrorCode.CATEGORY_NOT_FOUND,
                                    f"父分类不存在：{parent_id}")
            if self._depth_of(parent_id) + 1 > MAX_CATEGORY_DEPTH:
                raise CategoryError(
                    CategoryErrorCode.CATEGORY_DEPTH_EXCEEDED,
                    f"分类最多 {MAX_CATEGORY_DEPTH} 层",
                )
            if self._sibling_conflict(clean, parent_id):
                raise CategoryError(CategoryErrorCode.CATEGORY_NAME_CONFLICT,
                                    f"同级分类已存在：{clean}")
            category = TaskCategory(
                category_id=self._next_id(),
                name=clean,
                parent_id=parent_id,
                metadata=copy.deepcopy(dict(metadata or {})),
                created_at=stamp,
                updated_at=stamp,
            )
            self._items[category.category_id] = category
            return self._copy(category)

    def get(self, category_id: str) -> TaskCategory | None:
        with self._lock:
            item = self._items.get(str(category_id))
            return None if item is None else self._copy(item)

    def require(self, category_id: str) -> TaskCategory:
        item = self.get(category_id)
        if item is None:
            raise CategoryError(CategoryErrorCode.CATEGORY_NOT_FOUND,
                                f"task category not found: {category_id}")
        return item

    def list(self, *, parent_id: Any = _UNSET, limit: int = 100) -> list[TaskCategory]:
        """列出分类；``parent_id`` 给 None 只列根级，不给则列全部。"""
        with self._lock:
            if parent_id is _UNSET:
                rows = list(self._items.values())
            else:
                rows = self._children_of(parent_id)
            rows.sort(key=lambda item: (item.nkey, item.category_id))
            want = max(0, min(int(limit), MAX_CATEGORY_LIST_LIMIT))
            return [self._copy(item) for item in rows[:want]]

    def path_of(self, category_id: str) -> str:
        """``/数据安全/Web``。根级分类就是 ``/数据安全``。"""
        with self._lock:
            item = self._items.get(str(category_id))
            if item is None:
                raise CategoryError(CategoryErrorCode.CATEGORY_NOT_FOUND,
                                    f"task category not found: {category_id}")
            names = [node.name for node in self._ancestors(category_id)]
            names.append(item.name)
            return format_category_path(names)

    def find_by_path(self, path: Any) -> TaskCategory | None:
        """按归一化路径定位（大小写不敏感，与 ``nkey`` 一致）。找不到返回 None。"""
        segments = normalize_category_path(path)
        with self._lock:
            parent: str | None = None
            found: TaskCategory | None = None
            for segment in segments:
                key = category_nkey(segment)
                found = next(
                    (item for item in self._children_of(parent) if item.nkey == key),
                    None,
                )
                if found is None:
                    return None
                parent = found.category_id
            return None if found is None else self._copy(found)

    def ensure_path(self, path: Any, *,
                    metadata: Mapping[str, Any] | None = None,
                    now: float | None = None) -> TaskCategory:
        """按路径逐级创建（幂等），返回叶子节点。"""
        segments = normalize_category_path(path)
        with self._lock:
            parent: str | None = None
            for index, segment in enumerate(segments):
                key = category_nkey(segment)
                existing = next(
                    (item for item in self._children_of(parent) if item.nkey == key),
                    None,
                )
                if existing is not None:
                    parent = existing.category_id
                    continue
                created = self.create(
                    segment,
                    parent_id=parent,
                    metadata=metadata if index == len(segments) - 1 else None,
                    now=now,
                )
                parent = created.category_id
            assert parent is not None
            return self.require(parent)

    def rename(self, category_id: str, name: Any, *,
               now: float | None = None) -> TaskCategory:
        """改名；同级重名 → CATEGORY_NAME_CONFLICT。"""
        clean = _check_name(normalize_category_name(name))
        stamp = self._stamp(now)
        with self._lock:
            current = self._items.get(str(category_id))
            if current is None:
                raise CategoryError(CategoryErrorCode.CATEGORY_NOT_FOUND,
                                    f"task category not found: {category_id}")
            if self._sibling_conflict(clean, current.parent_id,
                                      skip_id=current.category_id):
                raise CategoryError(CategoryErrorCode.CATEGORY_NAME_CONFLICT,
                                    f"同级分类已存在：{clean}")
            updated = replace(current, name=clean, updated_at=stamp)
            self._items[updated.category_id] = updated
            return self._copy(updated)

    def move(self, category_id: str, new_parent_id: str | None, *,
             now: float | None = None) -> TaskCategory:
        """换父节点：自环 / 挂到子孙下 → CATEGORY_CYCLE；超深 → DEPTH_EXCEEDED。"""
        stamp = self._stamp(now)
        with self._lock:
            current = self._items.get(str(category_id))
            if current is None:
                raise CategoryError(CategoryErrorCode.CATEGORY_NOT_FOUND,
                                    f"task category not found: {category_id}")
            if new_parent_id is not None:
                if new_parent_id not in self._items:
                    raise CategoryError(CategoryErrorCode.CATEGORY_NOT_FOUND,
                                        f"父分类不存在：{new_parent_id}")
                walker: str | None = new_parent_id
                while walker is not None:
                    if walker == current.category_id:
                        raise CategoryError(
                            CategoryErrorCode.CATEGORY_CYCLE,
                            "不能把分类挂到它自己或它的子孙下面",
                        )
                    walker = self._items[walker].parent_id
            # 子树整体抬升：新深度 + 子树相对深度不能越过上限。
            # _depth_of 是 1-based（根级=1），relative 是子孙相对自己的层数（叶子=0）。
            subtree = self._subtree(current.category_id)
            base = self._depth_of(current.category_id) - 1
            relative = max((self._depth_of(item.category_id) - 1 - base
                            for item in subtree), default=0)
            if self._depth_of(new_parent_id) + 1 + relative > MAX_CATEGORY_DEPTH:
                raise CategoryError(
                    CategoryErrorCode.CATEGORY_DEPTH_EXCEEDED,
                    f"移动后超过 {MAX_CATEGORY_DEPTH} 层",
                )
            if self._sibling_conflict(current.name, new_parent_id,
                                      skip_id=current.category_id):
                raise CategoryError(CategoryErrorCode.CATEGORY_NAME_CONFLICT,
                                    f"同级分类已存在：{current.name}")
            updated = replace(current, parent_id=new_parent_id, updated_at=stamp)
            self._items[updated.category_id] = updated
            return self._copy(updated)

    def update(self, category_id: str, patch: Mapping[str, Any], *,
               now: float | None = None) -> TaskCategory:
        """PATCH：只改提供了的 ``name`` / ``parent_id`` / ``metadata``。"""
        raw = dict(patch or {})
        if not raw:
            raise CategoryError(CategoryErrorCode.INVALID_CATEGORY,
                                "没有要修改的字段")
        if "name" in raw:
            self.rename(category_id, raw["name"], now=now)
        if "parent_id" in raw:
            self.move(category_id, raw["parent_id"], now=now)
        if "metadata" in raw:
            metadata = raw["metadata"] or {}
            if not isinstance(metadata, Mapping):
                raise CategoryError(CategoryErrorCode.INVALID_CATEGORY,
                                    "metadata 必须是对象")
            with self._lock:
                current = self._items.get(str(category_id))
                if current is None:
                    raise CategoryError(CategoryErrorCode.CATEGORY_NOT_FOUND,
                                        f"task category not found: {category_id}")
                updated = replace(current, metadata=copy.deepcopy(dict(metadata)),
                                  updated_at=self._stamp(now))
                self._items[updated.category_id] = updated
        return self.require(category_id)

    def delete(self, category_id: str, *, cascade: bool = False,
               detach_tasks: bool = False) -> CategoryDeleteResult:
        """删分类。默认是「有子分类或有任务引用就拒绝」。

        ``cascade=True`` 连子孙一起删；``detach_tasks=True`` 把被删子树上的
        任务挪回未分类（ARTEX 的原行为）。两个开关都开才算「强制删除」。
        """
        with self._lock:
            current = self._items.get(str(category_id))
            if current is None:
                raise CategoryError(CategoryErrorCode.CATEGORY_NOT_FOUND,
                                    f"task category not found: {category_id}")
            children = self._children_of(current.category_id)
            if children and not cascade:
                raise CategoryError(
                    CategoryErrorCode.CATEGORY_HAS_CHILDREN,
                    f"分类下还有 {len(children)} 个子分类，先移动或级联删除",
                )
            subtree = self._subtree(current.category_id)
            refs = self._refs(item.category_id for item in subtree)
            if refs and not detach_tasks:
                raise CategoryError(
                    CategoryErrorCode.CATEGORY_IN_USE,
                    f"分类（含子孙）还被 {len(refs)} 个任务引用",
                )
            for item in subtree:
                self._tasks.pop(item.category_id, None)
                self._items.pop(item.category_id, None)
            return CategoryDeleteResult(
                category_id=current.category_id,
                deleted=tuple(item.category_id for item in subtree),
                detached_tasks=tuple(sorted(refs)),
            )

    # ---------------------------------------------------------------- 任务引用
    def attach_task(self, task_id: str, category_id: str) -> str | None:
        """把任务挂到分类，返回它原来的分类 id（原来没分类返回 None）。"""
        key = str(task_id or "").strip()
        if not key:
            raise CategoryError(CategoryErrorCode.TASK_NOT_FOUND, "任务 id 不能为空")
        with self._lock:
            if category_id not in self._items:
                raise CategoryError(CategoryErrorCode.CATEGORY_NOT_FOUND,
                                    f"task category not found: {category_id}")
            previous: str | None = None
            for cat_id, refs in self._tasks.items():
                if key in refs:
                    previous = cat_id
                    refs.discard(key)
            self._tasks.setdefault(category_id, set()).add(key)
            return previous

    def detach_task(self, task_id: str) -> str | None:
        """摘掉任务的分类归属，返回原分类 id。"""
        key = str(task_id or "").strip()
        with self._lock:
            previous: str | None = None
            for cat_id, refs in self._tasks.items():
                if key in refs:
                    previous = cat_id
                    refs.discard(key)
            return previous

    def category_of_task(self, task_id: str) -> str | None:
        key = str(task_id or "").strip()
        with self._lock:
            for cat_id, refs in self._tasks.items():
                if key in refs:
                    return cat_id
            return None

    def tasks(self, category_id: str, *, recursive: bool = True) -> list[str]:
        """某分类下的任务 id；``recursive`` 含子孙分类。"""
        with self._lock:
            if category_id not in self._items:
                raise CategoryError(CategoryErrorCode.CATEGORY_NOT_FOUND,
                                    f"task category not found: {category_id}")
            ids = {category_id}
            if recursive:
                ids.update(item.category_id for item in self._subtree(category_id))
            return sorted(self._refs(ids))

    def count_tasks(self, category_id: str, *, recursive: bool = True) -> int:
        """``task_count``：递归时包含子孙（给列表/树展示用）。"""
        return len(self.tasks(category_id, recursive=recursive))

    def filter_tasks(self, tasks: Iterable[Mapping[str, Any]], category_id: str,
                     *, recursive: bool = True) -> list[Mapping[str, Any]]:
        """按分类过滤任务列表；任务用 ``category_id`` 字段声明归属。"""
        with self._lock:
            if category_id not in self._items:
                raise CategoryError(CategoryErrorCode.CATEGORY_NOT_FOUND,
                                    f"task category not found: {category_id}")
            wanted = {category_id}
            if recursive:
                wanted.update(item.category_id for item in self._subtree(category_id))
        return [task for task in tasks
                if str(task.get("category_id") or "") in wanted]

    def move_tasks(self, task_ids: Sequence[str], category_id: str | None, *,
                   task_exists: Callable[[str], bool] | None = None) -> BatchResult:
        """批量移动/清空分类归属。逐条报告，先校验再落库（不会半截生效）。"""
        raw = [str(item or "").strip() for item in (task_ids or [])]
        if not raw:
            raise CategoryError(CategoryErrorCode.INVALID_CATEGORY,
                                "task_ids 不能为空")
        seen: set[str] = set()
        ordered: list[str] = []
        for item in raw:
            if item in seen:
                continue
            seen.add(item)
            ordered.append(item)
        if len(ordered) > MAX_CATEGORY_BATCH_SIZE:
            raise CategoryError(CategoryErrorCode.BATCH_TOO_LARGE,
                                f"一次最多移动 {MAX_CATEGORY_BATCH_SIZE} 个任务")
        with self._lock:
            if category_id is not None and category_id not in self._items:
                raise CategoryError(CategoryErrorCode.CATEGORY_NOT_FOUND,
                                    f"task category not found: {category_id}")
            items: list[BatchItem] = []
            updated: list[str] = []
            for task_id in ordered:
                if not task_id:
                    items.append(BatchItem(id="", ok=False, error="bad task id"))
                    continue
                if task_exists is not None and not task_exists(task_id):
                    items.append(BatchItem(id=task_id, ok=False, error="task not found"))
                    continue
                if category_id is None:
                    self.detach_task(task_id)
                else:
                    self.attach_task(task_id, category_id)
                items.append(BatchItem(id=task_id, ok=True))
                updated.append(task_id)
            snapshot = None if category_id is None else self._copy(self._items[category_id])
            return BatchResult(items=items, category=snapshot, updated=updated)

    # ---------------------------------------------------------------- 树 / 统计
    def depth(self, category_id: str) -> int:
        """层数：根级分类 = 1。"""
        self.require(category_id)
        with self._lock:
            return self._depth_of(category_id)

    def ancestors(self, category_id: str) -> list[TaskCategory]:
        with self._lock:
            self.require(category_id)
            return [self._copy(item) for item in self._ancestors(category_id)]

    def subtree_ids(self, category_id: str) -> list[str]:
        with self._lock:
            self.require(category_id)
            return [item.category_id for item in self._subtree(category_id)]

    def tree(self, *, root_id: str | None = None) -> list[CategoryNode]:
        """整棵（或某子树）的分类树快照。"""
        with self._lock:
            if root_id is not None:
                self.require(root_id)

            def build(parent_id: str | None, depth: int) -> list[CategoryNode]:
                out: list[CategoryNode] = []
                for item in self._children_of(parent_id):
                    names = [node.name for node in self._ancestors(item.category_id)]
                    names.append(item.name)
                    out.append(CategoryNode(
                        category_id=item.category_id,
                        name=item.name,
                        path=format_category_path(names),
                        depth=depth,
                        task_count=len(self._refs([item.category_id])),
                        children=tuple(build(item.category_id, depth + 1)),
                    ))
                return out

            return build(root_id, 0)

    def stats(self) -> dict[str, int]:
        with self._lock:
            return {
                "categories": len(self._items),
                "task_refs": sum(len(refs) for refs in self._tasks.values()),
                "roots": len(self._children_of(None)),
                "max_depth": max((self._depth_of(item.category_id)
                                  for item in self._items.values()), default=0),
            }

    def dump(self) -> dict[str, Any]:
        with self._lock:
            return {
                "schema_version": 1,
                "sequence": self._seq,
                "categories": [item.to_dict() for item in self._items.values()],
                "tasks": {cat_id: sorted(refs) for cat_id, refs in self._tasks.items()},
            }

    def load(self, payload: Mapping[str, Any] | None) -> int:
        """覆盖式导入；父子引用必须能闭合，否则整批拒绝。"""
        raw = dict(payload or {})
        rows = raw.get("categories") or []
        if not isinstance(rows, (list, tuple)):
            raise CategoryError(CategoryErrorCode.INVALID_CATEGORY,
                                "categories 必须是数组")
        decoded = [TaskCategory.decode(row) for row in rows]
        ids = {item.category_id for item in decoded}
        if len(ids) != len(decoded):
            raise CategoryError(CategoryErrorCode.INVALID_CATEGORY,
                                "导入数据里分类 id 重复")
        for item in decoded:
            if item.parent_id is not None and item.parent_id not in ids:
                raise CategoryError(CategoryErrorCode.INVALID_CATEGORY,
                                    f"父分类缺失：{item.parent_id}")
        tasks_raw = raw.get("tasks") or {}
        if not isinstance(tasks_raw, Mapping):
            raise CategoryError(CategoryErrorCode.INVALID_CATEGORY,
                                "tasks 必须是对象")
        refs: dict[str, set[str]] = {}
        for cat_id, task_ids in tasks_raw.items():
            if cat_id not in ids:
                raise CategoryError(CategoryErrorCode.INVALID_CATEGORY,
                                    f"引用表里分类缺失：{cat_id}")
            refs[str(cat_id)] = {str(task_id) for task_id in task_ids}
        with self._lock:
            self._items = {item.category_id: item for item in decoded}
            self._tasks = refs
            self._seq = int(raw.get("sequence") or len(decoded))
            return len(decoded)


__all__ = [
    "MAX_CATEGORY_NAME_RUNES",
    "MAX_CATEGORY_DEPTH",
    "MAX_CATEGORY_BATCH_SIZE",
    "MAX_CATEGORY_LIST_LIMIT",
    "MAX_CATEGORY_PATH_SEGMENTS",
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
]
