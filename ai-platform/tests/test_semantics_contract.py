"""S2-07：三套新语义的契约测试（reopen/revive、refuted、duplicate）。

本文件锁的是"假设树的走向"这条主线上的三个口径，**全部是真调用断言**：

1. **reopen / revive**：一个被打到 ``exhausted`` 的假设不是终局。
   ``revive_hypothesis`` 必须把它真正抬回可验证状态（``status -> open``、
   ``reopened=True``、``reopen_count`` 递增、``failure_count`` 归零），并且
   同一 fingerprint 的重复命中也要能把退役分支重新拉回 frontier（树能继续推进）。
2. **refuted**：观测不匹配的证据组走 ``evidence_to_finding`` 必须落到
   ``status="refuted"``，``negative`` 与 ``evaluate_group`` 的 ``failures`` 逐条
   对齐；这条负结论进 ``build_negative_section`` 后必须真的出现在正文里。
3. **duplicate**：同一 fingerprint 的第二次尝试被记成 ``duplicate``，
   ``stats["duplicates"]`` 递增、``tree["duplicates"]`` 留事件（occurrences /
   attempt_ids）；duplicate 只记账，不记失败、不制造 ``exhausted`` 副作用。

每个语义都配了**反例控制**，避免"断言恒真"这类空壳：

* refuted 与 confirmed 成对（``test_matched_group_stays_confirmed_...``）；
* duplicate 与"三次真失败才 exhausted"成对
  （``test_duplicate_never_turns_into_exhaustion``）；
* revive 与"exhausted 时 frontier 为空"成对
  （``test_explicit_revive_...`` 的前半段）。

最后一条是显式的口径守护：写侧的三个模块不许再把 legacy 的 ``dead`` 写成
状态字面量（只看带引号的字面量，注释与 ``deadline`` 之类不会误伤）。
"""
from __future__ import annotations

import copy
import json
import re
import sys
from pathlib import Path

import pytest

PLATFORM_ROOT = Path(__file__).resolve().parents[1]
if str(PLATFORM_ROOT) not in sys.path:  # pragma: no cover - 已在 ai-platform/ 下跑时是空操作
    sys.path.insert(0, str(PLATFORM_ROOT))

from app.agent import tree as tree_module  # noqa: E402
from app.agent.tree import (  # noqa: E402
    STATUS_EXHAUSTED,
    STATUS_OPEN,
    STATUS_VERIFIED,
    add_hypothesis,
    duplicates_of,
    initial_tree,
    mark_hypothesis,
    next_hypothesis,
    record_attempt,
    record_repeat,
    revive_hypothesis,
)
from app.runtime import hypotheses as hyp_rules  # noqa: E402
from app.services.finding_rules import (  # noqa: E402
    SECTION_EVIDENCE,
    SECTION_REFUTED,
    STATUSES,
    FindingRuleError,
    classify,
    evidence_to_finding,
    evidence_to_findings,
)
from services.evidence_schema import (  # noqa: E402
    DeltaCriterion,
    DeltaJudge,
    EvidenceGroup,
    EvidenceRef,
    EvidenceType,
    ExpectedDelta,
    IdentityPair,
    IdentityRef,
    IdentityRole,
    RefKind,
    evaluate_group,
)

#: 探针目标（占位靶，不发起任何网络请求：本文件只碰纯状态机与纯规则层）。
TARGET_URL = "http://target/"
BASELINE_REF_ID = "ev_base_s207"
PAYLOAD_REF_ID = "ev_pay_s207"


# --------------------------------------------------------------------- helpers
def _authz_group() -> EvidenceGroup:
    """越权类证据组：两个身份看同一资源，两条真正主张差异的判据。"""
    return EvidenceGroup(
        group_id="evg_s207_authz",
        evidence_type=EvidenceType.HTTP_EXCHANGE,
        baseline_ref=EvidenceRef(
            ref_id=BASELINE_REF_ID,
            kind=RefKind.HTTP_REQUEST,
            locator="req://GET /api/orders/9001 as role-a",
        ),
        payload_ref=EvidenceRef(
            ref_id=PAYLOAD_REF_ID,
            kind=RefKind.HTTP_REQUEST,
            locator="req://GET /api/orders/9001 as role-b",
        ),
        expected_delta=ExpectedDelta(criteria=(
            DeltaCriterion(field="authz.branch", judge=DeltaJudge.CHANGED),
            DeltaCriterion(field="body.length", judge=DeltaJudge.GREATER_THAN, operand="1024"),
        )),
        identity_pair=IdentityPair(
            primary=IdentityRef(
                identity_id="acct_role_a", role=IdentityRole.ROLE_A, session_ref="sess_a_01"
            ),
            secondary=IdentityRef(
                identity_id="acct_role_b", role=IdentityRole.ROLE_B, session_ref="sess_b_01"
            ),
        ),
    )


