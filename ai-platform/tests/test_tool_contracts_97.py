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
        return {key: sample_for(props.get(key, {})) for key in required}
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
    assert len(names) == 97
    for name in names:
        manifest = manifest_for(name)
        assert manifest, name
        args = sample_for(schemas[name])
        assert validate_args(schemas[name], args) == [], name
        output = sample_for(manifest["output_schema"])
        assert validate_args(manifest["output_schema"], output) == [], name
