"""12 个 v0 原语（ADR-003 §2.4）。

每个原语都要能回答四个问题：**前置是什么、效果是什么、怎么证明成了、失败会长什么样**。
``failure_modes`` / ``retry_space`` / ``verification`` 是规格书没要求、但搜索必需的三项。
"""
from __future__ import annotations

from dataclasses import dataclass, field

from app.catalog.predicates import PREDICATE_IDS


@dataclass(frozen=True)
class Primitive:
    id: str
    name: str
    domain: str
    risk: str
    preconditions: tuple[dict, ...]
    effects: tuple[dict, ...]
    required_tools: tuple[str, ...]
    signal: str                      # 机器可判的信号（ADR-005 的 signal 白名单）
    control_required: bool = True
    cost_requests: int = 1
    failure_modes: tuple[str, ...] = field(default=())
    retry_space: tuple[str, ...] = field(default=())
    source: str = "internal(ADR-003)"
    version: int = 1

    def __post_init__(self) -> None:
        if self.risk not in ("low", "medium", "high", "critical"):
            raise ValueError(f"{self.id}: bad risk {self.risk!r}")
        if not self.preconditions:
            raise ValueError(f"{self.id}: preconditions required")

    def as_payload(self) -> dict:
        """转成落库 payload（与 V9 种子同构，便于比对）。"""
        return {
            "preconditions": list(self.preconditions),
            "effects": list(self.effects),
            "cost": {"requests": self.cost_requests, "tokens": 0},
            "required_tools": list(self.required_tools),
            "verification": {"signal": self.signal, "control_required": self.control_required},
            "failure_modes": list(self.failure_modes),
            "retry_space": list(self.retry_space),
        }


