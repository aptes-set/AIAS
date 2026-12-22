"""P4-1 任务级沙箱测试（ADR-007）。

不依赖特权内核：bwrap 参数、任务目录映射、API 契约、客户端选择逻辑都能在 ai 容器里测。
真正"装包 + 跨任务隔离"的集成验证在 ``tests/manual_task_sandbox.py``（对 runner 跑）。
"""
from __future__ import annotations

import asyncio
import os

import pytest

from app.sandbox import profiles
from app.sandbox.bwrap import build_argv, find_bwrap, sandbox_env
from app.sandbox.client import RunnerClient, execute_code, set_runner_client
from app.sandbox.manager import TaskSandboxManager, _safe_id
from app.sandbox.snapshots import SnapshotError, SnapshotStore


def _store(tmp_path, keep: int = 5) -> tuple[SnapshotStore, "object", "object"]:
    task = tmp_path / "task"
    work = task / "workdir"
    upper = task / "upper"
    merged = task / "merged"
    for path in (work, upper, merged):
        path.mkdir(parents=True)
    return SnapshotStore(task, work, upper, merged, keep=keep), work, upper


# --------------------------------------------------------------------------- 快照/回滚（P4-2）


def test_snapshot_work_roundtrip(tmp_path):
    store, work, _upper = _store(tmp_path)
    (work / "a.txt").write_text("v1", encoding="utf-8")
    meta = store.create("work", "pre-exec")
    assert meta.id.startswith("snap-")
    assert meta.bytes > 0
    assert store.get(meta.id) is not None

    (work / "a.txt").write_text("v2", encoding="utf-8")
    (work / "b.txt").write_text("new", encoding="utf-8")
    result = store.restore(meta.id)
    assert result["restored"] is True
    assert "work" in result["layers"]
    assert (work / "a.txt").read_text(encoding="utf-8") == "v1"
    assert not (work / "b.txt").exists()


def test_snapshot_restore_latest(tmp_path):
    store, work, _upper = _store(tmp_path)
    (work / "a.txt").write_text("one", encoding="utf-8")
    store.create("work")
    (work / "a.txt").write_text("two", encoding="utf-8")
    second = store.create("work")
    (work / "a.txt").write_text("three", encoding="utf-8")
    result = store.restore("latest")
    assert result["snapshot_id"] == second.id
    assert (work / "a.txt").read_text(encoding="utf-8") == "two"


def test_snapshot_root_roundtrip(tmp_path):
    store, _work, upper = _store(tmp_path)
    etc = upper / "etc"
    etc.mkdir()
    (etc / "marker").write_text("v1", encoding="utf-8")
    meta = store.create("root")
    (etc / "marker").write_text("v2", encoding="utf-8")
    store.restore(meta.id)
    assert (etc / "marker").read_text(encoding="utf-8") == "v1"


def test_snapshot_prune_keeps_last(tmp_path):
    store, work, _upper = _store(tmp_path, keep=2)
    (work / "a.txt").write_text("0", encoding="utf-8")
    ids = [store.create("work").id for _ in range(3)]
    metas = store.list()
    assert len(metas) == 2
    assert {m.id for m in metas} == set(ids[-2:])
    assert store.get(ids[0]) is None


def test_snapshot_rejects_bad_scope_and_missing(tmp_path):
    store, _work, _upper = _store(tmp_path)
    with pytest.raises(SnapshotError):
        store.create("everything")
    with pytest.raises(SnapshotError):
        store.restore("snap-does-not-exist")
    with pytest.raises(SnapshotError):
        store.delete("../../etc")


def test_snapshot_delete(tmp_path):
    store, work, _upper = _store(tmp_path)
    (work / "a.txt").write_text("x", encoding="utf-8")
    meta = store.create("work")
    assert store.delete(meta.id) is True
    assert store.get(meta.id) is None
    assert store.delete(meta.id) is False


# --------------------------------------------------------------------------- profiles


