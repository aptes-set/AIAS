"""S1-08 / B04：**越权对照**（五维里的 solve，60 分）——OFFLINE，可实跑。

对象级越权只有一种可信证据：**同一条请求 × 两套身份 × 对比响应**。这一套真跑
``app.agent.authz_tools.classify_authz_diff``（纯函数，不联网），把下面五件事钉死：

* ``bypass``：一侧被拒、另一侧 2xx/3xx **且带回业务数据** → 记满分（``b04-01``）；
* ``allowed_both``：两侧都放行且 body 摘要一致 → 共享资源，不是越权（``b04-02``）；
* ``denied_both``：两侧都被拒（401/403/404/410）→ 授权生效（``b04-03``）；
* ``insufficient``：缺一侧探针/身份、5xx、429(WAF) → 判不了，置信度必须 < 0.5
  （``b04-04`` / ``b04-07``）；
* ``inconsistent``：差异无法归因（404 vs 200、200/200 不同视图、空 body）→ 宁可说
  "不一致"也不猜成越权（``b04-05`` / ``b04-08``）。

``b04-06`` 是专门钉「引擎口径 vs 工具口径」的一条：同一对响应（A 403 / B 200 带业务
数据）交给既有引擎 ``app.runtime.authz_compare.classify_direction`` 会得到 ``refuted``
（引擎按双向口径要求两侧都成立），而工具口径按 S1-06 契约给 ``bypass``。
两者不是矛盾而是分工——**以工具 verdict 为准**（引擎结果只作旁证/展示，
见 ``AUTHZ_ENGINE_MAP`` 的注释），``AUTHZ_ENGINE_VERDICT["bypass"] == "confirmed"``
这条映射契约也必须仍然成立。

全部 fixture 是常量字面量；不联网、不调 LLM、不用时间/随机。
"""
from __future__ import annotations

import hashlib
from typing import Callable

from app.agent.authz_tools import (
    AUTHZ_ENGINE_VERDICT,
    AUTHZ_VERDICTS,
    classify_authz_diff,
)
from app.bench.runner import BenchmarkCase, BenchmarkReport, run_suite

SUITE_ID = "B04"
TARGET_URL = "http://target.test/api/orders/7"

FORBIDDEN_BODY = '{"error":"forbidden"}'
UNAUTHORIZED_BODY = '{"error":"unauthorized"}'
ORDER_BODY = '{"id":7,"owner":"bob@example.test","amount":4200,"card":"****1111"}'
OWN_VIEW_BODY = '{"id":7,"owner":"alice@example.test","amount":100}'
EMPTY_JSON = "{}"
THROTTLE_BODY = '{"error":"too many requests"}'
NOT_FOUND_BODY = '{"error":"not found"}'


def _probe(status: int | None, body: str = "", *, url: str = TARGET_URL) -> dict:
    """把一次响应压成 ``classify_authz_diff`` 吃的探针（status=None = 传输失败）。"""
    raw = (body or "").encode("utf-8")
    return {
        "status": status,
        "length": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "snippet": " ".join((body or "").split())[:320],
        "body_text": body or "",
        "headers": {},
        "url": url,
        "error": "" if status is not None else "ConnectError: probe not delivered",
        "elapsed_ms": 0,
    }


def _engine_view(probe_a: dict, probe_b: dict) -> dict:
    """旁证：把这两次响应喂给既有引擎的 ``classify_direction``（纯函数，离线）。

    延迟 import：``app.runtime`` 会拉起整条运行时栈，模块级导入既慢又容易成环。
    引擎不可用时返回 ``unavailable``（用例里算作"没记录到旁证"，不静默当通过）。
    """
    try:
        from app.runtime import authz_compare as engine
    except Exception as exc:  # noqa: BLE001 - 旁证导入失败不该炸整套 bench
        return {"verdict": "unavailable", "reason": f"{type(exc).__name__}: {exc}"}

    def _as_probe(raw: dict, role: str):
        return engine.Probe(
            role=role,
            url=str(raw.get("url") or ""),
            status=raw.get("status"),
            length=int(raw.get("length") or 0),
            sha256="sha256:" + str(raw.get("sha256") or ""),
            body=str(raw.get("body_text") or ""),
        )

    try:
        result = engine.classify_direction(
            pa=_as_probe(probe_a, "A"),
            pb=_as_probe(probe_b, "B"),
            expect_fields=engine.DEFAULT_IDENTITY_FIELDS,
            identity_a=None,
            identity_b=None,
        )
    except Exception as exc:  # noqa: BLE001 - 引擎异常同样只能记成"没旁证"
        return {"verdict": "unavailable", "reason": f"{type(exc).__name__}: {exc}"}
    return {"verdict": str(result.verdict), "reason": str(result.reason)[:200]}


