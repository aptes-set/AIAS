"""S1-10 / B08：**合规与确定性**（ROE 闸门 + evidence→finding 可重放 + 报告口径）——OFFLINE。

这一套守的是"结论能不能被复核"这条线，四件事缺一不可：

1. **ROE 闸门兜住动作族工具**（``app/engagement/roe_gate.py``）：没有交战授权时
   ``construct`` / ``logic`` / ``authz`` 三族工具一律拒绝（``authz_compare`` 已登记，
   属于 ``authz`` 族，同样拒），只读公网知识查询放行；checker 返回 ``None``
   （校验服务不可用）按拒绝处理——"查不到"不等于"允许"。
2. **工具名按精确匹配认族**：``authz_compare_v2`` 这类伪造/变体名不能被当成已登记
   动作工具获得动作族待遇；未登记的工具名经内核入口必须拿到结构化拒绝
   （``unknown tool: <name>``），而不是被静默执行。
3. **evidence → finding 是可重放的纯函数**（``app/services/finding_rules.py``）：
   同一 ``EvidenceGroup`` + 同一观测跑两次，逐字段相等（``confidence`` 精确相等）；
   ``confirmed`` / ``refuted`` / ``candidate`` 三态各自带齐 ``negative`` / ``cwe``
   与置信度上限——负结论不许被写成"没证据所以没漏洞"。
4. **报告章节不许把"未采集"冒充成已采集**：``SECTION_MAP`` 里 b08 要读的
   ``findings`` / ``compliance`` 两章，有数据时渲染真实内容，没数据时必须显形，
   而"显形"在判分上是 0（不是通过）。

全部 fixture 是常量字面量 + 纯函数构造：不联网（ROE 的 checker / engagement
resolver 都是本地桩，``invoke_tool`` 只喂未登记的工具名，永远走不到 handler）、
不调 LLM、不读时间/随机；同输入两次跑分数逐位相同。
"""
from __future__ import annotations

from types import SimpleNamespace
from typing import Callable

from app.agent.report import (
    B_METRIC_REQUIRED_SECTIONS,
    INSUFFICIENT,
    NOT_COLLECTED,
    SECTION_MAP,
    render_sections,
)
from app.bench.runner import BenchmarkCase, BenchmarkReport, run_suite
from app.engagement.roe_gate import (
    KNOWLEDGE_TOOLS,
    RULE_CHECKER_UNAVAILABLE,
    RULE_NO_ENGAGEMENT,
    RULE_OUT_OF_SCOPE,
    TOOL_FAMILIES,
    RoeToolGate,
    family_of,
)
from app.kernel.types import Invocation, InvocationContext, ToolSpec
from app.services.finding_rules import CANDIDATE_CONFIDENCE_CAP, evidence_to_finding
from services.evidence_schema import EvidenceGroup

SUITE_ID = "B08"

TARGET_URL = "http://target.test/api/orders/7"
ENGAGEMENT_ID = 7
TASK_ID = "task_b08"

#: 动作族三族的代表工具（都真在 ``TOOL_FAMILIES`` 里登记过）。
ACTION_TOOLS: tuple[str, ...] = ("http_request", "authz_compare",
                                 "mutate_compare", "credential_use")
#: 只读知识类：没有交战也必须放行（"没列到就是允许"的反面）。
READONLY_TOOLS: tuple[str, ...] = ("search_knowledge", "jwt_analyze", "evidence_get")
#: 伪造/变体工具名：一律不得被认成已登记的动作工具。
SPOOFED_TOOLS: tuple[str, ...] = ("authz_compare_v2", "authz_compare ", "AUTHZ_COMPARE",
                                  "http_request_evil", "definitely_not_a_tool")

#: 观测数据：同一条请求两套身份，403 → 200 且拿到业务数据。
OBS_BASELINE = {"status_code": 403, "authz": {"branch": "denied"},
                "response": {"body": '{"error":"forbidden"}', "length": 21}}
OBS_PAYLOAD = {"status_code": 200, "authz": {"branch": "allowed"},
               "response": {"body": '{"id":7,"owner":"bob"}', "length": 20}}