def test_profile_defaults():
    prof = profiles.resolve_profile(None)
    assert prof.name == "standard"
    assert prof.network is False
    assert prof.timeout_s == 120


def test_profile_unknown_falls_back_to_standard():
    assert profiles.resolve_profile("no-such-profile").name == "standard"


def test_profile_overrides():
    prof = profiles.resolve_profile("deep", timeout_s=42)
    assert prof.timeout_s == 42
    assert prof.name == "deep"
    assert prof.network is True


# --------------------------------------------------------------------------- 目录映射


def test_safe_id_blocks_path_traversal():
    for raw in ("../../etc/passwd", "..", ".", "a/b/../c", "C:\\windows\\system32"):
        sid = _safe_id(raw)
        assert "/" not in sid and "\\" not in sid
        assert sid not in (".", "..")
        assert _safe_id("/var/lib/sentinel/tasks") != sid


def test_safe_id_distinguishes_collisions():
    assert _safe_id("a/b") != _safe_id("a_b")
    assert _safe_id("task-1") == _safe_id("task-1")


def test_safe_id_is_stable_and_bounded():
    sid = _safe_id("x" * 500)
    assert len(sid) <= 60
    assert sid == _safe_id("x" * 500)


# --------------------------------------------------------------------------- bwrap argv


def _argv(network: bool = False) -> list[str]:
    return build_argv(
        rootfs="/var/lib/sentinel/tasks/t/merged",
        workdir="/var/lib/sentinel/tasks/t/workdir",
        cmd=["python3", "-u", "/work/.sx/x.py"],
        bwrap="/usr/bin/bwrap",
        network=network,
    )


def test_argv_isolation_flags():
    argv = _argv()
    for flag in ("--die-with-parent", "--unshare-pid", "--unshare-uts",
                 "--unshare-ipc", "--clearenv"):
        assert flag in argv
    # userns 是沙箱的边界：沙箱内 root 只在这个映射里有效
    assert "--unshare-user" in argv
    assert argv[argv.index("--uid") + 1] == "0"
    # apt 降权在 userns 里不可用，改用 APT_CONFIG 关掉（见 sandbox_env）
    assert sandbox_env({})["APT_CONFIG"] == "/work/.sx/apt.conf"
    # 默认断网
    assert "--unshare-net" not in argv
    # 任务卷必须被遮住，否则能读到别的任务的 upper
    idx = argv.index("/var/lib/sentinel/tasks")
    assert argv[idx - 1] == "--tmpfs"
    # 工作区绑 + 进入
    assert argv.count("--bind") == 2
    assert argv[argv.index("--chdir") + 1] == "/work"
    assert argv[-3:] == ["python3", "-u", "/work/.sx/x.py"]
    # overlay lower 看不到 Docker 的 /etc/resolv.conf，必须显式绑回去
    if os.path.exists("/etc/resolv.conf"):
        idx = argv.index("/etc/resolv.conf")
        assert argv[idx - 1] == "--ro-bind"
    # 离线资产目录存在时只读挂入（P5 用；不存在则不加）
    if os.path.isdir("/artifacts"):
        idx = argv.index("/artifacts")
        assert argv[idx - 1] == "--ro-bind"


def test_argv_network_optin_removes_netns():
    argv = _argv(network=True)
    assert "--unshare-net" not in argv


def test_argv_clearenv_before_setenv():
    argv = _argv()
    assert argv.index("--clearenv") < argv.index("--setenv")


def test_argv_env_has_no_secrets():
    env = sandbox_env({})
    for leaked in ("OPENAI_API_KEY", "DEEPSEEK_API_KEY", "MYSQL_PASSWORD",
                   "REDIS_PASSWORD", "INTERNAL_API_TOKEN", "JWT_SECRET"):
        assert leaked not in env
    assert env["HOME"] == "/work"
    assert env["PATH"].startswith("/work/.local/bin")


