from app.runtime.auto_parallel import default_roles, should_auto_parallel


def test_broad_scan_gets_three_independent_recon_lanes():
    assert should_auto_parallel("对 http://example.test 做全面未授权渗透测试") is True
    roles = default_roles("http://example.test", "全面测试")
    assert [r["name"] for r in roles] == ["recon", "surface", "api"]
    assert len({r["brief"] for r in roles}) == 3
    assert all("http://example.test" in r["brief"] for r in roles)
    assert all("evidence_ids" in r["brief"] for r in roles)


def test_narrow_or_explicit_choreography_is_not_double_spawned():
    assert should_auto_parallel("只调用一次 finish_task，不要做其他探测") is False
    assert should_auto_parallel("请并行派三个子 agent 做固定任务") is False
    assert should_auto_parallel("不要派子 agent，只做一次 GET") is False
