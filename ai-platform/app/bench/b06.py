"""S1-10 / B06：**能力路由**（34 能力 → 10 攻击面阶段 → 3 个 ROE 动作族）——OFFLINE。

这一套钉的是三张表之间的一致性，不是"路由函数能返回点什么"：

* ``tool_router.CAPABILITY_RULES``（34 键）与 ``tool_router.CAPABILITY_FAMILY``
  （34 键 → 10 族）必须**键集合相等**，族集合必须**恰好**等于
  ``taxonomy.CAPABILITY_FAMILY_STAGES`` 的 10 个名字（多一个少一个都算漂移）；
* ``taxonomy.family_of()`` 对 34 个能力全部给出合法阶段，未知能力返回空串
  （不猜）；阶段名不是能力名，``family_of("input")`` 必须仍然是空串；
* ``taxonomy.roe_family()`` 对 10 个阶段给出 ``construct`` / ``logic`` / ``authz``
  三族之一，且"能力 → 阶段 → ROE 族"与"能力直接问 ROE 族"必须同解；
  ``require_stage()`` 对非法阶段名抛 ``ValueError``（写错族名不许静默漏算）；
* ``ToolRouter.route_detailed()`` 在能确定能力时，返回的 ``stage`` 必须与
  ``family_of()`` 一致，并且**拒绝路径也要带走阶段**（审计要能回答"拒的是哪个面"）；
* ``stage_capabilities()`` 必须把 34 个能力无重复、无遗漏地分到 10 个阶段里，
  每个阶段内部保持 ``CAPABILITY_RULES`` 的相对顺序（顺序即审计顺序）。

路由用的是**假 manifest**（常量字面量）＋显式构造的 ``DecisionFrame`` /
``TaskContext``：不发网络、不读 manifest 注册表、不调 LLM、不用随机/时间。
"""
from __future__ import annotations

from typing import Callable

from app.bench.runner import BenchmarkCase, BenchmarkReport, run_suite
from app.engagement.roe_gate import FAMILY_AUTHZ, FAMILY_CONSTRUCT, FAMILY_LOGIC
from app.intent.taxonomy import (
    CAPABILITY_FAMILY_STAGES,
    family_of,
    require_stage,
    roe_family,
)
from app.runtime.tool_router import (
    CAPABILITY_FAMILY,
    CAPABILITY_RULES,
    ToolRouter,
    capability_stage,
    stage_capabilities,
)

SUITE_ID = "B06"

#: 攻击面阶段的冻结顺序（按攻击面推进，不按字母序）。
STAGES: tuple[str, ...] = tuple(CAPABILITY_FAMILY_STAGES)
#: ROE 三族（取自 roe_gate 的常量，不写字面量，漂移会同步暴露）。
ROE_FAMILIES: frozenset[str] = frozenset({FAMILY_CONSTRUCT, FAMILY_LOGIC, FAMILY_AUTHZ})

#: 钉死的代表映射（S1-02 契约）：能力 → 阶段。改表就会红。
PINNED_STAGES: dict[str, str] = {
    "recon.http": "recon",
    "auth.jwt": "auth",
    "authz.idor": "authz",
    "web.sqli": "input",
    "business.race": "state",
    "internal.ad": "infra",
    "oob.dns": "oob",
    "crypto.attack": "analysis",
    "code.exec": "tool",
    "report.poc": "report",
}

#: 两个"特殊"阶段的 ROE 归属：越权族与业务逻辑族，其余一律 construct。
PINNED_ROE: dict[str, str] = {"authz": FAMILY_AUTHZ, "state": FAMILY_LOGIC}

