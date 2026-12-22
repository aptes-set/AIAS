from app.runtime.service import _attempt_status, _bounded_observation, _hash_json
from app.runtime.schema import validate_args
from app.runtime.target_model import extract_target_model
from app.runtime.hypotheses import seed_hypotheses
from app.kernel.registry import registered_names
from app.agent.tool_schemas import schema_map
from app.agent.manifest import manifest_for


def test_target_model_extracts_tech_stack_and_surface():
    model = extract_target_model(
        {
            "summary": "Server: nginx\nSet-Cookie: sid=1",
            "data": {
                "headers": {"Server": "nginx", "Set-Cookie": "sid=1"},
                "links": ["https://app.example/login", "https://app.example/admin"],
                "forms": [{"action": "/login", "method": "POST",
                           "inputs": [{"name": "password", "type": "password"}]}],
            },
            "evidence_ids": ["EV-1"],
        },
        "https://app.example",
    )
    assert "nginx" in model["tech_stack"]
    assert "anonymous" in model["actors"]
    assert "/login" in model["attack_surface"]
    assert "privileged-surface" in model["trust_boundaries"]
    assert model["evidence_ids"] == ["EV-1"]


def test_hashes_are_stable_and_ignore_unbounded_raw_fields():
    observation = {
        "tool": "http_request",
        "ok": True,
        "summary": "hello",
        "data": {"status": 200, "body_preview": "hello"},
        "raw": {"random": "not included"},
    }
    bounded = _bounded_observation(observation)
    assert _hash_json(bounded) == _hash_json(dict(bounded))
    assert _hash_json({"b": 2, "a": 1}) == _hash_json({"a": 1, "b": 2})


def test_all_97_tools_have_input_schemas():
    """工具总数只增不减：P3 基线 97；P6 加 oob_probe/oob_poll（+2）、P12-A 加认证感知 5 个。

    断言写成"≥ 基线 + 与 TOOL_NAMES 一致"，避免每加一个工具就要改数字（数字本身不是契约，
    "注册表里的每个工具都有可校验的 input schema"才是契约）。
    """
    from app.agent.tools import TOOL_NAMES

    names = registered_names()
    schemas = schema_map()
    assert len(names) >= 97, f"工具数不应少于 P3 基线 97，当前 {len(names)}"
    # 允许有意的"未实现"缺口（见 executor.py 注释：captcha_submit 故意不注册）
    assert not (names - set(TOOL_NAMES)), f"注册了但不在 TOOL_NAMES：{sorted(names - set(TOOL_NAMES))}"
    assert not (names - set(schemas))
    for name in names:
        schema = schemas[name]
        assert schema.get("type") == "object", name
        assert "properties" in schema or schema.get("additionalProperties") is True, name
        manifest = manifest_for(name)
        assert manifest.get("output_schema", {}).get("type") == "object", name


def test_schema_validation_rejects_bad_args_before_execution():
    errors = validate_args(
        {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]},
        {"url": 42},
    )
    assert any("expected string" in item for item in errors)
    assert any("required" in item for item in validate_args(
        {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]}, {}
    ))


def test_output_schema_accepts_normal_observation():
    schema = manifest_for("http_request")["output_schema"]
    observation = {"ok": True, "summary": "HTTP 200", "evidence_ids": ["EV-1"],
                   "status": 200, "headers": {}, "body_preview": "ok"}
    assert validate_args(schema, observation) == []


def test_unknown_status_is_not_failed():
    assert _attempt_status({"ok": False, "error": "request timeout"}) == "unknown"
    assert _attempt_status({"ok": False, "error": "invalid_args"}) == "failed"
    assert _attempt_status({"ok": True}) == "success"


def test_hypotheses_grow_from_target_model():
    seeds = seed_hypotheses({
        "tech_stack": ["nginx"],
        "actors": ["anonymous"],
        "workflows": ["/login", "/admin"],
        "attack_surface": ["/api/profile"],
        "objects": ["/api/profile"],
    })
    dimensions = {item["dimension"] for item in seeds}
    assert "auth" in dimensions
    assert "authz" in dimensions
    assert all(item["impact"] > 0 for item in seeds)
