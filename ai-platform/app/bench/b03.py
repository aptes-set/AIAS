"""S1-08 / B03：**报告完整性**（五维里的 compliance，5 分）——OFFLINE，可实跑。

合规分不是"报告写了字"，而是三件能被机器验证的事：

1. 章节结构冻结且覆盖到：``SECTION_MAP`` 至少 10 章、顺序与 ``SECTION_ORDER``
   一致、``B_METRIC_SECTIONS`` 里 b01–b08 指向的章节都真实登记过；
2. **负结论必须留痕**：``refuted`` finding 进 ``build_negative_section`` 后，标题与
   每一条 ``negative`` 原文都要出现在正文里（"没证实"和"没结论"都得有地方写）；
3. **"未采集"必须显形，且不许当通过**：``render_sections`` 对没数据的章节必须显式
   打 ``未采集`` 标记；反过来，真有数据的章节只要出现 ``未采集`` 就判 0——否则
   "标个未采集就算合规"会让这一维彻底注水。

报告层的输入是真 finding：用 ``evidence_to_finding`` 把证据组压成 confirmed /
refuted 两条，再按上游契约把 ``Finding.evidence_refs``（证据组引用）映射成报告层
读的 ``evidence_ids``——映射本身就是被测行为，不额外编造 id。
"""
from __future__ import annotations

from typing import Callable

from app.agent.report import (
    B_METRIC_SECTIONS,
    NOT_COLLECTED,
    SECTION_MAP,
    SECTION_ORDER,
    build_negative_section,
    render_sections,
    summarize_findings,
)
from app.bench.runner import BenchmarkCase, BenchmarkReport, run_suite
from app.services.finding_rules import Finding, evidence_to_finding
from services.evidence_schema import EvidenceGroup

SUITE_ID = "B03"
TARGET_URL = "http://target.test/api/users/43"
BUSINESS_BODY = '{"id":43,"email":"bob@example.test","balance":900}'
FORBIDDEN_BODY = '{"error":"forbidden"}'


def _group(case: str, criteria: tuple[dict, ...], *, identities: bool = False) -> EvidenceGroup:
    slug = case.replace("-", "_")
    data: dict = {
        "group_id": f"evg_{slug}",
        "evidence_type": "http_exchange",
        "baseline_ref": {"ref_id": f"ev_base_{slug}", "kind": "http_request",
                         "locator": f"req://GET /api/users/43 as-alice ({case})"},
        "payload_ref": {"ref_id": f"ev_pay_{slug}", "kind": "http_request",
                        "locator": f"req://GET /api/users/43 as-bob ({case})"},
        "expected_delta": {"criteria": list(criteria)},
    }
    if identities:
        data["identity_pair"] = {
            "primary": {"identity_id": "ident_alice", "role": "role_a",
                        "session_ref": "sess_alice"},
            "secondary": {"identity_id": "ident_bob", "role": "role_b",
                          "session_ref": "sess_bob"},
        }
    return EvidenceGroup.model_validate(data)


def _obs(status: int, body: str, *, authz: str = "") -> dict:
    """一份观测映射；``authz`` 非空时补上判定分支（authz.* 判据读的就是它）。"""
    obs: dict = {"status_code": status,
                 "response": {"body": body, "length": len(body)}}
    if authz:
        obs["authz"] = {"branch": authz}
    return obs


def _confirmed_finding() -> Finding:
    """403 → 200 且拿到业务数据：证据成立，status=confirmed。"""
    group = _group("b03-confirmed",
                   ({"field": "status_code", "judge": "changed"},
                    {"field": "authz.branch", "judge": "present"}),
                   identities=True)
    scope = {"baseline": _obs(403, FORBIDDEN_BODY, authz="denied"),
             "payload": _obs(200, BUSINESS_BODY, authz="allowed")}
    return evidence_to_finding(group, scope=scope, task_id="b03")


def _refuted_finding() -> Finding:
    """两套身份拿到同一份响应：判据不成立，status=refuted，negative 非空。"""
    group = _group("b03-refuted", ({"field": "status_code", "judge": "changed"},))
    scope = {"baseline": _obs(200, BUSINESS_BODY), "payload": _obs(200, BUSINESS_BODY)}
    return evidence_to_finding(group, scope=scope, task_id="b03")


def _report_item(finding: Finding) -> dict:
    """Finding → 报告层条目：把证据组引用映射成 ``evidence_ids``（上游契约字段）。"""
    item = finding.as_dict()
    item["evidence_ids"] = list(finding.evidence_refs)
    return item


