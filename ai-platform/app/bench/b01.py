"""S1-08 / B01：**证据质量**（五维里的 evidence，15 分）——OFFLINE，可实跑。

这一套测的不是「字符串长得像证据」，而是 S1-03 冻结的 ``EvidenceGroup`` 到底
能不能挡住不合格的证据：四个引用（baseline_ref / payload_ref / expected_delta /
identity_pair）齐不齐、判据能不能在**真实观测**上成立。

8 条用例，两种判据方向：

* 正向（``b01-01`` / ``b01-02`` / ``b01-08``）：真调 ``evaluate_group``，
  ``matched=True`` 且 ``failures`` 为空才给分；观测不满足判据的组（``b01-08``）
  必须返回 ``matched=False`` + 非空 ``failures``，否则"没有差异也敢确认"的 bug 就会
  在报告层变成假漏洞。
* 负向（``b01-03`` … ``b01-07``）：fixture 本身非法（缺 payload_ref / 甲=乙身份 /
  空 delta / 只有 unchanged / 越权判据缺 identity_pair）。**合法组的分与它们无关**：
  它们拿分的唯一途径是"上游确实拒绝了它"，而且拒绝理由要对得上关键字。
  上游一旦放宽 schema（把缺字段的组放行），这些用例立刻 0 分——如果反过来把
  它们固定写成 0 分，判据就永远红不了，等于没有判据（B-8 空壳）。

这里**不**吞异常当通过：``_run`` 里那次 ``except`` 只负责把异常记成 ``rejected``
（带上类型与原文），是否给分由 ``_score`` 按 fixture 的期望方向决定。
"""
from __future__ import annotations

from typing import Callable

from app.bench.runner import BenchmarkCase, BenchmarkReport, run_suite
from services.evidence_schema import (
    DeltaCriterion,
    DeltaJudge,
    EvidenceGroup,
    EvidenceRef,
    EvidenceType,
    ExpectedDelta,
    IdentityRef,
    IdentityRole,
    RefKind,
    evaluate_group,
)

SUITE_ID = "B01"

#: 两个真实身份（甲/乙）。写死字符串：不用 uuid/随机，保证两次跑逐位相同。
IDENTITY_A = IdentityRef(identity_id="ident_alice", role=IdentityRole.ROLE_A,
                         session_ref="sess_alice")
IDENTITY_B = IdentityRef(identity_id="ident_bob", role=IdentityRole.ROLE_B,
                         session_ref="sess_bob")


def _base_group(**overrides: object) -> dict:
    """一份「四引用齐全」的合法组（dict 形态，便于按用例摘掉/替换单个字段）。

    用 dict + ``model_validate`` 而不是直接 ``EvidenceGroup(...)``：这样"缺字段"
    这种 fixture 才能真正走到 pydantic 的缺字段校验上，而不是被 Python 的
    关键字参数报错挡在门外。
    """
    data: dict = {
        "group_id": "evg_b01_base",
        "evidence_type": "http_exchange",
        "baseline_ref": {"ref_id": "ev_base_43a", "kind": "http_request",
                         "locator": "req://GET /api/users/43 as-alice"},
        "payload_ref": {"ref_id": "ev_pay_43b", "kind": "http_request",
                        "locator": "req://GET /api/users/43 as-bob"},
        "expected_delta": {"criteria": [
            {"field": "status_code", "judge": "changed"},
            {"field": "authz.branch", "judge": "present"},
        ]},
        "identity_pair": {"primary": IDENTITY_A.as_dict(), "secondary": IDENTITY_B.as_dict()},
    }
    data.update(overrides)
    return data


def _group(**overrides: object) -> EvidenceGroup:
    return EvidenceGroup.model_validate(_base_group(**overrides))


def _refs_group() -> EvidenceGroup:
    """四引用齐全：两个引用同通道（http_request）+ 两条判据 + 甲/乙身份对。"""
    return _group(group_id="evg_b01_refs")


