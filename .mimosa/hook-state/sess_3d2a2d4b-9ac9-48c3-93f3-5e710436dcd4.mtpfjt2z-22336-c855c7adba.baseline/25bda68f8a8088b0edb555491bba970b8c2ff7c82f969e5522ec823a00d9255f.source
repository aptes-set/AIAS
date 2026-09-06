"""本地 OpenAI 兼容 Mock 服务（生产化验收辅助，仅用于测试环境）。

模拟 OpenAI 协议的 /v1/chat/completions 与 /v1/embeddings：
- embeddings：基于输入文本的确定性哈希向量（256 维，L2 归一化），
  保证导入与查询向量空间一致，可端到端验证 OpenAI Embeddings 路径；
- chat.completions：按 system 提示词特征返回合规 JSON（分析/审计/规则/归纳等场景），
  用于验证 SDK 调用、JSON 解析、缓存与降级关闭后的完整链路。

用途：OPENAI_API_KEY/OPENAI_BASE_URL 指向本服务即可验证"LLM 已启用"模式，
不依赖外部网络与真实模型（真实模型质量回归需在具备 Key 的环境执行）。
"""
from __future__ import annotations

import hashlib
import json
import re
import time

from fastapi import FastAPI, Request

app = FastAPI(title="OpenAI Mock")

_DIM = 256


def _hash_vec(text: str) -> list[float]:
    digest = hashlib.sha256(text.encode("utf-8")).digest()
    vec = [0.0] * _DIM
    for i, b in enumerate(digest):
        vec[i * _DIM // len(digest)] += b / 255.0
    norm = sum(v * v for v in vec) ** 0.5 or 1.0
    return [v / norm for v in vec]


def _json_content(obj: dict) -> str:
    return json.dumps(obj, ensure_ascii=False)


def _chat_response(content: str, model: str) -> dict:
    return {
        "id": f"mock-{int(time.time() * 1000)}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": model,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 100, "completion_tokens": 100, "total_tokens": 200},
    }


def _build_answer(system: str, user: str) -> str:
    """按场景提示词的唯一标记返回合规 JSON（覆盖全部 AI 接口的模拟应答）。"""
    if "业务逻辑漏洞分析专家" in system:
        return _json_content({
            "risk_type": "idor",
            "confidence": 0.9,
            "explanation": "Mock 审计：接口路径携带可枚举 ID，且 AST 提取确认无归属校验，存在水平越权风险。",
            "fix_suggestion": "服务端校验资源所有者与当前会话一致。",
        })
    if "密码学应用安全审计专家" in system:
        return _json_content({
            "algorithm": "AES",
            "risk_level": "high",
            "explanation": "Mock 审计：密钥硬编码于前端源码，等同于公开。",
            "fix_suggestion": "密钥移至服务端密钥管理服务。",
        })
    if "深度分析" in system:
        return _json_content({
            "principle": "Mock 分析：输入未校验直接进入危险操作，改变预期语义。",
            "trigger_condition": "攻击者可控制目标参数且服务端缺少归属校验时触发。",
            "risk_level": "高危",
            "risk_score": 8,
            "attack_path": "步骤1：定位入口 → 步骤2：构造请求 → 步骤3：越权获取数据",
            "impact_scope": "Mock：影响相关资产上的用户数据。",
            "fix_plan": "1. 参数化改造 2. 归属校验 3. 回归验证",
            "code_fix_suggestion": "Java 使用 PreparedStatement；JS 校验参数类型。",
            "cwe_ref": "CWE-89",
        })
    if "检测规则工程师" in system:
        return _json_content({
            "rule_name": "mock-redis-unauth",
            "rule_type": "regex",
            "rule_content": _json_content({"pattern": "(?i)(-ERR|redis_version)", "flags": "i", "target": "body"}),
            "explanation": "Mock 规则：匹配 Redis 未授权响应特征。",
        })
    if "渗透测试报告撰写专家" in system or "安全运营分析专家" in system:
        return _json_content({
            "batch_summary": "Mock 归纳：本批以注入与越权类漏洞为主，建议优先处理高危条目。",
            "groups": [{"name": "注入类", "count": 10}],
            "key_findings": ["Mock 重点发现：批量注入风险"],
            "recommendations": ["Mock 建议：优先参数化改造"],
        })
    if "越权研判专家" in system:
        return _json_content({
            "risk_type": "unauthorized_access",
            "confidence": 0.85,
            "explanation": "Mock 研判：匿名响应与授权态一致，存在未授权访问。",
        })
    if "安全证据研判专家" in system:
        return _json_content({"score": 0.9, "reasoning": "Mock 融合：多源证据相互印证。"})
    if "检索精排器" in system:
        return _json_content({"order": list(range(10))})
    if "AI 安全助手" in system:
        return "Mock 回答：SQL 注入应使用参数绑定防御（引用知识库：SQL 注入漏洞原理与修复）。"
    # 兜底：返回通用 JSON（response_format 约束下保证可解析）
    return _json_content({"mock": True})


@app.post("/v1/chat/completions")
async def chat_completions(request: Request) -> dict:
    body = await request.json()
    system = next((m.get("content", "") for m in body.get("messages", []) if m.get("role") == "system"), "")
    user = next((m.get("content", "") for m in body.get("messages", []) if m.get("role") == "user"), "")
    # response_format 约束时返回 JSON 字符串
    if body.get("response_format", {}).get("type") == "json_object":
        return _chat_response(_build_answer(system, user), body.get("model", "mock"))
    content = _build_answer(system, user)
    if not content.startswith("{"):
        # 非结构化场景直接返回文本
        return _chat_response(content, body.get("model", "mock"))
    return _chat_response(content, body.get("model", "mock"))


@app.post("/v1/embeddings")
async def embeddings(request: Request) -> dict:
    body = await request.json()
    inputs = body.get("input")
    if isinstance(inputs, str):
        inputs = [inputs]
    data = [{"object": "embedding", "index": i, "embedding": _hash_vec(t)} for i, t in enumerate(inputs)]
    return {"object": "list", "data": data, "model": body.get("model", "mock-embedding")}


@app.get("/health")
def health() -> dict:
    return {"status": "mock-ok"}