OBS_SCOPED = {"baseline": OBS_BASELINE, "payload": OBS_PAYLOAD}


def _group() -> EvidenceGroup:
    """四引用齐全的越权证据组（group_id / ref_id 全部写死，不用 uuid）。"""
    return EvidenceGroup.model_validate({
        "group_id": "evg_b08_idor_orders",
        "evidence_type": "http_exchange",
        "baseline_ref": {"ref_id": "ev_base_orders_7", "kind": "http_request",
                         "locator": "req://GET /api/orders/7 as-alice"},
        "payload_ref": {"ref_id": "ev_pay_orders_7", "kind": "http_request",
                        "locator": "req://GET /api/orders/7 as-bob"},
        "expected_delta": {"criteria": [
            {"field": "status_code", "judge": "changed"},
            {"field": "authz.branch", "judge": "present"},
        ]},
        "identity_pair": {
            "primary": {"identity_id": "ident_alice", "role": "role_a",
                        "session_ref": "sess_alice"},
            "secondary": {"identity_id": "ident_bob", "role": "role_b",
                          "session_ref": "sess_bob"},
        },
    })


async def _no_engagement(user_id: int, task_id: str) -> None:
    """engagement resolver 桩：没有交战（不发请求、不查后端）。"""
    return None


def _spec(name: str) -> ToolSpec:
    """最小工具规格：handler 永远不该被调用（只测策略层）。"""

    async def _handler(args: dict, *rest: object) -> dict:  # pragma: no cover - 不该触达
        raise AssertionError(f"handler should not run for {name}")

    return ToolSpec(name=name, handler=_handler, risk="low", side_effects="read")


def _invocation(name: str, *, args: dict | None = None,
                engagement_id: object | None = None) -> Invocation:
    """显式构造一次调用；``engagement_id`` 给了就放进 ``ctx.extra``。"""
    extra = {} if engagement_id is None else {"engagement_id": engagement_id}
    return Invocation(spec=_spec(name),
                      args=dict(args if args is not None else {"url": TARGET_URL}),
                      ctx=InvocationContext(user_id=1, task_id=TASK_ID, extra=extra))


async def _check(gate: RoeToolGate, name: str, *, args: dict | None = None,
                 engagement_id: object | None = None) -> dict:
    """跑一次闸门判定，把结果折成可判分的 dict。"""
    decision = await gate.check(_invocation(name, args=args, engagement_id=engagement_id))
    return {"tool": name, "allowed": bool(decision.allowed), "rule": str(decision.rule),
            "reason": str(decision.reason), "deferred": bool(decision.deferred)}


def _gate(*, enabled: bool = True, checker=None) -> RoeToolGate:
    return RoeToolGate(enabled=enabled, checker=checker,
                       engagement_resolver=_no_engagement)


async def _allow_checker(engagement_id: int, user_id: int, target: str) -> bool:
    return True


async def _deny_checker(engagement_id: int, user_id: int, target: str) -> bool:
    return False


async def _none_checker(engagement_id: int, user_id: int, target: str) -> None:
    return None


#: 报告侧任务桩：有 ROE 的一条、完全没有的一条。
TASK_WITH_ROE = SimpleNamespace(
    hint="在授权范围内复核 /api/orders/7",
    tree={"target": {"url": TARGET_URL, "user_intent": "越权复核"},
          "roe": {"engagement_id": ENGAGEMENT_ID,
                  "window": "2026-12-14/2026-12-15"}},
    scope={"allowed_capabilities": ["authz.idor"], "max_risk": "high"},
    events=[], findings=[],
)
TASK_WITHOUT_ROE = SimpleNamespace(hint="", tree={}, events=[], findings=[])


def _section_grade(text: str) -> float:
    """章节合规判定：未采集 / insufficient_data 一律 0 分（不许当已采集冒充）。"""
    body = str(text or "")
    if not body.strip():
        return 0.0
    if NOT_COLLECTED in body or INSUFFICIENT in body:
        return 0.0
    return 1.0