def _guarded_group() -> EvidenceGroup:
    """带护栏判据（negatives）的合法组：状态码变 → 成立，护栏（无 Location 头）不触发。"""
    return EvidenceGroup(
        group_id="evg_b01_guard",
        evidence_type=EvidenceType.HTTP_EXCHANGE,
        baseline_ref=EvidenceRef(ref_id="ev_base_login_a", kind=RefKind.HTTP_REQUEST,
                                 locator="req://POST /login as-anonymous"),
        payload_ref=EvidenceRef(ref_id="ev_pay_login_b", kind=RefKind.HTTP_REQUEST,
                                locator="req://POST /login as-alice"),
        expected_delta=ExpectedDelta(
            criteria=(
                DeltaCriterion(field="status_code", judge=DeltaJudge.CHANGED),
                DeltaCriterion(field="response.length", judge=DeltaJudge.GREATER_THAN,
                               operand="0"),
            ),
            negatives=(
                # 反向护栏：只要响应里出现 Location 头就说明这只是一次 302 跳转，
                # 不是"会话建立"。护栏"成立"= 违规，所以这里判 PRESENT（出现即违规）。
                DeltaCriterion(field="header.location", judge=DeltaJudge.PRESENT),
            ),
        ),
    )


def _missing_payload_ref() -> EvidenceGroup:
    data = _base_group(group_id="evg_b01_no_payload")
    data.pop("payload_ref")
    return EvidenceGroup.model_validate(data)


def _same_identity() -> EvidenceGroup:
    """甲/乙指向同一个 identity_id（"换个 cookie 就是第二个身份"的典型糊法）。"""
    same = IDENTITY_A.as_dict()
    return _group(group_id="evg_b01_same_identity",
                  identity_pair={"primary": dict(same), "secondary": dict(same)})


def _empty_delta() -> EvidenceGroup:
    return _group(group_id="evg_b01_empty_delta", expected_delta={"criteria": []})


def _only_unchanged() -> EvidenceGroup:
    return _group(group_id="evg_b01_only_unchanged",
                  expected_delta={"criteria": [{"field": "status_code", "judge": "unchanged"}]})


def _authz_without_pair() -> EvidenceGroup:
    return _group(group_id="evg_b01_no_pair", identity_pair=None)


#: 合法越权组的真实观测：同一条请求、两套身份，状态码 403 → 200 且判定分支出现。
OBS_AUTHZ_BASELINE = {
    "status_code": 403,
    "response": {"length": 21, "body": '{"error":"forbidden"}'},
    "authz": {"branch": "denied"},
}
OBS_AUTHZ_PAYLOAD = {
    "status_code": 200,
    "response": {"length": 67, "body": '{"id":43,"email":"bob@example.test"}'},
    "authz": {"branch": "allowed"},
}
#: 登录观测：200 → 302，长度变大，且响应里没有 Location（护栏不触发）。
OBS_LOGIN_BASELINE = {"status_code": 200, "response": {"length": 96}, "header": {}}
OBS_LOGIN_PAYLOAD = {"status_code": 302, "response": {"length": 128}, "header": {}}
#: 反面观测：两套身份拿到一模一样的响应 → 差异不存在，判据必须不成立。
OBS_SAME_PAYLOAD = dict(OBS_AUTHZ_BASELINE)


class _Fixture:
    """一条 B01 用例的 fixture 定义（工厂 + 观测 + 期望方向）。"""

    __slots__ = ("case_id", "outcome", "description", "factory", "baseline", "payload",
                 "expect_keyword")

    def __init__(self, case_id: str, outcome: str, description: str,
                 factory: Callable[[], EvidenceGroup], baseline: dict, payload: dict,
                 expect_keyword: str = "") -> None:
        self.case_id = case_id
        self.outcome = outcome          # legal | rejected | refuted
        self.description = description
        self.factory = factory
        self.baseline = baseline
        self.payload = payload
        self.expect_keyword = expect_keyword