def test_sandbox_env_filters_bad_values():
    env = sandbox_env({"GOOD": "1", "BAD": None, "NUL": "a\x00b"})
    assert env["GOOD"] == "1"
    assert "BAD" not in env
    assert "NUL" not in env


# --------------------------------------------------------------------------- manager


def test_manager_without_bwrap_is_fail_closed(tmp_path):
    mgr = TaskSandboxManager(root=tmp_path, bwrap=None)
    result = asyncio.run(mgr.exec(task_id="t1", code="print(1)"))
    assert result["unavailable"] is True
    assert "bubblewrap" in result["error"]


def test_manager_rejects_bad_input(tmp_path, monkeypatch):
    mgr = TaskSandboxManager(root=tmp_path, bwrap="/bin/true")
    bad_lang = asyncio.run(mgr.exec(task_id="t1", language="ruby", code="puts 1"))
    assert "unsupported language" in bad_lang["error"]
    empty = asyncio.run(mgr.exec(task_id="t1", code="   "))
    assert "empty code" in empty["error"]
    huge = asyncio.run(mgr.exec(task_id="t1", code="x" * 100_001))
    assert "too large" in huge["error"]


def test_manager_info_and_destroy_unknown(tmp_path):
    mgr = TaskSandboxManager(root=tmp_path, bwrap="/bin/true")
    info = asyncio.run(mgr.info("nope"))
    assert info["exists"] is False
    destroyed = asyncio.run(mgr.destroy("nope"))
    assert destroyed["destroyed"] is False
    assert destroyed["reason"] == "not found"


def test_manager_health_reports_root(tmp_path):
    mgr = TaskSandboxManager(root=tmp_path, bwrap=find_bwrap() or "/bin/true")
    health = mgr.health()
    assert health["sandbox"] == "bwrap"
    assert health["root_writable"] is True
    assert health["max_tasks"] >= 1


# --------------------------------------------------------------------------- runner API


class _FakeManager:
    def __init__(self) -> None:
        self.count = 0
        self.destroyed: list[str] = []

    def ensure_root(self) -> None:
        pass

    async def sweep(self, force_oldest: bool = False) -> int:
        return 0

    async def shutdown(self) -> None:
        pass

    def health(self) -> dict:
        return {"ok": True, "sandbox": "bwrap", "tasks": 0}

    async def exec(self, **kwargs) -> dict:
        return {"exit_code": 0, "stdout": "ok", "task_id": kwargs.get("task_id", ""),
                "sandbox": "bwrap", "network": kwargs.get("network", False)}

    async def list_tasks(self) -> list[dict]:
        return []

    async def info(self, task_id: str) -> dict:
        return {"exists": False, "task_id": task_id}

    async def reset(self, task_id: str) -> dict:
        self.destroyed.append(task_id)
        return {"destroyed": True, "task_id": task_id, "reset": True}

    async def destroy(self, task_id: str) -> dict:
        self.destroyed.append(task_id)
        return {"destroyed": True, "task_id": task_id}

    async def snapshot(self, task_id: str, scope: str = "work", label: str = "") -> dict:
        return {"task_id": task_id, "snapshot": {"id": "snap-1", "scope": scope,
                                                 "label": label, "created_at": 0.0, "bytes": 1}}

    async def list_snapshots(self, task_id: str) -> dict:
        return {"task_id": task_id, "snapshots": [{"id": "snap-1"}], "count": 1}

    async def restore(self, task_id: str, snapshot_id: str = "latest",
                      scope: str | None = None) -> dict:
        return {"task_id": task_id, "restored": True, "snapshot_id": snapshot_id,
                "layers": ["work"]}

    async def delete_snapshot(self, task_id: str, snapshot_id: str) -> dict:
        return {"task_id": task_id, "deleted": True, "snapshot_id": snapshot_id}

    async def http_request(self, **kwargs) -> dict:
        return {"status": 200, "body": "ok", "task_id": kwargs.get("task_id", ""),
                "sandbox_http": True}


