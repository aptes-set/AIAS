"""S5-05：角色 -> 模型分档配置加载器。

读仓库根 `config/role-models.json`（`roles.{recon,auth,input,verify}` 四档）。
约定与 `app.agent.platform_tools.load_mcp_servers` 一致：文件缺失 / JSON 坏 /
结构不对一律 fail-closed 返回 `{}`，不向上抛异常——调用方据此走 fallback 档位。
"""
from __future__ import annotations

import json
import pathlib
from typing import Any

ROLE_KEYS: tuple[str, ...] = ("recon", "auth", "input", "verify")
REQUIRED_ROLE_FIELDS: tuple[str, ...] = ("provider", "model", "temperature", "max_tokens", "reason")
DEFAULT_PATH = pathlib.Path(__file__).resolve().parents[2] / "config" / "role-models.json"


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _normalize_role(raw: Any) -> dict | None:
    """单档校验 + 归一化；不合法返回 None（由调用方整体 fail-closed）。"""
    if not isinstance(raw, dict):
        return None
    out: dict[str, Any] = {}
    for field in ("provider", "model", "reason"):
        text = raw.get(field)
        if not isinstance(text, str) or not text.strip():
            return None
        out[field] = text.strip()
    temperature = _num(raw.get("temperature"))
    if temperature is None or not 0.0 <= temperature <= 1.0:
        return None
    max_tokens = _num(raw.get("max_tokens"))
    if max_tokens is None or max_tokens < 1:
        return None
    out["temperature"] = temperature
    out["max_tokens"] = int(max_tokens)
    if isinstance(raw.get("tier"), str) and raw["tier"].strip():
        out["tier"] = raw["tier"].strip()
    return out


def load_role_models(path: str | pathlib.Path | None = None) -> dict:
    """读角色分档配置；坏文件 fail-closed 返回 {}，缺任一 role 也返回 {}。"""
    file = pathlib.Path(path) if path is not None else DEFAULT_PATH
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict) or not isinstance(data.get("roles"), dict):
        return {}
    roles: dict[str, dict] = {}
    for key in ROLE_KEYS:
        role = _normalize_role(data["roles"].get(key))
        if role is not None:
            roles[key] = role
    if len(roles) < len(ROLE_KEYS):
        return {}
    out = {k: data[k] for k in ("version", "updated_at", "provider", "budget_notes", "fallback", "tiers")
           if k in data}
    out["roles"] = roles
    return out