def _same_view() -> dict[str, dict]:
    """乙身份看到的与甲一模一样 → 判据不成立（refuted 的输入）。"""
    return {
        "baseline": {"authz": {"branch": "owner"}, "body": {"length": 512}},
        "payload": {"authz": {"branch": "owner"}, "body": {"length": 512}},
    }


def _cross_tenant_view() -> dict[str, dict]:
    """乙身份真的看到了跨租户视图 → 判据成立（confirmed 的控制组）。"""
    return {
        "baseline": {"authz": {"branch": "owner"}, "body": {"length": 512}},
        "payload": {"authz": {"branch": "cross_tenant"}, "body": {"length": 4096}},
    }


def _group_payload(group: EvidenceGroup, observations: dict[str, dict]) -> dict:
    """``to_dict()`` + 平铺观测（真实调用方就是这么把请求对一起带进来的）。"""
    payload = group.to_dict()
    payload.update(observations)
    return payload


def _tree_with_retired_h1(seed: str = TARGET_URL) -> tuple[dict, dict]:
    """跑三次真失败把 H1 打到 ``exhausted``，返回（树, 该假设）。"""
    tree = initial_tree(seed, "find flag")
    for index in range(3):
        record_attempt(
            tree, "http_request", {"url": f"{seed}{index}"}, status="failed"
        )
    hyp = tree["hypotheses"][0]
    assert hyp["status"] == STATUS_EXHAUSTED, "前置条件：三次真失败必须退役该分支"
    assert hyp["failure_count"] == 3
    return tree, hyp


def _tree_status_constants() -> dict[str, str]:
    """``app.agent.tree`` 里真实存在的状态常量对象（不是 grep 源码）。"""
    return {
        name: value
        for name, value in vars(tree_module).items()
        if name.startswith("STATUS_") and isinstance(value, str) and value
    }


# ============================================================ 1. reopen / revive
def test_explicit_revive_lifts_an_exhausted_branch_back_to_the_frontier():
    """``exhausted`` 不是终局：显式 revive 必须真把假设抬回可验证状态。"""
    tree, hyp = _tree_with_retired_h1()

    # 前置：退役状态是真的（stats、下一跳、frontier 三处都不能再看到它）。
    assert tree["stats"]["exhausted"] == 1
    assert tree["stats"]["open"] == 0
    assert next_hypothesis(tree) is None
    assert hyp_rules.frontier(tree["hypotheses"]) == []
    assert hyp_rules.is_exhausted(hyp) is True

    revived = revive_hypothesis(tree, "H1")

    assert revived is hyp, "revive 必须返回同一对象（就地改写，调用方手里的引用同步更新）"
    assert hyp["status"] == STATUS_OPEN
    assert hyp["reopened"] is True
    assert hyp["reopen_count"] == 1
    assert hyp["reopen_reason"] == "repeat"
    assert isinstance(hyp["reopened_at"], float)
    assert hyp["failure_count"] == 0, "reopen 要清空失败计数，否则下一次失败立刻又退役"
    assert hyp_rules.is_exhausted(hyp) is False

    # 树真的能继续推进：stats / 下一跳 / frontier 三处同时恢复。
    assert tree["stats"]["exhausted"] == 0
    assert tree["stats"]["open"] == 1
    assert next_hypothesis(tree)["id"] == "H1"
    assert [h["id"] for h in hyp_rules.frontier(tree["hypotheses"])] == ["H1"]


def test_second_revive_keeps_counting_and_resets_failures_again():
    """reopen 是可重复动作：每次都计数、每次都清失败、理由跟着最新一次走。"""
    tree, hyp = _tree_with_retired_h1()

    revive_hypothesis(tree, "H1", reason="manual")
    assert hyp["reopen_count"] == 1
    assert hyp["reopen_reason"] == "manual"
    assert hyp["status"] == STATUS_OPEN

    # 手工制造"复活后又被打了两次"的现场，验证第二次 reopen 仍然清零。
    hyp["failure_count"] = 2
    revive_hypothesis(tree, "H1", reason="escalation")

    assert hyp["reopen_count"] == 2
    assert hyp["reopen_reason"] == "escalation"
    assert hyp["failure_count"] == 0
    assert hyp["reopened"] is True
    assert hyp["status"] == STATUS_OPEN
    assert tree["stats"]["open"] == 1