def _api_client(monkeypatch, token="test-token"):
    from fastapi.testclient import TestClient

    from app.sandbox.runner_api import create_app

    monkeypatch.setenv("INTERNAL_API_TOKEN", token)
    monkeypatch.delenv("SANDBOX_RUNNER_TOKEN", raising=False)
    app = create_app(manager=_FakeManager())
    return TestClient(app)


def test_runner_api_requires_token(monkeypatch):
    with _api_client(monkeypatch) as client:
        assert client.get("/v1/health").status_code == 401
        assert client.get("/v1/health", headers={"X-Internal-Token": "wrong"}).status_code == 401
        ok = client.get("/v1/health", headers={"X-Internal-Token": "test-token"})
        assert ok.status_code == 200
        assert ok.json()["sandbox"] == "bwrap"


def test_runner_api_exec_and_destroy(monkeypatch):
    with _api_client(monkeypatch) as client:
        headers = {"X-Internal-Token": "test-token"}
        body = {"task_id": "t1", "language": "python", "code": "print(1)"}
        resp = client.post("/v1/exec", json=body, headers=headers)
        assert resp.status_code == 200
        assert resp.json()["task_id"] == "t1"
        # 缺 code 时 422（Pydantic 校验，不会静默跑空脚本）
        assert client.post("/v1/exec", json={"task_id": "t1"}, headers=headers).status_code == 422
        assert client.delete("/v1/tasks/t1", headers=headers).status_code == 200
        assert client.get("/v1/tasks", headers=headers).json()["count"] == 0


def test_runner_api_http_in_sandbox(monkeypatch):
    with _api_client(monkeypatch) as client:
        headers = {"X-Internal-Token": "test-token"}
        resp = client.post("/v1/http", json={
            "task_id": "t1", "method": "GET", "url": "http://x.example/",
        }, headers=headers)
        assert resp.status_code == 200
        assert resp.json()["status"] == 200
        assert resp.json()["sandbox_http"] is True


def test_runner_api_snapshot_routes(monkeypatch):
    with _api_client(monkeypatch) as client:
        headers = {"X-Internal-Token": "test-token"}
        created = client.post("/v1/tasks/t1/snapshots",
                              json={"scope": "work", "label": "pre"}, headers=headers)
        assert created.status_code == 200
        assert created.json()["snapshot"]["id"] == "snap-1"
        listed = client.get("/v1/tasks/t1/snapshots", headers=headers)
        assert listed.json()["count"] == 1
        restored = client.post("/v1/tasks/t1/restore",
                               json={"snapshot_id": "snap-1", "scope": "work"}, headers=headers)
        assert restored.json()["restored"] is True
        deleted = client.delete("/v1/tasks/t1/snapshots/snap-1", headers=headers)
        assert deleted.json()["deleted"] is True
        # 未带 token 一律 401
        assert client.get("/v1/tasks/t1/snapshots").status_code == 401


# --------------------------------------------------------------------------- client 选择


def test_execute_code_process_backend_allows_network(monkeypatch):
    monkeypatch.setenv("SANDBOX_BACKEND", "process")
    result = asyncio.run(execute_code(task_id="t1", code="print(1)", network=True))
    assert "error" not in result
    assert result["exit_code"] == 0
    assert "1" in result["stdout"]


def test_execute_code_process_backend_blocks_snapshot(monkeypatch):
    monkeypatch.setenv("SANDBOX_BACKEND", "process")
    result = asyncio.run(execute_code(task_id="t1", code="print(1)", snapshot_before="work"))
    assert "snapshot_before" in result["error"]


def test_manager_snapshot_missing_task(tmp_path):
    mgr = TaskSandboxManager(root=tmp_path / "root", bwrap="/bin/true")
    result = asyncio.run(mgr.snapshot("nope"))
    assert "not found" in result["error"]
    info = asyncio.run(mgr.info("nope"))
    assert info["exists"] is False


