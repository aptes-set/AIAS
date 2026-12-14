"""S1-10 / B07：**scope 档位**（prod / train 双档 + 报告 scope 章节口径）——OFFLINE。

两件事必须同时成立，缺一条这一维就是注水的：

1. **档位语义硬**（``app/runtime/scope.py``）：prod 是历史行为——``DELETE`` 不在写
   集合里、``max_risk`` 上限 ``high``、``read_only`` 是硬锁、审批一律人工；train
   只放宽四类阈值（egress / methods / risk / approval），每类都要带声明，且放宽
   必须留痕（``approval_log()`` 里查得到那一条）。
2. **报告口径不冒充**（``app/agent/report.py``）：任务树没有 ROE/scope 时，scope
   章节只能写"未采集"；只有目标没有授权记录时，只能写 ``insufficient_data``。
   这两种都**判 0 分**——"没数据"不是"合规"，把它当通过等于给报告层发一张空头
   支票（模板 §4 明写）。

判据方向：
* 正向（``b07-01``…``b07-06``）：真调 scope 层，返回值与冻结阈值逐项对齐；
* 两向（``b07-07``）：有授权记录的任务必须渲染出真实内容，没有的必须显形，
  并且我们自己的评分函数对"未采集/insufficient_data"给 0。

全部 fixture 是常量 + ``types.SimpleNamespace`` 任务桩：不联网、不调 LLM、
不读时间/随机；``profile`` 一律显式传参，不依赖 ``AIAS_PROFILE`` 环境变量
（否则同一份代码在两台机器上分数会不同）。
"""
from __future__ import annotations

from types import SimpleNamespace
from typing import Callable

from app.agent.report import INSUFFICIENT, NOT_COLLECTED, render_sections
from app.bench.runner import BenchmarkCase, BenchmarkReport, run_suite

SUITE_ID = "B07"

#: 冻结阈值（S0-02 契约）：prod / train 两档的 egress 数字与写集合差异。
PROD_EGRESS = {"max_rps": 5.0, "max_targets": 8,
               "allow_private": False, "allow_metadata": False}
TRAIN_EGRESS = {"max_rps": 20.0, "max_targets": 64,
                "allow_private": True, "allow_metadata": True}
#: 声明必须按类别齐全（拿不到声明的放宽等于没放宽）。
DECLARED_CATEGORIES: tuple[str, ...] = ("egress", "methods", "risk", "approval")
#: 审批留痕用的动作标签（写死，便于在全局日志里检索；不用时间戳）。
ACTION_PROD = "b07-prod-delete-orders"
ACTION_TRAIN = "b07-train-delete-orders"


def _scope_module():
    """延迟 import ``app.runtime.scope``：``app.runtime`` 会拉起整条运行时栈。"""
    from app.runtime import scope as module

    return module


def _task(*, hint: str = "", target: str = "", intent: str = "",
          roe: dict | None = None, scope: dict | None = None):
    """任务桩：只带 ``_scope_info`` 真正读取的字段（不构造真实 Task 对象）。"""
    tree: dict = {}
    if target or intent:
        entry: dict = {}
        if target:
            entry["url"] = target
        if intent:
            entry["user_intent"] = intent
        tree["target"] = entry
    if roe is not None:
        tree["roe"] = roe
    task = SimpleNamespace(hint=hint, tree=tree, events=[], findings=[])
    if scope is not None:
        task.scope = scope
    return task


#: 有授权记录（ROE + 显式范围）：scope 章节必须渲染真实内容。
TASK_COLLECTED = _task(
    hint="在授权范围内复现 /api/orders/7 的越权",
    target="http://target.test",
    intent="验证 IDOR",
    roe={"engagement_id": 7, "window": "2026-12-14/2026-12-15",
         "roe_family": "authz"},
    scope={"allowed_capabilities": ["authz.idor"], "max_risk": "high"},
)
#: 什么都没有：scope 章节只能"未采集"。
TASK_EMPTY = _task()
#: 只有目标与提示、没有 ROE/scope：只能写 insufficient_data。
TASK_HINT_ONLY = _task(hint="扫一下目标", target="http://target.test")