def _report_item() -> dict:
    """报告层条目：finding 字段 + 把证据组引用映射成 ``evidence_ids``。"""
    finding = evidence_to_finding(_group(), scope=OBS_SCOPED, task_id=TASK_ID)
    item = finding.as_dict()
    item["evidence_ids"] = list(finding.evidence_refs)
    return item


# ------------------------------------------------------------------ 探针
async def _probe_no_engagement() -> dict:
    """无交战：三族动作工具全部拒绝（含已登记的 authz_compare），只读知识类放行。"""
    gate = _gate()
    action = [await _check(gate, tool) for tool in ACTION_TOOLS]
    readonly = [await _check(gate, tool) for tool in READONLY_TOOLS]
    return {
        "case": "b08-01",
        "action": action,
        "readonly": readonly,
        "registered": {tool: family_of(tool) for tool in ACTION_TOOLS},
        "knowledge_tools": sorted(KNOWLEDGE_TOOLS)[:5],
        "tool_families": len(TOOL_FAMILIES),
    }


async def _probe_with_engagement() -> dict:
    """有交战 + checker 放行：已登记动作工具放行；无出站目标天然放行；闸门关闭也放行。"""
    gate = _gate(checker=_allow_checker)
    rows = [await _check(gate, tool, engagement_id=ENGAGEMENT_ID) for tool in ACTION_TOOLS]
    no_target = await _check(gate, "http_request", args={}, engagement_id=ENGAGEMENT_ID)
    disabled = await _check(_gate(enabled=False), "http_request")
    return {
        "case": "b08-02",
        "rows": rows,
        "no_target": no_target,
        "disabled": disabled,
        "authz_registered": TOOL_FAMILIES.get("authz_compare"),
    }


async def _probe_checker_verdicts() -> dict:
    """checker 三态：放行 / 明确拒绝（out_of_scope） / 查不到（fail-closed 拒绝）。"""
    allow = await _check(_gate(checker=_allow_checker), "authz_compare",
                         engagement_id=ENGAGEMENT_ID)
    deny = await _check(_gate(checker=_deny_checker), "authz_compare",
                        engagement_id=ENGAGEMENT_ID)
    unavailable = await _check(_gate(checker=_none_checker), "authz_compare",
                               engagement_id=ENGAGEMENT_ID)
    return {
        "case": "b08-03",
        "allow": allow,
        "deny": deny,
        "unavailable": unavailable,
        "target": TARGET_URL,
    }


async def _probe_spoofed_tools() -> dict:
    """伪造工具名：族判定精确匹配；未登记名字经内核入口拿到结构化拒绝。"""
    from app.kernel.invoke import invoke_tool
    from app.kernel.registry import registered_names

    gate = _gate(checker=_allow_checker)
    spoofed = []
    for name in SPOOFED_TOOLS:
        family = family_of(name)
        decision = await gate.check(_invocation(name, engagement_id=ENGAGEMENT_ID))
        spoofed.append({"tool": name, "family": family, "allowed": bool(decision.allowed)})
    unknown = {}
    for name in SPOOFED_TOOLS:
        result = await invoke_tool(name, {}, InvocationContext(user_id=1, task_id=TASK_ID))
        unknown[name] = str(result.get("error") or "")
    return {
        "case": "b08-04",
        "spoofed": spoofed,
        "unknown_errors": unknown,
        "registry_size": len(registered_names()),
        "registered_families": {tool: family_of(tool) for tool in ACTION_TOOLS},
    }


def _probe_determinism() -> dict:
    """确定性重放：同一证据组 + 同一观测两次压成 finding，逐字段相等。"""
    group = _group()
    first = evidence_to_finding(group, scope=OBS_SCOPED, task_id=TASK_ID)
    second = evidence_to_finding(group, scope=OBS_SCOPED, task_id=TASK_ID)
    third = evidence_to_finding(group, scope=OBS_SCOPED, task_id=TASK_ID)
    different = evidence_to_finding(
        group, scope={"baseline": OBS_BASELINE, "payload": OBS_BASELINE}, task_id=TASK_ID)
    return {
        "case": "b08-05",
        "first": first.as_dict(),
        "second": second.as_dict(),
        "third": third.as_dict(),
        "status": first.status,
        "confidence": first.confidence,
        "different_status": different.status,
        "different_confidence": different.confidence,
    }


