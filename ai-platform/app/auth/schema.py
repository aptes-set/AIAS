"""Adapter 声明式登录配置 v2 校验器（P2-07）。

设计要点：

- 只做**静态**校验：不访问网络、不读环境、不执行 IO；
- 返回问题列表（``validate_adapter``），由 registry 汇总后记日志并决定是否启动失败；
- 校验项：必填键、id 与文件名一致、字段 key 全局唯一、mapping 引用存在、
  步骤转移 from/to 存在、字段类型合法、captcha/send_code 结构完整。

字段 key 全局唯一的原因：前端提交的 ``values`` 是扁平字典（``values[key]``），
跨步骤重名会让"邮箱"和"邀请码"互相覆盖，属于必须拦截的配置错误。
"""
from __future__ import annotations

import re
from typing import Any

# 支持的字段类型（P2-07 验收：text/email/password/tel/select/checkbox/textarea + captcha + sms_code）
FIELD_TYPES = frozenset({
    "text", "email", "password", "tel", "select",
    "checkbox", "textarea", "captcha", "sms_code",
})

# adapter 顶层必填键
REQUIRED_KEYS = ("id", "label", "login_url", "version", "steps", "submit")

SCHEMA_VERSION = 2

# mapping 里允许的 captcha 引用后缀
CAPTCHA_REFS = frozenset({"id", "image"})

_FIELD_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

# 各步骤允许的字段标签类扩展键（未知扩展键不报错，保持向后兼容）


class AdapterError(ValueError):
    """adapter 声明非法（聚合所有问题，便于一次改完）。"""

    def __init__(self, adapter_id: str, problems: list[str]):
        self.adapter_id = adapter_id
        self.problems = list(problems)
        joined = "；".join(self.problems)
        super().__init__(f"auth adapter {adapter_id or '<unknown>'} invalid: {joined}")


def validate_adapter(data: Any, *, filename: str | None = None) -> list[str]:
    """校验一个 adapter dict，返回问题列表；空列表表示合法。

    ``filename`` 用于校验 ``id`` 与文件名一致（registry 层必传）。
    """
    problems: list[str] = []
    if not isinstance(data, dict):
        return ["adapter 必须是 JSON 对象"]

    _check_top_level(data, problems)
    if problems:
        # 顶层结构不成立时继续深处的校验会产生大量噪声，直接返回
        return problems

    _check_id_matches_filename(data, filename, problems)
    _check_browser(data, problems)
    step_ids = _check_steps(data, problems)
    _check_captcha(data, problems)
    _check_send_code(data, problems)
    _check_submit(data, step_ids, problems)
    return problems


def assert_valid_adapter(data: Any, *, filename: str | None = None) -> dict[str, Any]:
    """合法则原样返回，非法抛 :class:`AdapterError`。"""
    problems = validate_adapter(data, filename=filename)
    if problems:
        adapter_id = ""
        if isinstance(data, dict):
            adapter_id = str(data.get("id") or "")
        raise AdapterError(adapter_id, problems)
    return data  # type: ignore[return-value]


# --------------------------------------------------------------------------- #
# 顶层
# --------------------------------------------------------------------------- #
def _check_top_level(data: dict[str, Any], problems: list[str]) -> None:
    for key in REQUIRED_KEYS:
        if key not in data:
            problems.append(f"缺少必填键: {key}")
    if "version" in data:
        version = data.get("version")
        if not isinstance(version, int) or isinstance(version, bool):
            problems.append(f"version 必须是整数 2，当前为 {version!r}")
        elif version != SCHEMA_VERSION:
            problems.append(f"version 必须是 {SCHEMA_VERSION}，当前为 {version}")
    for key in ("id", "label", "login_url"):
        if key in data and (not isinstance(data[key], str) or not data[key].strip()):
            problems.append(f"{key} 必须是非空字符串")
    if isinstance(data.get("id"), str) and "." in data["id"]:
        problems.append(f"id 不能包含 '.'（会被当作文件名分隔符）: {data['id']}")


def _check_id_matches_filename(data: dict[str, Any], filename: str | None, problems: list[str]) -> None:
    if not filename:
        return
    stem = filename[:-5] if filename.endswith(".json") else filename
    adapter_id = data.get("id")
    if isinstance(adapter_id, str) and adapter_id != stem:
        problems.append(f"id 与文件名不一致: id={adapter_id!r} filename={stem!r}")