# --------------------------------------------------------------------------- 资源配额（P4-5）


def test_profile_limit_values():
    from app.sandbox import profiles

    std = profiles.PROFILES["standard"]
    values = TaskSandboxManager.limit_values(std)
    assert values["cpu_seconds"] == std.cpu_seconds
    assert values["memory_bytes"] == std.memory_mb * 1024 * 1024
    assert values["core_bytes"] == 0
    deep = profiles.PROFILES["deep"]
    assert TaskSandboxManager.limit_values(deep)["memory_bytes"] > values["memory_bytes"]


def test_quota_status():
    from app.sandbox import profiles

    std = profiles.PROFILES["standard"]
    limit = std.disk_mb * 1024 * 1024
    assert TaskSandboxManager.quota_status(std, limit) is None
    over = TaskSandboxManager.quota_status(std, limit + 10 * 1024 * 1024)
    assert over is not None
    assert over["resource"] == "disk"
    assert over["limit_mb"] == std.disk_mb
    assert over["used_mb"] > std.disk_mb


def test_classify_failure():
    assert TaskSandboxManager.classify_failure(-9, "") == "cpu"
    assert TaskSandboxManager.classify_failure(137, "") == "cpu"
    assert TaskSandboxManager.classify_failure(1, "MemoryError: boom") == "memory"
    assert TaskSandboxManager.classify_failure(1, "Cannot allocate memory") == "memory"
    assert TaskSandboxManager.classify_failure(1, "syntax error") is None
    assert TaskSandboxManager.classify_failure(0, "") is None


def test_execute_code_runner_backend(monkeypatch):
    class _Stub(RunnerClient):
        async def exec(self, **kwargs):
            return {"exit_code": 0, "stdout": "runner-ok", "task_id": kwargs["task_id"]}

    monkeypatch.setenv("SANDBOX_BACKEND", "runner")
    set_runner_client(_Stub(base_url="http://stub", token="x"))
    try:
        result = asyncio.run(execute_code(task_id="t9", code="print(1)"))
        assert result["stdout"] == "runner-ok"
        assert result["task_id"] == "t9"
    finally:
        set_runner_client(None)


def test_runner_client_reports_unavailable(monkeypatch):
    client = RunnerClient(base_url="http://127.0.0.1:9", token="x", http_timeout=0.2)
    result = asyncio.run(client.exec(task_id="t1", code="print(1)", timeout=1))
    assert result["unavailable"] is True
    assert "unavailable" in result["error"]


def test_runner_client_unauthorized(monkeypatch):
    """401 必须变成可读错误，且提示 token 配置问题。"""
    import httpx

    class _Resp:
        status_code = 401
        text = "unauthorized"

        def json(self):
            return {}

    class _Client:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def request(self, *a, **kw):
            return _Resp()

    monkeypatch.setattr(httpx, "AsyncClient", _Client)
    client = RunnerClient(base_url="http://stub", token="x")
    result = asyncio.run(client.health())
    assert result["status"] == 401
    assert "INTERNAL_API_TOKEN" in result["error"]


# --------------------------------------------------------------------------- 内核接线


def test_execute_tool_passes_task_id_to_runner(monkeypatch):
    """execute_code 的 ToolSpec 必须把内核 task_id 传给执行后端（任务环境复用靠它）。"""
    import app.sandbox.client as client_mod
    from app.agent.executor import execute_tool

    seen: dict = {}

    async def fake_execute_code(**kwargs):
        seen.update(kwargs)
        return {"exit_code": 0, "stdout": "ok"}

    monkeypatch.setattr(client_mod, "execute_code", fake_execute_code)
    result = asyncio.run(execute_tool("execute_code", {"language": "bash", "code": "echo hi"},
                                      user_id=7, task_id="task-abc"))
    assert result["exit_code"] == 0
    assert seen["task_id"] == "task-abc"
    assert seen["language"] == "bash"