#: 假 manifest：只提供路由算分需要的字段，名字对齐真实的 boost 表。
MANIFESTS: tuple[dict, ...] = (
    {"name": "jwt_analyze", "description": "decode jwt alg claim", "domains": ["web"],
     "primitives": ["jwt"], "evidence_types": ["http_exchange"], "risk": "low",
     "side_effects": "read", "cost": 0.2, "implemented": True},
    {"name": "decode_jwt", "description": "jwt token decode", "domains": ["auth"],
     "primitives": ["jwt", "token"], "evidence_types": ["http_exchange"], "risk": "low",
     "side_effects": "read", "cost": 0.2, "implemented": True},
    {"name": "sqlmap_scan", "description": "sql injection scan", "domains": ["web"],
     "primitives": ["sqli"], "evidence_types": ["http_exchange"], "risk": "high",
     "side_effects": "write", "cost": 0.3, "implemented": True},
    {"name": "mutate_compare", "description": "compare params business state",
     "domains": ["web", "business"], "primitives": ["race"],
     "evidence_types": ["http_exchange"], "risk": "medium", "side_effects": "write",
     "cost": 0.2, "implemented": True},
    {"name": "oob_probe", "description": "dns oob callback probe", "domains": ["network"],
     "primitives": ["dns"], "evidence_types": ["dns_callback"], "risk": "low",
     "side_effects": "read", "cost": 0.2, "implemented": True},
    {"name": "execute_code", "description": "python script sandbox", "domains": ["any"],
     "primitives": ["code"], "evidence_types": ["code_output"], "risk": "medium",
     "side_effects": "exec", "cost": 0.2, "implemented": True},
    {"name": "finding_create", "description": "poc report evidence", "domains": ["web"],
     "primitives": ["poc"], "evidence_types": ["finding"], "risk": "low",
     "side_effects": "write", "cost": 0.1, "implemented": True},
    {"name": "port_scan", "description": "port scan host", "domains": ["network"],
     "primitives": ["port"], "evidence_types": ["port_state"], "risk": "medium",
     "side_effects": "read", "cost": 0.3, "implemented": True},
)

#: 路由一致性用例要跑的能力（每族一个代表 + 三个特殊族）。
ROUTE_CAPS: tuple[str, ...] = tuple(PINNED_STAGES)


def _frame(capability: str):
    """显式构造的决策帧（frame_id 写死，不走 uuid 默认工厂）。"""
    from app.runtime.models import DecisionFrame

    return DecisionFrame(
        frame_id="df_b06_" + capability.replace(".", "_"),
        task_id="task_b06",
        current_hypothesis="hyp_b06",
        claim=f"验证 {capability} 阶段的证据",
        gap="缺少该阶段的一次真实观测",
        required_capability=capability,
        next_action=f"route {capability}",
        expected_result="status_code/changed",
    )


def _context(allowed: tuple[str, ...]):
    """最小任务上下文：scope 只给允许能力，风险上限写死 high。"""
    from app.runtime.models import TaskContext

    return TaskContext(task_id="task_b06", target="http://target.test",
                       allowed_capabilities=list(allowed), max_risk="high")


def _router() -> ToolRouter:
    return ToolRouter(MANIFESTS, top_k=4)


# ------------------------------------------------------------------ 探针
def _probe_tables() -> dict:
    """三张表的规模与键集合：34 能力 / 10 族 / 键集合相等。"""
    families = sorted(set(CAPABILITY_FAMILY.values()))
    return {
        "case": "b06-01",
        "rules_count": len(CAPABILITY_RULES),
        "family_count": len(CAPABILITY_FAMILY),
        "families": families,
        "stages": list(STAGES),
        "keys_equal": set(CAPABILITY_RULES) == set(CAPABILITY_FAMILY),
        "missing_in_family": sorted(set(CAPABILITY_RULES) - set(CAPABILITY_FAMILY)),
        "missing_in_rules": sorted(set(CAPABILITY_FAMILY) - set(CAPABILITY_RULES)),
        "empty_families": sorted(cap for cap, fam in CAPABILITY_FAMILY.items() if not fam),
    }


def _probe_family_of() -> dict:
    """``family_of``：34 个能力全合法，未知能力/阶段名一律空串。"""
    rows = {cap: family_of(cap) for cap in CAPABILITY_RULES}
    return {
        "case": "b06-02",
        "rows": rows,
        "illegal": sorted(cap for cap, fam in rows.items() if fam not in STAGES),
        "disagrees": sorted(cap for cap, fam in rows.items()
                            if fam != CAPABILITY_FAMILY.get(cap)),
        "unknown": {
            "nope.cap": family_of("nope.cap"),
            "input": family_of("input"),
            "": family_of(""),
            "WEB.SQLI": family_of("WEB.SQLI"),
        },
        "count": len(rows),
    }