# --------------------------------------------------------------------------- #
# browser
# --------------------------------------------------------------------------- #
def _check_browser(data: dict[str, Any], problems: list[str]) -> None:
    browser = data.get("browser")
    if browser is None:
        return
    if not isinstance(browser, dict):
        problems.append("browser 必须是对象")
        return
    fallback = browser.get("fallback", True)
    if not isinstance(fallback, bool):
        problems.append("browser.fallback 必须是布尔值")
    markers = browser.get("biometric_markers", [])
    if not isinstance(markers, list) or any(not isinstance(m, str) or not m.strip() for m in markers):
        problems.append("browser.biometric_markers 必须是字符串数组")
    mode = browser.get("mode")
    if mode is not None and mode not in ("host", "novnc"):
        problems.append(f"browser.mode 只能是 host|novnc，当前为 {mode!r}")


# --------------------------------------------------------------------------- #
# steps / fields
# --------------------------------------------------------------------------- #
def _check_steps(data: dict[str, Any], problems: list[str]) -> list[str]:
    steps = data.get("steps")
    if not isinstance(steps, list) or not steps:
        problems.append("steps 必须是非空数组")
        return []

    steps = [s for s in steps]
    seen_ids: set[str] = set()
    seen_keys: dict[str, str] = {}  # field key -> step id
    step_ids: list[str] = []

    for index, step in enumerate(steps):
        where = f"steps[{index}]"
        if not isinstance(step, dict):
            problems.append(f"{where} 必须是对象")
            continue
        step_id = step.get("id")
        if not isinstance(step_id, str) or not step_id.strip():
            problems.append(f"{where}.id 必须是非空字符串")
            continue
        if step_id in seen_ids:
            problems.append(f"{where}.id 重复: {step_id}")
        seen_ids.add(step_id)
        step_ids.append(step_id)

        title = step.get("title")
        if not isinstance(title, str) or not title.strip():
            problems.append(f"{where}.title 必须是非空字符串")

        fields = step.get("fields")
        if not isinstance(fields, list) or not fields:
            problems.append(f"{where}.fields 必须是非空数组")
            continue
        for f_index, field in enumerate(fields):
            _check_field(field, f"{where}.fields[{f_index}]", step_id, seen_keys, problems)

    # captcha 类型字段必须配套 captcha 区块（否则刷新/取值链路断裂）
    if _has_field_type(data, "captcha") and not data.get("captcha"):
        problems.append("存在 type=captcha 的字段，但缺少 captcha 区块")
    return step_ids


def _check_field(
    field: Any,
    where: str,
    step_id: str,
    seen_keys: dict[str, str],
    problems: list[str],
) -> None:
    if not isinstance(field, dict):
        problems.append(f"{where} 必须是对象")
        return
    key = field.get("key")
    if not isinstance(key, str) or not key.strip():
        problems.append(f"{where}.key 必须是非空字符串")
    elif not _FIELD_KEY_RE.match(key):
        problems.append(f"{where}.key 含非法字符（只允许字母/数字/下划线）: {key}")
    elif key in seen_keys:
        problems.append(f"{where}.key 重复: {key}（已出现在步骤 {seen_keys[key]}）")
    else:
        seen_keys[key] = step_id

    for label_key in ("label", "label_orig"):
        value = field.get(label_key)
        if not isinstance(value, str) or not value.strip():
            problems.append(f"{where}.{label_key} 必须是非空字符串")

    field_type = field.get("type")
    if field_type not in FIELD_TYPES:
        problems.append(f"{where}.type 非法: {field_type!r}（允许 {sorted(FIELD_TYPES)}）")

    required = field.get("required")
    if not isinstance(required, bool):
        problems.append(f"{where}.required 必须是布尔值")

    if "options" in field:
        options = field["options"]
        if field_type != "select":
            problems.append(f"{where}.options 仅用于 select 字段（当前 type={field_type!r}）")
        if not isinstance(options, list) or not options:
            problems.append(f"{where}.options 必须是非空数组")
        elif any(not isinstance(o, str) or not o.strip() for o in options):
            problems.append(f"{where}.options 每项必须是非空字符串")
    elif field_type == "select":
        problems.append(f"{where} 是 select 字段，缺少 options")

    autocomplete = field.get("autocomplete")
    if autocomplete is not None and not isinstance(autocomplete, str):
        problems.append(f"{where}.autocomplete 必须是字符串")


