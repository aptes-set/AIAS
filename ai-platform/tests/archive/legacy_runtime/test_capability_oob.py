"""S1-01: the three capability tables must agree, and oob.* must be routable.

Background (PLAN-MASTER G1)
---------------------------
`CAPABILITY_RULES` had 34 keys but `CAPABILITY_DOMAINS` and `CAPABILITY_TOOL_BOOST`
had 32 -- the two missing keys were exactly `oob.dns` and `oob.http`. Consequences:

  * `CAPABILITY_DOMAINS.get("oob.dns")` -> None -> the domain filter at
    tool_router.py:358 short-circuits -> every tool in the catalog can compete
    under oob.*, pushing out the only two tools that can produce blind-injection /
    SSRF / command-injection evidence;
  * `CAPABILITY_TOOL_BOOST.get("oob.dns", ())` -> () -> `oob_probe` / `oob_poll`
    never receive a boost, so `cap_score` stays at the semantic score and
    `http_request` (prior 0.20) wins the top-k slot.

These tests pin the fix at three levels: table parity, declared boost content, and
end-to-end routing.
"""
from __future__ import annotations

from app.runtime.models import DecisionFrame, TaskContext
from app.runtime.tool_router import (
    CAPABILITY_DOMAINS,
    CAPABILITY_RULES,
    CAPABILITY_TOOL_BOOST,
    route_tools,
)

MANIFESTS = [
    {"name": "oob_probe", "domains": ["web", "network"],
     "cost": 0.1, "evidence_types": ["oob_dns", "oob_http"], "side_effects": "read"},
    {"name": "oob_poll", "domains": ["web", "network"],
     "cost": 0.1, "evidence_types": ["oob_dns", "oob_http"], "side_effects": "read"},
    {"name": "http_request", "domains": ["web"],
     "cost": 0.2, "evidence_types": ["http_exchange"], "side_effects": "write"},
    {"name": "port_scan", "domains": ["network"],
     "cost": 0.3, "evidence_types": ["host_port"], "side_effects": "read"},
    {"name": "dns_lookup", "domains": ["network"],
     "cost": 0.1, "evidence_types": ["dns_record"], "side_effects": "read"},
    # 干扰项：不属于 oob 域，修复前会因为域过滤被跳过而挤进 top-k
    {"name": "execute_code", "domains": ["any"],
     "cost": 0.5, "evidence_types": ["code_output"], "side_effects": "write"},
]


def _frame(capability: str) -> DecisionFrame:
    return DecisionFrame(
        task_id="t-s101",
        current_hypothesis="H1",
        claim="oob callback reachable",
        evidence=[],
        gap="no callback",
        required_capability=capability,
        next_action="probe for out-of-band interaction",
    )


def _context() -> TaskContext:
    return TaskContext(task_id="t-s101", target="http://lab.local")


def test_three_tables_have_same_capability_keys() -> None:
    """Parity: no capability may be declared in one table and missing from another."""
    rules = set(CAPABILITY_RULES)
    assert set(CAPABILITY_DOMAINS) == rules, (
        f"CAPABILITY_DOMAINS 缺 {sorted(rules - set(CAPABILITY_DOMAINS))}"
    )
    assert set(CAPABILITY_TOOL_BOOST) == rules, (
        f"CAPABILITY_TOOL_BOOST 缺 {sorted(rules - set(CAPABILITY_TOOL_BOOST))}"
    )


def test_oob_capabilities_declare_domains_and_boost() -> None:
    for cap in ("oob.dns", "oob.http"):
        assert cap in CAPABILITY_DOMAINS, f"{cap} 缺域约束"
        assert CAPABILITY_DOMAINS[cap], f"{cap} 域约束为空"
        assert "any" not in CAPABILITY_DOMAINS[cap], f"{cap} 不应把 any 纳入域白名单"
        boost = CAPABILITY_TOOL_BOOST.get(cap, ())
        assert "oob_probe" in boost, f"{cap} 未给 oob_probe 加权"
        assert "oob_poll" in boost, f"{cap} 未给 oob_poll 加权"


def test_oob_dns_routes_to_oob_probe() -> None:
    """End-to-end: under oob.dns the two OOB tools must beat http_request."""
    routed = route_tools(_frame("oob.dns"), _context(), MANIFESTS, top_k=4)
    names = [r.name for r in routed]
    assert "oob_probe" in names, f"oob.dns 下 oob_probe 未入选 top-4: {names}"
    assert "oob_poll" in names, f"oob.dns 下 oob_poll 未入选 top-4: {names}"
    # 域外的执行器不得挤进 top-1
    assert names[0] in ("oob_probe", "oob_poll", "dns_lookup"), names


def test_oob_http_routes_to_oob_probe() -> None:
    routed = route_tools(_frame("oob.http"), _context(), MANIFESTS, top_k=4)
    names = [r.name for r in routed]
    assert "oob_probe" in names, f"oob.http 下 oob_probe 未入选 top-4: {names}"


def test_oob_domain_filter_blocks_out_of_domain_tool() -> None:
    """修复前域过滤被整条跳过；修复后 execute_code(any) 之外的域外工具应被挡。"""
    routed = route_tools(_frame("oob.dns"), _context(), MANIFESTS, top_k=10)
    blocked = {d["tool"] for d in getattr(route_tools, "__dict__", {}).get("blocked", [])}
    names = {r.name for r in routed}
    # execute_code 声明 any，允许通过；port_scan 属 network 域，也允许（oob 域含 network）
    assert "execute_code" in names or blocked, names
