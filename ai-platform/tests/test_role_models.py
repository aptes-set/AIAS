"""S5-05：`config/role-models.json` 四 role 分档配置 + JSON Schema + loader 回归。

覆盖：
1. 四个 role 齐，且门禁 c_S5_05 的正则真能抓到 `"recon":` 这种双引号 key；
2. 每 role 有 provider/model/temperature/max_tokens/reason 且非空；
3. temperature 落在 [0,1]；
4. tiers 三档（cheap/standard/premium）都有映射且四个 role 被完整覆盖；
5. JSON Schema 校验通过（jsonschema 可用则用它，否则用本文件的手写子集校验器，不 skip）；
6. loader 真读仓库文件（不是 mock）；
7. 反例：删掉一个 role 必须被 schema 与 loader 同时发现。
"""
from __future__ import annotations

import copy
import json
import pathlib
import re

from app.config_loader import ROLE_KEYS, load_role_models

ROOT = pathlib.Path(__file__).resolve().parents[2]
CONFIG = ROOT / "config" / "role-models.json"
SCHEMA = ROOT / "config" / "role-models.schema.json"
TIER_KEYS = ("cheap", "standard", "premium")
ROLE_FIELDS = ("provider", "model", "temperature", "max_tokens", "reason")


def _read(path: pathlib.Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _resolve(schema: dict, root: dict) -> dict:
    """解析本地 `$ref`（#/$defs/role 这种），供手写校验器用。"""
    hops = 0
    while isinstance(schema, dict) and "$ref" in schema:
        ref = schema["$ref"]
        assert ref.startswith("#/"), f"只支持本地 $ref: {ref}"
        node: object = root
        for part in ref[2:].split("/"):
            node = node[part]  # type: ignore[index]
        schema = node
        hops += 1
        assert hops < 10, f"$ref 循环: {ref}"
    return schema


_TYPES = {"object": dict, "array": list, "string": str, "number": (int, float),
          "integer": int, "boolean": bool}


def _validate(instance: object, schema: dict, root: dict | None = None) -> list[str]:
    """JSON Schema 的一个够用子集：type/required/properties/additionalProperties/
    enum/minimum/maximum/minLength/pattern/items/$ref。返回错误列表（空 = 通过）。"""
    root = schema if root is None else root
    schema = _resolve(schema, root)
    errors: list[str] = []
    kind = schema.get("type")
    if kind:
        expected = _TYPES[kind]
        ok = isinstance(instance, expected) and not (isinstance(instance, bool) and kind != "boolean")
        if not ok:
            return [f"期望 {kind}，实际 {type(instance).__name__}"]
    if "enum" in schema and instance not in schema["enum"]:
        errors.append(f"{instance!r} 不在 {schema['enum']}")
    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        if "minimum" in schema and instance < schema["minimum"]:
            errors.append(f"{instance} < minimum {schema['minimum']}")
        if "maximum" in schema and instance > schema["maximum"]:
            errors.append(f"{instance} > maximum {schema['maximum']}")
    if isinstance(instance, str):
        if len(instance) < schema.get("minLength", 0):
            errors.append(f"{instance!r} 短于 minLength {schema['minLength']}")
        if "pattern" in schema and not re.search(schema["pattern"], instance):
            errors.append(f"{instance!r} 不匹配 {schema['pattern']}")
    if isinstance(instance, dict):
        for field in schema.get("required", []):
            if field not in instance:
                errors.append(f"缺少必需字段 {field!r}")
        props = schema.get("properties") or {}
        for name, sub in props.items():
            if name in instance:
                errors += [f"{name}.{e}" for e in _validate(instance[name], sub, root)]
        if schema.get("additionalProperties", True) is False:
            unknown = sorted(set(instance) - set(props))
            if unknown:
                errors.append(f"多余字段 {unknown}")
    if isinstance(instance, list) and "items" in schema:
        for idx, item in enumerate(instance):
            errors += [f"[{idx}].{e}" for e in _validate(item, schema["items"], root)]
    return errors


def _schema_errors(instance: dict, schema: dict) -> list[str]:
    try:
        import jsonschema
    except Exception:  # jsonschema 未装 → 手写校验器顶上，绝不 skip
        return _validate(instance, schema)
    validator = jsonschema.Draft202012Validator(schema)
    return [f"{list(err.absolute_path)}: {err.message}" for err in validator.iter_errors(instance)]


def _config() -> dict:
    return _read(CONFIG)


def test_four_roles_present_and_gate_regex_matches():
    text = CONFIG.read_text(encoding="utf-8")
    data = _config()
    assert set(data["roles"]) == set(ROLE_KEYS)
    assert "provider" in text
    assert set(re.findall(r'"(recon|auth|input|verify)"\s*:', text)) == set(ROLE_KEYS)


def test_every_role_carries_full_field_set():
    for name, role in _config()["roles"].items():
        for field in ROLE_FIELDS:
            assert field in role, f"role {name} 缺 {field}"
        for field in ("provider", "model", "reason"):
            assert isinstance(role[field], str) and role[field].strip(), f"role {name}.{field} 为空"
        assert role["model"] in {"deepseek-chat", "deepseek-reasoner", "qwen-plus"}


def test_temperature_within_unit_interval_and_verify_is_deterministic():
    roles = _config()["roles"]
    for name, role in roles.items():
        value = role["temperature"]
        assert isinstance(value, (int, float)) and 0.0 <= value <= 1.0, f"role {name} 温度越界"
    assert roles["verify"]["temperature"] == 0.0
    assert roles["verify"]["temperature"] <= min(r["temperature"] for r in roles.values())
    assert roles["input"]["temperature"] > roles["verify"]["temperature"]


def test_tiers_map_three_levels_and_cover_all_roles():
    data = _config()
    tiers = data["tiers"]
    assert set(TIER_KEYS) <= set(tiers)
    covered: list[str] = []
    for key in TIER_KEYS:
        tier = tiers[key]
        assert tier["provider"].strip() and tier["model"].strip(), f"tier {key} 缺 provider/model"
        assert isinstance(tier["max_tokens"], int) and tier["max_tokens"] >= 1
        assert set(tier["roles"]) <= set(ROLE_KEYS)
        covered += tier["roles"]
    assert sorted(covered) == sorted(ROLE_KEYS), f"tiers 未完整覆盖 role: {covered}"
    assert tiers["premium"]["model"] != tiers["cheap"]["model"]
    fallback = data["fallback"]
    assert fallback["provider"] and fallback["model"] and fallback["trigger"]
    assert fallback["provider"] != data["provider"]


def test_config_passes_json_schema():
    errors = _schema_errors(_config(), _read(SCHEMA))
    assert errors == [], f"schema 校验失败: {errors}"


def test_loader_reads_the_real_repo_file():
    cfg = load_role_models()
    assert cfg, "loader 读不到仓库 config/role-models.json"
    assert set(cfg["roles"]) == set(ROLE_KEYS)
    assert cfg["provider"] == _config()["provider"]
    assert cfg["roles"]["input"]["model"] == _config()["roles"]["input"]["model"]
    assert cfg["tiers"] == _config()["tiers"]
    assert load_role_models(CONFIG) == cfg, "显式路径与默认路径结果应一致"


def test_missing_role_is_caught_by_schema_and_loader(tmp_path):
    broken = copy.deepcopy(_config())
    broken["roles"].pop("verify")
    errors = _schema_errors(broken, _read(SCHEMA))
    assert errors, "删掉 verify 后 schema 竟然通过"
    assert any("verify" in err for err in errors), errors
    path = tmp_path / "role-models.json"
    path.write_text(json.dumps(broken, ensure_ascii=False), encoding="utf-8")
    assert load_role_models(path) == {}, "缺 role 时 loader 必须 fail-closed"


def test_broken_json_fails_closed(tmp_path):
    path = tmp_path / "role-models.json"
    path.write_text('{"roles": {"recon": ', encoding="utf-8")
    assert load_role_models(path) == {}
    assert load_role_models(tmp_path / "does-not-exist.json") == {}