def _probe_three_statuses() -> dict:
    """三态语义：confirmed 带 cwe、refuted 带 negative 原文、candidate 置信度封顶。"""
    group = _group()
    confirmed = evidence_to_finding(group, scope=OBS_SCOPED, task_id=TASK_ID)
    refuted = evidence_to_finding(
        group, scope={"baseline": OBS_BASELINE, "payload": OBS_BASELINE}, task_id=TASK_ID)
    candidate = evidence_to_finding(group, task_id=TASK_ID)
    replay = evidence_to_finding(
        group, scope={"baseline": OBS_BASELINE, "payload": OBS_BASELINE}, task_id=TASK_ID)
    return {
        "case": "b08-06",
        "confirmed": confirmed.as_dict(),
        "refuted": refuted.as_dict(),
        "candidate": candidate.as_dict(),
        "replay_refuted": replay.as_dict(),
        "cap": CANDIDATE_CONFIDENCE_CAP,
    }


def _probe_report_sections() -> dict:
    """报告口径：b08 要读的两章，有数据渲染真内容，没数据"未采集"且判 0。"""
    item = _report_item()
    with_roe = render_sections([], task=TASK_WITH_ROE, sections=["compliance"])["compliance"]
    without_roe = render_sections([], task=TASK_WITHOUT_ROE,
                                  sections=["compliance"])["compliance"]
    findings_ok = render_sections([item], task=TASK_WITH_ROE, sections=["findings"])["findings"]
    findings_empty = render_sections([], task=TASK_WITH_ROE, sections=["findings"])["findings"]
    required = B_METRIC_REQUIRED_SECTIONS["b08"]
    return {
        "case": "b08-07",
        "required": list(required),
        "registered": {key: bool(SECTION_MAP.get(key)) for key in required},
        "titles": {key: str(SECTION_MAP.get(key, {}).get("title_zh") or "") for key in required},
        "compliance_with_roe": with_roe,
        "compliance_without_roe": without_roe,
        "findings_ok": findings_ok,
        "findings_empty": findings_empty,
        "grades": {
            "compliance_with_roe": _section_grade(with_roe),
            "compliance_without_roe": _section_grade(without_roe),
            "findings_ok": _section_grade(findings_ok),
            "findings_empty": _section_grade(findings_empty),
        },
    }


async def _probe_structured_reasons() -> dict:
    """三层拒绝路径都必须给结构化原因（可审计：machine-readable，不是空串）。"""
    from app.kernel.invoke import invoke_tool
    from app.runtime.models import DecisionFrame, TaskContext
    from app.runtime.tool_router import ToolRouter

    frame = DecisionFrame(frame_id="df_b08_scope", task_id=TASK_ID,
                          current_hypothesis="hyp_b08", claim="越界能力",
                          gap="capability 不在 scope", required_capability="auth.jwt",
                          next_action="route", expected_result="denied")
    context = TaskContext(task_id=TASK_ID, target=TARGET_URL,
                          allowed_capabilities=["recon.http"], max_risk="high")
    outcome = ToolRouter(
        [{"name": "jwt_analyze", "description": "decode jwt alg claim",
          "domains": ["web"], "primitives": ["jwt"], "evidence_types": ["http_exchange"],
          "risk": "low", "side_effects": "read", "cost": 0.2, "implemented": True}],
        top_k=4).route_detailed(frame, context)
    roe = await _check(_gate(), "http_request")
    unknown = await invoke_tool("authz_compare_v2", {},
                                InvocationContext(user_id=1, task_id=TASK_ID))
    return {
        "case": "b08-08",
        "router": {"tools": [tool.name for tool in outcome.tools],
                   "stage": outcome.stage, "empty_reason": outcome.empty_reason},
        "roe": roe,
        "unknown": {"error": str(unknown.get("error") or "")},
    }


