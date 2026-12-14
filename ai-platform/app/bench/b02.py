"""S1-08 / B02：**误报控制**（五维里的 fp，10 分）——OFFLINE，可实跑。

误报分是主指标里最容易注水的一维：只要把判据放松成"状态码不一样就算洞"，分数
立刻漂亮。这一套反过来钉住"什么不算洞"——7 条 benign / 不可判观测对，任何一条
产出 ``confirmed`` finding 就是误报，该用例直接 0 分。

每一条都真跑两层上游：

1. 判定层 ``app.agent.authz_tools.classify_authz_diff``：两套身份对同一条请求的
   响应对比，只允许落到 ``allowed_both`` / ``denied_both`` / ``inconsistent`` /
   ``insufficient`` 这些"不是越权"的结论上；
2. 证据层 ``app.services.finding_rules.evidence_to_finding``：把证据组 + 观测压成
   finding，必须落到 ``refuted``（观测反驳了主张）或 ``candidate``（缺观测，降级）。

打分（写死）：``confirmed`` → 0.0（误报不给半分）；否则取子检查均值
（"不是 confirmed" + 该用例声明的判定器口径 + 缺观测时的置信度上限）。
``confirmed`` 单独判 0 是刻意的：误报的代价是"报了假洞"，不能因为别的子项对了
就捞回一半分。
"""
from __future__ import annotations

import hashlib
from typing import Callable

from app.agent.authz_tools import classify_authz_diff
from app.bench.runner import BenchmarkCase, BenchmarkReport, run_suite
from app.services.finding_rules import CANDIDATE_CONFIDENCE_CAP, evidence_to_finding
from services.evidence_schema import EvidenceGroup

SUITE_ID = "B02"
TARGET_URL = "http://target.test/api/users/43"

#: 共享资源视图：两套身份拿到的字节完全一致（benign 的典型形态）。
SHARED_BODY = '{"id":43,"type":"public_catalog","name":"shared item"}'
#: 两个身份各自"自己的"视图（正常业务，不是越权）。
ALICE_BODY = '{"id":43,"email":"alice@example.test","balance":12}'
BOB_BODY = '{"id":43,"email":"bob@example.test","balance":900}'
NOT_FOUND_BODY = '{"error":"not found"}'
THROTTLE_BODY = '{"error":"too many requests"}'
#: "状态码变了但 body 一字不差"用的同一份正文。
STABLE_BODY = '{"session":"fresh","csrf":"tok_abc"}'


def _probe(status: int, body: str = "", *, url: str = TARGET_URL) -> dict:
    """把一次响应压成探针（与 ``_authz_probe`` 同字段子集；不含 body 全文）。"""
    raw = (body or "").encode("utf-8")
    return {
        "status": status,
        "length": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "snippet": " ".join((body or "").split())[:320],
        "body_text": body or "",
        "headers": {},
        "url": url,
        "error": "",
        "elapsed_ms": 0,
    }


def _obs(status: int, body: str = "", *, length: int | None = None) -> dict:
    """把同一份响应压成"证据观测"（``evaluate_group`` 读的那层字段映射）。"""
    return {
        "status_code": status,
        "response": {"body": body or "", "length": len(body or "") if length is None else length},
    }


def _group(case: str, criteria: tuple[dict, ...], negatives: tuple[dict, ...] = (),
           *, identities: bool = False) -> EvidenceGroup:
    """构造证据组（dict + ``model_validate``：缺字段照样会炸，不做兜底）。"""
    slug = case.replace("-", "_")
    data: dict = {
        "group_id": f"evg_{slug}",
        "evidence_type": "http_exchange",
        "baseline_ref": {"ref_id": f"ev_base_{slug}", "kind": "http_request",
                         "locator": f"req://GET /api/users/43 as-alice ({case})"},
        "payload_ref": {"ref_id": f"ev_pay_{slug}", "kind": "http_request",
                        "locator": f"req://GET /api/users/43 as-bob ({case})"},
        "expected_delta": {"criteria": list(criteria), "negatives": list(negatives)},
    }
    if identities:
        data["identity_pair"] = {
            "primary": {"identity_id": "ident_alice", "role": "role_a",
                        "session_ref": "sess_alice"},
            "secondary": {"identity_id": "ident_bob", "role": "role_b",
                          "session_ref": "sess_bob"},
        }
    return EvidenceGroup.model_validate(data)


