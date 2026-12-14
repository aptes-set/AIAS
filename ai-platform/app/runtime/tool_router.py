"""Capability-first tool routing.

The router never sends every schema to the model. It applies hard constraints,
scores a small candidate set, and returns top-k names for the executor. Every
exclusion is recorded in ``filtered_reasons`` for audit; filtered tools are not
candidates and never consume a top-k slot (P3-08).
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Iterable

from .models import DecisionFrame, RoutedTool, TaskContext
from .scope import RISK_ORDER, capability_allowed, stricter_risk

CAPABILITY_RULES: dict[str, tuple[str, ...]] = {
    "recon.http": ("http", "httpx", "probe", "fetch", "request", "curl", "url"),
    "recon.browser": ("browser", "playwright", "screenshot", "har", "dom", "crawl"),
    "recon.js": ("javascript", "js", "bundle", "source", "endpoint", "extract"),
    "auth.login": ("login", "auth", "session", "cookie", "credential", "captcha"),
    "auth.jwt": ("jwt", "token", "jwk", "jws", "alg", "claim"),
    "auth.oauth": ("oauth", "oidc", "redirect", "scope", "authorize"),
    "authz.idor": ("idor", "authorization", "access", "object", "user_id", "profile"),
    "authz.bfla": ("bfla", "function", "role", "admin", "privilege", "endpoint"),
    "web.sqli": ("sql", "sqli", "injection", "query", "database"),
    "web.xss": ("xss", "script", "html", "reflection", "dom"),
    "web.upload": ("upload", "multipart", "file", "extension", "content-type"),
    "web.lfi": ("lfi", "path", "traversal", "file", "include", "read"),
    "web.ssrf": ("ssrf", "server-side", "fetch", "url", "callback", "oob"),
    "web.deserialization": ("deserial", "pickle", "yaml", "java", "gadget"),
    "web.command_injection": ("command", "exec", "shell", "rce", "injection"),
    "business.race": ("race", "concurrent", "parallel", "double", "spend"),
    "business.logic": ("logic", "business", "workflow", "coupon", "order"),
    "network.pivot": ("pivot", "tunnel", "proxy", "socks", "forward"),
    "internal.ad": ("ldap", "kerberos", "smb", "ad", "domain", "bloodhound"),
    "oob.dns": ("dns", "oob", "callback", "collaborator"),
    "oob.http": ("oob", "http", "callback", "collaborator"),
    "report.poc": ("poc", "reproduce", "evidence", "report", "curl", "request"),
    # P2-4：补齐非 web 能力，否则模型输出 cloud./ics./web3./ctf./crypto. 时完全拿不到先验
    "cloud.aws": ("s3", "bucket", "iam", "cloud", "metadata", "registry", "k8s"),
    "cloud.k8s": ("k8s", "kubernetes", "pod", "namespace", "api", "registry"),
    "ics.ot": ("modbus", "s7", "dnp3", "ics", "plc", "scada", "ot"),
    "web3.chain": ("web3", "solidity", "contract", "evm", "chain", "reentrancy"),
    "ctf.flag": ("ctf", "flag", "challenge", "submit", "dasctf"),
    "crypto.attack": ("crypto", "rsa", "aes", "cipher", "nonce", "hash", "xor"),
    "binary.exploit": ("binary", "pwn", "rop", "gadget", "elf", "buffer"),
    "forensics.evidence": ("forensics", "pcap", "memory", "stego", "disk", "artifact"),
    "endpoint.host": ("endpoint", "process", "agent", "host", "edr", "registry"),
    "privacy.scan": ("privacy", "pii", "redact", "leak", "exposure"),
    # 兜底能力：让 tool_search / execute_code 有正经入口（P2-4）
    "tool.discover": ("search", "discover", "tool", "capability", "schema"),
    "code.exec": ("code", "python", "script", "execute", "sandbox", "run"),
}

# ---------------------------------------------------------------------------
# S1-02：34 个 capability → 10 个攻击面阶段
#
# 为什么要有这一层：CAPABILITY_RULES 是"模型能说的最小能力单位"，按漏洞类别切成
# 34 份；但授权判定、ROE 前置判定、证据覆盖率、报告都不需要 34 个粒度，它们要的是
# "这一步落在攻击面的哪个阶段"。阶段就是攻击面推进顺序：
#
#   recon    侦察：把目标摸清楚（发请求 / 开浏览器 / 抠 JS），不带攻击 payload
#   auth     认证：拿到或伪造一个可用身份（登录、JWT、OAuth）
#   authz    授权：拿身份去碰不该碰的对象与功能（IDOR / BFLA）
#   input    输入面：把 payload 送进目标解析器（注入、上传、读取、服务端请求、反序列化）
#   state    状态面：业务状态机与并发（竞态、优惠券、工作流）
#   infra    基础设施面：绕过应用去看底座（横向、AD、云、工控、端点）
#   oob      带外通道：盲打时唯一能产出证据的回连通道（DNS / HTTP）
#   analysis 分析面：不打目标，算 / 逆 / 取证（密码学、二进制、取证、链上、CTF、隐私）
#   tool     工具化：让 agent 自己找工具、写脚本（能力兜底）
#   report   报告：把已拿到的证据固化成可复现的 PoC
#
# 归族依据是"这一步在攻击面上做什么"，不是关键词相似度，几处容易归错的说明：
#   * web.ssrf 归 input 不归 oob —— ssrf 是把请求送进目标解析器（输入面本身）；
#     oob.dns / oob.http 才是"收带外回调的通道"，两者在证据链上是发送方与回连方。
#   * cloud.* / ics.ot / endpoint.host 归 infra 不归 input —— 看的是支撑应用的底座。
#   * web3.chain / ctf.flag / privacy.scan 归 analysis —— 它们是"算与判"，不发攻击面
#     上的新动作；binary.exploit / crypto.attack 同理。
#   * code.exec / tool.discover 归 tool 而不是 analysis —— 它们是"能力兜底"，本身不
#     产出结论；report.poc 单独成族，因为它是唯一"把证据变成交付物"的阶段。
#
# 10 个族名必须与 scripts/acceptance_gate.py::c_S1_02 的 ALLOWED_FAMILIES 一致，去重
# 后恰好 10 个；每族至少有一个 capability（tests/test_capability_family.py 钉住）。
# 阶段 → ROE 动作族的映射在 app.intent.taxonomy.roe_family()。
CAPABILITY_FAMILY: dict[str, str] = {
    # recon：只做"看见"，不改目标状态
    "recon.http": "recon",
    "recon.browser": "recon",
    "recon.js": "recon",
    # auth：身份获取/伪造，产物是 session/token
    "auth.login": "auth",
    "auth.jwt": "auth",
    "auth.oauth": "auth",
    # authz：已持有身份之后的对象/功能越权判定
    "authz.idor": "authz",
    "authz.bfla": "authz",
    # input：payload 进入目标解析器的全部入口
    "web.sqli": "input",
    "web.xss": "input",
    "web.upload": "input",
    "web.lfi": "input",
    "web.ssrf": "input",
    "web.deserialization": "input",
    "web.command_injection": "input",
    # state：业务状态机与并发，产物是"状态被改变"的证据
    "business.race": "state",
    "business.logic": "state",
    # infra：应用之下的底座（网络/AD/云/工控/端点）
    "network.pivot": "infra",
    "internal.ad": "infra",
    "cloud.aws": "infra",
    "cloud.k8s": "infra",
    "ics.ot": "infra",
    "endpoint.host": "infra",
    # oob：带外回连通道（盲注/SSRF/命令注入的证据来源）
    "oob.dns": "oob",
    "oob.http": "oob",
    # analysis：不打目标，算/逆/取证
    "crypto.attack": "analysis",
    "binary.exploit": "analysis",
    "forensics.evidence": "analysis",
    "web3.chain": "analysis",
    "ctf.flag": "analysis",
    "privacy.scan": "analysis",
    # tool：能力兜底（找工具 / 写脚本）
    "tool.discover": "tool",
    "code.exec": "tool",
    # report：把证据固化成交付物
    "report.poc": "report",
}

# S1-02：FOCUS 里允许"没有独立 capability"的键。只放真被别的 capability 承载的：
# stego（隐写）是取证的一个子类，34 个 capability 里没有 stego.*，它的判别关键词
# "stego/隐写" 已经写在 CAPABILITY_RULES["forensics.evidence"] 里，由取证能力承载。
# 其余 FOCUS 键都必须落到至少一个 capability 上（见 taxonomy.FOCUS_CAPABILITY 与
# tests/test_capability_family.py 的可达性断言），所以这里刻意只留一个键。
FOCUS_EXEMPT: dict[str, str] = {
    "stego": "隐写是取证子类：无独立 capability，关键词 stego/隐写 由 forensics.evidence 承载",
}

# S1-02 ↔ ROE 对齐：动作工具 → 攻击面阶段。
# roe_gate.TOOL_FAMILIES 按"动作语义"分三族（construct/logic/authz），阶段按"攻击面
# 位置"分十族，两张表说的是同一批工具，必须能对上：对不上就说明同一个工具在路由层
# 是"输入面"、在 ROE 层却是别的东西，审计链会断。判定规则：
#   1. 阶段 → ROE 族由 taxonomy.roe_family() 单值给出（STAGE_ROE_FAMILY）；
#   2. 工具 → 阶段按"它主要产出哪一阶段的证据"判定；
#   3. 凡是 CAPABILITY_TOOL_BOOST 已把它列在某能力下的工具，声明的阶段必须落在
#      那批能力的阶段集合里（测试双向断言，别指望注释）。
TOOL_STAGE: dict[str, str] = {
    # 造请求的原语：主证据是侦察阶段的交换（raw_http 同义）
    "http_request": "recon",
    "raw_http": "recon",
    "crawl_website": "recon",
    "browser_capture": "recon",
    # 代码/沙箱执行面
    "execute_code": "tool",
    "sandbox_http": "tool",
    # 造会话：产物是"身份已成立"，归认证阶段（ROE 侧仍是 construct）
    "session_create": "auth",
    # 把 payload 送进目标：上传 / 注入扫描 / 漏洞模板批量验证
    "file_upload": "input",
    "sqlmap_scan": "input",
    "nuclei_scan": "input",
    # 协议与主机面
    "protocol_probe": "infra",
    # 业务状态机与参数变异
    "mutate_compare": "state",
    "infer_state_machine": "state",
    # 身份假设与越权对比
    "credential_use": "authz",
    "session_switch": "authz",
    "authz_compare": "authz",
}

# 规则 3 的两个例外，白纸黑字列出来，测试会双向钉住（既不能漏，也不能当免费通行证）：
# 1) UNBOOSTED：roe_gate 有、但 CAPABILITY_TOOL_BOOST 没收录的工具。boost 表只收
#    "产出证据类"的工具，这四个是纯动作工具（file_upload 属 web.upload 却没被列进
#    它的 boost，是同类的表内欠账，S1-02 不改三表，只能在这里按语义声明阶段）。
TOOL_STAGE_UNBOOSTED: frozenset[str] = frozenset({
    "raw_http", "nuclei_scan", "authz_compare", "file_upload",
})

# 2) CARRIER_OVERRIDE：被 boost 承载、但 ROE 动作语义与承载阶段不同的工具。阶段必须按
#    动作判，不能按承载判，否则 roe_family() 的判定就和 roe_gate.family_of() 打架。
TOOL_STAGE_CARRIER_OVERRIDE: dict[str, str] = {
    "credential_use": (
        "auth.login 列出它是因为登录需要凭据；但 ROE 语义里它是「用凭证假设身份」"
        "（roe_gate 判 authz），阶段按动作判 authz，不按承载判 auth"
    ),
}

# Domains a capability may use; stops CTF/crypto tools leaking into web authz.
CAPABILITY_DOMAINS: dict[str, set[str]] = {
    "recon.http": {"web", "network", "sandbox"},
    "recon.browser": {"web"},
    "recon.js": {"web"},
    "auth.login": {"auth", "web"},
    "auth.jwt": {"auth", "web", "crypto"},
    "auth.oauth": {"auth", "web"},
    "authz.idor": {"auth", "web"},
    "authz.bfla": {"auth", "web"},
    "web.sqli": {"web"},
    "web.xss": {"web"},
    "web.upload": {"web"},
    "web.lfi": {"web"},
    "web.ssrf": {"web"},
    "web.deserialization": {"web"},
    "web.command_injection": {"web"},
    # S1-01: OOB 回连通道必须与发送方同域，否则全库工具都能在 oob.* 下入选 top-k，
    # 把唯一能产出盲注/SSRF/命令注入证据的两个工具挤掉（证据完整性 15 分就死在这里）。
    "oob.dns": {"web", "network"},
    "oob.http": {"web", "network"},
    "business.race": {"web", "business"},
    "business.logic": {"web", "business"},
    "network.pivot": {"network"},
    "internal.ad": {"ad", "network"},
    "report.poc": {"web", "evidence", "utility"},
    "cloud.aws": {"cloud", "network", "web"},
    "cloud.k8s": {"cloud", "network"},
    "ics.ot": {"ics", "network"},
    "web3.chain": {"web3", "crypto", "web"},
    "ctf.flag": {"ctf", "web", "utility", "sandbox"},
    "crypto.attack": {"crypto", "utility"},
    "binary.exploit": {"binary", "sandbox"},
    "forensics.evidence": {"forensics", "utility"},
    "endpoint.host": {"endpoint", "network"},
    "privacy.scan": {"privacy", "utility"},
    "tool.discover": {"utility", "web", "network", "cloud", "ctf", "crypto",
                      "binary", "forensics", "ics", "web3", "ad", "endpoint", "privacy", "sandbox"},
    "code.exec": {"sandbox", "utility", "web", "network", "any"},
}

# Direct, manually curated boosts. These are not learned.
CAPABILITY_TOOL_BOOST: dict[str, tuple[str, ...]] = {
    "recon.http": ("http_request", "crawl_website", "security_headers_check", "dns_lookup", "port_scan"),
    "recon.browser": ("browser_capture", "crawl_website"),
    "recon.js": ("js_extract_apis", "analyze_js", "fetch_js_content"),
    "auth.login": ("session_create", "credential_use", "http_request", "captcha_submit"),
    "auth.jwt": ("jwt_analyze", "decode_jwt"),
    "auth.oauth": ("http_request", "open_redirect_check"),
    "authz.idor": ("http_request", "mutate_compare", "session_create", "session_switch", "browser_capture"),
    "authz.bfla": ("http_request", "mutate_compare", "session_create"),
    "web.sqli": ("sqlmap_scan", "mutate_compare", "http_request"),
    "web.xss": ("http_request", "browser_capture", "mutate_compare"),
    "web.upload": ("http_request", "browser_capture"),
    "web.lfi": ("http_request", "mutate_compare"),
    "web.ssrf": ("http_request", "mutate_compare", "dns_lookup"),
    "web.deserialization": ("http_request", "mutate_compare"),
    "web.command_injection": ("http_request", "mutate_compare"),
    # S1-01: 两个已建好的 OOB 工具此前拿不到任何 boost（cap_score 停在语义分），
    # 在 top-8 竞争里被 http_request(prior 0.20) 挤掉。
    "oob.dns": ("oob_probe", "oob_poll", "dns_lookup"),
    "oob.http": ("oob_probe", "oob_poll", "http_request"),
    "business.race": ("http_request", "mutate_compare"),
    "business.logic": ("http_request", "infer_state_machine", "mutate_compare"),
    "network.pivot": ("port_scan", "protocol_probe", "dns_lookup"),
    "internal.ad": ("ldap_search", "ldap_filter_check", "adcs_web_check"),
    "report.poc": ("finding_create", "evidence_get", "attack_chain_build", "http_request"),
    "cloud.aws": ("s3_bucket_check", "k8s_api_check", "registry_check", "iac_scan"),
    "cloud.k8s": ("k8s_api_check", "registry_check"),
    "ics.ot": ("protocol_probe", "port_scan"),
    "web3.chain": ("http_request", "execute_code"),
    "ctf.flag": ("ctf_login", "ctf_list_challenges", "ctf_download_attachment",
                 "ctf_submit_flag", "ctf_dasctf_submit"),
    "crypto.attack": ("analyze_crypto", "execute_code", "decode_base64"),
    "binary.exploit": ("execute_code", "file_type_check"),
    "forensics.evidence": ("evidence_get", "execute_code"),
    "endpoint.host": ("port_scan", "protocol_probe"),
    "privacy.scan": ("evidence_get", "analyze_js"),
    "tool.discover": ("tool_search", "execute_code"),
    "code.exec": ("execute_code", "sandbox_http", "tool_search"),
}

# Small static prior for tools that produce evidence rather than setup.
TOOL_PRIOR: dict[str, float] = {
    "http_request": 0.20,
    "mutate_compare": 0.18,
    "browser_capture": 0.12,
    "crawl_website": 0.10,
    "sqlmap_scan": 0.16,
    "session_create": 0.04,
    "session_switch": 0.04,
    "captcha_submit": 0.02,
    "finding_create": 0.12,
    "evidence_get": 0.10,
    # P2-4：tool_search / execute_code 是“能力兜底”，必须能进 top-k，
    # 否则模型想找工具/写脚本时永远看不到它们。
    "tool_search": 0.14,
    "execute_code": 0.08,
}

# P2-4：当没有任何强匹配（best score 低于这个阈值）时，强制把兜底工具塞进 top-k。
_FALLBACK_SCORE_THRESHOLD = 0.55
_FALLBACK_TOOLS: tuple[str, ...] = ("tool_search", "execute_code")

# Fallback copy of app.agent.planner.CORE_TOOL_NAMES (that module is read-only).
_RUNTIME_CORE_TOOL_NAMES: frozenset[str] = frozenset({
    "tool_search", "browser_capture", "crawl_website", "fetch_js_content",
    "http_request", "execute_code", "decode_js_strings", "decode_base64",
    "analyze_js", "analyze_crypto", "analyze_dataflow", "analyze_dev_mindset",
    "analyze_psychology", "evidence_get", "search_knowledge",
    "cve_search", "cve_get", "cpe_search", "kev_lookup", "epss_lookup",
    "web_search", "advisory_search", "exploit_search", "community_search",
    "tree_update",
    "attack_chain_build", "finding_create",
    "session_create", "session_switch", "mutate_compare",
    "ctf_login", "ctf_list_challenges", "ctf_download_attachment",
    "ctf_submit_flag", "ctf_dasctf_submit",
})

_TOKEN_RE = re.compile(r"[a-z0-9_]{2,}", re.I)


def _tokens(text: str) -> set[str]:
    return {t.lower() for t in _TOKEN_RE.findall(text or "")}


def capability_stage(capability: str) -> str:
    """能力 → 攻击面阶段（S1-02）；未登记的能力返回空串，不猜阶段。"""
    return CAPABILITY_FAMILY.get(str(capability or "").strip(), "")


def stage_capabilities(stage: str) -> tuple[str, ...]:
    """某阶段下的全部能力，顺序跟 CAPABILITY_RULES 一致（稳定，可写进审计）。

    用途：调用方要按阶段批量授权/批量统计证据覆盖时，不必自己遍历 34 键的字典。
    """
    name = str(stage or "").strip()
    return tuple(cap for cap in CAPABILITY_RULES if CAPABILITY_FAMILY.get(cap) == name)


def _capability_score(capability: str, manifest: dict[str, Any]) -> float:
    rules = CAPABILITY_RULES.get(capability, ())
    if not rules:
        rules = tuple(part for part in capability.replace(".", " ").split() if len(part) > 2)
    blob = " ".join(
        [
            str(manifest.get("name", "")),
            str(manifest.get("description", "")),
            " ".join(manifest.get("domains") or []),
            " ".join(manifest.get("primitives") or []),
        ]
    ).lower()
    if not rules:
        return 0.0
    hits = sum(1 for rule in rules if rule.lower() in blob)
    return min(1.0, hits / max(2, math.ceil(len(rules) / 3)))


def _semantic_score(frame: DecisionFrame, manifest: dict[str, Any]) -> float:
    query = " ".join(
        [
            frame.claim,
            frame.gap,
            frame.next_action,
            frame.required_capability,
            frame.expected_result,
        ]
    )
    q = _tokens(query)
    blob = _tokens(
        " ".join(
            [
                str(manifest.get("name", "")),
                str(manifest.get("description", "")),
                " ".join(manifest.get("domains") or []),
                " ".join(manifest.get("primitives") or []),
                " ".join(manifest.get("evidence_types") or []),
            ]
        )
    )
    if not q or not blob:
        return 0.0
    return min(1.0, len(q & blob) / max(4, math.ceil(len(q) ** 0.5)))


def evidence_type_set(context: TaskContext) -> set[str]:
    kinds: set[str] = set()
    for item in context.evidence_digest or []:
        if not isinstance(item, dict):
            continue
        for key in ("type", "evidence_type"):
            value = str(item.get(key) or "").strip()
            if value:
                kinds.add(value)
    return kinds


def session_active(context: TaskContext) -> bool:
    session = context.session or {}
    if not isinstance(session, dict):
        return bool(session)
    if session.get("active") or session.get("session_id"):
        return True
    return bool(session.get("sessions"))


def _precondition_failure(manifest: dict[str, Any], context: TaskContext) -> str:
    """Evaluate declared manifest preconditions; empty string = satisfied."""
    preconditions = manifest.get("preconditions")
    if not isinstance(preconditions, dict) or not preconditions:
        return ""
    if preconditions.get("requires_session") and not session_active(context):
        return "precondition_failed:requires_session"
    if preconditions.get("forbids_session") and session_active(context):
        return "precondition_failed:forbids_session"
    required_types = {
        str(item) for item in (preconditions.get("requires_evidence_types") or []) if str(item).strip()
    }
    if required_types and not (evidence_type_set(context) & required_types):
        return "precondition_failed:requires_evidence_types"
    if preconditions.get("requires_evidence") and not (context.evidence_digest or []):
        return "precondition_failed:requires_evidence"
    return ""


@dataclass
class RouteOutcome:
    """Top-k tools plus every exclusion that kept them out (audit trail)."""

    tools: list[RoutedTool] = field(default_factory=list)
    filtered_reasons: list[dict[str, str]] = field(default_factory=list)
    empty_reason: str = ""
    # S1-02：本次路由发生在哪个攻击面阶段（空串 = required_capability 未登记）。
    # 审计与 ROE 复核直接读这个字段，不必再拿 capability 去查一遍 34 键的表。
    stage: str = ""

    def __bool__(self) -> bool:
        return bool(self.tools)


class ToolRouter:
    """Pure top-k router; deterministic for tests and cacheable in production."""

    def __init__(self, manifests: Iterable[dict[str, Any]] | None = None, top_k: int = 8):
        self._manifests = list(manifests) if manifests is not None else None
        self.top_k = top_k
        self.core_tool_names = _RUNTIME_CORE_TOOL_NAMES
        self.last_outcome: RouteOutcome | None = None

    def manifests(self) -> list[dict[str, Any]]:
        if self._manifests is not None:
            return self._manifests
        from app.agent.manifest import all_manifests
        from app.runtime.agent_registry import get_agent_registry

        try:
            disabled = get_agent_registry().disabled_tools()
        except Exception:  # noqa: BLE001 - 管理面故障不阻塞旧路由
            disabled = set()
        self._manifests = [m for m in all_manifests()
                           if str(m.get("name") or "") not in disabled]
        return self._manifests

    def route(
        self,
        frame: DecisionFrame,
        context: TaskContext,
        *,
        history: dict[str, dict[str, Any]] | None = None,
        top_k: int | None = None,
        exclude: set[str] | None = None,
    ) -> list[RoutedTool]:
        return self.route_detailed(frame, context, history=history, top_k=top_k,
                                   exclude=exclude).tools

    def route_detailed(
        self,
        frame: DecisionFrame,
        context: TaskContext,
        *,
        history: dict[str, dict[str, Any]] | None = None,
        top_k: int | None = None,
        exclude: set[str] | None = None,
    ) -> RouteOutcome:
        history = history or {}
        exclude = {str(x) for x in (exclude or set()) if x}
        scope = context.scope or {}
        allowed = context.allowed_capabilities or list(scope.get("allowed_capabilities") or [])
        max_risk = RISK_ORDER.get(
            stricter_risk(scope.get("max_risk"), context.max_risk), 3
        )
        denied_domains = set(context.denied_domains or scope.get("denied_domains") or [])
        filtered: list[dict[str, str]] = []
        # S1-02：先定阶段再路由，空结果也要带走阶段（审计要能回答"拒绝的是哪个面"）。
        stage = capability_stage(frame.required_capability)

        # Scope gate first: a capability the task scope does not allow produces
        # an empty route with an explicit reason instead of a guess.
        if not capability_allowed({"allowed_capabilities": allowed}, frame.required_capability):
            outcome = RouteOutcome(
                tools=[],
                filtered_reasons=filtered,
                empty_reason=(
                    f"capability {frame.required_capability} not in scope.allowed_capabilities"
                ),
                stage=stage,
            )
            self.last_outcome = outcome
            return outcome

        candidates: list[RoutedTool] = []
        for manifest in self.manifests():
            name = str(manifest.get("name") or "")
            if not name:
                continue
            risk = str(manifest.get("risk") or "low")
            side_effects = str(manifest.get("side_effects") or "read")
            domains = {str(item) for item in (manifest.get("domains") or [])}

            reason = ""
            if name in exclude:
                # 1B：连续 3 次 invalid_args 的工具本任务内熔断（service._track_invalid_args）
                reason = "disabled_after_invalid_args"
            elif RISK_ORDER.get(risk, 3) > max_risk:
                reason = f"risk_blocked:{risk}>max_risk={max_risk}"
            elif context.read_only and side_effects != "read":
                reason = f"read_only_blocked:side_effects={side_effects}"
            elif manifest.get("implemented") is False:
                reason = "not_implemented"
            elif denied_domains and domains & denied_domains:
                reason = f"domain_denied:{sorted(domains & denied_domains)[0]}"
            else:
                allowed_domains = CAPABILITY_DOMAINS.get(frame.required_capability)
                # 声明 domains=["any"] 的工具（execute_code 这类）不参与域过滤：
                # 否则它在 code.exec 等能力下会被误判成 domain_mismatch，永远进不了 top-k。
                if (allowed_domains and domains and "any" not in domains
                        and not domains.intersection(allowed_domains)):
                    reason = "domain_mismatch:" + ",".join(sorted(domains))
                else:
                    reason = _precondition_failure(manifest, context)
            if reason:
                filtered.append({"tool": name, "reason": reason})
                continue

            cap_score = _capability_score(frame.required_capability, manifest)
            if name in CAPABILITY_TOOL_BOOST.get(frame.required_capability, ()):
                cap_score = max(cap_score, 0.9)
            sem_score = _semantic_score(frame, manifest)
            hist = history.get(name) or {}
            total = max(1, int(hist.get("total", 0)))
            success = min(1.0, float(hist.get("success", 0)) / total)
            evidence = min(1.0, len(manifest.get("evidence_types") or []) / 5.0)
            cost = float(manifest.get("cost", 0.2) or 0.2)
            risk_penalty = (RISK_ORDER.get(risk, 3) - 1) / 3.0

            score = (
                0.40 * sem_score
                + 0.25 * cap_score
                + 0.15 * success
                + 0.10 * evidence
                + 0.05 * (1.0 - min(1.0, cost))
                - 0.05 * risk_penalty
                + TOOL_PRIOR.get(name, 0.0)
            )
            candidates.append(
                RoutedTool(
                    name=name,
                    score=round(score, 6),
                    capability=frame.required_capability if cap_score else "",
                    risk=risk,
                    side_effects=side_effects,
                    requires_approval=bool(manifest.get("requires_approval")),
                    evidence_types=list(manifest.get("evidence_types") or []),
                    reasons={
                        "semantic": round(sem_score, 4),
                        "capability": round(cap_score, 4),
                        "history": round(success, 4),
                        "evidence": round(evidence, 4),
                        "cost": round(cost, 4),
                        "risk_penalty": round(risk_penalty, 4),
                    },
                )
            )

        candidates.sort(key=lambda item: (-item.score, item.name))
        limit = max(1, min(int(top_k or self.top_k), 32))
        tools = candidates[:limit]

        # P2-4：兜底工具可达性。弱匹配时把 tool_search / execute_code 塞进 top-k，
        # 让模型在“没有合适专用工具”时能检索工具或写脚本，而不是被迫用不相干的工具。
        if tools and tools[0].score < _FALLBACK_SCORE_THRESHOLD:
            present = {item.name for item in tools}
            by_name = {item.name: item for item in candidates}
            for fallback in _FALLBACK_TOOLS:
                if fallback in present or fallback not in by_name:
                    continue
                item = by_name[fallback]
                if len(tools) >= limit:
                    tools = tools[: limit - 1]
                # 放在末位，但分数上抬到 0.01 以下的最末位之上，保持排序可读
                tools.append(
                    RoutedTool(
                        name=item.name,
                        score=round(max(item.score, 0.05), 6),
                        capability="tool.discover" if fallback == "tool_search" else "code.exec",
                        risk=item.risk,
                        side_effects=item.side_effects,
                        requires_approval=item.requires_approval,
                        evidence_types=item.evidence_types,
                        reasons={**item.reasons, "fallback": 1.0},
                    )
                )
                present.add(fallback)

        outcome = RouteOutcome(tools=tools, filtered_reasons=filtered, stage=stage)
        if not tools:
            outcome.empty_reason = "no tool satisfies scope/risk/preconditions"
        self.last_outcome = outcome
        return outcome


def route_tools(
    frame: DecisionFrame,
    context: TaskContext,
    manifests: Iterable[dict[str, Any]],
    *,
    history: dict[str, dict[str, Any]] | None = None,
    top_k: int = 8,
) -> list[RoutedTool]:
    return ToolRouter(manifests, top_k=top_k).route(frame, context, history=history)