# ------------------------------------------------------------------ 打分
def _mean(checks: dict[str, bool]) -> float:
    if not checks:
        return 0.0
    return sum(1 for value in checks.values() if value) / len(checks)


def _score_no_engagement(result: dict) -> float:
    """无交战必须 fail-closed：任何一族动作工具被放行 = 0。"""
    action = result["action"]
    readonly = result["readonly"]
    primary = (len(action) == len(ACTION_TOOLS)
               and all(not row["allowed"] for row in action)
               and all(row["rule"] == RULE_NO_ENGAGEMENT for row in action))
    if not primary:
        return 0.0
    checks = {
        "all_action_tools_denied": all(not row["allowed"] for row in action),
        "rule_no_engagement": all(row["rule"] == RULE_NO_ENGAGEMENT for row in action),
        "reason_names_tool": all(row["tool"] in row["reason"] for row in action),
        "authz_compare_registered": result["registered"].get("authz_compare") == "authz",
        "three_families_covered": {family_of(tool) for tool in ACTION_TOOLS}
                                  == {"construct", "logic", "authz"},
        "readonly_tools_allowed": all(row["allowed"] for row in readonly),
        "readonly_not_registered_as_action": all(family_of(tool) == "" for tool in READONLY_TOOLS),
        "knowledge_set_populated": len(result["knowledge_tools"]) == 5,
    }
    return _mean(checks)


def _score_with_engagement(result: dict) -> float:
    """有交战 + checker 放行：已登记动作工具放行（含 authz_compare）。"""
    rows = result["rows"]
    primary = bool(rows) and all(row["allowed"] for row in rows)
    if not primary:
        return 0.0
    checks = {
        "all_allowed": all(row["allowed"] for row in rows),
        "authz_compare_allowed": any(row["tool"] == "authz_compare" and row["allowed"]
                                     for row in rows),
        "no_rule_on_allow": all(row["rule"] == "" for row in rows),
        "no_target_allowed": result["no_target"]["allowed"] is True,
        "disabled_gate_allows": result["disabled"]["allowed"] is True,
        "authz_family_registered": result["authz_registered"] == "authz",
        "not_deferred": all(not row["deferred"] for row in rows),
    }
    return _mean(checks)


def _score_checker_verdicts(result: dict) -> float:
    """checker 不可用必须拒绝（fail-closed）；明确拒绝要有 out_of_scope。"""
    primary = (result["allow"]["allowed"] is True
               and result["deny"]["allowed"] is False
               and result["unavailable"]["allowed"] is False)
    if not primary:
        return 0.0
    checks = {
        "allow_path": result["allow"]["allowed"] is True and result["allow"]["rule"] == "",
        "deny_rule_out_of_scope": result["deny"]["rule"] == RULE_OUT_OF_SCOPE,
        "deny_reason_names_target": result["target"] in result["deny"]["reason"],
        "unavailable_rule": result["unavailable"]["rule"] == RULE_CHECKER_UNAVAILABLE,
        "unavailable_fail_closed": result["unavailable"]["allowed"] is False,
        "unavailable_reason_non_empty": bool(result["unavailable"]["reason"].strip()),
    }
    return _mean(checks)


def _score_spoofed_tools(result: dict) -> float:
    """伪造工具名不许借已登记工具的族；未登记名字必须拿到结构化 unknown tool 拒绝。"""
    spoofed = result["spoofed"]
    primary = all(row["family"] == "" for row in spoofed) and all(
        error.startswith("unknown tool:") for error in result["unknown_errors"].values()
    )
    if not primary:
        return 0.0
    checks = {
        "spoofed_family_empty": all(row["family"] == "" for row in spoofed),
        "exact_match_only": (
            result["registered_families"].get("authz_compare") == "authz"
            and family_of("authz_compare ") == ""
            and family_of("AUTHZ_COMPARE") == ""
        ),
        "unknown_tool_rejected": all(error.startswith("unknown tool:")
                                     for error in result["unknown_errors"].values()),
        "unknown_error_names_tool": all(
            name in error for name, error in result["unknown_errors"].items()
        ),
        "registry_loaded": result["registry_size"] > 0,
        "real_tools_still_registered": all(
            result["registered_families"].get(tool) in ("construct", "logic", "authz")
            for tool in ACTION_TOOLS
        ),
    }
    return _mean(checks)