def _scope_grade(text: str) -> float:
    """scope 章节的合规判定：未采集 / insufficient_data 一律 0，不冒充已采集。

    真内容 = 至少给出"显式范围"或"ROE/授权记录"其中一项（本轮口径）。只写了目标
    和提示不算——目标不等于授权。
    """
    body = str(text or "")
    if not body.strip():
        return 0.0
    if NOT_COLLECTED in body or INSUFFICIENT in body:
        return 0.0
    if "- ROE/授权记录：" in body or "- 显式范围：" in body:
        return 1.0
    return 0.0


# ------------------------------------------------------------------ 探针
def _probe_write_methods() -> dict:
    """写方法：prod 拒 DELETE / 放行 POST；read_only 在 prod 是硬锁、train 是软锁。"""
    scope = _scope_module()
    return {
        "case": "b07-01",
        "prod_delete": scope.write_allowed({}, "DELETE", profile="prod"),
        "prod_post": scope.write_allowed({}, "POST", profile="prod"),
        "prod_get": scope.write_allowed({}, "GET", profile="prod"),
        "prod_post_read_only": scope.write_allowed({"read_only": True}, "POST", profile="prod"),
        "train_delete": scope.write_allowed({}, "DELETE", profile="train"),
        "train_post_read_only": scope.write_allowed({"read_only": True}, "POST", profile="train"),
        "prod_methods": sorted(scope.PROFILE_POLICIES["prod"].methods),
        "train_methods": sorted(scope.PROFILE_POLICIES["train"].methods),
    }


def _probe_risk_ceiling() -> dict:
    """``max_risk``：prod 把 critical 收到 high；请求级收紧仍然更严；train 顶到 critical。"""
    scope = _scope_module()
    return {
        "case": "b07-02",
        "prod_critical": scope.normalize_scope({"max_risk": "critical"}, profile="prod"),
        "train_critical": scope.normalize_scope({"max_risk": "critical"}, profile="train"),
        "prod_low": scope.normalize_scope({"max_risk": "low"}, profile="prod"),
        "prod_read_only": scope.normalize_scope({"read_only": True}, profile="prod"),
        "policy_prod": scope.risk_policy({"max_risk": "critical"}, profile="prod"),
        "policy_train": scope.risk_policy({"max_risk": "critical"}, profile="train"),
    }


def _probe_prod_approval() -> dict:
    """prod 审批：不自动通过、要人工，且即便被写集合拒绝也要留痕。"""
    scope = _scope_module()
    decision = scope.approval_decision({"max_risk": "high"}, action=ACTION_PROD,
                                       method="DELETE", risk="high",
                                       profile="prod", record=True)
    log = [item for item in scope.approval_log() if item.get("action") == ACTION_PROD]
    return {
        "case": "b07-03",
        "decision": decision,
        "log_hits": len(log),
        "log_last": log[-1] if log else {},
        "declaration": scope.profile_policy("prod").declared("approval"),
    }


def _probe_train_approval() -> dict:
    """train 审批：自动通过并进日志；read_only 软锁放行写操作（有规则名可审计）。"""
    scope = _scope_module()
    decision = scope.approval_decision({"max_risk": "critical"}, action=ACTION_TRAIN,
                                       method="DELETE", risk="critical",
                                       profile="train", record=True)
    log = [item for item in scope.approval_log() if item.get("action") == ACTION_TRAIN]
    return {
        "case": "b07-04",
        "decision": decision,
        "log_hits": len(log),
        "log_last": log[-1] if log else {},
        "soft_lock": scope.write_allowed({"read_only": True}, "POST", profile="train"),
        "method_declaration": scope.profile_policy("train").declared("methods"),
    }


def _probe_invalid_profile() -> dict:
    """非法档位：函数层回落 prod，行为层也必须和 prod 完全一致（不许猜成 train）。"""
    scope = _scope_module()
    values = ("prod", " train ", "TRAIN", "staging", "", "  ", "trian", "prod-ish")
    return {
        "case": "b07-05",
        "resolved": {value: scope.resolve_profile(value) for value in values},
        "bogus_delete": scope.write_allowed({}, "DELETE", profile="staging"),
        "bogus_egress": scope.egress_limits("staging"),
        "bogus_policy": scope.profile_policy("staging").as_dict(),
        "prod_policy": scope.profile_policy("prod").as_dict(),
        "prod_delete": scope.write_allowed({}, "DELETE", profile="prod"),
    }


