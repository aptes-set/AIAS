"""S1-02: 34 capabilities -> 10 attack-surface stages, aligned with the ROE families.

门禁 ``scripts/acceptance_gate.py::c_S1_02`` 只做字面检查（34 键 / 10 族 / 与
``CAPABILITY_RULES`` 键集全等 / ``FOCUS_EXEMPT`` 只允许 stego / 测试里出现
``family_of`` 字样）。这里补的是它查不了的那一半：

  * 阶段顺序表 ``CAPABILITY_FAMILY_STAGES`` 与 ``CAPABILITY_FAMILY`` 的取值必须互相
    覆盖，且每个阶段都真有能力（否则"10 个族"只是十个空名字）；
  * FOCUS 的 22 个漏洞类别必须真能落到 capability 上；stego 例外，但例外本身要能被
    验证——它的判别关键词确实写在 ``forensics.evidence`` 的规则里，不是随手开的口子；
  * ``roe_gate.TOOL_FAMILIES`` 里的每个动作工具，其声明阶段经 ``roe_family()`` 映射
    后必须与 ``roe_gate.family_of()`` 的判定一致：两张表说的是同一批工具，不一致就是
    映射错了（改映射，不是放宽断言）；
  * 非法输入必须返回空串或抛 ``ValueError``，不允许猜一个阶段兜底。
"""
from __future__ import annotations

import pytest

from app.engagement import roe_gate
from app.intent.taxonomy import (
    CAPABILITY_FAMILY_STAGES,
    FOCUS,
    FOCUS_CAPABILITY,
    STAGE_ROE_FAMILY,
    family_of,
    require_stage,
    roe_family,
)
from app.runtime.models import DecisionFrame, TaskContext
from app.runtime.tool_router import (
    CAPABILITY_FAMILY,
    CAPABILITY_RULES,
    CAPABILITY_TOOL_BOOST,
    FOCUS_EXEMPT,
    TOOL_STAGE,
    TOOL_STAGE_CARRIER_OVERRIDE,
    TOOL_STAGE_UNBOOSTED,
    ToolRouter,
    capability_stage,
    stage_capabilities,
)

MANIFESTS = [
    {"name": "http_request", "domains": ["web"], "cost": 0.2,
     "evidence_types": ["http_exchange"], "side_effects": "write"},
    {"name": "sqlmap_scan", "domains": ["web"], "cost": 0.3,
     "evidence_types": ["sqli_proof"], "side_effects": "write"},
    {"name": "port_scan", "domains": ["network"], "cost": 0.3,
     "evidence_types": ["host_port"], "side_effects": "read"},
]


def _frame(capability: str) -> DecisionFrame:
    return DecisionFrame(
        task_id="t-s102",
        current_hypothesis="H1",
        claim="the query parameter reaches the database",
        evidence=[],
        gap="no boolean differential",
        required_capability=capability,
        next_action="compare true/false responses",
    )


def _context(**kwargs) -> TaskContext:
    return TaskContext(task_id="t-s102", target="http://lab.local", **kwargs)


# ---------------------------------------------------------------------------
# 34 -> 10: 表本身
# ---------------------------------------------------------------------------
def test_family_table_covers_every_capability() -> None:
    """键集必须与 CAPABILITY_RULES 全等：多一个少一个都会出现"没有阶段的能力"。"""
    assert set(CAPABILITY_FAMILY) == set(CAPABILITY_RULES), (
        f"缺阶段 {sorted(set(CAPABILITY_RULES) - set(CAPABILITY_FAMILY))} / "
        f"多出来的键 {sorted(set(CAPABILITY_FAMILY) - set(CAPABILITY_RULES))}"
    )
    assert len(CAPABILITY_FAMILY) == 34


def test_exactly_ten_legal_stages() -> None:
    assert len(CAPABILITY_FAMILY_STAGES) == 10
    ordered = set(CAPABILITY_FAMILY_STAGES)
    assert len(ordered) == len(CAPABILITY_FAMILY_STAGES), "阶段顺序表里有重复族名"

    used = set(CAPABILITY_FAMILY.values())
    assert len(used) == 10, f"去重后应恰好 10 个阶段族，实际 {len(used)}: {sorted(used)}"
    assert used == ordered, (
        f"字典用了顺序表里没有的阶段 {sorted(used - ordered)} / "
        f"顺序表里有没人用的阶段 {sorted(ordered - used)}"
    )
    for capability, stage in CAPABILITY_FAMILY.items():
        # 非法族名在这里抛 ValueError，而不是靠门禁的字符串集合比对
        assert require_stage(stage) == stage, capability


