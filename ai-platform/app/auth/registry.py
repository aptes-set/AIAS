"""Adapter 注册表（P2-07）：启动时校验全部 adapter，非法即报错。

- 目录默认 ``app/auth/adapters/``，可通过 ``AUTH_ADAPTER_DIR`` 指到临时目录（测试用）；
- 模块导入时执行一次 ``load_all(strict=True)``，等价"启动时校验"：
  每个问题单独记 ERROR 日志，汇总后抛 :class:`AdapterConfigError`；
- ``AUTH_ADAPTER_STRICT=0`` 只记日志不中断（排障用，默认不开启）。
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

from .schema import (
    AdapterError,
    assert_valid_adapter,
    default_step,
    step_fields,
)

logger = logging.getLogger("app.auth.registry")

ADAPTER_DIR = Path(__file__).parent / "adapters"

_CACHE: dict[str, dict[str, Any]] | None = None


class AdapterConfigError(RuntimeError):
    """一个或多个 adapter 声明非法，注册表拒绝加载。"""

    def __init__(self, problems: dict[str, list[str]]):
        self.problems = problems
        lines = [f"{adapter_id}: {'；'.join(items)}" for adapter_id, items in problems.items()]
        super().__init__("auth adapter 校验失败:\n" + "\n".join(lines))


def adapter_dir() -> Path:
    """当前 adapter 目录（测试可覆盖为 tmp 目录）。"""
    override = os.getenv("AUTH_ADAPTER_DIR")
    return Path(override) if override else ADAPTER_DIR


def _strict() -> bool:
    return (os.getenv("AUTH_ADAPTER_STRICT") or "1") not in ("0", "false", "False")


def load_all(strict: bool = True) -> dict[str, dict[str, Any]]:
    """加载并校验目录下所有 adapter。

    ``strict=True``：任一 adapter 非法 → 记日志后抛 :class:`AdapterConfigError`；
    ``strict=False``：跳过非法项并返回合法子集（仅限排障/测试隔离）。
    """
    directory = adapter_dir()
    adapters: dict[str, dict[str, Any]] = {}
    problems: dict[str, list[str]] = {}

    if not directory.is_dir():
        logger.error("auth adapter 目录不存在: %s", directory)
        if strict:
            raise AdapterConfigError({"<dir>": [f"目录不存在: {directory}"]})
        return adapters

    for path in sorted(directory.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001 配置问题必须暴露
            problems[path.name] = [f"JSON 解析失败: {exc}"]
            continue

        adapter_id = str(data.get("id") or path.stem) if isinstance(data, dict) else path.stem
        try:
            assert_valid_adapter(data, filename=path.name)
        except AdapterError as exc:
            problems[adapter_id] = list(exc.problems)
            continue
        adapters[adapter_id] = data  # type: ignore[assignment]

    for adapter_id, items in problems.items():
        for item in items:
            logger.error("auth adapter 非法 adapter=%s: %s", adapter_id, item)

    if problems and strict:
        raise AdapterConfigError(problems)

    logger.info("auth adapters loaded count=%s dir=%s", len(adapters), directory)
    return adapters


def reload() -> dict[str, dict[str, Any]]:
    """强制重新读盘（测试/热更新用）。"""
    global _CACHE
    _CACHE = load_all(strict=_strict())
    return _CACHE


def _snapshot() -> dict[str, dict[str, Any]]:
    global _CACHE
    if _CACHE is None:
        reload()
    return _CACHE or {}


def list_adapters() -> list[dict[str, Any]]:
    """返回给前端/agent 的 adapter 摘要。

    保留 v1 的 ``fields``（= 首步骤字段）与 ``has_captcha``/``has_send_code``，
    新增 v2 的 ``version``/``steps``/``browser``，避免旧调用方被打断。
    """
    items: list[dict[str, Any]] = []
    for adapter_id, data in sorted(_snapshot().items()):
        first = default_step(data)
        steps = data.get("steps") or []
        items.append({
            "id": adapter_id,
            "label": data.get("label", adapter_id),
            "login_url": data.get("login_url", ""),
            "version": data.get("version", 1),
            "fields": step_fields(first),
            "steps": [
                {
                    "id": s.get("id"),
                    "title": s.get("title"),
                    "field_count": len(step_fields(s)),
                }
                for s in steps if isinstance(s, dict)
            ],
            "has_captcha": bool(data.get("captcha")),
            "has_send_code": bool(data.get("send_code")),
            "needs_browser": _needs_browser(data),
            "browser": data.get("browser") or {},
        })
    return items


def get_adapter(adapter_id: str) -> dict[str, Any]:
    """按 id 取合法 adapter；未知 id 抛 ``KeyError``。"""
    adapters = _snapshot()
    adapter = adapters.get(adapter_id)
    if adapter is None:
        raise KeyError(f"unknown auth adapter: {adapter_id}")
    return adapter


def _needs_browser(adapter: dict[str, Any]) -> bool:
    """adapter 是否声明必须走浏览器模式（复杂/反爬站点）。"""
    browser = adapter.get("browser") or {}
    if browser.get("required"):
        return True
    return not (adapter.get("submit") or {}).get("endpoint")


# 导入即校验 = 服务启动时校验（失败直接阻断启动，避免"静默降级"）
try:
    reload()
except AdapterConfigError:
    raise
except Exception:  # noqa: BLE001 磁盘异常等
    logger.exception("auth adapter 启动校验异常")
    raise
