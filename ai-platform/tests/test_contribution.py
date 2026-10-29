"""模块五：自进化知识库测试（脱敏模块 + ingest-contribution + knowledge-stats）。"""
import uuid

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import contribution as contrib
from app.services.data_anonymizer import (
    anonymize_record,
    anonymize_url,
    anonymize_text,
    check_residual_sensitivity,
    quality_gate,
)

client = TestClient(app)

RAW_RECORD = {
    "contribution_id": "c-20260906-0001",
    "user_id": "hash-uid-88",
    "vuln_type": "idor",
    "target_type": "电商系统",
    "target_url": "https://shop.real-example.cn/api/order/detail?id=123",
    "attack_chain": [
        {"step": 1, "action": "登录用户 张伟（13812341234）", "result": "获取会话"},
        {"step": 2, "action": "访问 https://shop.real-example.cn/api/order/detail?id=123", "result": "返回张伟订单"},
        {"step": 3, "action": "替换 id=124，IP 为 10.0.0.8 的内网出口", "result": "返回李娜（lina@corp.com.cn）的订单"},
    ],
    "key_params": [{"name": "order_id", "type": "resource_id", "risk": "idor"}],
    "success_evidence": "替换 ID 后响应包含其他用户手机号 13987654321",
    "expert_confirmation": True,
}


# ---------------- 脱敏模块 ----------------

def test_anonymize_domain():
    """真实域名替换为占位符。"""
    out = anonymize_url("https://shop.real-example.cn/api/order/detail?id=123")
    assert "real-example.cn" not in out
    assert out.startswith("https://example-target.com/api/order/detail?id=123")


def test_anonymize_pii():
    """手机号/邮箱/身份证被掩码。"""
    out = anonymize_text("张伟 13812341234 邮箱 zhangwei@corp.com.cn 证号 110101199003077758")
    assert "13812341234" not in out
    assert "zhangwei@" not in out
    assert "110101199003077758" not in out
    assert "<PHONE>" in out and "<EMAIL>" in out and "<IDCARD>" in out


def test_anonymize_ip_and_username():
    """IP 与用户名上下文被脱敏。"""
    out = anonymize_text("来源 IP 192.168.1.66，username=laowang，登录账号: admin01")
    assert "192.168.1.66" not in out
    assert "laowang" not in out and "admin01" not in out


def test_anonymize_preserves_attack_pattern():
    """脱敏保留漏洞模式结构：路径/参数/风险关键词不变。"""
    out = anonymize_record(RAW_RECORD)
    assert "/api/order/detail" in str(out["attack_chain"])
    assert out["key_params"][0]["name"] == "order_id"
    assert out["vuln_type"] == "idor"


def test_anonymize_idempotent():
    """重复脱敏不产生二次变化。"""
    once = anonymize_record(RAW_RECORD)
    twice = anonymize_record(once)
    assert twice == once


def test_residual_check_and_quality_gate():
    """复检器能发现未脱敏内容；质量门拒绝敏感残留与缺失字段。"""
    assert "phone" in check_residual_sensitivity("手机号 13812341234 未脱敏")
    ok, reason = quality_gate(anonymize_record(RAW_RECORD))
    assert ok, reason
    ok2, reason2 = quality_gate({"vuln_type": "idor", "attack_chain": []})
    assert not ok2 and "attack_chain" in reason2


# ---------------- ingest-contribution / knowledge-stats ----------------

def test_ingest_valid_contribution():
    """合法脱敏案例入库，写入贡献集合。"""
    resp = client.post("/api/v1/ingest-contribution", json=anonymize_record(RAW_RECORD))
    assert resp.status_code == 200
    data = resp.json()
    assert data["ingested"] is True
    assert data["chunks_written"] >= 1
    assert data["collection"] == contrib.settings.contributions_collection


def test_ingest_rejects_unsanitized():
    """含未脱敏 PII 的案例被质量门拒绝（422）。"""
    dirty = {**RAW_RECORD, "success_evidence": "响应含手机号 13812341234"}
    resp = client.post("/api/v1/ingest-contribution", json=dirty)
    assert resp.status_code == 422
    assert "手机" in resp.json()["detail"] or "phone" in resp.json()["detail"]


def test_ingest_requires_vuln_type():
    """缺少 vuln_type 返回 422（Pydantic 校验）。"""
    record = anonymize_record({k: v for k, v in RAW_RECORD.items() if k != "vuln_type"})
    resp = client.post("/api/v1/ingest-contribution", json=record)
    assert resp.status_code == 422


def test_ingest_stats_reflect_growth():
    """入库后 knowledge-stats 的贡献集合 chunk 数增长（重复内容幂等去重）。"""
    before = client.get("/api/v1/knowledge-stats").json()["collections"]["contributions"]["chunks"]
    client.post("/api/v1/ingest-contribution", json=anonymize_record(RAW_RECORD))
    mid = client.get("/api/v1/knowledge-stats").json()["collections"]["contributions"]["chunks"]
    assert mid >= before
    # 相同内容重复提交：chunk ID 确定性生成，upsert 幂等不增长（去重语义）
    client.post("/api/v1/ingest-contribution", json=anonymize_record(RAW_RECORD))
    mid2 = client.get("/api/v1/knowledge-stats").json()["collections"]["contributions"]["chunks"]
    assert mid2 == mid
    # 不同案例（唯一 contribution_id）入库：chunk 数必须增长
    # 用 uuid 保证重复跑测试时仍能观察到增长（Qdrant 是持久化的，固定 id 会在第二次跑时命中幂等分支）
    new_case = {**anonymize_record(RAW_RECORD),
                "contribution_id": f"c-test-{uuid.uuid4().hex}",
                "success_evidence": "垂直越权：普通用户会话访问 /api/admin/users 返回 200 且含管理数据",
                "vuln_type": "privilege_escalation"}
    resp = client.post("/api/v1/ingest-contribution", json=new_case)
    assert resp.status_code == 200
    after = client.get("/api/v1/knowledge-stats").json()
    assert after["collections"]["contributions"]["chunks"] > mid
    assert "privilege_escalation" in after["covered_vuln_types"]


def test_stats_cover_all_knowledge_domains():
    """统计覆盖三个知识域：主库 / dev_mindset / contributions。"""
    data = client.get("/api/v1/knowledge-stats").json()
    assert set(data["collections"]) == {"knowledge", "dev_mindset", "contributions"}
    assert data["total_chunks"] >= data["collections"]["dev_mindset"]["chunks"]
    # 开发者思维库应已可统计（35 篇文档已就位）
    assert data["collections"]["dev_mindset"]["chunks"] > 0
