"""五维一体体系集成测试：数据流捕获 → AI 分析 → 专家信号 → 知识库更新。

模拟完整链路（引擎侧数据流捕获结果以内存数据替代，AI 中台真实参与）：
1. 引擎捕获的请求数据流 → extract-keywords 关键词标注；
2. 数据流图 + 关键词 → analyze-dataflow 风险推理；
3. AI 推理建议执行后的人工研判记录 → convert-expert-signal 训练信号；
4. 脱敏后的贡献案例 → ingest-contribution 入库 → knowledge-stats 增长。
"""
import uuid

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import contribution as contrib
from app.services.data_anonymizer import anonymize_record

client = TestClient(app)


@pytest.fixture()
def captured_dataflow():
    """引擎 core/dataflow_capture.py 输出的捕获样例（已脱敏目标域名）。"""
    return [
        {"request_id": "r1", "url": "https://example-target.com/order/list", "method": "GET",
         "response_status": 200, "response_body_sample": "<html>订单列表 10086</html>", "trigger_page": "/home"},
        {"request_id": "r2", "url": "https://example-target.com/api/order/detail?id=10086", "method": "GET",
         "headers": {"Authorization": "Bearer ***"},
         "response_status": 200,
         "response_body_sample": '{"order_id":"10086","user_id":"67890","phone":"13812341234","amount":199.00}',
         "trigger_page": "/order/list"},
        {"request_id": "r3", "url": "https://example-target.com/api/order/pay", "method": "POST",
         "params": {"order_id": "10086", "status": "paid"},
         "response_status": 200, "response_body_sample": '{"code":200}', "trigger_page": "/order/detail"},
    ]


def test_full_five_dimension_chain(captured_dataflow):
    """全链路：捕获 → 关键词 → 数据流推理 → 专家信号 → 知识库入库与统计。"""
    # ---- 1. 关键词提取 ----
    kw_resp = client.post("/api/v1/extract-keywords", json={"requests": captured_dataflow})
    assert kw_resp.status_code == 200
    keywords = kw_resp.json()["keywords"]
    kw_map = {k["name"]: k for k in keywords}
    assert kw_map["id"]["type"] == "resource_id"
    assert kw_map["status"]["type"] == "state_field"

    # ---- 2. 数据流推理 ----
    df_resp = client.post("/api/v1/analyze-dataflow", json={"requests": captured_dataflow, "keywords": keywords})
    assert df_resp.status_code == 200
    findings = df_resp.json()["risk_findings"]
    assert any(f["risk_type"] == "idor" for f in findings), findings
    idor = next(f for f in findings if f["risk_type"] == "idor")
    assert idor["test_suggestion"]

    # ---- 3. 按测试建议执行后的人工研判 → 训练信号 ----
    expert_record = {
        "expert_analysis_id": "ea-it-0001",
        "target_url": "https://example-target.com/api/order/detail?id=10086",
        "vuln_type": "idor",
        "attack_chain": [
            {"step": 1, "action": "登录普通用户 A", "result": "获取会话"},
            {"step": 2, "action": "GET /api/order/detail?id=10086", "result": "返回 A 订单"},
            {"step": 3, "action": "替换 id=10087", "result": "返回用户 B 订单，包含其手机号，越权确认"},
        ],
        "key_params": [{"name": "id", "type": "resource_id", "risk": "idor"}],
        "key_evidence": [{"type": "response_diff", "description": "替换 ID 后响应包含他人手机号"}],
        "conclusion": "confirmed",
        "expert_notes": "与 AI 数据流推理结论一致，服务端缺归属校验。",
    }
    sig_resp = client.post("/api/v1/convert-expert-signal", json=expert_record)
    assert sig_resp.status_code == 200
    signal = sig_resp.json()
    assert signal["signal_type"] == "idor_attack_pattern"
    assert any(r.startswith("dev_mindset/") for r in signal["knowledge_refs"])

    # ---- 4. 知识库更新（贡献入库 → 统计增长）----
    stats_before = client.get("/api/v1/knowledge-stats").json()
    contribution = anonymize_record({
        # uuid 保证重复跑测试时仍能观察到 chunk 增长（Qdrant 持久化，固定 id 第二次会命中幂等）
        "contribution_id": f"contrib-it-{uuid.uuid4().hex}",
        "vuln_type": "idor",
        "target_type": "电商系统",
        "attack_chain": expert_record["attack_chain"],
        "key_params": expert_record["key_params"],
        "success_evidence": "替换订单 ID 后返回他人订单数据（响应差异模式：不同 user_id/phone）",
        "expert_confirmation": True,
        "expert_notes": signal["abstract_pattern"],
    })
    ingest_resp = client.post("/api/v1/ingest-contribution", json=contribution)
    assert ingest_resp.status_code == 200
    assert ingest_resp.json()["ingested"] is True

    stats_after = client.get("/api/v1/knowledge-stats").json()
    assert stats_after["collections"]["contributions"]["chunks"] > stats_before["collections"]["contributions"]["chunks"]
    assert "idor" in stats_after["covered_vuln_types"]
    # 主知识库与思维库均已建索引
    assert stats_after["collections"]["dev_mindset"]["chunks"] > 0
