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


def _validate(schema: dict[str, Any], value: Any, path: str, errors: list[str]) -> None:
    expected = schema.get("type")
    if expected == "object":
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