def test_every_stage_has_at_least_one_capability() -> None:
    """10 个族必须都有人：空阶段等于把一段攻击面从统计里抹掉。"""
    for stage in CAPABILITY_FAMILY_STAGES:
        caps = stage_capabilities(stage)
        assert caps, f"{stage} 阶段没有任何 capability"
        assert set(caps) == {c for c, f in CAPABILITY_FAMILY.items() if f == stage}
        for capability in caps:
            assert family_of(capability) == stage
            assert capability_stage(capability) == stage
    # 顺序稳定：同一阶段两次调用结果一致，且顺序跟 CAPABILITY_RULES 走
    assert stage_capabilities("input") == tuple(
        c for c in CAPABILITY_RULES if CAPABILITY_FAMILY.get(c) == "input"
    )


# ---------------------------------------------------------------------------
# FOCUS 可达性（真断言，不是把 FOCUS 抄一遍）
# ---------------------------------------------------------------------------
def test_every_focus_key_is_reachable_or_exempt() -> None:
    covered = set(FOCUS_CAPABILITY)
    exempted = set(FOCUS_EXEMPT)
    assert covered & exempted == set(), "同一个 FOCUS 键不能既被覆盖又豁免"
    assert covered | exempted == set(FOCUS), (
        f"未处理的 FOCUS 键: {sorted(set(FOCUS) - covered - exempted)}"
    )
    for focus, caps in FOCUS_CAPABILITY.items():
        assert caps, f"{focus} 的承载能力为空"
        for capability in caps:
            assert capability in CAPABILITY_RULES, f"{focus} 指向不存在的 capability {capability}"
            # 承载能力必须真能落到阶段上，否则覆盖是纸面的
            assert family_of(capability) in CAPABILITY_FAMILY_STAGES


def test_focus_exemption_is_verifiable_not_a_hole() -> None:
    """豁免的唯一合法理由：没有独立 capability，但关键词确实由别的能力承载。"""
    assert "stego" in FOCUS_EXEMPT
    assert set(FOCUS_EXEMPT) <= {"stego"}, "FOCUS_EXEMPT 只允许 stego"
    for focus, reason in FOCUS_EXEMPT.items():
        assert str(reason).strip(), f"{focus} 的豁免没写理由"
        carriers = [
            capability
            for capability, rules in CAPABILITY_RULES.items()
            if any(term.lower() in rule.lower() for term in FOCUS[focus] for rule in rules)
        ]
        assert carriers, (
            f"{focus} 既无独立 capability，判别关键词也没被任何能力规则承载 —— 这是漏洞不是豁免"
        )


# ---------------------------------------------------------------------------
# 阶段 -> ROE 族
# ---------------------------------------------------------------------------
def test_roe_family_maps_every_stage_into_roe_gate_families() -> None:
    roe_names = {
        roe_gate.FAMILY_CONSTRUCT,
        roe_gate.FAMILY_LOGIC,
        roe_gate.FAMILY_AUTHZ,
    }
    assert set(STAGE_ROE_FAMILY) == set(CAPABILITY_FAMILY_STAGES), (
        f"阶段没有 ROE 映射: {sorted(set(CAPABILITY_FAMILY_STAGES) - set(STAGE_ROE_FAMILY))}"
    )
    assert set(STAGE_ROE_FAMILY.values()) == roe_names, (
        f"映射取值必须恰好覆盖 ROE 三族，实际 {sorted(set(STAGE_ROE_FAMILY.values()))}"
    )
    assert roe_family("authz") == roe_gate.FAMILY_AUTHZ
    assert roe_family("state") == roe_gate.FAMILY_LOGIC
    assert roe_family("input") == roe_gate.FAMILY_CONSTRUCT
    # 能力名入参：先归阶段再映射，和直接问阶段必须一致
    for capability, stage in CAPABILITY_FAMILY.items():
        assert roe_family(capability) == STAGE_ROE_FAMILY[stage], capability


# ---------------------------------------------------------------------------
# 与 roe_gate 的动作族对齐（本任务的核心断言）
# ---------------------------------------------------------------------------
def _boost_stages(tool: str) -> set[str]:
    """该工具被 CAPABILITY_TOOL_BOOST 承载的全部阶段（空集 = 没被任何能力收录）。"""
    return {
        CAPABILITY_FAMILY[capability]
        for capability, tools in CAPABILITY_TOOL_BOOST.items()
        if tool in tools
    }