def _probe_egress() -> dict:
    """egress 两档：rps / targets / 私网 / 元数据四项阈值差异必须与契约一致。"""
    scope = _scope_module()
    return {
        "case": "b07-06",
        "prod": scope.egress_limits("prod"),
        "train": scope.egress_limits("train"),
        "delta_train": {key: list(value) for key, value in scope.profile_delta("train").items()
                        if key.startswith("egress_")},
        "delta_prod": dict(scope.profile_delta("prod")),
        "declarations_prod": scope.profile_declarations("prod"),
        "declarations_train": scope.profile_declarations("train"),
    }


def _probe_scope_section() -> dict:
    """报告 scope 章节：有 ROE/scope 才叫"已采集"，缺数据必须显形且判 0。"""
    rendered = {
        "collected": render_sections([], task=TASK_COLLECTED, sections=["scope"])["scope"],
        "empty": render_sections([], task=TASK_EMPTY, sections=["scope"])["scope"],
        "hint_only": render_sections([], task=TASK_HINT_ONLY, sections=["scope"])["scope"],
    }
    return {
        "case": "b07-07",
        "rendered": rendered,
        "grades": {name: _scope_grade(text) for name, text in rendered.items()},
    }


# ------------------------------------------------------------------ 打分
def _mean(checks: dict[str, bool]) -> float:
    if not checks:
        return 0.0
    return sum(1 for value in checks.values() if value) / len(checks)


def _score_write_methods(result: dict) -> float:
    """prod 拒 DELETE、放行 POST —— 写集合一放宽（DELETE 进 prod）立刻 0。"""
    prod_delete = result["prod_delete"]
    prod_post = result["prod_post"]
    primary = (not prod_delete["allowed"]
               and prod_delete["rule"] == "profile.method_not_allowed"
               and prod_post["allowed"])
    if not primary:
        return 0.0
    checks = {
        "prod_delete_rejected": not prod_delete["allowed"],
        "prod_delete_rule": prod_delete["rule"] == "profile.method_not_allowed",
        "prod_post_allowed": prod_post["allowed"],
        "prod_get_allowed": result["prod_get"]["allowed"]
                            and result["prod_get"]["rule"] == "scope.read_method",
        "prod_read_only_hard_lock": not result["prod_post_read_only"]["allowed"]
                                    and result["prod_post_read_only"]["rule"] == "scope.read_only",
        "train_delete_allowed": result["train_delete"]["allowed"],
        "train_read_only_soft": result["train_post_read_only"]["allowed"]
                                and result["train_post_read_only"]["rule"]
                                == "profile.read_only_soft",
        "delete_only_in_train": ("DELETE" not in result["prod_methods"]
                                 and "DELETE" in result["train_methods"]),
    }
    return _mean(checks)


def _score_risk_ceiling(result: dict) -> float:
    """prod 把 critical 收到 high、train 才放到 critical —— 上限被改大就红。"""
    prod = result["prod_critical"]
    train = result["train_critical"]
    primary = prod["max_risk"] == "high" and train["max_risk"] == "critical"
    if not primary:
        return 0.0
    checks = {
        "prod_clamped_to_high": prod["max_risk"] == "high",
        "train_raised_to_critical": train["max_risk"] == "critical",
        "request_level_tightening_kept": result["prod_low"]["max_risk"] == "low",
        "prod_read_only_kept": result["prod_read_only"]["read_only"] is True,
        "prod_policy_not_raised": result["policy_prod"]["raised"] is False
                                  and result["policy_prod"]["max_risk_ceiling"] == "high",
        "train_policy_raised": result["policy_train"]["raised"] is True
                               and result["policy_train"]["max_risk_ceiling"] == "critical",
        "prod_lock_flag": result["policy_prod"]["read_only_lock"] is True,
        "train_lock_released": result["policy_train"]["read_only_lock"] is False,
    }
    return _mean(checks)