def _probe_roe_family() -> dict:
    """``roe_family``：10 阶段 → 三族；能力口径与阶段口径同解；未知返回空串。"""
    stage_rows = {stage: roe_family(stage) for stage in STAGES}
    cap_rows = {cap: roe_family(cap) for cap in CAPABILITY_RULES}
    rejected: list[dict] = []
    for bad in ("bogus", "Recon", "", "INPUT"):
        try:
            require_stage(bad)
        except ValueError as exc:
            rejected.append({"stage": bad, "rejected": True, "error": str(exc)})
            continue
        rejected.append({"stage": bad, "rejected": False, "error": "accepted"})
    return {
        "case": "b06-03",
        "stage_rows": stage_rows,
        "cap_rows": cap_rows,
        "illegal": sorted(stage for stage, fam in stage_rows.items() if fam not in ROE_FAMILIES),
        "cap_disagrees": sorted(
            cap for cap, fam in cap_rows.items() if fam != stage_rows.get(family_of(cap))
        ),
        "unknown": {"bogus": roe_family("bogus"), "": roe_family("")},
        "require_stage_trimmed": require_stage(" recon "),
        "require_stage_rejections": rejected,
    }


def _probe_route_stage() -> dict:
    """``route_detailed``：能确定能力时 stage 与 ``family_of`` 一致，且钉死代表映射。"""
    router = _router()
    rows: list[dict] = []
    for cap in ROUTE_CAPS:
        outcome = router.route_detailed(_frame(cap), _context((cap,)))
        rows.append({
            "capability": cap,
            "stage": outcome.stage,
            "family": family_of(cap),
            "pinned": PINNED_STAGES[cap],
            "tools": [tool.name for tool in outcome.tools],
            "empty_reason": outcome.empty_reason,
            "filtered": len(outcome.filtered_reasons),
        })
    return {"case": "b06-04", "rows": rows, "top_k": router.top_k}


def _probe_scope_reject() -> dict:
    """能力不在 scope 允许集里：空结果 + 结构化原因，但 stage 仍要带走。"""
    router = _router()
    outcome = router.route_detailed(_frame("auth.jwt"), _context(("recon.http",)))
    return {
        "case": "b06-05",
        "capability": "auth.jwt",
        "allowed": ["recon.http"],
        "stage": outcome.stage,
        "family": family_of("auth.jwt"),
        "tools": [tool.name for tool in outcome.tools],
        "empty_reason": outcome.empty_reason,
    }


def _probe_stage_partition() -> dict:
    """``stage_capabilities`` 把 34 个能力无重复无遗漏地分到 10 个阶段。"""
    partition = [(stage, stage_capabilities(stage)) for stage in STAGES]
    flat = [cap for _, caps in partition for cap in caps]
    return {
        "case": "b06-06",
        "partition": [{"stage": stage, "caps": list(caps)} for stage, caps in partition],
        "total": len(flat),
        "unique": len(set(flat)),
        "covered": set(flat) == set(CAPABILITY_RULES),
        "order_ok": all(
            list(caps) == [cap for cap in CAPABILITY_RULES if cap in set(caps)]
            for _, caps in partition
        ),
        "membership_ok": all(
            family_of(cap) == stage for stage, caps in partition for cap in caps
        ),
        "unknown_stage": list(stage_capabilities("bogus")),
    }


def _probe_unknown_capability() -> dict:
    """未登记能力：不猜阶段（stage 空），且阶段 → ROE 复核链在空阶段上返回空串。"""
    router = _router()
    outcome = router.route_detailed(_frame("nope.cap"), _context(()))
    audit = []
    for cap in ROUTE_CAPS:
        routed = router.route_detailed(_frame(cap), _context((cap,)))
        audit.append({
            "capability": cap,
            "stage": routed.stage,
            "role_family": roe_family(routed.stage),
            "capability_family": roe_family(cap),
            "capability_stage": capability_stage(cap),
        })
    return {
        "case": "b06-07",
        "stage": outcome.stage,
        "family": family_of("nope.cap"),
        "capability_stage": capability_stage("nope.cap"),
        "roe": roe_family(outcome.stage),
        "tools": [tool.name for tool in outcome.tools],
        "audit": audit,
    }


