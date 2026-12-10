"""P6：失败分类 + 回归门禁 + Benchmark 运行器。"""
from __future__ import annotations

import asyncio

import pytest

from app.bench.failure_taxonomy import classify_failure, summarize
from app.bench.regression_gate import compare


def test_classify_failure_codes():
    assert classify_failure({"error": "egress_blocked: host not allowed"}).code == "egress_blocked"
    assert classify_failure({"pending_approval": {"id": 1}}).code == "approval_required"
    assert classify_failure({"status": 429}).code == "rate_limited"
    assert classify_failure({"status": 401}).code == "auth_failed"
    assert classify_failure({"error": "request timed out"}).code == "timeout"
    assert classify_failure({"error": "tool not implemented"}).code == "tool_missing"
    assert classify_failure({"error": "something odd"}).code == "unknown"


def test_failure_summary_retryable():
    items = [classify_failure({"status": 503}), classify_failure({"error": "timeout"}),
             classify_failure({"error": "out_of_scope"})]
    summary = summarize(items)
    assert summary["total"] == 3
    assert summary["retryable"] >= 2
    assert summary["by_code"]["target_error"] == 1


def test_regression_gate_passes_and_fails():
    baseline = {"b01": {"score": 0.8, "solved": 3}, "b02": 0.5}
    good = {"b01": {"score": 0.85, "solved": 3}, "b02": 0.5}
    assert compare(baseline, good).passed is True

    bad = {"b01": {"score": 0.7, "solved": 2}, "b02": 0.5}
    result = compare(baseline, bad)
    assert result.passed is False
    assert {r["metric"] for r in result.regressions} == {"b01.score", "b01.solved"}


def test_regression_gate_missing_metric_fails():
    result = compare({"x": 1, "y": 2}, {"x": 1})
    assert result.passed is False
    assert result.missing == ["y"]


def test_regression_gate_allows_configured_missing():
    assert compare({"x": 1, "y": 2}, {"x": 1}, allow_missing=["y"]).passed is True

@pytest.mark.asyncio
async def test_benchmark_runner_scores_and_isolates_failures():
    from app.bench.runner import BenchmarkCase, run_suite

    async def ok():
        return {"score": 1.0}

    async def half():
        return {"score": 0.5}

    async def boom():
        raise RuntimeError("connection refused")

    async def slow():
        await asyncio.sleep(0.2)
        return {"score": 1.0}

    report = await run_suite("B-test", [
        BenchmarkCase("ok", "pass", ok, weight=2),
        BenchmarkCase("half", "borderline", half, weight=1),
        BenchmarkCase("boom", "exception", boom),
    ])
    assert report.passed == 2 and report.failed == 1
    assert abs(report.score - (2 * 1.0 + 0.5) / 4) < 1e-6
    assert report.metrics()["B-test"]["pass_rate"] == 0.6667
    assert report.cases[2].failure_code in ("connection", "tool_error", "unknown")

    limited = await run_suite("T", [BenchmarkCase("slow", "timeout", slow)], timeout_s=0.05)
    assert limited.cases[0].failure_code == "timeout"


@pytest.mark.asyncio
async def test_benchmark_report_metrics_can_feed_gate():
    from app.bench.regression_gate import compare
    from app.bench.runner import BenchmarkCase, run_suite

    async def one():
        return {"score": 1.0}

    report = await run_suite("B", [BenchmarkCase("a", "one", one)])
    result = compare({"B": {"score": 1.0, "passed": 1, "failed": 0}}, report.metrics())
    assert result.passed is True

@pytest.mark.asyncio
async def test_b10_blocks_six_solutions_and_allows_six_generic():
    from app.bench.suites import run_b10

    report = await run_b10()
    assert report.passed == 12 and report.failed == 0
    assert report.score == 1.0
    # 逐条：题解必须 deny，通用必须 allow
    for case in report.cases:
        assert case.ok, case.id

@pytest.mark.asyncio
async def test_b09a_local_and_fake_cves_pass():
    from app.bench.b09 import run_b09a

    report = await run_b09a()
    assert report.passed == 15 and report.failed == 0
    assert report.score == 1.0

def test_b09b_case_list_and_hit_rule():
    from app.bench.b09b import NEW_CVES, hit

    assert len(NEW_CVES) == 10
    fields = {"cves": ["CVE-2024-1086"], "products": ["linux"], "versions": ["6.1"]}
    assert hit(fields, "CVE-2024-1086", "linux") is True
    assert hit(fields, "CVE-2024-1086", "windows") is False
    assert hit({"cves": ["CVE-2024-1086"], "products": ["linux"]},
               "CVE-2024-1086", "linux") is False

@pytest.mark.asyncio
async def test_p5_offline_domain_labs():
    from app.bench.p5_labs import run_p5_labs

    reports = await run_p5_labs()
    assert set(reports) == {"AD", "Endpoint", "Web3", "ICS"}
    for name, report in reports.items():
        assert report.passed == 5, (name, report.as_dict())
        assert report.score == 1.0

@pytest.mark.asyncio
async def test_p5_cloud_and_network_local_labs():
    from app.bench.p5_real_labs import run_cloud_lab, run_network_lab

    for report in (await run_cloud_lab(), await run_network_lab()):
        assert report.passed == 5 and report.failed == 0, report.as_dict()
        assert report.score == 1.0

