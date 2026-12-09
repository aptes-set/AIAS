"""Small JSON-schema validator for tool arguments.

We intentionally validate the subset tool schemas use (object/required/type/
enum/array/items) instead of pulling a new runtime dependency into the image.
The point is fail-closed: bad args never reach a tool handler.
"""
from __future__ import annotations

from typing import Any

_TYPE_MAP = {
    "string": str,
    "number": (int, float),
    "integer": int,
    "boolean": bool,
    "object": dict,
    "array": list,
}


def validate_args(schema: dict[str, Any] | None, args: Any) -> list[str]:
    errors: list[str] = []
    _validate(schema or {}, args, "$", errors)
    return errors


def _validates(schema: dict[str, Any], value: Any) -> bool:
    probe: list[str] = []
    _validate(schema, value, "$", probe)
    return not probe


def _validate(schema: dict[str, Any], value: Any, path: str, errors: list[str]) -> None:
    # 1B（NEW-07）：支持 anyOf —— "url 或 js_text 至少给一个"这种契约只能用它表达。
    any_of = schema.get("anyOf")
    if isinstance(any_of, list) and any_of:
        if not any(_validates(sub, value) for sub in any_of if isinstance(sub, dict)):
            errors.append(f"{path}: does not match any allowed shape")
        return

    expected = schema.get("type")
    if expected == "object" or (expected is None and ("required" in schema or "properties" in schema)):
        # anyOf 里的子 schema 常常只写 {"required": [...]}（没有 type），
        # 这里把"只声明 required/properties"的 schema 也按 object 处理。
        if not isinstance(value, dict):
            errors.append(f"{path}: expected object")
            return
        required = schema.get("required") or []
        for key in required:
            if key not in value:
                errors.append(f"{path}.{key}: required")
        props = schema.get("properties") or {}
        for key, child in props.items():
            if key in value:
                _validate(child, value[key], f"{path}.{key}", errors)
        if schema.get("additionalProperties") is False:
            for key in value:
                if key not in props:
                    errors.append(f"{path}.{key}: additional property not allowed")
        return

    if expected == "array":
        if not isinstance(value, list):
            errors.append(f"{path}: expected array")
            return
        item_schema = schema.get("items")
        if isinstance(item_schema, dict):
            for index, item in enumerate(value):
                _validate(item_schema, item, f"{path}[{index}]", errors)
        return

    if expected == "integer" and isinstance(value, bool):
        errors.append(f"{path}: expected integer, got boolean")
        return
    expected_type = _TYPE_MAP.get(str(expected))
    if expected_type and not isinstance(value, expected_type):
        errors.append(f"{path}: expected {expected}, got {type(value).__name__}")
        return

    enum = schema.get("enum")
    if enum is not None and value not in enum:
        errors.append(f"{path}: value {value!r} not in enum")