def _has_field_type(data: dict[str, Any], field_type: str) -> bool:
    for step in data.get("steps") or []:
        if not isinstance(step, dict):
            continue
        for field in step.get("fields") or []:
            if isinstance(field, dict) and field.get("type") == field_type:
                return True
    return False


# --------------------------------------------------------------------------- #
# captcha / send_code
# --------------------------------------------------------------------------- #
def _check_captcha(data: dict[str, Any], problems: list[str]) -> None:
    captcha = data.get("captcha")
    if captcha is None:
        return
    if not isinstance(captcha, dict):
        problems.append("captcha 必须是对象")
        return
    for key in ("endpoint", "id_field", "image_field"):
        value = captcha.get(key)
        if not isinstance(value, str) or not value.strip():
            problems.append(f"captcha.{key} 必须是非空字符串")
    refreshable = captcha.get("refreshable", True)
    if not isinstance(refreshable, bool):
        problems.append("captcha.refreshable 必须是布尔值")


def _check_send_code(data: dict[str, Any], problems: list[str]) -> None:
    spec = data.get("send_code")
    if spec is None:
        return
    if not isinstance(spec, dict):
        problems.append("send_code 必须是对象")
        return
    label = spec.get("label")
    if not isinstance(label, str) or not label.strip():
        problems.append("send_code.label 必须是非空字符串")
    endpoint = spec.get("endpoint")
    if not isinstance(endpoint, str) or not endpoint.strip():
        problems.append("send_code.endpoint 必须是非空字符串")
    method = spec.get("method", "POST")
    if not isinstance(method, str) or not method.strip():
        problems.append("send_code.method 必须是非空字符串")
    cooldown = spec.get("cooldown_seconds", 30)
    if not isinstance(cooldown, int) or isinstance(cooldown, bool) or cooldown < 0:
        problems.append("send_code.cooldown_seconds 必须是 >=0 的整数")
    mapping = spec.get("mapping")
    if not isinstance(mapping, dict) or not mapping:
        problems.append("send_code.mapping 必须是非空对象")
    else:
        _check_mapping(data, mapping, "send_code.mapping", problems)


# --------------------------------------------------------------------------- #
# submit
# --------------------------------------------------------------------------- #
def _check_submit(data: dict[str, Any], step_ids: list[str], problems: list[str]) -> None:
    spec = data.get("submit")
    if spec is None:
        return  # 顶层必填键已拦截
    if not isinstance(spec, dict):
        problems.append("submit 必须是对象")
        return
    endpoint = spec.get("endpoint")
    if not isinstance(endpoint, str) or not endpoint.strip():
        problems.append("submit.endpoint 必须是非空字符串")
    method = spec.get("method", "POST")
    if not isinstance(method, str) or not method.strip():
        problems.append("submit.method 必须是非空字符串")

    mapping = spec.get("mapping")
    if not isinstance(mapping, dict):
        problems.append("submit.mapping 必须是对象")
    else:
        _check_mapping(data, mapping, "submit.mapping", problems)

    step_param = spec.get("step_param")
    if step_param is not None and (not isinstance(step_param, str) or not step_param.strip()):
        problems.append("submit.step_param 必须是非空字符串")

    success = spec.get("success")
    if success is None:
        problems.append("submit.success 必须是对象（path/equals）")
    else:
        _check_success(success, "submit.success", problems)

    transitions = spec.get("transitions")
    if transitions is None:
        return
    if not isinstance(transitions, list):
        problems.append("submit.transitions 必须是数组")
        return
    known = set(step_ids)
    for index, transition in enumerate(transitions):
        where = f"submit.transitions[{index}]"
        if not isinstance(transition, dict):
            problems.append(f"{where} 必须是对象")
            continue
        for key in ("from", "to"):
            value = transition.get(key)
            if not isinstance(value, str) or not value.strip():
                problems.append(f"{where}.{key} 必须是非空字符串")
            elif value not in known:
                problems.append(f"{where}.{key} 指向不存在的步骤: {value}")
        when = transition.get("when")
        if not isinstance(when, dict):
            problems.append(f"{where}.when 必须是对象（path/equals）")
        else:
            _check_success(when, f"{where}.when", problems)