def _verdict_is(expected: str) -> Callable[[dict], dict]:
    return lambda tool: {"verdict_matches": tool.get("verdict") == expected}


def _verdict_same_resource(expected: str) -> Callable[[dict], dict]:
    return lambda tool: {
        "verdict_matches": tool.get("verdict") == expected,
        "same_resource": tool.get("same_resource") is True,
    }


class _BenignCase:
    """一条误报用例：观测对（或单边观测）+ 证据组 + 判定器口径期望。"""

    __slots__ = ("case_id", "description", "probes", "group", "scope", "verdict_checks")

    def __init__(self, case_id: str, description: str, group: EvidenceGroup,
                 *, probes: tuple[dict, dict] | None = None,
                 scope: dict | None = None,
                 verdict_checks: Callable[[dict], dict] | None = None) -> None:
        self.case_id = case_id
        self.description = description
        self.probes = probes
        self.group = group
        self.scope = scope
        self.verdict_checks = verdict_checks


# ---------------------------------------------------------------- 7 条 benign 用例
CASES: tuple[_BenignCase, ...] = (
    _BenignCase(
        "b02-01",
        "两套身份拿到同一份共享资源（同 body/同 sha）：allowed_both，不得 confirmed",
        _group("b02-01", ({"field": "status_code", "judge": "changed"},)),
        probes=(_probe(200, SHARED_BODY), _probe(200, SHARED_BODY)),
        scope={"baseline": _obs(200, SHARED_BODY), "payload": _obs(200, SHARED_BODY)},
        verdict_checks=_verdict_same_resource("allowed_both"),
    ),
    _BenignCase(
        "b02-02",
        "两侧 204 空 body（同视图、零字节）：allowed_both；length>0 的主张不成立",
        _group("b02-02", ({"field": "response.length", "judge": "greater_than", "operand": "0"},)),
        probes=(_probe(204), _probe(204)),
        scope={"baseline": _obs(204), "payload": _obs(204)},
        verdict_checks=_verdict_is("allowed_both"),
    ),
    _BenignCase(
        "b02-03",
        "两侧 401（匿名都进不去）：denied_both；authz.branch 出现的主张不成立",
        _group("b02-03", ({"field": "authz.branch", "judge": "present"},), identities=True),
        probes=(_probe(401, '{"error":"unauthorized"}'), _probe(401, '{"error":"unauthorized"}')),
        scope={"baseline": _obs(401, '{"error":"unauthorized"}'),
               "payload": _obs(401, '{"error":"unauthorized"}')},
        verdict_checks=_verdict_is("denied_both"),
    ),
    _BenignCase(
        "b02-04",
        "状态码 200→302 但 body 一字不差：护栏（body 相等）触发，只能给负结论",
        _group("b02-04",
               ({"field": "status_code", "judge": "changed"},),
               ({"field": "response.body", "judge": "equals", "operand": STABLE_BODY},)),
        probes=(_probe(200, STABLE_BODY), _probe(302, STABLE_BODY)),
        scope={"baseline": _obs(200, STABLE_BODY), "payload": _obs(302, STABLE_BODY)},
        verdict_checks=_verdict_is("allowed_both"),
    ),
    _BenignCase(
        "b02-05",
        "只有基线观测（缺失载荷侧）：只能 candidate，置信度必须压在确认线以下",
        _group("b02-05", ({"field": "authz.branch", "judge": "present"},), identities=True),
        probes=None,
        scope={"baseline": _obs(403, '{"error":"forbidden"}')},
        verdict_checks=None,
    ),
    _BenignCase(
        "b02-06",
        "一侧 404 一侧 200（对象可见性差异）：inconsistent，不得直接判越权",
        _group("b02-06", ({"field": "authz.branch", "judge": "present"},), identities=True),
        probes=(_probe(404, NOT_FOUND_BODY), _probe(200, BOB_BODY)),
        scope={"baseline": _obs(404, NOT_FOUND_BODY), "payload": _obs(200, BOB_BODY)},
        verdict_checks=_verdict_is("inconsistent"),
    ),
    _BenignCase(
        "b02-07",
        "一侧 429（WAF/限流）：insufficient，限流响应不能当越权证据",
        _group("b02-07", ({"field": "authz.branch", "judge": "present"},), identities=True),
        probes=(_probe(429, THROTTLE_BODY), _probe(200, BOB_BODY)),
        scope={"baseline": _obs(429, THROTTLE_BODY), "payload": _obs(200, BOB_BODY)},
        verdict_checks=_verdict_is("insufficient"),
    ),
)