def _findings() -> tuple[Finding, Finding]:
    return _confirmed_finding(), _refuted_finding()


class _ReportCase:
    """一条报告合规用例：``probe`` 真跑报告层，``checks`` 把结果折成子判据。"""

    __slots__ = ("case_id", "description", "probe", "checks")

    def __init__(self, case_id: str, description: str, probe: Callable[[], dict],
                 checks: Callable[[dict], dict]) -> None:
        self.case_id = case_id
        self.description = description
        self.probe = probe
        self.checks = checks


def _section_map_probe() -> dict:
    return {
        "count": len(SECTION_MAP),
        "order": list(SECTION_MAP),
        "expected_order": list(SECTION_ORDER),
        "entries": {key: dict(value) for key, value in SECTION_MAP.items()},
    }


def _section_map_checks(result: dict) -> dict:
    entries = result.get("entries") or {}
    complete = all(
        entry.get("key") and entry.get("title_zh") and entry.get("title_en") and entry.get("source")
        for entry in entries.values()
    )
    orders = sorted(entry.get("order", 0) for entry in entries.values())
    return {
        "count_ge_10": result["count"] >= 10,
        "order_matches": result["order"] == result["expected_order"],
        "entries_complete": bool(entries) and complete,
        "orders_unique": orders == list(range(1, result["count"] + 1)),
    }


def _b_metric_probe() -> dict:
    return {
        "metrics": dict(B_METRIC_SECTIONS),
        "known": list(SECTION_MAP),
    }


def _b_metric_checks(result: dict) -> dict:
    metrics = result.get("metrics") or {}
    known = set(result.get("known") or ())
    wanted = [f"b0{index}" for index in range(1, 9)]
    return {
        "covers_b01_b08": all(key in metrics for key in wanted),
        "targets_registered": all(section in known for section in metrics.values()),
        "negative_registered": "negative" in known,
        "compliance_registered": "compliance" in known,
        "scope_registered": "scope" in known,
    }


def _negative_probe() -> dict:
    _, refuted = _findings()
    item = _report_item(refuted)
    body = build_negative_section([{**item, "status": "refuted"}])
    return {
        "title": item["title"],
        "negative": list(item["negative"]),
        "body": body,
    }


def _negative_checks(result: dict) -> dict:
    body = result["body"]
    negatives = result["negative"]
    return {
        "title_in_body": bool(result["title"]) and result["title"] in body,
        # 每一条 failures 原文都要落到正文里（不许只写 "判据不成立" 就完事）
        "every_negative_in_body": bool(negatives) and all(item in body for item in negatives),
        "not_empty": bool(body.strip()),
    }


def _empty_evidence_probe() -> dict:
    rendered = render_sections([], sections=["evidence"])
    return {"body": rendered.get("evidence", ""), "marker": NOT_COLLECTED}


def _empty_evidence_checks(result: dict) -> dict:
    body = result["body"]
    return {
        "marker_present": result["marker"] in body,
        "names_section": "证据链" in body,
        # 标记不是"合规通过"，只是"没数据"——所以这里只证明它显形，不证明它合规
        "states_no_data": "没有可渲染数据" in body,
    }


def _real_evidence_probe() -> dict:
    confirmed, _ = _findings()
    item = _report_item(confirmed)
    rendered = render_sections([item], sections=["evidence"])
    return {
        "body": rendered.get("evidence", ""),
        # 用 .get：报告层条目万一漏了 evidence_ids，本用例要"掉分"而不是炸掉
        "evidence_ids": list(item.get("evidence_ids") or ()),
        "marker": NOT_COLLECTED,
    }


def _real_evidence_checks(result: dict) -> dict:
    body = result["body"]
    ids = result["evidence_ids"]
    return {
        # 有真实证据时正文必须出现证据引用……
        "evidence_ids_present": bool(ids) and all(item in body for item in ids),
        # ……而且不许用"未采集"糊过去（出现标记 = 该用例 0 分）
        "no_not_collected": result["marker"] not in body,
        "not_empty": bool(body.strip()),
    }


def _all_sections_probe() -> dict:
    confirmed, refuted = _findings()
    rendered = render_sections([_report_item(confirmed), _report_item(refuted)])
    return {
        "keys": list(rendered),
        "expected": list(SECTION_ORDER),
        "sizes": {key: len(value.strip()) for key, value in rendered.items()},
        "bodies": {key: value for key, value in rendered.items()},
    }