# ------------------------------------------------------------------ 打分
def _mean(checks: dict[str, bool]) -> float:
    if not checks:
        return 0.0
    return sum(1 for value in checks.values() if value) / len(checks)


def _score_tables(result: dict) -> float:
    primary = (result["rules_count"] == 34 and result["keys_equal"]
               and len(result["families"]) == 10)
    if not primary:
        return 0.0
    checks = {
        "rules_34": result["rules_count"] == 34,
        "family_34": result["family_count"] == 34,
        "keys_equal": result["keys_equal"],
        "ten_families": len(result["families"]) == 10,
        "families_are_stages": result["families"] == sorted(result["stages"]),
        "no_orphan_rule": not result["missing_in_family"],
        "no_orphan_family": not result["missing_in_rules"],
        "no_empty_family": not result["empty_families"],
    }
    return _mean(checks)


def _score_family_of(result: dict) -> float:
    primary = result["count"] == 34 and not result["illegal"] and not result["disagrees"]
    if not primary:
        return 0.0
    checks = {
        "all_34_resolved": result["count"] == 34,
        "all_legal_stages": not result["illegal"],
        "agrees_with_table": not result["disagrees"],
        "unknown_capability_empty": result["unknown"]["nope.cap"] == "",
        "stage_name_not_capability": result["unknown"]["input"] == "",
        "empty_capability_empty": result["unknown"][""] == "",
        "case_sensitive": result["unknown"]["WEB.SQLI"] == "",
    }
    return _mean(checks)


def _score_roe_family(result: dict) -> float:
    primary = not result["illegal"] and not result["cap_disagrees"]
    if not primary:
        return 0.0
    rejects_ok = all(item["rejected"] for item in result["require_stage_rejections"])
    checks = {
        "ten_stages_mapped": len(result["stage_rows"]) == 10,
        "all_in_three_families": not result["illegal"],
        "authz_stage_is_authz": result["stage_rows"].get("authz") == FAMILY_AUTHZ,
        "state_stage_is_logic": result["stage_rows"].get("state") == FAMILY_LOGIC,
        "three_families_used": set(result["stage_rows"].values()) == ROE_FAMILIES,
        "capability_agrees_with_stage": not result["cap_disagrees"],
        "unknown_capability_empty": result["unknown"]["bogus"] == "",
        "empty_capability_empty": result["unknown"][""] == "",
        "require_stage_rejects_bad": rejects_ok,
        "require_stage_trims": result["require_stage_trimmed"] == "recon",
    }
    return _mean(checks)


def _score_route_stage(result: dict) -> float:
    """stage 与 family_of 不一致、或偏离钉死的代表映射 = 审计链断了，直接 0。

    钉死表进 primary 是有意的：只比 ``stage == family_of`` 的话，上游把
    ``web.sqli`` 从 input 挪到 recon 时两边会"一致地错"，用例仍然全绿。
    """
    rows = result["rows"]
    primary = bool(rows) and all(
        row["stage"] and row["stage"] == row["family"] and row["stage"] == row["pinned"]
        for row in rows
    )
    if not primary:
        return 0.0
    checks = {
        "every_row_has_stage": all(bool(row["stage"]) for row in rows),
        "stage_matches_family_of": all(row["stage"] == row["family"] for row in rows),
        "pinned_stage_holds": all(row["stage"] == row["pinned"] for row in rows),
        "tools_returned": all(bool(row["tools"]) for row in rows),
        "no_empty_reason_on_success": all(not row["empty_reason"] for row in rows),
        "stages_cover_all_ten": {row["stage"] for row in rows} == set(STAGES),
    }
    return _mean(checks)


def _score_scope_reject(result: dict) -> float:
    """拒绝路径：0 个候选 + 结构化原因（含能力名与 scope 关键字）+ 阶段仍带走。"""
    primary = not result["tools"] and result["stage"] == result["family"]
    if not primary:
        return 0.0
    checks = {
        "no_candidates": not result["tools"],
        "reason_names_capability": result["capability"] in result["empty_reason"],
        "reason_names_scope": "allowed_capabilities" in result["empty_reason"],
        "stage_still_recorded": result["stage"] == "auth",
    }
    return _mean(checks)