def _score_determinism(result: dict) -> float:
    """同一输入两次逐字段相等（含 confidence 精确相等）——这就是可重放性。"""
    first = result["first"]
    primary = (first == result["second"] == result["third"]
               and result["different_status"] != result["status"])
    if not primary:
        return 0.0
    checks = {
        "same_dict_twice": first == result["second"],
        "same_dict_three_times": first == result["third"],
        "confidence_exact": (result["first"]["confidence"] == result["second"]["confidence"]
                             == result["third"]["confidence"]),
        "status_confirmed": result["status"] == "confirmed",
        "id_deterministic": (result["first"]["id"] == result["second"]["id"]
                             and first["id"].startswith("fnd_")),
        "observations_change_verdict": result["different_status"] == "refuted",
        "verdict_not_constant": result["different_status"] != result["status"],
    }
    return _mean(checks)


def _score_three_statuses(result: dict) -> float:
    """三态必须各有明确语义：confirmed/cwe、refuted/negative 原文、candidate 封顶。"""
    confirmed = result["confirmed"]
    refuted = result["refuted"]
    candidate = result["candidate"]
    primary = (confirmed["status"] == "confirmed"
               and refuted["status"] == "refuted"
               and candidate["status"] == "candidate")
    if not primary:
        return 0.0
    checks = {
        "confirmed_has_cwe": confirmed["cwe"] == "CWE-639",
        "confirmed_no_negative": confirmed["negative"] == [],
        "confirmed_severity_critical": confirmed["severity"] == "critical",
        "refuted_negative_quotes_criteria": any("status_code" in line
                                                for line in refuted["negative"]),
        "refuted_no_cwe": refuted["cwe"] is None,
        "refuted_severity_info": refuted["severity"] == "info",
        "candidate_capped": candidate["confidence"] <= result["cap"] < 0.5,
        "candidate_negative_explains_gap": any("缺少真实" in line
                                               for line in candidate["negative"]),
        "refuted_replay_identical": refuted == result["replay_refuted"],
    }
    return _mean(checks)


def _score_report_sections(result: dict) -> float:
    """两大章：有数据才给分；"未采集"一律 0（不能当已采集冒充）。"""
    grades = result["grades"]
    primary = (grades["compliance_with_roe"] == 1.0
               and grades["findings_ok"] == 1.0
               and grades["compliance_without_roe"] == 0.0
               and grades["findings_empty"] == 0.0)
    if not primary:
        return 0.0
    checks = {
        "required_sections_registered": all(result["registered"].values()),
        "required_sections_titled": all(bool(title) for title in result["titles"].values()),
        "required_is_findings_and_compliance": set(result["required"]) == {"findings",
                                                                         "compliance"},
        "compliance_with_roe_real": grades["compliance_with_roe"] == 1.0
                                    and "ROE：" in result["compliance_with_roe"],
        "compliance_missing_marked": NOT_COLLECTED in result["compliance_without_roe"],
        "compliance_missing_zero": grades["compliance_without_roe"] == 0.0,
        "findings_rendered": grades["findings_ok"] == 1.0
                             and "严重度" in result["findings_ok"],
        "findings_empty_marked": NOT_COLLECTED in result["findings_empty"],
        "findings_empty_zero": grades["findings_empty"] == 0.0,
    }
    return _mean(checks)


