"""S0 沙箱线程预算回归测试。

覆盖 `RuntimeError: can't start new thread` 修复的两块关键行为：
  1) 沙箱 worker 按需只加载目标插件（避免全量 import 24 个插件占满地址空间）；
  2) 线程栈预算可显式收窄，且非法/禁用取值不会影响默认行为。

这些用例不依赖外网与容器资源限制，纯本地可复现。
"""
import sys
import textwrap

import pytest

from core import plugin_worker
from core.plugin_manager import PluginManager
from core.plugin_sandbox import PluginSandbox


PLUGIN_TEMPLATE = """
from core.base_plugin import BasePlugin


class {cls}(BasePlugin):
    plugin_name = "{name}"
    plugin_type = "test"

    async def run(self, target, options=None):
        return {{"target": target}}
"""


def _make_package(tmp_path, modules):
    pkg = tmp_path / "s0_demo_plugins"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    for module_name, (cls, plugin_name) in modules.items():
        (pkg / f"{module_name}.py").write_text(
            textwrap.dedent(PLUGIN_TEMPLATE.format(cls=cls, name=plugin_name)), encoding="utf-8"
        )
    return pkg


@pytest.fixture()
def demo_package(tmp_path, monkeypatch):
    _make_package(tmp_path, {
        "alpha_plugin": ("AlphaPlugin", "alpha"),
        "beta_plugin": ("BetaPlugin", "beta"),
    })
    monkeypatch.syspath_prepend(str(tmp_path))
    yield "s0_demo_plugins"
    for mod in [m for m in sys.modules if m.startswith("s0_demo_plugins")]:
        sys.modules.pop(mod, None)


def test_load_plugin_only_imports_target_module(demo_package):
    pm = PluginManager(plugin_package=demo_package)
    plugin = pm.load_plugin("alpha")

    assert plugin is not None
    assert plugin.plugin_name == "alpha"
    assert [p.plugin_name for p in pm.list_plugins()] == ["alpha"]
    # 另一个插件模块不应被导入（全量加载会把整个目录都拉进来）
    assert f"{demo_package}.beta_plugin" not in sys.modules


def test_load_plugin_falls_back_to_full_scan(demo_package, tmp_path):
    # 模块名不符合 `<plugin_name>_plugin` 约定：应回退全量扫描仍能找到插件
    (tmp_path / "s0_demo_plugins" / "custom_impl.py").write_text(
        textwrap.dedent(PLUGIN_TEMPLATE.format(cls="GammaPlugin", name="gamma")), encoding="utf-8"
    )

    pm = PluginManager(plugin_package=demo_package)
    plugin = pm.load_plugin("gamma")

    assert plugin is not None
    assert plugin.plugin_name == "gamma"


def test_load_plugin_unknown_returns_none(demo_package):
    pm = PluginManager(plugin_package=demo_package)
    assert pm.load_plugin("does_not_exist") is None


def test_thread_budget_applies_and_clamps(monkeypatch):
    calls = []
    # 注意：不要用 threading.stack_size() 无参读取做断言——部分 Windows 构建上
    # 无参读取本身会把设置重置为 0，属于 CPython 平台怪癖，与生产路径无关。
    monkeypatch.setattr(plugin_worker.threading, "stack_size",
                        lambda size=None: calls.append(size))

    plugin_worker._apply_thread_budget(512)
    plugin_worker._apply_thread_budget(1)   # 低于下限按 MIN_THREAD_STACK_KB 收敛
    plugin_worker._apply_thread_budget(0)   # 0 表示不干预

    assert calls == [512 * 1024, plugin_worker.MIN_THREAD_STACK_KB * 1024]


def test_sandbox_defaults_keep_isolation_and_thread_budget():
    sandbox = PluginSandbox()
    # 隔离能力（RLIMIT_AS 阈值）不因线程预算修复被削弱
    assert sandbox.memory_limit_mb == 512
    assert sandbox.thread_stack_kb == 1024
    assert sandbox.executor_workers == 8
    assert sandbox.malloc_arena_max == 2