def test_tool_stages_cover_exactly_the_roe_action_tools() -> None:
    assert set(TOOL_STAGE) == set(roe_gate.TOOL_FAMILIES), (
        f"阶段表缺 {sorted(set(roe_gate.TOOL_FAMILIES) - set(TOOL_STAGE))} / "
        f"多出 {sorted(set(TOOL_STAGE) - set(roe_gate.TOOL_FAMILIES))}"
    )


def test_tool_stage_agrees_with_roe_gate_family() -> None:
    """工具的 capability 族 → roe 族，必须与 roe_gate.family_of 的判定逐条一致。"""
    mismatched: dict[str, tuple[str, str, str]] = {}
    for tool, stage in TOOL_STAGE.items():
        assert require_stage(stage) == stage, f"{tool} 声明了非法阶段 {stage!r}"
        expected = roe_gate.family_of(tool)
        assert expected, f"{tool} 在 roe_gate 里没有动作族，却出现在阶段表里"
        actual = roe_family(stage)
        if actual != expected:
            mismatched[tool] = (stage, actual, expected)
    assert not mismatched, (
        "阶段→ROE 映射与 roe_gate 不一致（改映射，不要放宽断言）: "
        f"{ {t: f'{s}: {a} != {e}' for t, (s, a, e) in mismatched.items()} }"
    )


def test_stage_declarations_reconcile_with_boost_tables() -> None:
    """两个例外集合必须与数据现状双向吻合：既不能漏，也不能当免费通行证。"""
    unboosted = {tool for tool in TOOL_STAGE if not _boost_stages(tool)}
    assert unboosted == set(TOOL_STAGE_UNBOOSTED), (
        f"没被 boost 承载的工具应为 {sorted(TOOL_STAGE_UNBOOSTED)}，实际 {sorted(unboosted)}"
    )
    override = {
        tool
        for tool, stage in TOOL_STAGE.items()
        if _boost_stages(tool) and stage not in _boost_stages(tool)
    }
    assert override == set(TOOL_STAGE_CARRIER_OVERRIDE), (
        f"承载阶段与声明阶段不一致的工具应为 {sorted(TOOL_STAGE_CARRIER_OVERRIDE)}，"
        f"实际 {sorted(override)}"
    )
    for tool, reason in TOOL_STAGE_CARRIER_OVERRIDE.items():
        assert tool in TOOL_STAGE, f"{tool} 不在阶段表里"
        assert str(reason).strip(), f"{tool} 的越权声明没写理由"


# ---------------------------------------------------------------------------
# 生产路径：路由结果要带着阶段出来
# ---------------------------------------------------------------------------
def test_router_records_the_attack_surface_stage() -> None:
    outcome = ToolRouter(MANIFESTS, top_k=3).route_detailed(_frame("web.sqli"), _context())
    assert outcome.stage == "input", outcome.stage
    assert outcome.tools, "web.sqli 下应有候选工具，否则 stage 字段只是装饰"
    assert [tool.name for tool in outcome.tools][0] in ("sqlmap_scan", "http_request")


def test_scope_denied_route_still_reports_the_stage() -> None:
    context = _context(allowed_capabilities=["recon.http"])
    outcome = ToolRouter(MANIFESTS, top_k=3).route_detailed(_frame("web.sqli"), context)
    assert not outcome.tools
    assert outcome.stage == "input", "空结果也必须带走阶段，否则审计答不出拒绝的是哪个面"
    assert "not in scope" in outcome.empty_reason


# ---------------------------------------------------------------------------
# 反例：未知能力/未知族名不兜底
# ---------------------------------------------------------------------------
def test_unknown_capability_and_unknown_stage_do_not_guess() -> None:
    assert family_of("web.not_a_capability") == ""
    assert family_of("") == ""
    assert family_of("input") == "", "阶段名不是能力名，两个命名空间不能混用"
    assert capability_stage("nope.nope") == ""
    assert roe_family("bogus") == ""
    assert roe_family("") == ""
    assert stage_capabilities("bogus") == ()
    with pytest.raises(ValueError):
        require_stage("not-a-stage")
    with pytest.raises(ValueError):
        require_stage("")
