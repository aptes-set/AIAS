"""S0-02：``app.runtime.scope`` 的 PROFILE 双档（train / prod）回归。

覆盖四类放宽项 + 回落 + 审计 + 负例：

1. egress 阈值（``EGRESS_MAX_RPS`` / ``EGRESS_MAX_TARGETS`` / RFC1918 / 元数据）；
2. DELETE 与写集合（train 含 DELETE，prod 不含）；
3. read_only / max_risk 分级（train 上限 critical + 软锁，prod high + 硬锁）；
4. approval 自动通过并记录（返回含"放行了什么/为什么/档位名"的 dict，且进日志）；
5. 非法 ``AIAS_PROFILE`` 回落 prod；
6. prod 负例：DELETE 拒绝、read_only 硬锁拒绝（``pytest.raises`` + 明确
   ``allowed is False`` 断言）；
7. prod 档位下既有公开函数（``normalize_scope`` / ``scope_summary`` /
   ``capability_allowed`` / ``domain_denied``）语义不变。
"""
from __future__ import annotations

import json

import pytest

from app.runtime import scope as sc


class ScopeDenied(PermissionError):
    """把"不放行"的判定变成本地异常，便于 pytest.raises 断言。"""


def _must_allow(decision: dict) -> dict:
    if not decision["allowed"]:
        raise ScopeDenied(decision["rule"])
    return decision


@pytest.fixture(autouse=True)
def _isolated(monkeypatch):
    """每个用例都在"未设置档位 + 空审计日志"的干净状态下跑。"""
    monkeypatch.delenv(sc.ENV_PROFILE, raising=False)
    sc.reset_approval_log()
    yield
    sc.reset_approval_log()


# --------------------------------------------------------------------- 档位回落
def test_default_profile_is_prod():
    assert sc.profile() == "prod"
    assert sc.resolve_profile() == "prod"
    assert sc.DEFAULT_PROFILE == "prod"
    assert set(sc.PROFILE_POLICIES) == {"train", "prod"}
    assert sc.PROFILE == "prod"


@pytest.mark.parametrize("bad", ["", "   ", "dev", "staging", "TRAINING", "prod2", "0", "train;prod"])
def test_invalid_profile_falls_back_to_prod(monkeypatch, bad):
    monkeypatch.setenv(sc.ENV_PROFILE, bad)
    assert sc.profile() == "prod"
    assert sc.profile_policy().name == "prod"
    assert sc.egress_limits()["max_rps"] == sc.EGRESS_MAX_RPS["prod"]


def test_invalid_explicit_argument_falls_back_to_prod():
    assert sc.resolve_profile(None) in {"prod", "train"}
    assert sc.resolve_profile("who-knows") == "prod"
    assert sc.profile_policy("who-knows").name == "prod"
    assert sc.resolve_profile(" Train ") == "train"  # 合法值允许空白/大小写


def test_env_is_read_per_call_not_frozen(monkeypatch):
    monkeypatch.setenv(sc.ENV_PROFILE, "train")
    assert sc.profile() == "train"
    assert sc.is_train() is True
    monkeypatch.setenv(sc.ENV_PROFILE, "prod")
    assert sc.profile() == "prod"
    assert sc.is_train() is False


# ------------------------------------------------------------------- egress 阈值
def test_egress_thresholds_relaxed_in_train():
    prod = sc.egress_limits("prod")
    train = sc.egress_limits("train")
    assert train["max_rps"] > prod["max_rps"]
    assert train["max_targets"] > prod["max_targets"]
    assert (prod["allow_private"], prod["allow_metadata"]) == (False, False)
    assert (train["allow_private"], train["allow_metadata"]) == (True, True)
    assert sc.EGRESS_MAX_RPS == {"prod": 5.0, "train": 20.0}
    assert sc.EGRESS_MAX_TARGETS == {"prod": 8, "train": 64}


def test_egress_relaxation_is_declared():
    assert sc.egress_limits("prod")["declaration"].startswith("egress:")
    train_decl = sc.egress_limits("train")["declaration"]
    assert train_decl.startswith("egress:")
    assert "RFC1918" in train_decl and "元数据" in train_decl