PRIMITIVES: tuple[Primitive, ...] = (
    Primitive(
        "http.read_file", "任意文件读取", "web", "high",
        preconditions=({"predicate": "can_control_input", "args": {"kind": "path_or_param"}},),
        effects=({"predicate": "can_read_file", "args": {"path": "$target_path"}},),
        required_tools=("http_request", "raw_http"),
        signal="body_regex|hash_match",
        failure_modes=("filtered_traversal", "not_found", "auth_required"),
        retry_space=("path_encoding", "path_deepening", "wrapper"),
    ),
    Primitive(
        "http.write_file", "任意文件写入", "web", "high",
        preconditions=({"predicate": "can_control_input", "args": {"kind": "path"}},
                       {"predicate": "can_upload", "args": {"dir": "$target_dir"}}),
        effects=({"predicate": "can_write_file", "args": {"path": "$target_path"}},),
        required_tools=("http_request",),
        signal="hash_match", cost_requests=2,
        failure_modes=("readonly_dir", "filtered_name", "not_executable"),
        retry_space=("extension", "content_type", "name_case"),
    ),
    Primitive(
        "cmd.exec", "命令执行", "any", "critical",
        preconditions=({"predicate": "can_control_input", "args": {"kind": "cmd"}},),
        effects=({"predicate": "can_exec_cmd", "args": {"user": "$user"}},),
        required_tools=("http_request", "raw_http"),
        signal="body_regex|timing_diff|oob_callback",
        failure_modes=("waf_blocked", "no_output", "disable_functions"),
        retry_space=("delimiter", "encoding", "blind_oob"),
    ),
    Primitive(
        "ssti.eval", "模板表达式求值", "web", "critical",
        preconditions=({"predicate": "can_control_input", "args": {"kind": "template"}},),
        effects=({"predicate": "can_eval_template", "args": {"engine": "$engine"}},
                 {"predicate": "can_exec_cmd", "args": {"user": "$user"}}),
        required_tools=("http_request",),
        signal="body_regex",
        failure_modes=("sandboxed_jinja", "no_eval", "filtered_braces"),
        retry_space=("engine_syntax", "filter_bypass"),
    ),
    Primitive(
        "deser.java", "Java 反序列化", "web", "critical",
        preconditions=({"predicate": "can_deserialize", "args": {"ecosystem": "java"}},),
        effects=({"predicate": "can_exec_cmd", "args": {"user": "$user"}},),
        required_tools=("raw_http", "execute_code"),
        signal="oob_callback",
        failure_modes=("no_gadget_on_classpath", "jdk_gadget_blocked", "filter_installed"),
        retry_space=("gadget_chain", "serialization_format"),
    ),
    Primitive(
        "deser.php", "PHP 反序列化/phar", "web", "critical",
        preconditions=({"predicate": "can_deserialize", "args": {"ecosystem": "php"}},
                       {"predicate": "can_write_file", "args": {"path": "$phar_path"}}),
        effects=({"predicate": "can_exec_cmd", "args": {"user": "$user"}},),
        required_tools=("http_request", "raw_http"),
        signal="oob_callback|body_regex", cost_requests=2,
        failure_modes=("no_gadget", "phar_disabled", "metadata_sanitized"),
        retry_space=("gadget_class", "wrapper"),
    ),
    Primitive(
        "ssrf.fetch", "服务端请求伪造", "web", "high",
        preconditions=({"predicate": "can_control_input", "args": {"kind": "url"}},),
        effects=({"predicate": "can_ssrf", "args": {"host_port": "$target"}},
                 {"predicate": "can_reach", "args": {"host": "$target_host", "port": "$target_port"}}),
        required_tools=("http_request",),
        signal="body_regex|timing_diff|oob_callback",
        failure_modes=("allowlist_only", "dns_rebinding_blocked", "no_response"),
        retry_space=("scheme", "encoding", "redirect_chain"),
    ),
    Primitive(
        "auth.session_forge", "会话/令牌伪造", "auth", "critical",
        preconditions=({"predicate": "has_secret", "args": {"kind": "jwt_secret|session_key"}},),
        effects=({"predicate": "can_forge_token", "args": {"scheme": "$scheme"}},
                 {"predicate": "has_session", "args": {"role": "$role"}}),
        required_tools=("execute_code", "http_request"),
        signal="session_diff",
        failure_modes=("strong_secret", "alg_pinned", "server_side_session"),
        retry_space=("alg_confusion", "kid_injection", "key_bruteforce"),
    ),
    Primitive(
        "credential.use", "凭据复用", "any", "high",
        preconditions=({"predicate": "has_credential", "args": {"principal": "$user"}},),
        effects=({"predicate": "has_session", "args": {"role": "$role"}},
                 {"predicate": "is_privileged", "args": {"principal": "$user", "level": "$level"}}),
        required_tools=("session_create", "http_request"),
        signal="session_diff",
        failure_modes=("expired", "mfa_required", "ip_bound"),
        retry_space=("other_endpoint", "other_protocol"),
    ),
    Primitive(
        "pivot.blackbox", "内网通道", "network", "high",
        preconditions=({"predicate": "can_exec_cmd", "args": {"user": "$user"}},),
        effects=({"predicate": "has_pivot", "args": {"network": "$network"}},
                 {"predicate": "can_reach", "args": {"host": "$host", "port": "$port"}}),
        required_tools=("execute_code",),
        signal="timing_diff|body_regex",
        failure_modes=("egress_blocked", "no_binary", "dns_only"),
        retry_space=("tunnel_protocol", "port_fallback"),
    ),
    Primitive(
        "cloud.metadata", "云元数据获取", "cloud", "critical",
        preconditions=({"predicate": "can_ssrf", "args": {"host_port": "169.254.169.254"}},),
        effects=({"predicate": "can_cloud_metadata", "args": {"provider": "$provider"}},
                 {"predicate": "has_credential", "args": {"principal": "$role", "kind": "cloud"}}),
        required_tools=("http_request",),
        signal="body_regex",
        failure_modes=("imdsv2_required", "proxy_strips", "not_cloud"),
        retry_space=("imds_version", "endpoint_variant"),
    ),
    Primitive(
        "upload.write", "上传落地可控文件", "web", "high",
        preconditions=({"predicate": "can_control_input", "args": {"kind": "file"}},),
        effects=({"predicate": "can_upload", "args": {"dir": "$dir"}},),
        required_tools=("http_request",),
        signal="hash_match",
        failure_modes=("type_checked", "renamed", "stored_outside_webroot"),
        retry_space=("double_extension", "content_type", "magic_bytes"),
    ),
)

PRIMITIVE_IDS: frozenset[str] = frozenset(p.id for p in PRIMITIVES)
PRIMITIVE_ARGS: dict[str, dict] = {p.id: {"preconditions": list(p.preconditions),
                                         "effects": list(p.effects)} for p in PRIMITIVES}
_BY_ID = {p.id: p for p in PRIMITIVES}


def producers_of(predicate_id: str) -> tuple[str, ...]:
    """哪些原语能产出该谓词（从 effects 推导，**不手写**）。"""
    return tuple(p.id for p in PRIMITIVES
                 if any(c["predicate"] == predicate_id for c in p.effects))


def consumers_of(predicate_id: str) -> tuple[str, ...]:
    """哪些原语需要该谓词作为前置（从 preconditions 推导）。"""
    return tuple(p.id for p in PRIMITIVES
                 if any(c["predicate"] == predicate_id for c in p.preconditions))


PRODUCERS: dict[str, tuple[str, ...]] = {pid: producers_of(pid) for pid in PREDICATE_IDS}
CONSUMERS: dict[str, tuple[str, ...]] = {pid: consumers_of(pid) for pid in PREDICATE_IDS}


def get_primitive(primitive_id: str) -> Primitive | None:
    return _BY_ID.get(primitive_id)


def tools_of(primitive_id: str) -> tuple[str, ...]:
    p = _BY_ID.get(primitive_id)
    return p.required_tools if p else ()