def _check_success(spec: Any, where: str, problems: list[str]) -> None:
    if not isinstance(spec, dict):
        problems.append(f"{where} 必须是对象（path/equals）")
        return
    path = spec.get("path")
    if not isinstance(path, str) or not path.strip():
        problems.append(f"{where}.path 必须是非空字符串")
    if "equals" not in spec:
        problems.append(f"{where}.equals 缺失")
    # success 允许 type 键（历史字段），但不参与判定；保留兼容
    if "type" in spec and not isinstance(spec["type"], str):
        problems.append(f"{where}.type 必须是字符串")


def _check_mapping(data: dict[str, Any], mapping: dict[str, Any], where: str, problems: list[str]) -> None:
    """mapping 的引用必须存在：``values.<key>`` 指向真实字段，``captcha.id`` 需要 captcha 区块。"""
    field_keys = set(_field_keys(data))
    captcha = data.get("captcha") or {}
    for target, source in mapping.items():
        if not isinstance(target, str) or not target.strip():
            problems.append(f"{where} 的目标键必须是非空字符串")
            continue
        if not isinstance(source, str):
            # 常量值（比如固定 grant_type）合法
            continue
        ref = source.strip()
        if ref.startswith("captcha."):
            sub = ref.split(".", 1)[1]
            if sub not in CAPTCHA_REFS:
                problems.append(f"{where}.{target} 引用非法 captcha 字段: {ref}（允许 id/image）")
            elif not captcha:
                problems.append(f"{where}.{target} 引用 {ref} 但 adapter 没有 captcha 区块")
            continue
        if ref.startswith("values."):
            key = ref.split(".", 1)[1]
        else:
            # 兼容 v1 写法：裸字段名等价于 values.<key>
            key = ref
        if key not in field_keys:
            problems.append(f"{where}.{target} 引用不存在的字段: {ref}")
        elif "." in key:
            problems.append(f"{where}.{target} 引用字段名非法: {ref}")


def _field_keys(data: dict[str, Any]) -> list[str]:
    keys: list[str] = []
    for step in data.get("steps") or []:
        if not isinstance(step, dict):
            continue
        for field in step.get("fields") or []:
            if isinstance(field, dict) and isinstance(field.get("key"), str):
                keys.append(field["key"])
    return keys


# --------------------------------------------------------------------------- #
# 供 service/discover 复用的读取工具
# --------------------------------------------------------------------------- #
def iter_fields(adapter: dict[str, Any]) -> list[dict[str, Any]]:
    """返回 adapter 的全部字段（按步骤顺序，保持 dict 原样）。"""
    fields: list[dict[str, Any]] = []
    for step in adapter.get("steps") or []:
        if not isinstance(step, dict):
            continue
        for field in step.get("fields") or []:
            if isinstance(field, dict):
                fields.append(field)
    return fields


def field_types(adapter: dict[str, Any]) -> dict[str, str]:
    """{field_key: type}，用于脱敏时判定 password 字段。"""
    return {str(f["key"]): str(f.get("type") or "") for f in iter_fields(adapter)}


def step_by_id(adapter: dict[str, Any], step_id: str) -> dict[str, Any] | None:
    for step in adapter.get("steps") or []:
        if isinstance(step, dict) and step.get("id") == step_id:
            return step
    return None


def default_step(adapter: dict[str, Any]) -> dict[str, Any]:
    steps = adapter.get("steps") or []
    return steps[0] if steps else {}


def step_fields(step: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not step:
        return []
    return [f for f in (step.get("fields") or []) if isinstance(f, dict)]


def step_needs_captcha(step: dict[str, Any] | None) -> bool:
    return any(f.get("type") == "captcha" for f in step_fields(step))


def resolve_path(body: Any, path: str) -> Any:
    """按 ``a.b.c`` 取值；任一层缺失返回 ``None``。"""
    current = body
    for part in (path or "").split("."):
        if not part:
            continue
        if not isinstance(current, dict):
            return None
        current = current.get(part)
    return current
