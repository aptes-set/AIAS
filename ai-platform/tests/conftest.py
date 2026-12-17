"""pytest 全局夹具：测试环境关闭内网鉴权，避免 100+ 用例被 401。

生产环境由 compose 注入 ``AI_REQUIRE_INTERNAL_TOKEN=1`` 开启；
测试进程在导入 app 前显式置 0（个别用例再用 monkeypatch 打开验证中间件本身）。
"""

import os

os.environ["AI_REQUIRE_INTERNAL_TOKEN"] = "0"
os.environ.setdefault("CVE_DB_PATH", os.path.join("data", "cve.db"))
# 单测里的 aiohttp/httpx 本地 fixture 是“内网目标”；生产默认 0（fail-closed）
os.environ.setdefault("ALLOW_INTERNAL_TARGETS", "1")
# P4-1：单测不依赖外部 runner（它要特权内核 + 独立容器），强制走 process 后端；
# 任务沙箱的集成验证见 tests/manual_task_sandbox.py（对运行中的 runner 跑）。
# 注意用赋值而非 setdefault：compose 里 SANDBOX_BACKEND=runner，测试必须自洽。
os.environ["SANDBOX_BACKEND"] = "process"
# P4-3：内核 egress 策略默认打开（compose），单测里关闭以保持既有工具用例可离线；
# 策略本身的用例在 tests/test_egress.py 里显式打开。
os.environ["KERNEL_EGRESS_ENABLED"] = "0"
# P1：生产 compose 默认打开范围/审批/预算；单测必须显式关闭，避免依赖生产开关。
# 需要验证策略的用例自行 monkeypatch 打开。
os.environ["KERNEL_SCOPE_ENABLED"] = "0"
os.environ["KERNEL_APPROVAL_ENABLED"] = "0"
os.environ["KERNEL_BUDGET_ENABLED"] = "0"
# 测试运行的共享资产图持久层必须彼此隔离，且不写入真实 data/ 目录。
# 每个 pytest 会话用独立临时 SQLite；生产默认路径见 app/runtime/asset_ledger.py。
import tempfile as _tempfile  # noqa: E402

_asset_ledger_test_path = os.path.join(
    _tempfile.gettempdir(), f"aias_asset_ledger_test_{os.getpid()}.sqlite3")
try:
    if os.path.exists(_asset_ledger_test_path):
        os.unlink(_asset_ledger_test_path)
except OSError:
    pass
os.environ["AIAS_ASSET_LEDGER_DB"] = _asset_ledger_test_path

# 探索图快照持久层同样必须测试隔离：每个 pytest 会话一个独立临时 SQLite，
# 不写入真实 data/ 目录。生产默认路径见 app/runtime/exploration_store.py。
_exploration_test_path = os.path.join(
    _tempfile.gettempdir(), f"aias_exploration_graphs_test_{os.getpid()}.sqlite3")
try:
    if os.path.exists(_exploration_test_path):
        os.unlink(_exploration_test_path)
except OSError:
    pass
os.environ["AIAS_EXPLORATION_DB"] = _exploration_test_path

# AI-native session transcripts must also be isolated and never write data/.
_agent_session_test_path = os.path.join(
    _tempfile.gettempdir(), f"aias_agent_sessions_test_{os.getpid()}.sqlite3")
try:
    if os.path.exists(_agent_session_test_path):
        os.unlink(_agent_session_test_path)
except OSError:
    pass
os.environ["AIAS_AGENT_SESSION_DB"] = _agent_session_test_path

# ---------------------------------------------------------------------------
# 归档目录不进收集（2026-12-09 复审补）
#
# `pytest.ini` 里的 `norecursedirs = archive` 只在**宿主**生效：ai 容器只把
# app/scripts/tests/data/knowledge 挂进去，/app/pytest.ini 根本不存在。
# 结果：容器内跑全量会把 tests/archive/** 一起收集（+92 items），其中
# tests/archive/test_cp4_api.py 直接 collection error —— 门禁看起来"红得莫名其妙"。
# 在 conftest 里声明 collect_ignore 与运行位置无关，宿主/容器一致。
# ---------------------------------------------------------------------------
collect_ignore = ["archive"]
collect_ignore_glob = ["archive/*"]



# ---------------------------------------------------------------------------
# 并发互斥（2026-12-09 复审加）
#
# 事故：G-04（全量 pytest）与另一个 pytest 会话同时跑时，13 条依赖真靶场/本地端口的
# 用例集体失败（test_bench_p6 / test_ctf_api / test_authz_tools / test_web3_ics_tools），
# 单独复跑全部 PASS。原因是这些用例共享固定端口的本地 lab 与临时目录。
# 结论：全量门禁必须串行。这里用文件锁把同一容器里的多个 pytest 会话排队，
# 而不是靠"记得别并发"。
#
# 副作用：单个会话内不受影响；锁等待超时（默认 1800s）会让后来者失败，
# 提示"另一个 pytest 会话在跑"，比随机 13 条红的误导小得多。
# ---------------------------------------------------------------------------
import os as _os  # noqa: E402
import pathlib  # noqa: E402
import time as _time  # noqa: E402

