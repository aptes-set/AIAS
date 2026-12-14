"""A3-02 regression suite: archive dependency fields + restore topology."""
from __future__ import annotations

from app.archive import ArchiveService, MemoryArchiveStore, read_package
from app.archive.archive_service import topo_order


def _service(tmp_path):
    return ArchiveService(
        MemoryArchiveStore(), tasks_dir=tmp_path / "tasks",
        archive_root=tmp_path / "archives", clock=lambda: 1000.0)


def _snapshot(task_id, **extra):
    data = {"task_id": task_id, "state": "done", "events": [], "tree": {}}
    data.update(extra)
    return data


def test_derive_dependencies_from_all_supported_fields():
    deps = ArchiveService.derive_dependencies({
        "source_task_ids": ["B", "B"],
        "parent_task_id": "C",
        "sourceTaskIds": ["D"],
        "derived_from": ["../bad", "E"],
    })
    assert deps == ["B", "D", "C", "E"]  # 字段扫描顺序：source_task_ids → sourceTaskIds → parent → derived_from
    assert ArchiveService.derive_dependencies({}) == []


def test_dependencies_export_to_manifest_and_restore_in_topological_order(tmp_path):
    svc = _service(tmp_path)
    record_b = svc.export_task("B", snapshot=_snapshot("B"))
    record_a = svc.export_task(
        "A", snapshot=_snapshot("A", source_task_ids=["B"], parent_task_id="B"))
    assert record_a.source_task_ids == ["B"]
    content_a = read_package(record_a.package_path)
    assert content_a.manifest.source_task_ids == ["B"]
    assert record_b.source_task_ids == []

    results = svc.restore_many([record_a.archive_id, record_b.archive_id])
    assert [item.task_id for item in results] == ["B", "A"]
    assert all(item.ok for item in results)


def test_topo_order_restore_and_cycle():
    deps = {"A": ["B"], "B": ["C"]}
    assert topo_order(["A", "B", "C"], deps, restore=True) == ["C", "B", "A"]
    cycle = {"A": ["B"], "B": ["A"]}
    assert sorted(topo_order(["A", "B"], cycle, restore=True)) == ["A", "B"]
