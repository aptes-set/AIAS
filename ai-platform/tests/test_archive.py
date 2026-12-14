"""S8-04 归档验收测试：零丢失往返 / 包内清单 / 路径穿越 / 坏包 / 换装回滚 /
staging 续做 / 批量拓扑序 / 双存储一致 / SQLite 跨重开 / 自动归档接线。

测试原则（决定了这些用例值不值得信）：

1. **真的读写真实任务存储**。任务不是手搓的 JSON 字典，而是用生产代码
   ``TaskRegistry.create_task / append_event / flush_all`` 落出来的
   ``data/agent_tasks/{task_id}.json``；导入写回后**逐字段比对原始 JSON**。
2. **破坏性断言看字节，不看返回值**。坏包不许动现有数据、回滚后原目录不变，
   都靠「整目录文件指纹」对比，而不是「函数没抛异常」。
3. **错误码是契约**。每个负例都断言 ``ArchiveError.code`` 的具体字符串，
   避免「随便抛了个异常」就算通过。
4. **两个 store 跑同一套用例**（memory / sqlite 参数化）；行为分叉会立刻红。
5. **没有 sleep**。所有时间戳都由注入时钟或显式 ``now`` 给出。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import sys
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.archive import (  # noqa: E402
    ArchiveError,
    ArchiveService,
    ArchiveState,
    MemoryArchiveStore,
    PackageStage,
    SQLiteArchiveStore,
    auto_archive_task,
    list_stages,
    read_package,
    resume_stage,
    sanitize_relative_path,
    topo_order,
)
from app.archive.archive_models import (  # noqa: E402
    ERR_CASE_CONFLICT,
    ERR_CHECKSUM,
    ERR_FORMAT,
    ERR_MISSING_MANIFEST,
    ERR_NOT_FOUND,
    ERR_PATH_UNSAFE,
    ERR_QUOTA,
    ERR_RESERVED_NAME,
    ERR_TASK_NOT_FOUND,
    ERR_TOO_LARGE,
    ERR_ZIP_CORRUPT,
)
from app.agent.task_registry import TaskRegistry  # noqa: E402


@pytest.fixture(autouse=True)
def _clean_archive_env(monkeypatch):
    """归档路径必须由测试决定，不能被宿主环境变量偷偷改道。"""
    for name in ("AIAS_ARCHIVE_DIR", "AIAS_ARCHIVE_DB", "AIAS_ARCHIVE_TASKS_DIR"):
        monkeypatch.delenv(name, raising=False)


# =========================================================== 夹具


class Env:
    """一个隔离的「数据目录 + 归档目录」沙盒，内含**真实** TaskRegistry。"""

    def __init__(self, tmp_path: Path) -> None:
        self.tmp = tmp_path
        self.tasks = tmp_path / "agent_tasks"
        self.tasks.mkdir(parents=True, exist_ok=True)
        self.archives = tmp_path / "archives"
        self.archive_root = self.archives / "tasks"
        self.registry = TaskRegistry(str(self.tasks))

    # ---------------------------------------------------------------- 任务

    def make_task(self, *, events: int = 2, state: str = "done",
                  report: str = "扫描完成") -> str:
        """用生产代码造一个真实任务，并确保它已落盘。"""
        task = self.registry.create_task(user_id=7, url="http://lab.local/admin",
                                         hint="查未授权", mode="auto")
        for index in range(events):
            self.registry.append_event(task.task_id, {
                "type": "tool_result", "name": f"tool{index}",
                "result": {"status": 200, "label": f"step{index}", "body": f"r{index}"},
            })
        self.registry.append_event(task.task_id, {
            "type": "tree",
            "tree": {"root": {"id": "n1", "children": [{"id": "n2"}, {"id": "n3"}]}},
        })
        task.state = state
        task.report = report
        task.report_id = f"rid-{task.task_id[:6]}"
        task.report_kind = "final"
        asyncio.run(self.registry.flush_all())
        return task.task_id

    def read_json(self, task_id: str) -> dict:
        path = self.tasks / f"{task_id}.json"
        return json.loads(path.read_text(encoding="utf-8"))

    def task_file(self, task_id: str) -> Path:
        return self.tasks / f"{task_id}.json"

    def drop_task(self, task_id: str) -> None:
        """模拟「任务已经被删掉」：只删磁盘文件与内存表，不走 delete()。

        走 ``registry.delete()`` 会触发自动归档，凭空多出第二个包，
        往返用例要的是「同一个包恢复同一个任务」。
        """
        self.registry._tasks.pop(task_id, None)  # noqa: SLF001 - 测试夹具
        self.task_file(task_id).unlink(missing_ok=True)

    # ---------------------------------------------------------------- 服务

    def service(self, store_kind: str = "memory", **kwargs) -> ArchiveService:
        if store_kind == "memory":
            store = MemoryArchiveStore()
        elif store_kind == "sqlite":
            store = SQLiteArchiveStore(str(self.archives / "archive_index.db"))
        else:  # pragma: no cover - 参数写错要立刻炸
            raise AssertionError(f"unknown store kind {store_kind!r}")
        return ArchiveService(store, tasks_dir=self.tasks,
                              archive_root=self.archive_root, **kwargs)

    @property
    def staging_root(self) -> Path:
        return self.archive_root / ".staging"

    # ---------------------------------------------------------------- 指纹

    def fingerprint(self, root: Path | None = None) -> dict[str, str]:
        """目录指纹：相对路径 → sha256。用来断言「字节没变」。"""
        base = root or self.tasks
        out: dict[str, str] = {}
        for path in sorted(base.rglob("*")):
            if path.is_file():
                rel = str(path.relative_to(base)).replace("\\", "/")
                out[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
        return out


@pytest.fixture()
def env(tmp_path: Path) -> Env:
    return Env(tmp_path)


STORES = ["memory", "sqlite"]


# =========================================================== 1. 零丢失往返


@pytest.mark.parametrize("store_kind", STORES)
def test_export_delete_import_roundtrip_zero_loss(env: Env, store_kind: str) -> None:
    """导出→删任务→导入：任务字段、事件条数、tree 必须逐个相等。"""
    service = env.service(store_kind)
    task_id = env.make_task(events=3)
    before = env.read_json(task_id)
    assert len(before["events"]) == 4  # 3 个 tool_result + 1 个 tree 事件

    record = service.export_task(task_id, label="往返")
    assert record.state is ArchiveState.READY
    assert record.event_count == len(before["events"])
    assert Path(record.package_path).is_file()
    assert record.package_sha256 and len(record.package_sha256) == 64

    env.drop_task(task_id)
    assert not env.task_file(task_id).exists()

    result = service.import_package(record.package_path, conflict="rename",
                                    task_id=task_id)
    assert result.action == "imported"
    assert result.task_id == task_id

    after = env.read_json(task_id)
    assert after == before, "导入后的任务 JSON 与导出前不相等（字段丢失）"
    assert len(after["events"]) == len(before["events"])
    assert after["tree"] == before["tree"]
    assert after["report"] == before["report"]
    assert after["events_flushed"] == before["events_flushed"]

    # 索引行同步更新为 restored，且能查到
    rows = service.list_archives()
    assert [row.archive_id for row in rows] == [record.archive_id]
    assert rows[0].state is ArchiveState.RESTORED
    assert rows[0].restored_at > 0


@pytest.mark.parametrize("store_kind", STORES)
def test_reexport_after_import_is_identical(env: Env, store_kind: str) -> None:
    """再导一次必须得到同样的成员字节：证明「导回去的文件没被改写」。"""
    service = env.service(store_kind)
    task_id = env.make_task(events=2)
    first = service.export_task(task_id)
    env.drop_task(task_id)
    service.import_package(first.package_path, conflict="overwrite", task_id=task_id)
    second = service.export_task(task_id)

    one = read_package(first.package_path)
    two = read_package(second.package_path)
    assert one.task == two.task
    assert one.events == two.events
    assert one.tree == two.tree
    assert ([entry.path for entry in one.manifest.entries]
            == [entry.path for entry in two.manifest.entries])
    for entry in one.manifest.entries:
        assert (one.manifest.entry_for(entry.path).sha256
                == two.manifest.entry_for(entry.path).sha256)


# =========================================================== 2. 包内文件清单


def test_package_member_list_and_manifest(env: Env) -> None:
    """包内成员固定：manifest/task/events/tree + logs/*.log，清单与成员一一对应。"""
    service = env.service("memory")
    task_id = env.make_task(events=2)
    record = service.export_task(task_id)

    with zipfile.ZipFile(record.package_path) as archive:
        names = set(archive.namelist())
        raw_manifest = archive.read("manifest.json")
        task_bytes = archive.read("task.json")
        events_bytes = archive.read("events.jsonl")

    assert {"manifest.json", "task.json", "events.jsonl", "tree.json"} <= names
    log_members = {name for name in names if name.startswith("logs/")}
    assert log_members, "没有 logs/*.log：日志重放没落盘"
    assert all(name.endswith(".log") for name in log_members)
    assert "logs/tools.log" in log_members  # tool_result 事件归到 tools 类别

    manifest = json.loads(raw_manifest)
    declared = {entry["path"] for entry in manifest["entries"]}
    assert declared == names - {"manifest.json"}, "清单与包内成员不一致"
    assert manifest["format_version"] == 1
    assert manifest["task_id"] == task_id
    assert manifest["event_count"] == 3  # 2 个 tool_result + 1 个 tree 事件

    # events.jsonl 一行一条、末尾有换行
    lines = events_bytes.decode("utf-8").splitlines()
    assert len(lines) == 3
    assert events_bytes.endswith(b"\n")
    assert all(json.loads(line)["type"] for line in lines)

    # task.json 与真实存储的文件内容等价（键值相等）
    assert json.loads(task_bytes) == env.read_json(task_id)

    # 时间线按事件序列重放：全局序号连续贯穿所有类别文件（跨文件靠序号对齐）
    assert "logs/tree.log" in log_members
    with zipfile.ZipFile(record.package_path) as archive:
        all_log_text = "".join(archive.read(name).decode("utf-8")
                               for name in sorted(log_members))
    assert "0001" in all_log_text and "0003" in all_log_text


# =========================================================== 3. 路径穿越


@pytest.mark.parametrize("bad_path,expected", [
    ("../x", ERR_PATH_UNSAFE),
    ("../../etc/passwd", ERR_PATH_UNSAFE),
    ("a/../../b", ERR_PATH_UNSAFE),
    ("..\\..\\windows\\system32", ERR_PATH_UNSAFE),
    ("C:\\Windows\\win.ini", ERR_PATH_UNSAFE),
    ("C:../x", ERR_PATH_UNSAFE),
    ("/abs/path", ERR_PATH_UNSAFE),
    ("//server/share/x", ERR_PATH_UNSAFE),
    ("CON", ERR_RESERVED_NAME),
    ("logs/aux.txt", ERR_RESERVED_NAME),
    # 整串首尾空格会被 strip 掉（"a/b " 等于合法路径 "a/b"），真正的危险是
    # **段内/段尾**空格与点：NTFS 会静默裁掉它们，导致两个条目变成同一个文件。
    ("a/b /c", ERR_RESERVED_NAME),
    ("a/b./c", ERR_RESERVED_NAME),
])
def test_path_traversal_and_reserved_names_rejected(bad_path: str,
                                                    expected: str) -> None:
    """净化函数必须拒绝穿越、绝对路径、驱动器号、保留名与结尾点/空格。"""
    with pytest.raises(ArchiveError) as excinfo:
        sanitize_relative_path(bad_path)
    assert excinfo.value.code == expected


def test_sanitize_accepts_normal_relative_paths() -> None:
    """合法路径要放行（并且把 ``.`` 与重复斜杠折叠掉，不误伤）。"""
    assert sanitize_relative_path("logs/tools.log") == "logs/tools.log"
    assert sanitize_relative_path("./logs//agent.log") == "logs/agent.log"
    assert sanitize_relative_path("a/b/c.json") == "a/b/c.json"


def test_malicious_zip_member_rejected_before_anything_is_written(env: Env) -> None:
    """带 ``../escape.txt`` 成员的包在**读包阶段**就被拒，目录外不能出现文件。"""
    evil = env.tmp / "evil.zip"
    with zipfile.ZipFile(evil, "w") as archive:
        archive.writestr("manifest.json", b"{}")
        archive.writestr("../escape.txt", b"pwned")
    outside = env.tmp / "escape.txt"
    with pytest.raises(ArchiveError) as excinfo:
        read_package(evil)
    assert excinfo.value.code == ERR_PATH_UNSAFE
    assert not outside.exists()

    service = env.service("memory")
    with pytest.raises(ArchiveError) as excinfo:
        service.import_package(evil)
    assert excinfo.value.code == ERR_PATH_UNSAFE


def test_case_conflicting_members_rejected(env: Env) -> None:
    """``Task.json`` 与 ``task.json`` 同时存在：Windows 上会互相覆盖，必须拒绝。"""
    clash = env.tmp / "case.zip"
    with zipfile.ZipFile(clash, "w") as archive:
        archive.writestr("Task.json", b"{}")
        archive.writestr("task.json", b"{}")
    with pytest.raises(ArchiveError) as excinfo:
        read_package(clash)
    assert excinfo.value.code == ERR_CASE_CONFLICT


# =========================================================== 4. 坏包


def _rebuild_package(source: Path, target: Path, *,
                     mutate: dict[str, bytes] | None = None,
                     drop: set[str] | None = None) -> Path:
    """按原包内容重建一个变体包（用于造坏包）。"""
    drop = drop or set()
    mutate = mutate or {}
    with zipfile.ZipFile(source) as src, zipfile.ZipFile(target, "w") as dst:
        for info in src.infolist():
            if info.filename in drop:
                continue
            data = mutate.get(info.filename, src.read(info.filename))
            dst.writestr(info, data)
    return target


@pytest.mark.parametrize("case,expected", [
    ("missing_manifest", ERR_MISSING_MANIFEST),
    ("member_sha", ERR_CHECKSUM),
    ("corrupt_zip", ERR_ZIP_CORRUPT),
    ("format_version", ERR_FORMAT),
])
def test_bad_package_reports_code_and_touches_nothing(env: Env, case: str,
                                                      expected: str) -> None:
    """四类坏包各自给出明确错误码，且任务目录字节不变。"""
    service = env.service("memory")
    task_id = env.make_task(events=2)
    good = service.export_task(task_id)
    before = env.fingerprint()

    broken = env.tmp / f"{case}.zip"
    if case == "missing_manifest":
        _rebuild_package(Path(good.package_path), broken, drop={"manifest.json"})
    elif case == "member_sha":
        assert read_package(good.package_path).task  # 原包本身是好的
        tampered = json.dumps({"task_id": task_id, "tampered": True}).encode("utf-8")
        _rebuild_package(Path(good.package_path), broken,
                         mutate={"task.json": tampered})
    elif case == "corrupt_zip":
        broken.write_bytes(b"PK\x03\x04 this is not a zip file at all")
    else:  # format_version
        with zipfile.ZipFile(good.package_path) as archive:
            manifest = json.loads(archive.read("manifest.json"))
        manifest["format_version"] = 99
        _rebuild_package(Path(good.package_path), broken,
                         mutate={"manifest.json": json.dumps(manifest).encode("utf-8")})

    with pytest.raises(ArchiveError) as excinfo:
        service.import_package(broken)
    assert excinfo.value.code == expected, excinfo.value.message
    assert env.fingerprint() == before, "坏包导入改动了现有任务数据"

    # 索引行也不能被坏包污染
    assert [row.archive_id for row in service.list_archives()] == [good.archive_id]


def test_whole_package_sha_mismatch_detected(env: Env) -> None:
    """整包 sha 不符（包被替换）必须拒绝——这是恢复时的第一道闸。"""
    service = env.service("memory")
    task_id = env.make_task()
    record = service.export_task(task_id)
    with pytest.raises(ArchiveError) as excinfo:
        service.import_package(record.package_path, expected_sha256="0" * 64)
    assert excinfo.value.code == ERR_CHECKSUM


def test_export_unknown_task_returns_typed_error(env: Env) -> None:
    """任务不存在是 404 语义，不是 500。"""
    service = env.service("memory")
    with pytest.raises(ArchiveError) as excinfo:
        service.export_task("deadbeefdeadbeef")
    assert excinfo.value.code == ERR_TASK_NOT_FOUND
    assert excinfo.value.http_status == 404


# =========================================================== 5. 换装回滚


def test_stage_rollback_restores_original_bytes(env: Env) -> None:
    """两阶段换装中途失败 → 回滚后原目录**字节级**不变。"""
    task_id = env.make_task(events=1)
    original_bytes = env.task_file(task_id).read_bytes()
    before = env.fingerprint()

    stage = PackageStage(env.staging_root, "rollback-case-1")
    stage.prepare(meta={"kind": "test"})
    stage.plan(env.tasks, {
        f"{task_id}.json": b'{"task_id": "half-written"}',
        "brand-new.json": b'{"task_id": "brand-new"}',
    })
    # 只应用任务文件那一条，然后「崩」：此时目录里一半新一半旧
    move = next(item for item in stage.moves
                if item.target.endswith(f"{task_id}.json"))
    os.replace(move.staged, move.target)
    assert env.task_file(task_id).read_bytes() != original_bytes

    stage.rollback()

    assert env.task_file(task_id).read_bytes() == original_bytes
    assert not (env.tasks / "brand-new.json").exists()
    assert env.fingerprint() == before
    assert not stage.dir.exists(), "回滚后暂存目录应被清掉"


def test_service_import_failure_leaves_directory_untouched(env: Env) -> None:
    """服务层导入失败（换装阶段抛错）同样不留下任何改动。"""
    service = env.service("memory")
    task_id = env.make_task(events=1)
    record = service.export_task(task_id)
    before = env.fingerprint()

    def _boom(*args, **kwargs):
        raise OSError("模拟换装阶段磁盘故障")

    original_apply = PackageStage.apply
    try:
        PackageStage.apply = _boom  # type: ignore[assignment]
        with pytest.raises(OSError):
            service.import_package(record.package_path, conflict="overwrite",
                                   task_id=task_id)
    finally:
        PackageStage.apply = original_apply  # type: ignore[assignment]

    assert env.fingerprint() == before
    assert service.list_archives()[0].state is ArchiveState.READY


# =========================================================== 6. staging 续做


def test_staging_leftover_can_resume(env: Env) -> None:
    """进程被强杀留下 half-done stage：journal 能认出来，并能续做完成。"""
    task_id = env.make_task(events=1)
    stage = PackageStage(env.staging_root, "resume-case-1")
    stage.prepare(meta={"kind": "import"})
    stage.plan(env.tasks, {
        f"{task_id}.json": b'{"task_id": "resumed"}',
        "second.json": b'{"task_id": "second"}',
    })
    first = next(item for item in stage.moves
                 if item.target.endswith(f"{task_id}.json"))
    os.replace(first.staged, first.target)  # 只完成一半

    states = {item["stage_id"]: item for item in list_stages(env.staging_root)}
    assert states["resume-case-1"]["state"] == "partial"
    assert states["resume-case-1"]["applied"] == 1
    assert states["resume-case-1"]["moves"] == 2

    outcome = resume_stage(env.staging_root, "resume-case-1")
    assert outcome["action"] == "resumed"
    assert outcome["applied"] == 1  # 只补做剩下的那条
    assert env.task_file(task_id).read_bytes() == b'{"task_id": "resumed"}'
    assert (env.tasks / "second.json").read_bytes() == b'{"task_id": "second"}'
    assert list_stages(env.staging_root) == [], "提交后暂存目录必须清干净"


def test_service_recover_cleans_staging_leftovers(env: Env) -> None:
    """``service.recover()`` 收拾残骸：半成品回滚、已装完的清理。"""
    service = env.service("memory")
    task_id = env.make_task(events=1)
    before = env.fingerprint()

    partial = PackageStage(env.staging_root, "recover-partial")
    partial.prepare()
    partial.plan(env.tasks, {
        f"{task_id}.json": b'{"task_id": "partial"}',
        "partial-extra.json": b'{"x": 1}',
    })
    move = next(item for item in partial.moves
                if item.target.endswith(f"{task_id}.json"))
    os.replace(move.staged, move.target)  # 2 条里只做 1 条 → partial

    done = PackageStage(env.staging_root, "recover-done")
    done.prepare()
    done.plan(env.tasks, {"done.json": b'{"ok": 1}'})
    done.apply()  # 全部完成 → completed

    summary = service.recover()
    assert "recover-partial" in summary["stages"]["rolled_back"]
    assert "recover-done" in summary["stages"]["completed"]
    assert env.fingerprint() == {
        **before,
        "done.json": hashlib.sha256(b'{"ok": 1}').hexdigest(),
    }
    assert not (env.tasks / "partial-extra.json").exists()


# =========================================================== 7. 批量拓扑排序


def test_topo_order_directions() -> None:
    """恢复：源在前；归档/删除：派生在前。环则退化成输入顺序。"""
    deps = {"A": ["B"], "B": ["C"]}
    assert topo_order(["A", "B", "C"], deps, restore=True) == ["C", "B", "A"]
    assert topo_order(["A", "B", "C"], deps, restore=False) == ["A", "B", "C"]
    cycle = {"A": ["B"], "B": ["A"]}
    assert sorted(topo_order(["A", "B"], cycle, restore=True)) == ["A", "B"]


def test_restore_many_restores_dependency_first(env: Env) -> None:
    """A 依赖 B：批量恢复必须先装 B（否则 A 指向不存在的父任务）。"""
    service = env.service("memory")
    task_b = env.make_task(events=1, report="B 的报告")
    record_b = service.export_task(task_b, label="源任务")
    task_a = env.make_task(events=1, report="A 的报告")
    record_a = service.export_task(task_a, label="派生任务",
                                   source_task_ids=[task_b])
    assert record_a.source_task_ids == [task_b]

    env.drop_task(task_a)
    env.drop_task(task_b)

    results = service.restore_many([record_a.archive_id, record_b.archive_id])
    ordered = [item.task_id for item in results]
    assert ordered == [task_b, task_a], f"恢复顺序错了：{ordered}"
    assert all(item.ok for item in results)
    assert env.task_file(task_b).exists() and env.task_file(task_a).exists()


def test_archive_many_records_per_item_failure(env: Env) -> None:
    """批量导出一半失败：成功的照常写包，失败的逐条记账。"""
    service = env.service("memory")
    task_id = env.make_task(events=1)
    items = service.archive_many([task_id, "ffffffffffffffff"])
    assert [item.ok for item in items] == [True, False]
    assert items[1].code == ERR_TASK_NOT_FOUND
    assert len(list(env.archive_root.glob("task-*.zip"))) == 1


# =========================================================== 8. 双存储一致 + 跨重开


@pytest.mark.parametrize("store_kind", STORES)
def test_store_semantics_are_identical(env: Env, store_kind: str) -> None:
    """同一套操作在两个 store 上得到同样的行、同样的顺序、同样的统计。"""
    service = env.service(store_kind)
    first = service.export_task(env.make_task(events=1), label="一")
    second = service.export_task(env.make_task(events=2), label="二")

    rows = service.list_archives()
    assert [row.archive_id for row in rows] == [second.archive_id, first.archive_id]
    assert [row.label for row in rows] == ["二", "一"]
    assert service.store.get(first.archive_id).event_count == 2
    assert service.store.stats()["total"] == 2

    service.delete_archive(first.archive_id)
    assert [row.archive_id for row in service.list_archives()] == [second.archive_id]
    assert service.store.stats()["total"] == 1
    assert service.store.get("nonexistent1") is None


def test_sqlite_store_survives_reopen(env: Env) -> None:
    """SQLite 跨重开仍能 list（内存版做不到，这正是索引要落库的原因）。"""
    db_path = env.archives / "reopen.db"
    task_id = env.make_task(events=1)
    store = SQLiteArchiveStore(str(db_path))
    service = ArchiveService(store, tasks_dir=env.tasks,
                             archive_root=env.archive_root)
    record = service.export_task(task_id, label="跨重开")
    store.close()

    reopened = SQLiteArchiveStore(str(db_path))
    service2 = ArchiveService(reopened, tasks_dir=env.tasks,
                              archive_root=env.archive_root)
    rows = service2.list_archives()
    assert [row.archive_id for row in rows] == [record.archive_id]
    assert rows[0].package_sha256 == record.package_sha256
    assert rows[0].state is ArchiveState.READY
    assert service2.get_archive(record.archive_id)["integrity"]["ok"] is True
    reopened.close()


# =========================================================== 9. 破坏性负例


def test_delete_unknown_archive_is_not_found(env: Env) -> None:
    service = env.service("memory")
    with pytest.raises(ArchiveError) as excinfo:
        service.delete_archive("nosucharchive1")
    assert excinfo.value.code == ERR_NOT_FOUND


def test_import_skip_leaves_file_untouched(env: Env) -> None:
    """``skip``：同名任务存在时整体跳过，原文件字节不变。"""
    service = env.service("memory")
    task_id = env.make_task(events=1)
    record = service.export_task(task_id)
    before = env.fingerprint()
    result = service.import_package(record.package_path, conflict="skip")
    assert result.action == "skipped"
    assert env.fingerprint() == before


def test_import_rename_creates_new_id_and_patches_task_id(env: Env) -> None:
    """``rename``：新任务 ID 必须同时写进 JSON，否则 registry 会按旧 ID 再建一份。"""
    service = env.service("memory")
    task_id = env.make_task(events=1)
    record = service.export_task(task_id)
    before = env.fingerprint()

    result = service.import_package(record.package_path, conflict="rename")
    assert result.action == "imported"
    assert result.task_id == f"{task_id}-r1"
    assert result.renamed_from == task_id
    assert env.fingerprint()[f"{task_id}.json"] == before[f"{task_id}.json"]
    renamed = env.read_json(result.task_id)
    assert renamed["task_id"] == result.task_id
    assert renamed["events"] == env.read_json(task_id)["events"]


def test_quota_exceeded_blocks_export_before_writing(env: Env) -> None:
    """配额压到 1 字节：导出被拒，且磁盘上一个包都不留。"""
    service = env.service("memory", quota_bytes=1, max_archives=10)
    task_id = env.make_task(events=1)
    with pytest.raises(ArchiveError) as excinfo:
        service.export_task(task_id)
    assert excinfo.value.code in (ERR_QUOTA, ERR_TOO_LARGE)
    assert list(env.archive_root.glob("task-*.zip")) == []


def test_max_archives_exceeded(env: Env) -> None:
    service = env.service("memory", max_archives=1)
    service.export_task(env.make_task(events=1))
    with pytest.raises(ArchiveError) as excinfo:
        service.export_task(env.make_task(events=1))
    assert excinfo.value.code == ERR_QUOTA


def test_package_size_limit_enforced_and_cleaned_up(env: Env) -> None:
    """单包上限压到 64 字节：导出被拒，``.partial`` 与正式包都不留残留。"""
    service = env.service("memory", max_package_bytes=64)
    task_id = env.make_task(events=1)
    with pytest.raises(ArchiveError) as excinfo:
        service.export_task(task_id)
    assert excinfo.value.code == ERR_TOO_LARGE
    assert list(env.archive_root.glob("*.zip")) == []
    assert list(env.archive_root.glob("*.partial")) == []


def test_restore_after_delete_is_not_found(env: Env) -> None:
    """删掉的归档再也恢复不了（索引行都没了，不是等文件找不到才发现）。"""
    service = env.service("memory")
    task_id = env.make_task(events=1)
    record = service.export_task(task_id)
    service.delete_archive(record.archive_id)
    with pytest.raises(ArchiveError) as excinfo:
        service.restore_archive(record.archive_id)
    assert excinfo.value.code == ERR_NOT_FOUND


def test_delete_removes_package_and_row(env: Env) -> None:
    service = env.service("memory")
    task_id = env.make_task(events=1)
    record = service.export_task(task_id)
    assert Path(record.package_path).exists()
    service.delete_archive(record.archive_id)
    assert not Path(record.package_path).exists()
    assert list(env.archive_root.glob("*.deleting-*")) == []
    assert service.list_archives() == []


# =========================================================== 10. 自动归档接线


def test_task_registry_delete_archives_task(tmp_path: Path) -> None:
    """``TaskRegistry.delete()`` 删除前自动归档：真的写出 zip + 索引行。"""
    root = tmp_path / "wire"
    tasks = root / "agent_tasks"
    tasks.mkdir(parents=True, exist_ok=True)
    registry = TaskRegistry(str(tasks))
    task = registry.create_task(user_id=9, url="http://lab.local/x",
                                hint="接线验证", mode="auto")
    registry.append_event(task.task_id, {"type": "tool_result", "name": "http",
                                         "result": {"status": 200}})
    asyncio.run(registry.flush_all())

    assert registry.delete(task.task_id) is True
    assert not (tasks / f"{task.task_id}.json").exists()

    packages = list((root / "archives" / "tasks").glob("task-*.zip"))
    assert len(packages) == 1, f"删除没有写出归档包：{packages}"
    store = SQLiteArchiveStore(str(root / "archives" / "archive_index.db"))
    rows = store.list_archives()
    assert len(rows) == 1
    assert rows[0].task_id == task.task_id
    assert rows[0].state is ArchiveState.READY
    assert read_package(packages[0]).task_id == task.task_id
    store.close()


def test_task_registry_delete_survives_archive_failure(tmp_path: Path,
                                                       monkeypatch) -> None:
    """归档失败必须 fail-open：删除照常成功。"""
    tasks = tmp_path / "tasks"
    registry = TaskRegistry(str(tasks))
    task = registry.create_task(user_id=1, url="http://lab.local/y",
                                hint="fail-open", mode="auto")
    asyncio.run(registry.flush_all())

    import app.archive.archive_service as service_module

    def _boom(*args, **kwargs):
        raise RuntimeError("模拟归档故障")

    monkeypatch.setattr(service_module, "auto_archive_task", _boom)
    assert registry.delete(task.task_id) is True
    assert not (tasks / f"{task.task_id}.json").exists()
    assert list((tmp_path / "archives").glob("**/*.zip")) == []


