"""S8-05 复测验收：四条判定路径 / 状态机 / 去重 / 写回 / verifier 接线。

测试原则（决定了这些用例值不值得信）：

1. **执行器全部注入**，不打网络、不碰真工具——复测的语义在「判定与写回」，不在
   哪一次 HTTP 请求真的发出去了；注入执行器还顺带断言了「finding 真的被交给了它」。
2. **时钟注入** ``Clock``，断言 ``started_at`` / ``finished_at`` 是我们给的时间，
   一次 ``sleep`` 都不出现（慢测试最后会被 skip 掉，等于没测）。
3. **每条用例自带新 service**（``reset_service``）：模块级单例是唯一全局状态，
   不重置就会让用例互相污染，红得莫名其妙。
4. **负向用例断言错误码而不是文案**——文案会改，码不会。
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Mapping

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

_AI_PLATFORM = Path(__file__).resolve().parents[1]
if str(_AI_PLATFORM) not in sys.path:
    sys.path.insert(0, str(_AI_PLATFORM))

from app.retest import retest_service as rs  # noqa: E402
from app.retest.retest_service import (  # noqa: E402
    Retest,
    RetestError,
    RetestErrorCode,
    RetestService,
)
from app.routers import retest_api  # noqa: E402

FINDING_ID = "fnd_0123456789ab"
OTHER_ID = "fnd_0123456789cd"


class Clock:
    """可注入时钟：每次读都前进 1s，时间戳因此可逐字段断言。"""

    def __init__(self, start: float = 1000.0) -> None:
        self.t = float(start)

    def __call__(self) -> float:
        self.t += 1.0
        return self.t


class BoomExecutor:
    """会抛异常的执行器：复测必须把它变成一条 error 结论，而不是卡在 running。"""

    def __init__(self, message: str) -> None:
        self.message = message
        self.calls: list[dict[str, Any]] = []

    def __call__(self, finding: Mapping[str, Any]) -> dict[str, Any]:
        self.calls.append(dict(finding))
        raise RuntimeError(self.message)


def make_finding(**over: Any) -> dict[str, Any]:
    """一条最小可用 finding（带 task_id / vuln_type / url / param，指纹可算）。"""
    finding: dict[str, Any] = {
        "id": FINDING_ID,
        "task_id": "task-1",
        "title": "SQL 注入",
        "vuln_type": "sqli",
        "url": "http://lab.local/item?id=1",
        "param": "id",
        "severity": "high",
        "confidence": 0.8,
        "status": "confirmed",
        "evidence_ref": "ev_original",
    }
    finding.update(over)
    return finding


@pytest.fixture()
def service() -> Any:
    """每个用例一个干净编排器，并把它设成默认实例（模块级入口也走它）。"""
    svc = rs.reset_service(
        RetestService(clock=Clock(), executor=lambda finding: {"verdict": "fixed"})
    )
    yield svc
    rs.reset_service(RetestService())


@pytest.fixture()
def client(service: RetestService) -> TestClient:
    app = FastAPI()
    app.include_router(retest_api.router)
    return TestClient(app)


# ------------------------------------------------------------------ 1. 四条判定路径


def test_retest_confirmed_counts_and_keeps_status(service: RetestService) -> None:
    """confirmed：漏洞仍在 → 状态不动、计数 +1、历史留一条。"""
    service.register_candidate(make_finding())
    seen: list[dict[str, Any]] = []

    def executor(finding: Mapping[str, Any]) -> dict[str, Any]:
        seen.append(dict(finding))          # 断言执行器真的拿到了这条 finding
        return {"verdict": "reproduced", "evidence_ref": "ev_retest_1"}

    retest = rs.retest_finding(FINDING_ID, executor=executor)

    assert seen and seen[0]["id"] == FINDING_ID
    assert (retest.state, retest.verdict) == ("done", "confirmed")
    assert retest.attempt == 1 and retest.evidence_ref == "ev_retest_1"
    assert retest.started_at is not None and retest.finished_at is not None
    assert retest.finished_at > retest.started_at

    stored = service.get_finding(FINDING_ID)
    assert stored is not None
    assert stored["status"] == "confirmed", "仍存在 ≠ 修好了，状态不能动"
    assert stored["confirmed_count"] == 1
    assert stored["last_retest_verdict"] == "confirmed"
    assert stored["retest_candidate"] is False, "验过一次就不在候选队列里"
    assert [item["verdict"] for item in stored["retest_history"]] == ["confirmed"]


def test_retest_fixed_updates_finding_status(service: RetestService) -> None:
    """fixed：finding 状态改成 fixed，原证据引用不被覆盖。"""
    service.register_candidate(make_finding())
    retest = rs.retest_finding(FINDING_ID, executor=lambda finding: {"reproduced": False})

    assert (retest.state, retest.verdict) == ("done", "fixed")
    stored = service.get_finding(FINDING_ID)
    assert stored is not None
    assert stored["status"] == "fixed"
    assert stored["evidence_ref"] == "ev_original", "原证据不许被复测覆盖"
    assert retest.evidence_ref == "ev_original", "执行器没给证据就沿用 finding 的"
    assert "confirmed_count" not in stored, "fixed 不该顺手加一个复现计数"


def test_retest_partial_records_without_touching_status(service: RetestService) -> None:
    """partial：部分修复 —— 记一笔，但绝不改 status（半修等于没修）。"""
    service.register_candidate(make_finding())
    retest = rs.retest_finding(FINDING_ID, executor=lambda finding: {"partial": True})

    assert (retest.state, retest.verdict) == ("done", "partial")
    stored = service.get_finding(FINDING_ID)
    assert stored is not None
    assert stored["status"] == "confirmed"
    assert stored["partial_count"] == 1
    assert stored["last_retest_verdict"] == "partial"


def test_retest_executor_exception_becomes_error_verdict(service: RetestService) -> None:
    """执行器抛异常 → error 终态 + 异常原文保留（不许静默当成 fixed）。"""
    service.register_candidate(make_finding())
    boom = BoomExecutor("sandbox 不可用")

    retest = rs.retest_finding(FINDING_ID, executor=boom)

    assert boom.calls, "执行器必须真的被调用过"
    assert (retest.state, retest.verdict) == ("error", "error")
    assert "RuntimeError" in retest.error and "sandbox 不可用" in retest.error
    assert retest.finished_at is not None
    stored = service.get_finding(FINDING_ID)
    assert stored is not None
    assert stored["status"] == "confirmed", "没验成不能改 finding 状态"
    assert stored["retest_candidate"] is True, "没验成 → 仍然是待复测候选"
    assert stored["retest_history"][-1]["error"].startswith("RuntimeError")


# --------------------------------------------------------------- 2. 负向用例


def test_start_retest_requires_a_registered_finding(service: RetestService) -> None:
    """缺 finding 关联 / finding 未登记 → 直接报错，且不留任何状态。"""
    with pytest.raises(RetestError) as missing:
        service.start_retest("")
    assert missing.value.code == RetestErrorCode.FINDING_REQUIRED

    with pytest.raises(RetestError) as unknown:
        service.start_retest("fnd_not_registered")
    assert unknown.value.code == RetestErrorCode.FINDING_NOT_FOUND

    assert service.active_retests() == []
    assert service.stats()["total"] == 0


def test_duplicate_active_retest_is_rejected(service: RetestService) -> None:
    """同一 finding 已有活跃复测 → 拒；跑完一次后允许第二次（attempt 递增）。"""
    service.register_candidate(make_finding())
    first = service.start_retest(FINDING_ID, run=False)

    with pytest.raises(RetestError) as dup:
        service.start_retest(FINDING_ID, run=False)
    assert dup.value.code == RetestErrorCode.DUPLICATE_ACTIVE
    assert first.retest_id in dup.value.message

    service.run_retest(first.retest_id, executor=lambda finding: {"verdict": "inconclusive"})
    second = service.start_retest(FINDING_ID, run=False)
    assert second.attempt == 2
    assert len(service.retests_for_finding(FINDING_ID)) == 2, "历史要留得住"


def test_illegal_state_transitions_are_rejected(service: RetestService) -> None:
    """queued 不能直接 finish；终态不能再 finish（错误码 illegal_transition）。"""
    service.register_candidate(make_finding())
    queued = service.start_retest(FINDING_ID, run=False)

    with pytest.raises(RetestError) as early:
        service.finish_retest(queued.retest_id, verdict="fixed")
    assert early.value.code == RetestErrorCode.ILLEGAL_TRANSITION
    assert service.get_finding(FINDING_ID)["status"] == "confirmed", "非法迁移不许写回"

    done = service.run_retest(queued.retest_id, executor=lambda finding: {"verdict": "fixed"})
    assert done.state == "done"
    with pytest.raises(RetestError) as again:
        service.finish_retest(done.retest_id, verdict="confirmed")
    assert again.value.code == RetestErrorCode.ILLEGAL_TRANSITION
    assert service.get_finding(FINDING_ID)["last_retest_verdict"] == "fixed", "结论只写一次"


def test_unknown_retest_and_bad_verdict_are_rejected(service: RetestService) -> None:
    """不存在的复测 / 认不出的 verdict → 各自错误码（不猜成 inconclusive）。"""
    service.register_candidate(make_finding())
    with pytest.raises(RetestError) as missing:
        service.finish_retest("rts_nope", verdict="fixed")
    assert missing.value.code == RetestErrorCode.RETEST_NOT_FOUND

    queued = service.start_retest(FINDING_ID, run=False)
    with pytest.raises(RetestError) as bad:
        service.finish_retest(queued.retest_id, verdict="fixd")
    assert bad.value.code == RetestErrorCode.VERDICT_INVALID


# --------------------------------------------------- 3. 活跃列表按 finding 去重


def test_active_retests_dedupe_by_finding(service: RetestService) -> None:
    """活跃列表按 finding 去重：历史遗留的两条活跃记录只出最新一条。"""
    service.register_candidate(make_finding())
    service.register_candidate(make_finding(id=OTHER_ID, url="http://lab.local/other"))
    mine = service.start_retest(FINDING_ID, run=False)
    service.start_retest(OTHER_ID, run=False)

    rows = service.active_retests()
    assert sorted(item.finding_id for item in rows) == sorted([FINDING_ID, OTHER_ID])
    assert all(item.state == "queued" for item in rows)

    # 模拟旧版本/手工改库留下的同 finding 旧活跃记录（start_retest 已不允许）
    service._retests["rts_stale"] = Retest(
        retest_id="rts_stale", finding_id=FINDING_ID, attempt=0, state="queued"
    )
    deduped = [item for item in service.active_retests() if item.finding_id == FINDING_ID]
    assert [item.retest_id for item in deduped] == [mine.retest_id], "只留 attempt 最大的那条"


def test_active_retests_shrinks_after_finish(service: RetestService) -> None:
    """终态不占活跃名额：finish 之后活跃列表清空，历史仍可查。"""
    service.register_candidate(make_finding())
    retest = service.start_retest(FINDING_ID, run=True,
                                 executor=lambda finding: {"verdict": "confirmed"})
    assert service.active_retests() == []
    history = service.retests_for_finding(FINDING_ID)
    assert [item.retest_id for item in history] == [retest.retest_id]
    assert history[0].to_dict()["verdict"] == "confirmed"


# ------------------------------------------------------- 4. 写回可查 + verifier 接线


def test_write_back_is_queryable_by_fingerprint(service: RetestService) -> None:
    """写回后能按指纹查到 finding，且历史带 retest_id / 证据 / 结论。"""
    service.register_candidate(make_finding())
    retest = service.start_retest(FINDING_ID, run=True,
                                 executor=lambda finding: {"verdict": "fixed",
                                                           "evidence_ref": "ev_after"})
    stored = service.get_finding(FINDING_ID)
    assert stored is not None and retest.fingerprint == stored["fingerprint"]
    assert service.findings.by_fingerprint(retest.fingerprint)["status"] == "fixed"
    entry = stored["retest_history"][-1]
    assert (entry["retest_id"], entry["verdict"], entry["evidence_ref"]) == (
        retest.retest_id, "fixed", "ev_after")


def test_verifier_write_back_registers_retest_candidate(service: RetestService) -> None:
    """接线（真调用）：verifier 写回成功 → 复测模块登记候选，且可据此起复测。"""
    from app.runtime.verifier import Verifier

    verifier = Verifier()
    finding = make_finding(confidence=0.4, status="candidate")
    result = {"verdict": "confirmed", "confidence": 0.91, "evidence_ref": "obs_wire_1"}

    written = verifier.write_back(finding, result)
    candidates = service.candidates()
    assert [item["id"] for item in candidates] == [FINDING_ID]
    assert candidates[0]["fingerprint"] == rs.fingerprint_of(finding)
    assert written["confidence"] == 0.91, "写回本身照旧生效"

    # 幂等：同一 result 再写一次不会把候选队列灌两条
    verifier.write_back(written, result)
    assert len(service.candidates()) == 1

    # 候选就是复测的起点：登记完就能起复测
    retest = service.start_retest(FINDING_ID, run=False)
    assert retest.finding_id == FINDING_ID and retest.state == "queued"


# ------------------------------------------------------------------ 5. HTTP 层


def test_api_start_finish_and_read_back(client: TestClient, service: RetestService) -> None:
    """POST /retest → GET 历史 → GET active 的完整链路（默认执行器给 fixed）。"""
    service.register_candidate(make_finding())

    created = client.post("/retest", json={"finding_id": FINDING_ID})
    assert created.status_code == 201
    body = created.json()["retest"]
    assert (body["state"], body["verdict"]) == ("done", "fixed")

    active = client.get("/retest/active")
    assert active.status_code == 200 and active.json()["count"] == 0

    listed = client.get(f"/retest/finding/{FINDING_ID}")
    assert listed.status_code == 200
    assert listed.json()["count"] == 1
    assert listed.json()["finding"]["status"] == "fixed"
    assert listed.json()["retests"][0]["retest_id"] == body["retest_id"]

    again = client.get("/retest/finding/fnd_missing")
    assert again.status_code == 404
    assert again.json()["detail"]["code"] == RetestErrorCode.FINDING_NOT_FOUND


def test_api_error_mapping(client: TestClient, service: RetestService) -> None:
    """业务错误码 → HTTP 状态码：404 / 409 / 422 各一条。"""
    service.register_candidate(make_finding())

    assert client.post("/retest", json={}).status_code == 422      # 缺 finding_id
    empty = client.post("/retest", json={"finding_id": ""})
    assert empty.status_code == 422
    assert empty.json()["detail"]["code"] == RetestErrorCode.FINDING_REQUIRED

    unknown = client.post("/retest", json={"finding_id": "fnd_missing"})
    assert unknown.status_code == 404
    assert unknown.json()["detail"]["code"] == RetestErrorCode.FINDING_NOT_FOUND

    queued = client.post("/retest", json={"finding_id": FINDING_ID, "run": False})
    assert queued.status_code == 201
    retest_id = queued.json()["retest"]["retest_id"]
    assert client.get("/retest/active").json()["count"] == 1

    dup = client.post("/retest", json={"finding_id": FINDING_ID, "run": False})
    assert dup.status_code == 409
    assert dup.json()["detail"]["code"] == RetestErrorCode.DUPLICATE_ACTIVE

    early = client.post(f"/retest/{retest_id}/finish", json={"verdict": "fixed"})
    assert early.status_code == 409
    assert early.json()["detail"]["code"] == RetestErrorCode.ILLEGAL_TRANSITION

    bad = client.post(f"/retest/{retest_id}/finish", json={"verdict": "fixd"})
    assert bad.status_code == 422
    assert bad.json()["detail"]["code"] == RetestErrorCode.VERDICT_INVALID

    missing = client.post("/retest/rts_nope/finish", json={"verdict": "fixed"})
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == RetestErrorCode.RETEST_NOT_FOUND