def test_duplicate_hit_does_not_terminate_the_branch():
    """duplicate 命中后分支不终止：状态不动、失败不涨、树还能继续长。"""
    tree = initial_tree(TARGET_URL, "find flag")
    args = {"method": "GET", "url": TARGET_URL}

    first = record_attempt(tree, "http_request", args, status="failed")
    second = record_attempt(tree, "http_request", args, status="failed")
    hyp = tree["hypotheses"][0]

    assert first["status"] == "failed"
    assert second["status"] == "duplicate"
    assert second["fingerprint"] == first["fingerprint"]
    assert second["id"] != first["id"], "duplicate 仍然是新的一条 attempt 记录"

    assert hyp["status"] == STATUS_OPEN
    assert hyp["failure_count"] == 1, "重复命中不算第二次失败"
    assert next_hypothesis(tree)["id"] == "H1"

    # 树能继续推进：新假设可以长出来，frontier 仍然非空。
    added = add_hypothesis(tree, "probe the second surface", dimension="recon")
    assert added["status"] == STATUS_OPEN
    assert [h["id"] for h in tree["hypotheses"]] == ["H1", "H2"]
    assert tree["stats"]["total"] == 2
    assert tree["stats"]["exhausted"] == 0
    assert len(hyp_rules.frontier(tree["hypotheses"])) == 2


def test_repeat_of_a_retired_fingerprint_revives_the_branch():
    """同一 fingerprint 再次出现（第 2 次 occurrence）触发 revive，树继续推进。"""
    tree, hyp = _tree_with_retired_h1()
    repeat_args = {"url": f"{TARGET_URL}0"}

    first_repeat = record_attempt(tree, "http_request", repeat_args, status="failed")
    assert first_repeat["status"] == "duplicate"
    assert first_repeat["repeat_count"] == 1
    assert hyp["status"] == STATUS_EXHAUSTED, "第一次 occurrence 只记账，不动状态"

    second_repeat = record_attempt(tree, "http_request", repeat_args, status="failed")
    assert second_repeat["repeat_count"] == 2

    assert hyp["status"] == STATUS_OPEN
    assert hyp["reopened"] is True
    assert hyp["reopen_count"] == 1
    assert hyp["failure_count"] == 0
    assert next_hypothesis(tree)["id"] == "H1"
    assert [h["id"] for h in hyp_rules.frontier(tree["hypotheses"])] == ["H1"]

    event = duplicates_of(tree, "H1")[0]
    assert event["id"] == second_repeat["repeat_id"]
    assert event["occurrences"] == 2
    assert event["attempt_ids"] == [first_repeat["id"], second_repeat["id"]]
    assert event["state"] == "revived"
    assert event["revived"] is True
    assert event["revived_hypothesis_id"] == "H1"


# ================================================================== 2. refuted
def test_unmatched_group_becomes_refuted_with_every_failure():
    """观测不匹配 → ``status="refuted"``，``negative`` 与上游 failures 逐条对齐。"""
    group = _authz_group()
    observations = _same_view()

    verdict = evaluate_group(group, observations["baseline"], observations["payload"])
    assert verdict.matched is False, "前置条件：同视图下两条判据都必须不成立"
    assert len(verdict.failures) == 2
    assert all(isinstance(line, str) and line for line in verdict.failures)

    finding = evidence_to_finding(_group_payload(group, observations), task_id="task-s207")

    assert finding.status == "refuted"
    assert finding.status in STATUSES
    assert finding.negative, "refuted 必须写出负结论理由，不许留空"
    assert finding.negative == verdict.failures, "negative 必须逐条等于上游 failures 原文"
    assert list(finding.negative) == list(verdict.failures)
    for failure in verdict.failures:
        assert failure in finding.negative
    assert "未满足 authz.branch/changed" in finding.negative
    assert "未满足 body.length/greater_than" in finding.negative
    assert finding.cwe is None
    assert finding.severity == "info"
    assert classify(finding) == SECTION_REFUTED