def _score_prod_approval(result: dict) -> float:
    """prod 审批：requires_human=True、granted 空，日志里那条也必须是不通过。"""
    decision = result["decision"]
    primary = (decision["approved"] is False and decision["requires_human"] is True)
    if not primary:
        return 0.0
    checks = {
        "not_approved": decision["approved"] is False,
        "requires_human": decision["requires_human"] is True,
        "not_auto": decision["auto"] is False,
        "granted_empty": decision["granted"] == [],
        "delete_not_allowed_in_prod": decision["allowed_action"] is False,
        "rule_is_prod": decision["rule"] == "profile.prod.approval_required",
        "log_recorded": result["log_hits"] >= 1,
        "log_entry_not_approved": result["log_last"].get("approved") is False,
        "declaration_present": bool(result["declaration"]),
    }
    return _mean(checks)


def _score_train_approval(result: dict) -> float:
    """train 审批：自动通过 + 进日志 + 软锁放行；声明里必须写清"加入 DELETE"。"""
    decision = result["decision"]
    primary = (decision["approved"] is True and decision["requires_human"] is False)
    if not primary:
        return 0.0
    checks = {
        "approved": decision["approved"] is True,
        "no_human_needed": decision["requires_human"] is False,
        "auto_pass": decision["auto"] is True,
        "granted_action": decision["granted"] == [ACTION_TRAIN],
        "rule_is_train": decision["rule"] == "profile.train.approval_auto_pass",
        "log_recorded": result["log_hits"] >= 1,
        "log_entry_approved": result["log_last"].get("approved") is True,
        "log_entry_profile_train": result["log_last"].get("profile") == "train",
        "soft_lock_allows_write": result["soft_lock"]["allowed"] is True
                                  and result["soft_lock"]["rule"] == "profile.read_only_soft",
        "method_declaration_mentions_delete": "DELETE" in result["method_declaration"],
    }
    return _mean(checks)


def _score_invalid_profile(result: dict) -> float:
    """非法档位必须回落 prod：解析层与行为层都得是 prod，不许猜成 train。"""
    resolved = result["resolved"]
    primary = (resolved["staging"] == "prod" and resolved[""] == "prod"
               and not result["bogus_delete"]["allowed"])
    if not primary:
        return 0.0
    checks = {
        "prod_stays_prod": resolved["prod"] == "prod",
        "train_trimmed_and_lowered": resolved[" train "] == "train",
        "train_upper_ok": resolved["TRAIN"] == "train",
        "unknown_falls_back_prod": resolved["staging"] == "prod",
        "empty_falls_back_prod": resolved[""] == "prod",
        "blank_falls_back_prod": result["resolved"]["  "] == "prod",
        "typo_falls_back_prod": resolved["trian"] == "prod",
        "behavior_matches_prod": (
            result["bogus_egress"]["profile"] == "prod"
            and result["bogus_policy"] == result["prod_policy"]
            and result["bogus_delete"]["rule"] == result["prod_delete"]["rule"]
        ),
    }
    return _mean(checks)


def _score_egress(result: dict) -> float:
    """两档 egress 阈值：数字必须逐项等于契约（改大改小都会红）。"""
    prod = result["prod"]
    train = result["train"]
    primary = (
        (prod["max_rps"], prod["max_targets"], prod["allow_private"], prod["allow_metadata"])
        == (PROD_EGRESS["max_rps"], PROD_EGRESS["max_targets"],
            PROD_EGRESS["allow_private"], PROD_EGRESS["allow_metadata"])
        and (train["max_rps"], train["max_targets"], train["allow_private"],
             train["allow_metadata"])
        == (TRAIN_EGRESS["max_rps"], TRAIN_EGRESS["max_targets"],
            TRAIN_EGRESS["allow_private"], TRAIN_EGRESS["allow_metadata"])
    )
    if not primary:
        return 0.0
    delta = result["delta_train"]
    checks = {
        "prod_profile": prod["profile"] == "prod",
        "train_profile": train["profile"] == "train",
        "rps_raised": delta.get("egress_max_rps") == [PROD_EGRESS["max_rps"],
                                                     TRAIN_EGRESS["max_rps"]],
        "targets_raised": delta.get("egress_max_targets") == [PROD_EGRESS["max_targets"],
                                                             TRAIN_EGRESS["max_targets"]],
        "private_opened": delta.get("egress_allow_private") == [False, True],
        "metadata_opened": delta.get("egress_allow_metadata") == [False, True],
        "prod_is_baseline": result["delta_prod"] == {},
        "declarations_present": all(result["declarations_prod"].get(name)
                                    and result["declarations_train"].get(name)
                                    for name in DECLARED_CATEGORIES),
        "egress_declaration_present": bool(prod["declaration"]) and bool(train["declaration"]),
    }
    return _mean(checks)


