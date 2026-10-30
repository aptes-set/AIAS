"""20 个谓词（ADR-002 §2.2）。

**单一真值源**：``produced_by`` / ``consumed_by`` 不在这里手写，而是由
``app/catalog/primitives.py`` 的原语 ``preconditions/effects`` 推导出来。
手写两处必然漂移——这是本项目已经吃过亏的地方（doc/code/DB 三处不一致）。

``origins`` 说明一条事实**从哪来**：
- ``recon``     ：侦察/解析直接从响应得出（如参数可控、端口可达）
- ``primitive`` ：某个原语执行成功后的效果
- ``grounding`` ：从观测内容里"读出来"的（如文件里发现密钥）
"""
from __future__ import annotations

from dataclasses import dataclass, field

ARG_TYPES = ("path", "string", "int", "host", "principal", "where")
ORIGINS = ("recon", "primitive", "grounding")


@dataclass(frozen=True)
class Predicate:
    id: str
    name: str
    args: dict[str, str]
    domain: str = "any"
    origins: tuple[str, ...] = ("grounding",)
    grounding: str = "deterministic_first"
    evidence_schema: dict = field(default_factory=dict)
    version: int = 1

    def __post_init__(self) -> None:
        for arg, kind in self.args.items():
            if kind not in ARG_TYPES:
                raise ValueError(f"{self.id}.{arg}: unknown arg type {kind!r}")
        for origin in self.origins:
            if origin not in ORIGINS:
                raise ValueError(f"{self.id}: unknown origin {origin!r}")

    def as_seed(self, produced_by: tuple[str, ...], consumed_by: tuple[str, ...]) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "args_schema": self.args,
            "domain": self.domain,
            "origins": list(self.origins),
            "grounding": self.grounding,
            "evidence_schema": self.evidence_schema,
            "produced_by": list(produced_by),
            "consumed_by": list(consumed_by),
            "version": self.version,
        }


PREDICATES: tuple[Predicate, ...] = (
    Predicate("can_control_input", "入口值可控", {"where": "where", "kind": "string"},
              origins=("recon", "grounding"),
              evidence_schema={"kind": "input_control", "fields": ["where", "kind", "control_id", "probe_id"]}),
    Predicate("can_read_file", "可读任意文件", {"path": "path"},
              origins=("primitive", "grounding"),
              evidence_schema={"kind": "file_read", "fields": ["path", "sha256", "snippet"]}),
    Predicate("can_write_file", "可写任意文件", {"path": "path"},
              origins=("primitive", "grounding"),
              evidence_schema={"kind": "file_write", "fields": ["path", "sha256", "readback"]}),
    Predicate("can_exec_cmd", "可执行系统命令", {"user": "string"},
              origins=("primitive", "grounding"),
              evidence_schema={"kind": "cmd_exec", "fields": ["user", "stdout_sha256", "oob_token"]}),
    Predicate("can_eval_template", "模板表达式可求值", {"engine": "string"}, domain="web",
              origins=("primitive",),
              evidence_schema={"kind": "template_eval", "fields": ["engine", "expr", "result"]}),
    Predicate("can_deserialize", "存在反序列化入口", {"ecosystem": "string"}, domain="web",
              origins=("recon", "grounding"),
              evidence_schema={"kind": "deser_entry", "fields": ["ecosystem", "entry", "callback"]}),
    Predicate("can_ssrf", "服务端请求可控", {"host_port": "string"}, domain="web",
              origins=("primitive", "grounding"),
              evidence_schema={"kind": "ssrf", "fields": ["target", "response_excerpt", "oob_token"]}),
    Predicate("can_redirect", "开放重定向", {"url": "string"}, domain="web",
              origins=("recon", "grounding"),
              evidence_schema={"kind": "redirect", "fields": ["location_header"]}),
    Predicate("can_upload", "可上传可控文件", {"dir": "path"}, domain="web",
              origins=("primitive", "grounding"),
              evidence_schema={"kind": "upload", "fields": ["dir", "name", "sha256"]}),
    Predicate("has_credential", "持有可用凭据", {"principal": "string", "kind": "string"},
              origins=("primitive", "grounding"),
              evidence_schema={"kind": "credential", "fields": ["principal", "login_status"]}),
    Predicate("has_session", "持有有效会话", {"role": "string"},
              origins=("primitive", "grounding"),
              evidence_schema={"kind": "session", "fields": ["role", "probe_url", "status"]}),
    Predicate("can_forge_token", "可伪造令牌", {"scheme": "string"}, domain="auth",
              origins=("primitive",),
              evidence_schema={"kind": "token_forge", "fields": ["scheme", "forged_id", "accepted_at"]}),
    Predicate("has_secret", "泄露密钥/口令", {"kind": "string"},
              origins=("grounding",),
              evidence_schema={"kind": "secret", "fields": ["kind", "sha256", "pattern"]}),
    Predicate("is_privileged", "主体具备权限级别", {"principal": "string", "level": "string"},
              origins=("primitive", "grounding"),
              evidence_schema={"kind": "privilege", "fields": ["principal", "level", "admin_url", "status"]}),
    Predicate("has_data", "可读取某类数据", {"class": "string"},
              origins=("primitive", "grounding"),
              evidence_schema={"kind": "data_access", "fields": ["class", "sample_fields", "count"]}),
    Predicate("can_reach", "网络可达", {"host": "host", "port": "int"}, domain="network",
              origins=("recon", "primitive", "grounding"),
              evidence_schema={"kind": "reach", "fields": ["host", "port", "banner_sha256"]}),
    Predicate("has_pivot", "具备内网通道", {"network": "string"}, domain="network",
              origins=("primitive",),
              evidence_schema={"kind": "pivot", "fields": ["network", "via", "probe"]}),
    Predicate("can_cloud_metadata", "可达云元数据", {"provider": "string"}, domain="cloud",
              origins=("primitive",),
              evidence_schema={"kind": "cloud_metadata", "fields": ["provider", "endpoint", "credential_shape"]}),
    Predicate("has_vuln", "已知漏洞适用", {"component": "string", "range": "string"},
              origins=("recon", "grounding"),
              evidence_schema={"kind": "known_vuln", "fields": ["cve", "version", "advisory_url", "matched_rule"]}),
    Predicate("has_oob_channel", "具备带外通道", {"channel": "string"},
              origins=("recon", "grounding"),
              evidence_schema={"kind": "oob", "fields": ["channel", "token", "received_at"]}),
)

PREDICATE_IDS: frozenset[str] = frozenset(p.id for p in PREDICATES)
PREDICATE_ARGS: dict[str, dict[str, str]] = {p.id: dict(p.args) for p in PREDICATES}


def is_known_predicate(predicate: str) -> bool:
    return predicate in PREDICATE_IDS


# 目标预设：目标不是新词汇，只是"带参数的谓词"（ADR-002 末）
GOAL_PRESETS: dict[str, dict] = {
    "flag": {"predicate": "can_read_file", "args": {"path": "/flag"}},
    "shell": {"predicate": "can_exec_cmd", "args": {"user": "*"}},
    "admin": {"predicate": "has_session", "args": {"role": "admin"}},
    "data": {"predicate": "has_data", "args": {"class": "*"}},
}