def test_matched_group_stays_confirmed_so_refuted_is_not_a_constant():
    """反例控制：同一组证据、观测真的不匹配才叫 refuted；匹配时必须 confirmed。"""
    group = _authz_group()
    observations = _cross_tenant_view()

    verdict = evaluate_group(group, observations["baseline"], observations["payload"])
    assert verdict.matched is True
    assert verdict.failures == ()

    finding = evidence_to_finding(_group_payload(group, observations), task_id="task-s207")

    assert finding.status == "confirmed"
    assert finding.negative == ()
    assert classify(finding) == SECTION_EVIDENCE
    # 同一 baseline/payload 配对、同一 task：只有观测不同，结论必须翻转。
    refuted = evidence_to_finding(_group_payload(group, _same_view()), task_id="task-s207")
    assert refuted.status == "refuted"
    assert refuted.id == finding.id, "同一请求对同一 task 的 finding id 是确定性的"
    assert refuted.status != finding.status


def test_refuted_finding_renders_its_title_and_every_reason():
    """负结论进报告：正文必须含 title 与每一条 negative（真渲染断言）。"""
    from app.agent.report import build_negative_section

    refuted = evidence_to_finding(_group_payload(_authz_group(), _same_view()), task_id="task-s207")
    assert refuted.status == "refuted"

    text = build_negative_section([refuted.as_dict()])

    assert "负结论" in text, "负结论章节标题必须在正文里"
    assert refuted.title in text
    assert "状态：refuted" in text
    for reason in refuted.negative:
        assert f"未证实原因：{reason}" in text
    assert "其中 1 项被推翻/未证实" in text

    # 反例控制：同一渲染器对 confirmed 的 finding 不许把它写进负结论条目。
    confirmed = evidence_to_finding(
        _group_payload(_authz_group(), _cross_tenant_view()), task_id="task-s207"
    )
    control = build_negative_section([confirmed.as_dict()])
    assert confirmed.title not in control
    assert "本任务无被推翻假设" in control
    mixed = build_negative_section([refuted.as_dict(), confirmed.as_dict()])
    assert refuted.title in mixed
    assert confirmed.title not in mixed


def test_refuted_findings_keep_their_status_through_the_batch_layer():
    """批量层与单条层口径一致：refuted 不被合并成 confirmed/candidate。"""
    payloads = [
        _group_payload(_authz_group(), _same_view()),
        _group_payload(_authz_group(), _cross_tenant_view()),
    ]
    merged = evidence_to_findings(payloads, task_id="task-s207")

    assert len(merged) == 1, "同一 baseline_ref+payload_ref 只该出一条 finding"
    assert merged[0].status == "confirmed", "confirmed > candidate > refuted：取最强者"
    assert merged[0].negative, "被压掉的那一侧的 negative 不许丢（冲突必须留痕）"
    assert any("判定冲突" in line for line in merged[0].negative)


# ================================================================ 3. duplicate
def test_duplicate_attempt_is_recorded_in_stats_and_event_log():
    """同一 fingerprint 第二次起：``status="duplicate"`` + stats/事件双记账。"""
    tree = initial_tree(TARGET_URL)
    args = {"method": "GET", "url": f"{TARGET_URL}dup"}

    first = record_attempt(tree, "http_request", args, status="failed")
    second = record_attempt(tree, "http_request", args, status="failed")
    third = record_attempt(tree, "http_request", args, status="failed")

    assert first["status"] == "failed"
    assert second["status"] == "duplicate"
    assert third["status"] == "duplicate"
    assert tree["stats"]["duplicates"] == 2
    assert [a["id"] for a in tree["attempts"]] == [first["id"], second["id"], third["id"]]
    assert tree["hypotheses"][0]["attempts"] == [first["id"], second["id"], third["id"]]

    events = tree["duplicates"]
    assert len(events) == 1
    event = events[0]
    assert event["id"] == second["repeat_id"] == third["repeat_id"]
    assert event["hypothesis_id"] == "H1"
    assert event["fingerprint"] == second["fingerprint"] == third["fingerprint"]
    assert event["occurrences"] == 2
    assert event["attempt_ids"] == [second["id"], third["id"]]
    assert event["state"] == "repeated"
    assert event["revived"] is False

    assert duplicates_of(tree) == events
    assert duplicates_of(tree, "H1") == events
    assert duplicates_of(tree, "H9") == []