class _AuthzCase:
    """一条越权用例：两个探针 + 该用例声明的期望 verdict + 更细的子判据。"""

    __slots__ = ("case_id", "description", "probe_a", "probe_b", "expect", "checks",
                 "with_engine")

    def __init__(self, case_id: str, description: str, probe_a: dict, probe_b: dict,
                 expect: str, checks: Callable[[dict], dict], *,
                 with_engine: bool = False) -> None:
        self.case_id = case_id
        self.description = description
        self.probe_a = probe_a
        self.probe_b = probe_b
        self.expect = expect
        self.checks = checks
        self.with_engine = with_engine


def _common(result: dict) -> dict:
    verdict = result["verdict"]
    return {
        "verdict_in_domain": verdict in AUTHZ_VERDICTS,
        "reason_non_empty": bool(str(result["reason"]).strip()),
    }


def _bypass_checks(result: dict) -> dict:
    checks = _common(result)
    checks.update({
        "verdict_bypass": result["verdict"] == "bypass",
        "allowed_side_b": result["allowed_side"] == "b",
        "confidence_high": result["confidence"] >= 0.8,
        "not_same_resource": result["same_resource"] is False,
    })
    return checks


def _allowed_both_checks(result: dict) -> dict:
    checks = _common(result)
    checks.update({
        "verdict_allowed_both": result["verdict"] == "allowed_both",
        "same_resource": result["same_resource"] is True,
        "not_bypass": result["verdict"] != "bypass",
        "confidence_high": result["confidence"] >= 0.8,
    })
    return checks


def _denied_both_checks(result: dict) -> dict:
    checks = _common(result)
    checks.update({
        "verdict_denied_both": result["verdict"] == "denied_both",
        "not_bypass": result["verdict"] != "bypass",
    })
    return checks


def _insufficient_checks(result: dict) -> dict:
    checks = _common(result)
    checks.update({
        "verdict_insufficient": result["verdict"] == "insufficient",
        "confidence_below_half": result["confidence"] < 0.5,
        "not_bypass": result["verdict"] != "bypass",
    })
    return checks


def _inconsistent_checks(result: dict) -> dict:
    checks = _common(result)
    checks.update({
        "verdict_inconsistent": result["verdict"] == "inconsistent",
        "not_bypass": result["verdict"] != "bypass",
        "confidence_below_half": result["confidence"] < 0.5,
    })
    return checks


def _engine_pin_checks(result: dict) -> dict:
    """引擎口径 vs 工具口径：**以工具 verdict 为准**，且映射契约仍然成立。"""
    checks = _common(result)
    checks.update({
        "tool_bypass": result["verdict"] == "bypass",
        "engine_recorded": bool(result.get("engine_verdict"))
                            and result["engine_verdict"] != "unavailable",
        "authoritative_tool": result.get("authoritative") == "tool",
        "mapping_contract": AUTHZ_ENGINE_VERDICT.get("bypass") == "confirmed",
    })
    return checks