# ------------------------------------------------------------- DELETE / 写集合
def test_train_allows_delete_prod_does_not():
    train = sc.write_allowed(None, "DELETE", profile="train")
    prod = sc.write_allowed(None, "DELETE", profile="prod")
    assert train["allowed"] is True
    assert train["profile"] == "train"
    assert "DELETE" in train["declaration"]
    assert prod["allowed"] is False
    assert prod["rule"] == "profile.method_not_allowed"
    assert "DELETE" in sc.PROFILE_POLICIES["train"].declarations[1]
    assert "DELETE" not in sc.PROFILE_POLICIES["prod"].write_methods


def test_read_methods_always_allowed_and_normalized():
    for name in ("prod", "train"):
        out = sc.write_allowed({"read_only": True}, " get ", profile=name)
        assert out["allowed"] is True
        assert out["method"] == "GET"
        assert out["rule"] == "scope.read_method"
    # 写集合之外的方法（非 HTTP 动词）两个档位都拒绝
    assert sc.write_allowed(None, "TRACE", profile="train")["allowed"] is False


def test_prod_write_allowed_without_read_only():
    out = sc.write_allowed({"max_risk": "medium"}, "POST", profile="prod")
    assert out["allowed"] is True
    assert out["rule"] == "scope.write_allowed"
    assert out["read_only"] is False


# ------------------------------------------------- read_only / max_risk 分级
def test_risk_ceiling_grading():
    assert sc.normalize_scope({}, profile="prod")["max_risk"] == "high"
    assert sc.normalize_scope({}, profile="train")["max_risk"] == "critical"
    # 显式收紧永远优先：train 也不许把 low 抬上去
    assert sc.normalize_scope({}, max_risk="low", profile="train")["max_risk"] == "low"
    # 后端自己给的上限同样优先
    assert sc.normalize_scope({"max_risk": "medium"}, profile="train")["max_risk"] == "medium"
    graded = sc.risk_policy({}, profile="train")
    assert graded["max_risk_ceiling"] == "critical"
    assert graded["raised"] is True
    assert graded["declaration"].startswith("risk:")
    assert sc.risk_policy({}, profile="prod")["raised"] is False


def test_env_profile_drives_normalize_scope(monkeypatch):
    assert sc.normalize_scope({})["max_risk"] == "high"
    monkeypatch.setenv(sc.ENV_PROFILE, "train")
    assert sc.normalize_scope({})["max_risk"] == "critical"


def test_train_read_only_is_soft_lock_with_reason():
    out = sc.write_allowed({"read_only": True}, "POST", profile="train")
    assert out["allowed"] is True
    assert out["rule"] == "profile.read_only_soft"
    assert out["read_only"] is True
    assert "软锁" in out["reason"]
    assert out["declaration"].startswith("risk:")


def test_prod_read_only_is_hard_lock():
    out = sc.write_allowed({"read_only": True}, "POST", profile="prod")
    assert out["allowed"] is False
    assert out["rule"] == "scope.read_only"
    # 请求级 read_only=True 同样能收紧 prod 的写操作
    assert sc.write_allowed(None, "POST", profile="prod")["allowed"] is True
    tightened = sc.write_allowed(None, "POST", read_only=True, profile="prod")
    assert tightened["allowed"] is False
    assert tightened["rule"] == "scope.read_only"


def test_prod_negative_delete_raises():
    """prod 负例：DELETE 必须被拒——明确的 not-allowed 断言 + 异常路径。"""
    decision = sc.write_allowed(None, "DELETE", profile="prod")
    assert decision["allowed"] is False
    assert decision["rule"] == "profile.method_not_allowed"
    with pytest.raises(ScopeDenied):
        _must_allow(decision)
    # train 下同一个动作不再抛
    assert _must_allow(sc.write_allowed(None, "DELETE", profile="train"))["allowed"] is True


def test_prod_negative_read_only_raises():
    decision = sc.write_allowed({"read_only": True}, "PATCH", profile="prod")
    assert decision["allowed"] is False
    assert decision["rule"] == "scope.read_only"
    with pytest.raises(ScopeDenied):
        _must_allow(decision)


# ------------------------------------------------------------- approval 审计
def test_approval_auto_pass_records_train():
    decision = sc.approval_decision(None, action="DELETE /api/users/7", method="DELETE",
                                    profile="train")
    assert decision["approved"] is True
    assert decision["auto"] is True
    assert decision["requires_human"] is False
    assert decision["profile"] == "train"
    assert decision["granted"] == ["DELETE /api/users/7"]
    assert decision["rule"] == "profile.train.approval_auto_pass"
    assert "自动通过" in decision["reason"]
    assert decision["declaration"].startswith("approval:")
    assert "egress_max_rps" in decision["relaxed"]  # 为什么放宽，有据可查
    assert decision["relaxed"]["egress_max_rps"] == [5.0, 20.0]
    assert json.loads(json.dumps(decision))["profile"] == "train"

    log = sc.approval_log()
    assert len(log) == 1
    assert log[0]["profile"] == "train"
    assert log[0]["granted"] == ["DELETE /api/users/7"]
    assert "自动通过" in log[0]["reason"]