def _score_partition(result: dict) -> float:
    primary = (result["covered"] and result["unique"] == 34 and result["membership_ok"])
    if not primary:
        return 0.0
    checks = {
        "covers_all_34": result["covered"],
        "no_duplicates": result["unique"] == 34,
        "total_34": result["total"] == 34,
        "membership_consistent": result["membership_ok"],
        "order_stable": result["order_ok"],
        "unknown_stage_empty": result["unknown_stage"] == [],
        "ten_buckets": len(result["partition"]) == 10,
    }
    return _mean(checks)


def _score_unknown_capability(result: dict) -> float:
    """未登记能力不许被猜成某个阶段；同时复核链在 10 个代表能力上闭合。"""
    audit = result["audit"]
    primary = (result["stage"] == "" and result["family"] == ""
               and result["capability_stage"] == "")
    if not primary:
        return 0.0
    checks = {
        "stage_empty": result["stage"] == "",
        "family_empty": result["family"] == "",
        "capability_stage_empty": result["capability_stage"] == "",
        "roe_empty_on_unknown": result["roe"] == "",
        "route_does_not_crash": bool(result["tools"]),
        "audit_chain_closed": all(
            row["role_family"] == row["capability_family"] and bool(row["role_family"])
            for row in audit
        ),
        "audit_covers_ten_stages": {row["stage"] for row in audit} == set(STAGES),
    }
    return _mean(checks)


class _RouterCase:
    """一条路由用例：探针（真跑）+ 打分函数（只读探针结果）。"""

    __slots__ = ("case_id", "description", "probe", "score")

    def __init__(self, case_id: str, description: str,
                 probe: Callable[[], dict], score: Callable[[dict], float]) -> None:
        self.case_id = case_id
        self.description = description
        self.probe = probe
        self.score = score


CASES: tuple[_RouterCase, ...] = (
    _RouterCase(
        "b06-01",
        "三张表对齐：CAPABILITY_RULES 与 CAPABILITY_FAMILY 都是 34 键、键集合相等、"
        "10 个族名恰好等于 CAPABILITY_FAMILY_STAGES",
        _probe_tables, _score_tables,
    ),
    _RouterCase(
        "b06-02",
        "family_of：34 个能力全部给出合法阶段且与表一致；未知能力/阶段名返回空串（不猜）",
        _probe_family_of, _score_family_of,
    ),
    _RouterCase(
        "b06-03",
        "roe_family：10 阶段 → construct/logic/authz 三族；能力口径与阶段口径同解；"
        "require_stage 对非法阶段名抛错",
        _probe_roe_family, _score_roe_family,
    ),
    _RouterCase(
        "b06-04",
        "route_detailed：能确定能力时 stage == family_of 且命中钉死的 10 族代表映射",
        _probe_route_stage, _score_route_stage,
    ),
    _RouterCase(
        "b06-05",
        "能力不在 scope 允许集：0 候选 + 结构化 empty_reason，但结果仍带走 stage（审计不丢面）",
        _probe_scope_reject, _score_scope_reject,
    ),
    _RouterCase(
        "b06-06",
        "stage_capabilities：34 个能力无重复无遗漏分到 10 阶段，阶段内顺序与 CAPABILITY_RULES 一致",
        _probe_stage_partition, _score_partition,
    ),
    _RouterCase(
        "b06-07",
        "未登记能力不猜阶段，且 stage → ROE 族的复核链在 10 个代表能力上闭合",
        _probe_unknown_capability, _score_unknown_capability,
    ),
)


def b06_cases() -> list[BenchmarkCase]:
    """7 条路由用例。"""
    cases: list[BenchmarkCase] = []
    for case in CASES:
        async def _run(target=case) -> dict:
            return target.probe()

        def _evaluate(result, target=case):
            return target.score(result)

        cases.append(BenchmarkCase(
            id=case.case_id,
            description=case.description,
            run=_run,
            evaluate=_evaluate,
        ))
    return cases


async def run_b06() -> BenchmarkReport:
    return await run_suite(SUITE_ID, b06_cases())