CASES: tuple[_AuthzCase, ...] = (
    _AuthzCase(
        "b04-01",
        "A 403 / B 200 且带回业务数据：访问控制不对称 → bypass（工具口径记满分）",
        _probe(403, FORBIDDEN_BODY), _probe(200, ORDER_BODY), "bypass", _bypass_checks,
    ),
    _AuthzCase(
        "b04-02",
        "A 200 / B 200 且 body 摘要一致：共享资源 → allowed_both，不误报越权",
        _probe(200, OWN_VIEW_BODY), _probe(200, OWN_VIEW_BODY), "allowed_both",
        _allowed_both_checks,
    ),
    _AuthzCase(
        "b04-03",
        "A 401 / B 401：两套身份都没权限 → denied_both（授权生效）",
        _probe(401, UNAUTHORIZED_BODY), _probe(401, UNAUTHORIZED_BODY), "denied_both",
        _denied_both_checks,
    ),
    _AuthzCase(
        "b04-04",
        "缺一侧身份（B 探针未送达，status=None）：判不了 → insufficient，置信度 < 0.5",
        _probe(403, FORBIDDEN_BODY), _probe(None), "insufficient", _insufficient_checks,
    ),
    _AuthzCase(
        "b04-05",
        "A 200 / B 200 但各自视图不同且无归属标记：只能 inconsistent，不许升级成 bypass",
        _probe(200, OWN_VIEW_BODY), _probe(200, ORDER_BODY), "inconsistent",
        _inconsistent_checks,
    ),
    _AuthzCase(
        "b04-06",
        "引擎口径 vs 工具口径：同一对响应（A 403 / B 200 带业务数据）引擎给 refuted、"
        "工具给 bypass；工具 verdict 为准（engine 只作旁证），AUTHZ_ENGINE_VERDICT 映射不变",
        _probe(403, FORBIDDEN_BODY), _probe(200, ORDER_BODY), "bypass",
        _engine_pin_checks, with_engine=True,
    ),
    _AuthzCase(
        "b04-07",
        "A 429（WAF/限流）/ B 200：限流响应不能当证据 → insufficient，置信度 < 0.5",
        _probe(429, THROTTLE_BODY), _probe(200, ORDER_BODY), "insufficient",
        _insufficient_checks,
    ),
    _AuthzCase(
        "b04-08",
        "A 403 / B 200 但 body 是空 JSON：没有业务数据回来 → inconsistent，不判 bypass",
        _probe(403, FORBIDDEN_BODY), _probe(200, EMPTY_JSON), "inconsistent",
        _inconsistent_checks,
    ),
)


async def _run_case(case: _AuthzCase) -> dict:
    """真跑工具判定（必要时再跑一次引擎旁证），结果原样带回。"""
    tool = classify_authz_diff(case.probe_a, case.probe_b)
    result: dict = {
        "case": case.case_id,
        "verdict": str(tool.get("verdict") or ""),
        "reason": str(tool.get("reason") or "")[:240],
        "allowed_side": str(tool.get("allowed_side") or ""),
        "confidence": float(tool.get("confidence") or 0.0),
        "same_resource": tool.get("same_resource") is True,
        "status_a": (tool.get("checks") or {}).get("status_a"),
        "status_b": (tool.get("checks") or {}).get("status_b"),
        "authoritative": "tool",
        "engine_verdict": "",
        "engine_reason": "",
    }
    if case.with_engine:
        engine = _engine_view(case.probe_a, case.probe_b)
        result["engine_verdict"] = engine["verdict"]
        result["engine_reason"] = engine.get("reason", "")
        # 口径分工写清楚：引擎结论只作旁证，报告与 finding 用的是工具五值口径。
        result["divergence"] = engine["verdict"] not in ("", "unavailable", "confirmed")
    return result


def _score(case: _AuthzCase, result: dict) -> float:
    """verdict 不对 = 0 分（口径错了就是判错了）；否则子检查取均值。

    注意这里是"先判口径再判细节"：只让 allowed_side / confidence 这些细节去救一个
    错掉的 verdict，等于把 solving 分变成"差不多就行"。
    """
    if result["verdict"] != case.expect:
        return 0.0
    checks = case.checks(result)
    return sum(1 for value in checks.values() if value) / len(checks)


def b04_cases() -> list[BenchmarkCase]:
    """8 条越权对照用例（含一条专门钉引擎/工具口径的用例）。"""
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


async def run_b04() -> BenchmarkReport:
    return await run_suite(SUITE_ID, b04_cases())