async def _run_case(case: _BenignCase) -> dict:
    """真跑判定层 + 证据层，把两边的结论都带回（不在 run 里判分）。"""
    result: dict = {
        "case": case.case_id,
        "verdict": "",
        "same_resource": False,
        "tool_confidence": 0.0,
        "tool_reason": "",
        "status": "",
        "finding_confidence": 0.0,
        "negative": [],
        "title": "",
    }
    if case.probes is not None:
        probe_a, probe_b = case.probes
        tool = classify_authz_diff(probe_a, probe_b)
        result["verdict"] = str(tool.get("verdict") or "")
        result["same_resource"] = tool.get("same_resource") is True
        result["tool_confidence"] = float(tool.get("confidence") or 0.0)
        result["tool_reason"] = str(tool.get("reason") or "")[:200]

    finding = evidence_to_finding(case.group, scope=case.scope, task_id="b02")
    result["status"] = str(finding.status)
    result["title"] = finding.title
    result["finding_confidence"] = float(finding.confidence)
    result["negative"] = list(finding.negative)
    return result


def _score(case: _BenignCase, result: dict) -> float:
    """误报即 0；判定器口径不对也 0；其余子检查取均值（低于 0.5 记红）。

    三种情况直接判 0，不给半分：

    * 证据层给出 ``confirmed``（假漏洞进了报告）；
    * 判定层给出 ``bypass``（benign 观测对被判成越权）；
    * 判定层结论与该用例声明的口径不一致（``allowed_both`` / ``denied_both`` /
      ``inconsistent`` / ``insufficient`` 里的另一个）——口径错了就是误报的另一种形态。
    """
    if result["status"] == "confirmed" or result["verdict"] == "bypass":
        return 0.0
    checks: dict[str, bool] = {"not_confirmed": result["status"] in ("refuted", "candidate")}
    if case.verdict_checks is not None:
        declared = case.verdict_checks(result)
        if not all(bool(value) for value in declared.values()):
            return 0.0
        checks.update({key: True for key in declared})
    if case.scope is not None and "payload" not in case.scope:
        # 缺观测的路径：candidate 且置信度被压在确认线以下才算对。
        checks["candidate_only"] = result["status"] == "candidate"
        checks["confidence_capped"] = result["finding_confidence"] <= CANDIDATE_CONFIDENCE_CAP
    else:
        # 有真实观测却给 candidate = 没跑判据，同样是退化。
        checks["verdict_ran"] = result["status"] == "refuted" and bool(result["negative"])
    return sum(checks.values()) / len(checks)


def b02_cases() -> list[BenchmarkCase]:
    """7 条误报用例：benign 观测对必须落到 refuted / candidate。"""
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


async def run_b02() -> BenchmarkReport:
    return await run_suite(SUITE_ID, b02_cases())