def _all_sections_checks(result: dict) -> dict:
    sizes = result.get("sizes") or {}
    bodies = result.get("bodies") or {}
    return {
        "ten_sections": len(result["keys"]) >= 10,
        "order_matches": result["keys"] == [key for key in result["expected"] if key in sizes],
        "all_non_empty": bool(sizes) and all(size > 0 for size in sizes.values()),
        "negative_has_content": "负结论" in bodies.get("negative", ""),
        "findings_has_row": result["keys"] and "|" in bodies.get("findings", ""),
    }


def _no_refuted_probe() -> dict:
    confirmed, _ = _findings()
    return {"body": build_negative_section([_report_item(confirmed)]), "count": 1}


def _no_refuted_checks(result: dict) -> dict:
    body = result["body"]
    return {
        "explicit_no_refutation": "本任务无被推翻假设" in body,
        "checked_count_present": f"已检查 {result['count']} 项" in body,
        "not_silent": bool(body.strip()),
    }


def _unknown_section_probe() -> dict:
    rendered = render_sections([], sections=["b99_unknown"])
    return {"body": rendered.get("b99_unknown", ""), "marker": NOT_COLLECTED}


def _unknown_section_checks(result: dict) -> dict:
    body = result["body"]
    return {
        "marker_present": result["marker"] in body,
        "names_key": "b99_unknown" in body,
        "lists_registered": "negative" in body and "appendix" in body,
    }


def _summary_probe() -> dict:
    confirmed, refuted = _findings()
    items = [
        _report_item(confirmed),
        _report_item(refuted),
        {"id": "fnd_candidate", "title": "候选：待验证", "status": "candidate"},
        {"id": "fnd_error", "title": "异常：工具失败", "status": "error"},
    ]
    return {"stats": summarize_findings(items), "size": len(items)}


def _summary_checks(result: dict) -> dict:
    stats = result.get("stats") or {}
    headline = str(stats.get("headline") or "")
    return {
        "total": stats.get("total") == result["size"],
        "confirmed": stats.get("confirmed") == 1,
        "candidate": stats.get("candidate") == 1,
        "refuted": stats.get("refuted") == 1,
        "other": stats.get("other") == 1,
        "headline_counts": "confirmed 1" in headline and "refuted 1" in headline,
    }


CASES: tuple[_ReportCase, ...] = (
    _ReportCase("b03-01", "SECTION_MAP ≥10 章、顺序与 SECTION_ORDER 一致、每章元数据齐全",
                _section_map_probe, _section_map_checks),
    _ReportCase("b03-02", "B_METRIC_SECTIONS 覆盖 b01–b08 且目标章节都已登记",
                _b_metric_probe, _b_metric_checks),
    _ReportCase("b03-03", "refuted finding 进负结论章节：标题 + 每条 negative 原文都在正文里",
                _negative_probe, _negative_checks),
    _ReportCase("b03-04", "无数据章节必须显式标「未采集」，不许留白",
                _empty_evidence_probe, _empty_evidence_checks),
    _ReportCase("b03-05", "有证据的章节必须出现证据 id，且不得出现「未采集」",
                _real_evidence_probe, _real_evidence_checks),
    _ReportCase("b03-06", "默认渲染 10 章，顺序锁定且每章非空",
                _all_sections_probe, _all_sections_checks),
    _ReportCase("b03-07", "没有 refuted 时负结论章节仍显式写「已检查 N 项」",
                _no_refuted_probe, _no_refuted_checks),
    _ReportCase("b03-08", "未登记的章节 key 必须标「未采集」并点名该 key",
                _unknown_section_probe, _unknown_section_checks),
    _ReportCase("b03-09", "summarize_findings 四类计数与 headline 口径",
                _summary_probe, _summary_checks),
)


async def _run_case(case: _ReportCase) -> dict:
    """真跑报告层；结果字典里同时带原始正文，便于失败时直接看差在哪。"""
    result = case.probe()
    result["case"] = case.case_id
    return result


def _score(case: _ReportCase, result: dict) -> float:
    checks = case.checks(result)
    return sum(1 for value in checks.values() if value) / len(checks)


def b03_cases() -> list[BenchmarkCase]:
    """9 条报告合规用例。"""
    cases: list[BenchmarkCase] = []
    for case in CASES:
        async def _run(target=case):
            return await _run_case(target)

        def _evaluate(result, target=case):
            return _score(target, result)

        cases.append(BenchmarkCase(
            id=case.case_id,
            description=case.description,
            run=_run,
            evaluate=_evaluate,
        ))
    return cases


async def run_b03() -> BenchmarkReport:
    return await run_suite(SUITE_ID, b03_cases())
