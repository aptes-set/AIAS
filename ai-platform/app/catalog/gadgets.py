"""Gadget 目录（ADR-003 §2.5）。

每个 gadget 必须能回答四件事：
1. 适用什么**版本/库**（否则只是噪音）；
2. 需要什么**入口**（反序列化/模板/表达式）；
3. 产生什么**效果**（用谓词表达，和原语共用一套词汇）；
4. **怎么验证**（带外回调优先）与**为什么失败**。

注意：这里只登记"机制"，不含任何题目/题解/flag——符合无题解约束。
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Gadget:
    id: str
    name: str
    ecosystem: str                     # java | php | python | dotnet | node | browser
    libraries: tuple[str, ...]
    preconditions: tuple[dict, ...]
    effects: tuple[dict, ...]
    verification: dict
    failure_reasons: tuple[str, ...] = field(default=())
    source: str = "internal(ADR-003)"
    version: int = 1

    def as_payload(self) -> dict:
        return {
            "libraries": list(self.libraries),
            "preconditions": list(self.preconditions),
            "effects": list(self.effects),
            "verification": dict(self.verification),
            "failure_reasons": list(self.failure_reasons),
        }


# 统一的"读文件"效果，供各生态复用
def _cmd(user: str = "$user") -> tuple[dict, ...]:
    return ({"predicate": "can_exec_cmd", "args": {"user": user}},)


GADGETS: tuple[Gadget, ...] = (
    Gadget(
        "java.cc6", "CommonsCollections6 反序列化", "java",
        libraries=("commons-collections:3.2.1", "commons-collections:3.2.2"),
        preconditions=(
            {"predicate": "can_deserialize", "args": {"ecosystem": "java"}},
            {"predicate": "has_vuln", "args": {"component": "commons-collections", "range": "<3.2.2"}},
        ),
        effects=_cmd(),
        verification={"signal": "oob_callback", "channel": "dns", "control_required": True},
        failure_reasons=("no_cc_on_classpath", "jdk_gadget_blocked", "serial_filter"),
    ),
    Gadget(
        "java.jndi", "JNDI 注入（Log4j / Fastjson）", "java",
        libraries=("log4j-core:<2.17", "fastjson:<1.2.83"),
        preconditions=(
            {"predicate": "can_control_input", "args": {"kind": "text"}},
            {"predicate": "has_vuln", "args": {"component": "log4j|fastjson", "range": "<fixed"}},
        ),
        effects=_cmd(),
        verification={"signal": "oob_callback", "channel": "ldap", "control_required": True},
        failure_reasons=("no_outbound", "jdk_trusturlcodebase_false", "patch_applied"),
    ),
    Gadget(
        "php.laravel.rce", "Laravel 反序列化链", "php",
        libraries=("laravel/framework:<8.4.2",),
        preconditions=(
            {"predicate": "can_deserialize", "args": {"ecosystem": "php"}},
            {"predicate": "has_vuln", "args": {"component": "laravel/framework", "range": "<8.4.2"}},
        ),
        effects=_cmd(),
        verification={"signal": "body_regex|oob_callback", "control_required": True},
        failure_reasons=("app_key_missing", "no_gadget", "metadata_sanitized"),
    ),
    Gadget(
        "php.monolog", "Monolog 反序列化链", "php",
        libraries=("monolog/monolog:<2.0",),
        preconditions=(
            {"predicate": "can_deserialize", "args": {"ecosystem": "php"}},
            {"predicate": "can_write_file", "args": {"path": "$phar_path"}},
            {"predicate": "has_vuln", "args": {"component": "monolog/monolog", "range": "<2.0"}},
        ),
        effects=_cmd(),
        verification={"signal": "oob_callback", "control_required": True},
        failure_reasons=("phar_disabled", "no_gadget"),
    ),
    Gadget(
        "python.pickle", "pickle 反序列化", "python",
        libraries=("python:>=3.6",),
        preconditions=(
            {"predicate": "can_deserialize", "args": {"ecosystem": "python"}},
        ),
        effects=_cmd(),
        verification={"signal": "oob_callback", "control_required": True},
        failure_reasons=("restricted_unpickler", "signed_payload", "no_exec"),
    ),
    Gadget(
        "dotnet.typeconfuse", "TypeConfuseDelegate / BinaryFormatter", "dotnet",
        libraries=("Newtonsoft.Json:<13.0.1", "System.Runtime.Serialization.Formatters"),
        preconditions=(
            {"predicate": "can_deserialize", "args": {"ecosystem": "dotnet"}},
        ),
        effects=_cmd(),
        verification={"signal": "oob_callback", "control_required": True},
        failure_reasons=("binder_restricted", "formatter_disabled"),
    ),
    Gadget(
        "node.prototype_pollution", "原型链污染 → RCE", "node",
        libraries=("lodash:<4.17.21", "express:<4.17.3"),
        preconditions=(
            {"predicate": "can_control_input", "args": {"kind": "json"}},
        ),
        effects=_cmd(),
        verification={"signal": "body_regex|oob_callback", "control_required": True},
        failure_reasons=("frozen_prototype", "no_sink", "sanitized_merge"),
    ),
    # ---- 浏览器（A5-5）：不是反序列化链，而是"浏览器侧入口 → 影响"的链 ----
    Gadget(
        "browser.dom_xss", "DOM XSS → 会话窃取 / 浏览器侧 SSRF", "browser",
        libraries=("browser:dom", "csp:unsafe-inline|missing"),
        preconditions=(
            {"predicate": "can_control_input", "args": {"where": "$source", "kind": "html"}},
            {"predicate": "can_reach", "args": {"host": "$victim", "port": 443}},
        ),
        effects=(
            {"predicate": "has_session", "args": {"role": "$victim"}},
            {"predicate": "can_ssrf", "args": {"host_port": "$internal"}},
        ),
        verification={"signal": "browser_dialog|oob_callback", "control_required": True},
        failure_reasons=("csp_blocked", "sink_not_reached", "httponly_cookie",
                         "encoding_sanitized"),
    ),
    Gadget(
        "browser.electron_node_integration", "Electron nodeIntegration → 客户端 RCE", "browser",
        libraries=("electron:<12.0.0", "electron:<14.0.0"),
        preconditions=(
            {"predicate": "has_vuln", "args": {"component": "electron", "range": "<12.0.0"}},
            {"predicate": "can_control_input", "args": {"kind": "html"}},
        ),
        effects=(
            {"predicate": "can_exec_cmd", "args": {"user": "$client"}},
            {"predicate": "can_read_file", "args": {"path": "*"}},
        ),
        verification={"signal": "oob_callback", "control_required": True},
        failure_reasons=("context_isolation", "node_integration_off", "sandbox_on",
                         "asar_integrity"),
    ),
)

GADGET_IDS: frozenset[str] = frozenset(g.id for g in GADGETS)


def get_gadget(gadget_id: str) -> Gadget | None:
    return next((g for g in GADGETS if g.id == gadget_id), None)


def gadgets_for(ecosystem: str) -> list[Gadget]:
    return [g for g in GADGETS if g.ecosystem == ecosystem]
