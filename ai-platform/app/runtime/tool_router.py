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

        self._manifests = all_manifests()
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

        # Scope gate first: a capability the task scope does not allow produces
        # an empty route with an explicit reason instead of a guess.
        if not capability_allowed({"allowed_capabilities": allowed}, frame.required_capability):
            outcome = RouteOutcome(
                tools=[],
                filtered_reasons=filtered,
                empty_reason=(
                    f"capability {frame.required_capability} not in scope.allowed_capabilities"
                ),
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

        outcome = RouteOutcome(tools=tools, filtered_reasons=filtered)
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