import pytest  # noqa: E402

try:  # POSIX（容器内）
    import fcntl as _fcntl
except ImportError:  # Windows（宿主直接跑 pytest）
    _fcntl = None
try:
    import msvcrt as _msvcrt
except ImportError:
    _msvcrt = None

_LOCK_PATH = pathlib.Path(_os.getenv("AIAS_PYTEST_LOCK", "/tmp/aias_pytest.lock"))
_LOCK_WAIT = float(_os.getenv("AIAS_PYTEST_LOCK_WAIT", "1800"))


def _try_lock(handle) -> bool:
    if _fcntl is not None:
        try:
            _fcntl.flock(handle.fileno(), _fcntl.LOCK_EX | _fcntl.LOCK_NB)
            return True
        except OSError:
            return False
    if _msvcrt is not None:
        try:
            handle.seek(0)
            _msvcrt.locking(handle.fileno(), _msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            return False
    return True  # 没有可用锁机制：退化为不锁（不要因此让全量测试红）


def _unlock(handle) -> None:
    try:
        if _fcntl is not None:
            _fcntl.flock(handle.fileno(), _fcntl.LOCK_UN)
        elif _msvcrt is not None:
            handle.seek(0)
            _msvcrt.locking(handle.fileno(), _msvcrt.LK_UNLCK, 1)
    except OSError:
        pass


@pytest.fixture(scope="session", autouse=True)
def _serialize_pytest_sessions():
    """同一时刻只允许一个 pytest 会话（共享 lab 端口/临时目录）。"""
    try:
        _LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
        handle = open(_LOCK_PATH, "w+")
    except OSError:
        yield  # 锁不可用（权限/路径）时不阻塞测试
        return
    acquired = False
    try:
        deadline = _time.time() + _LOCK_WAIT
        while True:
            if _try_lock(handle):
                acquired = True
                break
            if _time.time() > deadline:
                pytest.fail(f"另一个 pytest 会话持有 {_LOCK_PATH} 超过 {_LOCK_WAIT:.0f}s；"
                            "全量测试必须串行（见 conftest 注释）")
            _time.sleep(2.0)
        handle.seek(0)
        handle.truncate()
        handle.write(str(_os.getpid()))
        handle.flush()
        yield
    finally:
        if acquired:
            _unlock(handle)
        handle.close()


@pytest.fixture(autouse=True)
def _default_public_tenant_actor():
    """P14：单测默认以**显式** public 身份运行检索。

    背景：``get_actor()`` 不再隐式兜底成 public（无身份必须 fail-closed），
    而 100+ 既有用例/内部服务直接在进程内调检索，没有 HTTP 头来源。
    这里统一显式声明 public，等价于产品里 ``app.tenant.default_actor_scope()``
    的内部默认路径；需要验证"无 actor 被拒"的用例自行 ``acting_as(None)``。
    """
    from app.kb.governance import RetrievalActor, acting_as

    with acting_as(RetrievalActor(tenant="public", user_id="", roles=())):
        yield


@pytest.fixture(autouse=True)
def _isolate_exploration_store(tmp_path, monkeypatch):
    """每个用例独立探索图快照库：旧用例反复用任务名 t1 新建 runtime，不能互相串图。

    会话级 ``AIAS_EXPLORATION_DB`` 已指向临时文件；这里在用例级换成更窄的
    ``tmp_path`` 文件并重置进程单例（用例结束后同样重置，避免连接/状态泄漏）。
    需要验证“重启后恢复”的用例在同一用例内新建 runtime 即可共享同一份存储。
    """
    from app.runtime import exploration_store

    monkeypatch.setenv("AIAS_EXPLORATION_DB",
                       str(tmp_path / "exploration_graphs.sqlite3"))
    exploration_store.reset_exploration_store()
    try:
        yield
    finally:
        exploration_store.reset_exploration_store()


@pytest.fixture(autouse=True)
def _isolate_agent_session_store(tmp_path, monkeypatch):
    """Each test gets its own real SQLite session transcript."""
    from app.runtime import agent_session

    monkeypatch.setenv("AIAS_AGENT_SESSION_DB", str(tmp_path / "agent_sessions.sqlite3"))
    agent_session.reset_session_store()
    try:
        yield
    finally:
        agent_session.reset_session_store()
