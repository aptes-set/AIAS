import importlib
import inspect
import pkgutil
from typing import Any, Dict, List, Optional, Type

from core.base_plugin import BasePlugin
from utils.logger import get_logger

logger = get_logger(__name__)


class PluginManager:
    """
    插件管理器：负责扫描插件目录，动态加载并注册所有继承 BasePlugin 的插件类。
    仅暴露查询和获取插件的接口，不参与任务分发和 MQ 通信。
    """

    def __init__(self, plugin_package: str = "plugins"):
        """
        :param plugin_package: 插件包名，默认 "plugins"
        """
        self.plugin_package = plugin_package
        # 存储插件实例，key 为 plugin_name，value 为插件实例
        self._plugins: Dict[str, BasePlugin] = {}
        # 按插件类型分组缓存
        self._plugins_by_type: Dict[str, List[BasePlugin]] = {}

    def load_plugins(self) -> None:
        """
        扫描插件包，动态导入模块，实例化所有 BasePlugin 子类并注册。
        重复加载会清空之前注册的插件。
        """
        self._plugins.clear()
        self._plugins_by_type.clear()

        package = importlib.import_module(self.plugin_package)
        for _, module_name, _ in pkgutil.iter_modules(package.__path__):
            if module_name.startswith("_"):
                continue  # 跳过私有模块
            try:
                module = importlib.import_module(f"{self.plugin_package}.{module_name}")
                for _, obj in inspect.getmembers(module, inspect.isclass):
                    if issubclass(obj, BasePlugin) and obj is not BasePlugin:
                        self._register_plugin(obj)
            except Exception as e:
                logger.error(f"加载插件模块 {module_name} 失败: {e}")

        logger.info(f"共加载 {len(self._plugins)} 个插件")

    def load_plugin(self, name: str) -> Optional[BasePlugin]:
        """按需加载单个插件（沙箱子进程专用）。

        沙箱 worker 只需要目标插件，但 load_plugins() 会把 plugins 目录下全部模块
        import 进来：24 个插件全量导入约占 149MB 虚拟地址空间，在 512MB
        RLIMIT_AS 下大幅压缩了线程栈可用余量（见 core/plugin_worker.py 说明）。
        这里按 `<plugin_name>_plugin` 约定只导入目标模块；约定未命中时回退全量
        扫描，保证任何命名方式都能加载到插件。

        :param name: 插件名称（plugin_name）
        :return: 插件实例；不存在时返回 None
        """
        self._plugins.clear()
        self._plugins_by_type.clear()

        module_name = f"{name}_plugin"
        try:
            module = importlib.import_module(f"{self.plugin_package}.{module_name}")
        except Exception as e:  # noqa: BLE001 命名不匹配/模块缺失都走全量回退
            logger.warning(f"按需加载插件模块 {module_name} 失败({e})，回退全量加载")
            self.load_plugins()
            return self._plugins.get(name)

        for _, obj in inspect.getmembers(module, inspect.isclass):
            if obj is BasePlugin:
                continue
            if issubclass(obj, BasePlugin):
                self._register_plugin(obj)
        return self._plugins.get(name)

    def _register_plugin(self, plugin_class: Type[BasePlugin]) -> None:
        """实例化插件并注册"""
        try:
            instance = plugin_class()
            name = instance.plugin_name
            if name in self._plugins:
                logger.warning(f"插件名称重复，覆盖注册: {name}")
            self._plugins[name] = instance
            # 按类型分组
            self._plugins_by_type.setdefault(instance.plugin_type, []).append(instance)
            logger.debug(f"注册插件: {name} (type={instance.plugin_type})")
        except Exception as e:
            logger.error(f"实例化插件 {plugin_class.__name__} 失败: {e}")

    def get_plugin(self, name: str) -> Optional[BasePlugin]:
        """根据插件名称获取插件实例"""
        return self._plugins.get(name)

    def list_plugins(self) -> List[BasePlugin]:
        """返回所有插件实例列表"""
        return list(self._plugins.values())

    def get_plugins_by_type(self, plugin_type: str) -> List[BasePlugin]:
        """根据插件类型返回插件实例列表"""
        return self._plugins_by_type.get(plugin_type, [])

    def get_plugin_names(self) -> List[str]:
        """返回所有插件名称"""
        return list(self._plugins.keys())

    async def execute_plugin(self, name: str, target: str, options: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """
        异步调度执行指定插件。

        :param name: 插件名称（plugin_name）
        :param target: 扫描目标
        :param options: 可选参数
        :raises KeyError: 插件不存在
        :raises TypeError: 插件未实现异步 run 方法
        """
        plugin = self.get_plugin(name)
        if plugin is None:
            raise KeyError(f"插件不存在: {name}")
        result = plugin.run(target, options)
        if inspect.isawaitable(result):
            return await result
        raise TypeError(f"插件 {name} 的 run 方法不是协程，请改为 async def run(...)")