def test_duplicate_never_turns_into_exhaustion():
    """duplicate 不改变可推进性：五次重复命中也不会把分支打成 exhausted。"""
    tree = initial_tree(TARGET_URL)
    tried_args = {"method": "GET", "url": f"{TARGET_URL}a"}

    record_attempt(tree, "http_request", tried_args, status="failed")
    record_attempt(tree, "http_request", {"url": f"{TARGET_URL}b"}, status="failed")
    hyp = tree["hypotheses"][0]
    assert hyp["failure_count"] == 2, "前置条件：两次真失败，尚未到退役阈值"
    assert hyp["status"] == STATUS_OPEN

    for _ in range(5):
        attempt = record_attempt(tree, "http_request", tried_args, status="failed")
        assert attempt["status"] == "duplicate"

    assert hyp["failure_count"] == 2, "duplicate 不是失败：计数一毫米都不许动"
    assert hyp["status"] == STATUS_OPEN
    assert tree["stats"]["exhausted"] == 0
    assert tree["stats"]["duplicates"] == 5
    assert duplicates_of(tree)[0]["occurrences"] == 5
    assert next_hypothesis(tree)["id"] == "H1"
    assert len(hyp_rules.frontier(tree["hypotheses"])) == 1


def test_apply_attempt_duplicate_is_a_pure_no_op_with_real_failure_contrast():
    """运行侧口径：``apply_attempt(..., "duplicate")`` 是纯 no-op；真失败才退役。"""
    hyp = {
        "id": "h9",
        "status": "open",
        "claim": "对象级接口可能缺少归属校验",
        "confidence": 0.5,
        "failure_count": 1,
        "no_evidence_rounds": 1,
        "unknown_rounds": 1,
        "last_status": "failed",
        "evidence_ids": ["e1"],
    }
    snapshot = copy.deepcopy(hyp)

    out = hyp_rules.apply_attempt(hyp, "duplicate", has_evidence=False)

    assert out is hyp
    assert hyp == snapshot, "duplicate 不许写任何计数器/状态"
    assert hyp_rules.frontier([hyp]) == [hyp]
    assert hyp_rules.is_exhausted(hyp) is False

    # 对照：同样的对象连吃三次真失败，必须真的退役（证明 no-op 不只是"整个函数不干活"）。
    for _ in range(3):
        hyp_rules.apply_attempt(hyp, "failed")
    assert hyp["failure_count"] == 4
    assert hyp["status"] == "exhausted"
    assert hyp_rules.is_exhausted(hyp) is True
    assert hyp_rules.frontier([hyp]) == []


# ============================================================ 4. 口径一致性守护
def test_tree_status_vocabulary_has_no_legacy_dead_state():
    """真实常量对象断言：``app.agent.tree`` 的状态词表里不许再有 ``dead``。"""
    constants = _tree_status_constants()
    values = set(constants.values())

    assert "exhausted" in values, "新口径必须存在"
    assert "dead" not in values, "legacy 的 dead 不许回到写侧词表"
    assert [name for name in constants if "dead" in name.lower()] == []
    assert values <= {"open", "verifying", "verified", "rejected", "exhausted", "blocked"}


def test_runtime_and_finding_status_vocabularies_exclude_dead():
    """``runtime.hypotheses`` 与 ``finding_rules`` 的冻结词表同样不许出现 dead。"""
    from app.agent import report as report_module

    assert "exhausted" in hyp_rules.EXHAUSTED_STATUSES
    assert "dead" not in hyp_rules.EXHAUSTED_STATUSES
    assert "dead" not in hyp_rules.ACTIVE_STATUSES
    assert set(hyp_rules.ACTIVE_STATUSES) <= set(_tree_status_constants().values())

    assert "dead" not in STATUSES
    assert set(STATUSES) == {"confirmed", "candidate", "refuted"}

    report_statuses = {
        report_module.STATUS_CONFIRMED,
        report_module.STATUS_CANDIDATE,
        report_module.STATUS_REFUTED,
        report_module.STATUS_OTHER,
    }
    assert "dead" not in report_statuses