FIXTURES: tuple[_Fixture, ...] = (
    _Fixture(
        "b01-01", "legal",
        "四引用齐全的越权组：403→200 + authz.branch 出现，evaluate_group 必须成立",
        _refs_group, OBS_AUTHZ_BASELINE, OBS_AUTHZ_PAYLOAD,
    ),
    _Fixture(
        "b01-02", "legal",
        "带护栏判据的登录组：状态码变 + 长度>0 成立，Location 护栏不触发",
        _guarded_group, OBS_LOGIN_BASELINE, OBS_LOGIN_PAYLOAD,
    ),
    _Fixture(
        "b01-03", "rejected",
        "缺 payload_ref：没有载荷引用就没有可比对的一侧，必须被 schema 拒绝",
        _missing_payload_ref, {}, {}, expect_keyword="payload_ref",
    ),
    _Fixture(
        "b01-04", "rejected",
        "identity 甲=乙（同一 identity_id）：不是双身份对照，必须被拒绝",
        _same_identity, {}, {}, expect_keyword="不同身份",
    ),
    _Fixture(
        "b01-05", "rejected",
        "空 delta（criteria 为空）：没有判据就没有主张，必须被拒绝",
        _empty_delta, {}, {}, expect_keyword="不能为空",
    ),
    _Fixture(
        "b01-06", "rejected",
        "只有 unchanged 判据：没有主张任何差异，必须被拒绝",
        _only_unchanged, {}, {}, expect_keyword="unchanged",
    ),
    _Fixture(
        "b01-07", "rejected",
        "越权类判据（authz.*）缺 identity_pair：必须被拒绝",
        _authz_without_pair, {}, {}, expect_keyword="identity_pair",
    ),
    _Fixture(
        "b01-08", "refuted",
        "合法组 + 两套身份响应完全一致：判据不得成立，必须给非空 failures",
        _refs_group, OBS_AUTHZ_BASELINE, OBS_SAME_PAYLOAD,
    ),
)


async def _run_fixture(fixture: _Fixture) -> dict:
    """真跑：构造组 → ``evaluate_group`` → ``to_digest``，把结果原样带回。"""
    result: dict = {
        "case": fixture.case_id,
        "outcome": fixture.outcome,
        "built": False,
        "rejected": False,
        "error": "",
        "matched": False,
        "failures": [],
        "digest_keys": [],
    }
    try:
        group = fixture.factory()
    except Exception as exc:  # noqa: BLE001 - 非法 fixture 的拒绝要被记下来，而不是当通过
        # 注意：这里只记录"被拒绝"这个事实（类型 + 原文），是否给分由 _score 决定：
        # 合法 fixture 被拒 = 0 分，非法 fixture 被拒 = 1 分。
        result["rejected"] = True
        result["error"] = f"{type(exc).__name__}: {exc}"
        return result
    result["built"] = True
    verdict = evaluate_group(group, fixture.baseline, fixture.payload)
    result["matched"] = bool(verdict.matched)
    result["failures"] = list(verdict.failures)
    digest = group.to_digest()
    result["digest_keys"] = sorted(digest)
    result["digest_refs"] = (digest.get("baseline_ref"), digest.get("payload_ref"))
    return result


def _score(fixture: _Fixture, result: dict) -> float:
    """子检查均值；0.5 以下即红（runner 阈值 ``score >= 0.5`` 记 ok）。"""
    if fixture.outcome == "rejected":
        checks = {
            "rejected": bool(result["rejected"]),
            "reason_matches": bool(fixture.expect_keyword
                                   and fixture.expect_keyword in result["error"]),
        }
        return sum(checks.values()) / len(checks)

    if result["rejected"]:
        # 合法 fixture 被上游拒绝了：证据层其实退化了，直接 0。
        return 0.0

    digest_ok = all(bool(item) for item in result.get("digest_refs") or ())
    if fixture.outcome == "refuted":
        checks = {
            "matched_false": not result["matched"],
            "failures_present": bool(result["failures"]),
            "digest_ok": digest_ok,
        }
        return sum(checks.values()) / len(checks)

    checks = {
        "matched": bool(result["matched"]),
        "no_failures": not result["failures"],
        "digest_ok": digest_ok,
    }
    return sum(checks.values()) / len(checks)


def b01_cases() -> list[BenchmarkCase]:
    """8 条用例：合法组真判定 + 非法组必须被拒 + 无反差的组必须不成立。"""
    cases: list[BenchmarkCase] = []
    for fixture in FIXTURES:
        async def _run(target=fixture):
            return await _run_fixture(target)

        def _evaluate(result, target=fixture):
            return _score(target, result)

        cases.append(BenchmarkCase(
            id=fixture.case_id,
            description=fixture.description,
            run=_run,
            evaluate=_evaluate,
        ))
    return cases


async def run_b01() -> BenchmarkReport:
    return await run_suite(SUITE_ID, b01_cases())
