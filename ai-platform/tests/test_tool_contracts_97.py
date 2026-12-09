from app.agent.manifest import manifest_for
from app.agent.tool_schemas import schema_map
from app.kernel.registry import registered_names
from app.runtime.schema import validate_args


def sample_for(schema: dict):
    if not isinstance(schema, dict):
        return {}
    typ = schema.get("type")
    if typ == "object":
        props = schema.get("properties") or {}
        required = schema.get("required") or []
        if required:
            return {key: sample_for(props.get(key, {})) for key in required}
        # 1B / NEW-07：有 anyOf 但没 required 的 schema（"url 或 js_text 至少一个"），
        # 最小合法 fixture 要满足任意一个分支，否则 {} 校验不过。
        for branch in schema.get("anyOf") or []:
            branch_required = (branch or {}).get("required") or []
            if branch_required:
                return {key: sample_for(props.get(key, {})) for key in branch_required}
        return {}
    if typ == "array":
        return []
    if typ == "integer":
        return 0
    if typ == "number":
        return 0.0
    if typ == "boolean":
        return True
    enum = schema.get("enum")
    if enum:
        return enum[0]
    return "x"


def test_all_97_tool_contracts_have_valid_minimal_fixtures():
    names = registered_names()
    schemas = schema_map()
    # 97 是 P3 基线数；P6 加了 oob_probe/oob_poll，P12-A 加了认证感知 5 个。
    # 这里守的是"每个注册工具都有可校验的 manifest + 最小 fixture"，不是那个数字。
    assert len(names) >= 97, f"工具数少于 P3 基线 97：{len(names)}"
    for name in names:
        manifest = manifest_for(name)
        assert manifest, name
        args = sample_for(schemas[name])
        assert validate_args(schemas[name], args) == [], name
        output = sample_for(manifest["output_schema"])
        assert validate_args(manifest["output_schema"], output) == [], name