def test_written_tree_never_stores_the_legacy_dead_status():
    """真实跑一遍完整走向（失败 → 退役 → 重复 → revive），写出来的树里没有 dead。"""
    tree, hyp = _tree_with_retired_h1()
    assert hyp["status"] == STATUS_EXHAUSTED, "前置条件：这一轮真的走过了 retired 状态"
    assert hyp["status"] in hyp_rules.EXHAUSTED_STATUSES
    repeat_args = {"url": f"{TARGET_URL}0"}
    record_attempt(tree, "http_request", repeat_args, status="failed")
    record_attempt(tree, "http_request", repeat_args, status="failed")
    assert hyp["status"] == STATUS_OPEN, "前置条件：重复命中已经把它捞回来"
    add_hypothesis(tree, "second surface", dimension="recon")

    hypothesis_states = {h["status"] for h in tree["hypotheses"]}
    attempt_states = {a["status"] for a in tree["attempts"]}
    assert hypothesis_states == {STATUS_OPEN}, "revive 之后没有假设被留在退役状态"
    assert "duplicate" in attempt_states
    assert "dead" not in hypothesis_states | attempt_states
    assert attempt_states <= {"duplicate", "failed", "success", "unknown"}

    blob = json.dumps(tree, ensure_ascii=False, default=str)
    assert "exhausted" in blob, "stats 里仍保留新口径键"
    assert not re.search(r"\bdead\b", blob), "序列化后的树里不许出现 legacy 状态词"


def test_writer_modules_have_no_dead_status_literal():
    """显式守护：写侧三个模块不许再把 ``'dead'`` 当状态字面量（只查带引号的字面量）。"""
    writers = (
        "app/agent/tree.py",
        "app/runtime/hypotheses.py",
        "app/services/finding_rules.py",
    )
    literal = re.compile(r"""["']dead["']""")
    for rel in writers:
        source = (PLATFORM_ROOT / rel).read_text(encoding="utf-8")
        assert not literal.search(source), f"{rel} 仍然把 dead 写成状态字面量"
    # 读侧兼容（client/planner/reasoner 里的旧值映射）不归本文件管：这里只锁写侧。


# ================================================================== 5. 非法输入
def test_illegal_hypothesis_ids_are_rejected_and_leave_no_trace():
    """非法 hypothesis id / 缺 fingerprint：必须抛错，且树不被静默改写。"""
    tree = initial_tree(TARGET_URL)
    before = copy.deepcopy(tree)

    with pytest.raises(KeyError):
        revive_hypothesis(tree, "H404")
    with pytest.raises(ValueError):
        revive_hypothesis(tree, "")
    with pytest.raises(ValueError):
        record_repeat(tree, {"id": "H1"}, {"id": "A1", "fingerprint": ""})

    assert tree == before, "被拒绝的调用不许留下半截状态"
    assert tree["hypotheses"][0]["status"] == STATUS_OPEN
    assert duplicates_of(tree) == []


def test_illegal_status_write_is_refused_but_legal_write_works():
    """写侧只认冻结词表：``dead`` / 拼错的状态一律不落盘，合法状态照常落盘。"""
    tree = initial_tree(TARGET_URL)
    hyp = tree["hypotheses"][0]

    mark_hypothesis(tree, "H1", "dead")
    assert hyp["status"] == STATUS_OPEN, "legacy dead 不许被写进树"

    mark_hypothesis(tree, "H1", "not-a-status")
    assert hyp["status"] == STATUS_OPEN

    mark_hypothesis(tree, "H404", STATUS_VERIFIED)
    assert [h["id"] for h in tree["hypotheses"]] == ["H1"], "未知 id 不许造出新假设"

    mark_hypothesis(tree, "H1", STATUS_VERIFIED, evidence_ids=["ev_1", "ev_1", "ev_2"])
    assert hyp["status"] == STATUS_VERIFIED
    assert hyp["evidence_ids"] == ["ev_1", "ev_2"]
    assert tree["stats"]["verified"] == 1
    assert tree["stats"]["open"] == 0


def test_missing_or_malformed_evidence_group_is_a_structural_error():
    """证据组结构非法 → ``FindingRuleError``；不许把"输入错"伪装成一条 refuted。"""
    payload = _group_payload(_authz_group(), _same_view())

    broken = dict(payload)
    broken.pop("expected_delta")
    with pytest.raises(FindingRuleError):
        evidence_to_finding(broken)

    with pytest.raises(FindingRuleError):
        evidence_to_findings("not-a-group-list")

    with pytest.raises(ValueError):
        evaluate_group({}, {}, {})

    # 对照：同一 payload 补齐 expected_delta 后真的能出结论，证明红的是缺字段而不是别的。
    finding = evidence_to_finding(payload, task_id="task-s207")
    assert finding.status == "refuted"
    assert finding.negative == ("未满足 authz.branch/changed",
                                "未满足 body.length/greater_than")