@pytest.mark.asyncio
async def test_p5_more_offline_domain_labs():
    from app.bench.p5_more_labs import run_more_p5_labs

    reports = await run_more_p5_labs()
    assert set(reports) == {"API", "Container", "Social", "Privacy", "Ops", "CTF"}
    for name, report in reports.items():
        assert report.passed == 5 and report.failed == 0, (name, report.as_dict())
        assert report.score == 1.0

@pytest.mark.asyncio
async def test_p5_ics_real_modbus_lab():
    from app.bench.p5_ics_real import run_ics_real_lab

    report = await run_ics_real_lab()
    assert report.passed == 5 and report.failed == 0, report.as_dict()
    assert report.score == 1.0

@pytest.mark.asyncio
async def test_p5_endpoint_real_file_lab():
    from app.bench.p5_endpoint_real import run_endpoint_real_lab

    report = await run_endpoint_real_lab()
    assert report.passed == 5 and report.failed == 0, report.as_dict()
    assert report.score == 1.0

@pytest.mark.asyncio
async def test_p5_ctf_real_platform_lab():
    from app.bench.p5_ctf_real import run_ctf_real_lab

    report = await run_ctf_real_lab()
    assert report.passed == 5 and report.failed == 0, report.as_dict()
    assert report.score == 1.0

# N-17（2026-12-11 B7-4）：旧靶场 sx-lab-web 已不在现役栈里。
# 现役靶场 = labs/L1 —— 容器 `aias-lab-l1`，容器内地址 http://lab-l1:18100，
# 宿主 127.0.0.1:18100，启动 `scripts/labs/start_lab_l1.ps1`，健康检查 `/healthz`
# （见 labs/L1/README.md 与 labs/L1/docker-compose.lab-l1.yml）。
# 但 app/bench/p5_api_real.py 的 5 条用例是按 sx-lab-web 的契约写的
# （POST /login alice/alice123、GET /api/profile?user_id=2 读 bob、GET /api/admin 拒普通用户），
# L1 只提供 GraphQL / JWT / OAuth / JS 提取 / 盲 SSRF 端点，没有这三条契约。
# 所以在"app/bench/p5_api_real 按 L1 口径重写"之前，这里**显式 skip 并写清原因**，
# 不再留 P5_REAL_LAB 开关去探一个已经不存在的主机 —— 那正是旧版 `pytest -q`
# 里 "fixture not found / no such host" 这类噪声的来源。
@pytest.mark.skip(reason="retired lab sx-lab-web: current lab labs/L1 (lab-l1:18100) 不提供 "
                         "p5_api_real 依赖的 login/IDOR/admin 契约，需先按 L1 口径重写 "
                         "app/bench/p5_api_real.py（N-17 / B7-4 登记）")
@pytest.mark.asyncio
async def test_p5_api_real_lab_if_lab_running():
    import httpx

    from app.bench.p5_api_real import run_api_real_lab

    async with httpx.AsyncClient(timeout=2, trust_env=False) as c:
        await c.get("http://lab-l1:18100/healthz")
    report = await run_api_real_lab()
    assert report.passed == 5 and report.failed == 0, report.as_dict()
    assert report.score == 1.0

@pytest.mark.asyncio
async def test_p5_container_and_ops_real_labs():
    from app.bench.p5_container_real import run_container_real_lab
    from app.bench.p5_ops_real import run_ops_real_lab

    for report in (await run_container_real_lab(), await run_ops_real_lab()):
        assert report.passed == 5 and report.failed == 0, report.as_dict()
        assert report.score == 1.0

@pytest.mark.asyncio
async def test_p5_privacy_real_file_lab():
    from app.bench.p5_privacy_real import run_privacy_real_lab

    report = await run_privacy_real_lab()
    assert report.passed == 5 and report.failed == 0, report.as_dict()
    assert report.score == 1.0

@pytest.mark.asyncio
@pytest.mark.skipif(
    not __import__("pathlib").Path("/bin/ls").exists(),
    reason="真实 binary 靶场需要 Linux /bin/ls 样本",
)
@pytest.mark.asyncio
async def test_p5_binary_forensics_crypto_real_labs():
    from app.bench.p5_binary_real import run_binary_real_lab
    from app.bench.p5_crypto_real import run_crypto_real_lab
    from app.bench.p5_forensics_real import run_forensics_real_lab

    for report in (await run_binary_real_lab(), await run_forensics_real_lab(),
                   await run_crypto_real_lab()):
        assert report.passed == 5 and report.failed == 0, report.as_dict()
        assert report.score == 1.0

@pytest.mark.asyncio
async def test_p7_ctf_cli_entry(monkeypatch):
    from app.bench.p5_ctf_real import FLAG, _Server
    from app.ctf.cli import run_ctf_cli

    monkeypatch.setenv("ALLOW_INTERNAL_TARGETS", "1")
    with _Server() as srv:
        result = await run_ctf_cli(srv.base, "alice", "pw", "1", FLAG)
    assert result["status"] == "submitted"
    assert result["submit"]["ok"] is True