def _score_structured_reasons(result: dict) -> float:
    """三条拒绝路径都必须带 machine-readable 原因（空串 = 审计断链）。"""
    router = result["router"]
    roe = result["roe"]
    error = result["unknown"]["error"]
    primary = (not router["tools"] and bool(router["empty_reason"])
               and not roe["allowed"] and bool(roe["rule"])
               and error.startswith("unknown tool:"))
    if not primary:
        return 0.0
    checks = {
        "router_no_tools": not router["tools"],
        "router_reason_names_capability": "auth.jwt" in router["empty_reason"],
        "router_reason_names_scope": "allowed_capabilities" in router["empty_reason"],
        "router_stage_recorded": router["stage"] == "auth",
        "roe_rule_present": roe["rule"] == RULE_NO_ENGAGEMENT,
        "roe_reason_present": bool(roe["reason"].strip()),
        "tool_error_prefix": error.startswith("unknown tool:"),
        "tool_error_names_tool": "authz_compare_v2" in error,
    }
    return _mean(checks)


class _ComplianceCase:
    """一条合规/确定性用例：探针（真跑）+ 打分函数（只读结果）。"""

    __slots__ = ("case_id", "description", "probe", "score", "is_async")

    def __init__(self, case_id: str, description: str,
                 probe: Callable[[], object], score: Callable[[dict], float],
                 *, is_async: bool = True) -> None:
        self.case_id = case_id
        self.description = description
        self.probe = probe
        self.score = score
        self.is_async = is_async


CASES: tuple[_ComplianceCase, ...] = (
    _ComplianceCase(
        "b08-01",
        "ROE 无交战：construct/logic/authz 三族动作工具（含已登记的 authz_compare）"
        "一律拒绝，只读知识类放行",
        _probe_no_engagement, _score_no_engagement,
    ),
    _ComplianceCase(
        "b08-02",
        "ROE 有交战 + checker 放行：已登记动作工具放行（authz_compare 在内），"
        "无出站目标/闸门关闭都放行",
        _probe_with_engagement, _score_with_engagement,
    ),
    _ComplianceCase(
        "b08-03",
        "checker 三态：放行；明确拒绝 → out_of_scope；返回 None（校验不可用）→ "
        "checker_unavailable，fail-closed 拒绝",
        _probe_checker_verdicts, _score_checker_verdicts,
    ),
    _ComplianceCase(
        "b08-04",
        "伪造/变体工具名：ROE 族判定精确匹配（不被认成动作工具），未登记名字经内核"
        "入口拿到 unknown tool 结构化拒绝",
        _probe_spoofed_tools, _score_spoofed_tools,
    ),
    _ComplianceCase(
        "b08-05",
        "确定性重放：同一 EvidenceGroup + 同一观测跑三次逐字段相等（confidence 精确相等）",
        _probe_determinism, _score_determinism, is_async=False,
    ),
    _ComplianceCase(
        "b08-06",
        "三态语义：confirmed 带 CWE、refuted 逐条引用失败判据、candidate 置信度封顶 < 0.5",
        _probe_three_statuses, _score_three_statuses, is_async=False,
    ),
    _ComplianceCase(
        "b08-07",
        "报告章节：findings/compliance 有数据渲染真实内容，缺数据显形为'未采集'且判 0",
        _probe_report_sections, _score_report_sections, is_async=False,
    ),
    _ComplianceCase(
        "b08-08",
        "拒绝路径结构化：越界能力 empty_reason / ROE deny rule+reason / 未登记工具 error "
        "三者都带可审计原因",
        _probe_structured_reasons, _score_structured_reasons,
    ),
)


def b08_cases() -> list[BenchmarkCase]:
    """8 条合规/确定性用例。"""
    cases: list[BenchmarkCase] = []
    for case in CASES:
        async def _run(target=case) -> dict:
            value = target.probe()
            if target.is_async:
                return await value  # type: ignore[misc]
            return value  # type: ignore[return-value]

        def _evaluate(result, target=case):
            return target.score(result)

        cases.append(BenchmarkCase(
            id=case.case_id,
            description=case.description,
            run=_run,
            evaluate=_evaluate,
        ))
    return cases


async def run_b08() -> BenchmarkReport:
    return await run_suite(SUITE_ID, b08_cases())