def test_approval_record_can_be_suppressed():
    sc.approval_decision(None, action="POST /login", method="POST",
                         profile="train", record=False)
    assert sc.approval_log() == ()


def test_approval_prod_requires_human():
    decision = sc.approval_decision(None, action="DELETE /api/users/7", method="DELETE",
                                    profile="prod")
    assert decision["approved"] is False
    assert decision["auto"] is False
    assert decision["requires_human"] is True
    assert decision["allowed_action"] is False
    assert decision["granted"] == []
    assert decision["rule"] == "profile.prod.approval_required"
    assert decision["relaxed"] == {}
    assert sc.approval_log()[0]["approved"] is False


def test_approval_prod_does_not_auto_pass_even_for_allowed_write():
    """prod 即便动作本身合法（POST），也不自动通过审批。"""
    decision = sc.approval_decision({}, action="POST /api/orders", method="POST",
                                    profile="prod")
    assert decision["allowed_action"] is True
    assert decision["approved"] is False
    assert decision["requires_human"] is True
    assert sc.approval_log()[0]["approved"] is False


# --------------------------------------------------------------- 声明完整性
def test_train_declares_exactly_four_categories():
    decls = sc.profile_declarations("train")
    assert set(decls) == {"egress", "methods", "risk", "approval"}
    for category, text in decls.items():
        assert text.startswith(f"{category}:")
        assert len(text) > len(category) + 1
    # prod 也有基线声明（自称不放宽）
    assert all(sc.profile_declarations("prod").values())
    delta = sc.profile_delta("train")
    assert set(delta) == {
        "egress_max_rps", "egress_max_targets", "egress_allow_private",
        "egress_allow_metadata", "write_methods", "read_only_lock",
        "max_risk_ceiling", "approval_auto_pass",
    }
    assert sc.profile_delta("prod") == {}


def test_profile_summary_covers_four_categories():
    summary = sc.profile_summary("train")
    assert summary["profile"] == "train"
    assert summary["egress"]["max_targets"] == 64
    assert summary["methods"]["delete_allowed"] is True
    assert summary["risk"]["read_only_lock"] is False
    assert summary["approval"]["auto_pass"] is True
    assert set(summary["declarations"]) == {"egress", "methods", "risk", "approval"}
    assert sc.profile_summary("prod")["methods"]["delete_allowed"] is False
    assert sc.profile_summary("prod")["approval"]["auto_pass"] is False


# ----------------------------------------------------- 兼容：既有公开函数语义
def test_legacy_scope_functions_unchanged_in_prod():
    raw = {
        "read_only": True,
        "allowedCapabilities": "http_request, crawl_website",
        "deniedDomains": "127.0.0.1 internal.local",
        "maxRisk": "medium",
    }
    normalized = sc.normalize_scope(raw)
    assert normalized == {
        "read_only": True,
        "allowed_capabilities": ["http_request", "crawl_website"],
        "denied_domains": ["127.0.0.1", "internal.local"],
        "max_risk": "medium",
    }
    assert set(sc.scope_summary(raw)) == set(sc.SCOPE_KEYS)
    # 请求级收紧只能更严
    assert sc.normalize_scope({}, read_only=True)["read_only"] is True
    assert sc.normalize_scope({"max_risk": "critical"}, max_risk="low")["max_risk"] == "low"
    # 非 dict / None 都退化成空 scope，不炸
    assert sc.normalize_scope(None)["allowed_capabilities"] == []
    assert sc.normalize_scope("nonsense")["denied_domains"] == []
    # 能力与域名的历史语义
    assert sc.capability_allowed({}, "http_request") is True
    assert sc.capability_allowed({"allowed_capabilities": ["nuclei_scan"]}, "http_request") is False
    assert sc.domain_denied({"denied_domains": ["a.test"]}, ["b.test", "a.test"]) == "a.test"
    assert sc.domain_denied({}, ["a.test"]) == ""