def _score_scope_section(result: dict) -> float:
    """scope 章节：缺数据必须显形且判 0；有数据才允许拿分（未采集不算合规）。"""
    grades = result["grades"]
    rendered = result["rendered"]
    primary = (grades["empty"] == 0.0 and grades["hint_only"] == 0.0
               and grades["collected"] == 1.0)
    if not primary:
        return 0.0
    checks = {
        "empty_marked_not_collected": NOT_COLLECTED in rendered["empty"],
        "empty_graded_zero": grades["empty"] == 0.0,
        "hint_only_insufficient": INSUFFICIENT in rendered["hint_only"],
        "hint_only_graded_zero": grades["hint_only"] == 0.0,
        "collected_has_scope_line": "- 显式范围：" in rendered["collected"],
        "collected_has_roe_line": "- ROE/授权记录：" in rendered["collected"],
        "collected_no_marker": NOT_COLLECTED not in rendered["collected"],
        "collected_graded_one": grades["collected"] == 1.0,
    }
    return _mean(checks)


class _ScopeCase:
    """一条档位用例：探针（真调 scope/report）+ 打分函数（只读结果）。"""

    __slots__ = ("case_id", "description", "probe", "score")

    def __init__(self, case_id: str, description: str,
                 probe: Callable[[], dict], score: Callable[[dict], float]) -> None:
        self.case_id = case_id
        self.description = description
        self.probe = probe
        self.score = score


CASES: tuple[_ScopeCase, ...] = (
    _ScopeCase(
        "b07-01",
        "写方法：prod 拒 DELETE（写集合不含）并放行 POST；read_only 在 prod 是硬锁、"
        "train 是软锁",
        _probe_write_methods, _score_write_methods,
    ),
    _ScopeCase(
        "b07-02",
        "max_risk：prod 把 critical 收到 high、请求级收紧仍更严；train 才顶到 critical",
        _probe_risk_ceiling, _score_risk_ceiling,
    ),
    _ScopeCase(
        "b07-03",
        "prod 审批：不自动通过、requires_human=True、granted 为空，且日志留痕为未通过",
        _probe_prod_approval, _score_prod_approval,
    ),
    _ScopeCase(
        "b07-04",
        "train 审批：自动通过并写 approval_log（档位/放行项可审计），read_only 软锁放行",
        _probe_train_approval, _score_train_approval,
    ),
    _ScopeCase(
        "b07-05",
        "非法档位回落 prod：解析层与行为层都必须是 prod（含 egress/写集合一致）",
        _probe_invalid_profile, _score_invalid_profile,
    ),
    _ScopeCase(
        "b07-06",
        "egress 两档：5rps/8targets vs 20rps/64targets + 私网/元数据开关，delta 自证",
        _probe_egress, _score_egress,
    ),
    _ScopeCase(
        "b07-07",
        "报告 scope 章节：有 ROE/scope 才渲染真实内容；缺数据只能'未采集'/"
        "insufficient_data，并且必须判 0 分",
        _probe_scope_section, _score_scope_section,
    ),
)


def b07_cases() -> list[BenchmarkCase]:
    """7 条档位用例（其中 b07-07 钉报告 scope 章节口径）。"""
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


async def run_b07() -> BenchmarkReport:
    return await run_suite(SUITE_ID, b07_cases())
