from abc import ABC, abstractmethod
from typing import Any, Awaitable, Dict, Optional


class BasePlugin(ABC):
    """
    插件基类：所有扫描插件必须继承此类并实现异步 run 方法。

    插件只负责具体的检测逻辑，不允许直接操作 RabbitMQ、数据库或修改任务状态。
    插件通过返回值与顶层调度器交互，返回结果必须为字典格式。
    插件内部所有 I/O 必须使用异步库，禁止调用阻塞函数（如 asyncio.run、time.sleep）。
    """

    # 插件唯一名称，用于注册和查找（如 "port_scan"）
    plugin_name: str = "base"
    # 插件类型，用于分类（如 "port"、"web"、"vuln"）
    plugin_type: str = "base"
    # 插件版本号
    plugin_version: str = "1.0.0"
    # 插件描述信息
    plugin_description: str = "基础插件"

    @abstractmethod
    def run(self, target: str, options: Optional[Dict[str, Any]] = None) -> Awaitable[Dict[str, Any]]:
        """
        执行扫描任务的核心方法（协程，需 await 调用）。

        :param target: 扫描目标，可以是 IP、域名、URL 等
        :param options: 可选参数字典，例如端口列表、超时时间、自定义请求头等
        :return: 扫描结果，必须为字典格式
        """
        pass