def test_auto_archive_task_fail_open_on_bad_input(tmp_path: Path) -> None:
    """``auto_archive_task`` 自身对坏输入返回 ``None``，不抛。"""
    assert auto_archive_task({"task_id": "../evil"}, tasks_dir=tmp_path) is None
    assert auto_archive_task("nosuchtask", tasks_dir=tmp_path) is None


# =========================================================== 11. HTTP 入口


def _app_with_archive(archive_api, service):
    """把 router 挂到一个独立 app 上（main.py 不在本工单可改范围内）。"""
    from fastapi import FastAPI

    archive_api.configure(service=service)
    app = FastAPI()
    app.include_router(archive_api.router)
    return app


def test_router_end_to_end(env: Env) -> None:
    """路由真的穿过服务层：导出/列表/详情/恢复/删除 全链路 + 错误码映射。"""
    from fastapi.testclient import TestClient

    from app.routers import archive_api

    service = env.service("memory")
    client = TestClient(_app_with_archive(archive_api, service))
    task_id = env.make_task(events=2)

    exported = client.post("/archive/export", json={"task_id": task_id,
                                                    "label": "http"})
    assert exported.status_code == 200, exported.text
    archive_id = exported.json()["archive"]["archive_id"]

    listed = client.get("/archive/list")
    assert listed.status_code == 200
    assert listed.json()["count"] == 1

    detail = client.get(f"/archive/{archive_id}")
    assert detail.status_code == 200
    assert detail.json()["archive"]["integrity"]["ok"] is True

    env.drop_task(task_id)
    restored = client.post("/archive/restore", json={"archive_id": archive_id,
                                                     "conflict": "overwrite"})
    assert restored.status_code == 200, restored.text
    assert env.task_file(task_id).exists()

    deleted = client.delete(f"/archive/{archive_id}")
    assert deleted.status_code == 200
    assert client.get(f"/archive/{archive_id}").status_code == 404

    # 包不存在 → 404 + 错误码；冲突策略非法 → 422
    bad = client.post("/archive/import",
                      json={"package_path": str(env.tmp / "nope.zip")})
    assert bad.status_code == 404
    assert bad.json()["detail"]["code"] == ERR_NOT_FOUND
    wrong_conflict = client.post("/archive/restore",
                                 json={"archive_id": archive_id,
                                       "conflict": "nonsense"})
    assert wrong_conflict.status_code == 422
