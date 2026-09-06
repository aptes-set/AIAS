"""人工研判信号化服务（模块二）。

将安全研究员的人工研判记录转化为 AI 可学习的结构化训练信号：
- 信号类型抽象（signal_type）
- 攻击模式抽象描述（abstract_pattern）
- 关键指标（key_indicators）
- 可复用的测试模板（test_template）
- 知识库引用（knowledge_refs：CWE + 开发者思维模式）
- 信号质量评分（quality_score，模块五贡献评审复用）

转化以确定性规则为主（可复现、可测试），LLM 可用时对抽象描述做增强润色，
规则结果始终作为兜底，保证信号产出不依赖外部服务。
"""
from __future__ import annotations

import time

from app.concurrency import insight_semaphore
from app.config import settings
from app.llm import llm
from app.metrics import expert_signal
from app.services.dev_mindset import match_patterns

# 允许的漏洞类型与结论枚举（与后端 expert_analysis 表校验保持一致）
VULN_TYPES = {
    "idor", "privilege_escalation", "unauthorized_access", "logic_bypass",
    "injection", "info_disclosure", "insecure_crypto", "insecure_config",
    "data_exposure", "dos", "other",
}
CONCLUSIONS = {"confirmed", "suspected", "false_positive"}

# 漏洞类型 → 攻击模式信号类型
SIGNAL_TYPE_MAP = {
    "idor": "idor_attack_pattern",
    "privilege_escalation": "privilege_escalation_pattern",
    "unauthorized_access": "unauthorized_access_pattern",
    "logic_bypass": "logic_bypass_pattern",
    "injection": "injection_pattern",
    "info_disclosure": "info_disclosure_pattern",
    "insecure_crypto": "insecure_crypto_pattern",
    "insecure_config": "insecure_config_pattern",
    "data_exposure": "data_exposure_pattern",
    "dos": "dos_pattern",
    "other": "generic_pattern",
}

# 漏洞类型 → 知识库引用（CWE）
VULN_CWE_MAP = {
    "idor": ["CWE-639", "CWE-862"],
    "privilege_escalation": ["CWE-269", "CWE-862"],
    "unauthorized_access": ["CWE-306"],
    "logic_bypass": ["CWE-840"],
    "injection": ["CWE-89", "CWE-78"],
    "info_disclosure": ["CWE-200"],
    "insecure_crypto": ["CWE-327"],
    "insecure_config": ["CWE-16"],
    "data_exposure": ["CWE-319"],
    "dos": ["CWE-400"],
    "other": [],
}

# 漏洞类型 → 可复用测试模板
TEST_TEMPLATES = {
    "idor": "登录低权限用户 → 访问资源接口 → 替换资源 ID（相邻值/UUID 变体）→ 对比授权态与匿名态响应是否包含他人数据",
    "privilege_escalation": "登录普通用户 → 携带普通用户会话请求管理接口 → 检查是否返回 200 且内容为真实管理数据",
    "unauthorized_access": "不携带任何会话直接请求敏感接口 → 对比登录态响应 → 判断是否返回相同敏感数据",
    "logic_bypass": "走完正常业务流程并抓包 → 篡改流程状态/金额/步骤参数 → 重放请求 → 检查服务端是否独立校验前置条件",
    "injection": "在可控输入点注入典型 payload（'、;、{{}}、| 等）→ 观察报错/回显/行为差异 → 逐级确认注入面",
    "info_disclosure": "触发异常与遍历常规端点 → 检查响应中的堆栈/注释/内部路径/敏感字段",
    "insecure_crypto": "定位加密调用点 → 检查算法强度/密钥来源/IV 随机性 → 验证可逆性与伪造可行性",
    "insecure_config": "探测默认凭据、监控端点、调试端口与放行清单 → 验证未加固配置的可达性",
    "data_exposure": "扫描日志/响应/存储中的 PII → 检查传输与存储加密策略覆盖范围",
    "dos": "发送超大分页/深度递归/高频请求 → 监控响应时间与服务指标变化",
    "other": "按人工研判的攻击链路复现一次完整攻击 → 记录关键参数与响应差异",
}

# 参数类型 → 关键指标
_PARAM_INDICATORS = {
    "resource_id": "resource_id_in_url",
    "session_credential": "session_credential_replay",
    "business_ref": "business_ref_manipulation",
    "identity_field": "client_controlled_identity",
    "state_field": "client_controlled_state",
}


def _validate_record(record: dict) -> None:
    """校验人工研判记录必要字段，非法输入快速失败。"""
    if not isinstance(record, dict):
        raise ValueError("研判记录必须为 JSON 对象")
    vuln_type = record.get("vuln_type")
    if vuln_type not in VULN_TYPES:
        raise ValueError(f"vuln_type 必须为 {sorted(VULN_TYPES)} 之一")
    if record.get("conclusion") not in CONCLUSIONS:
        raise ValueError(f"conclusion 必须为 {sorted(CONCLUSIONS)} 之一")
    chain = record.get("attack_chain")
    if not isinstance(chain, list) or not chain:
        raise ValueError("attack_chain 不能为空")


def _chain_summary(attack_chain: list) -> str:
    """把步骤化攻击链压缩为一句话动作摘要。"""
    actions = []
    for step in attack_chain[:6]:
        if isinstance(step, dict) and step.get("action"):
            actions.append(str(step["action"])[:60])
        elif isinstance(step, str):
            actions.append(step[:60])
    return " → ".join(actions) if actions else "攻击链缺失"


def _derive_indicators(record: dict) -> list[str]:
    """从关键参数与关键证据推导关键指标。"""
    indicators: list[str] = []
    for param in record.get("key_params") or []:
        if isinstance(param, dict):
            tag = _PARAM_INDICATORS.get(str(param.get("type") or ""))
            if tag and tag not in indicators:
                indicators.append(tag)
            if str(param.get("risk") or "") in ("idor", "越权") and "resource_id_in_url" not in indicators:
                indicators.append("resource_id_in_url")
    vuln_type = record.get("vuln_type")
    if vuln_type in ("idor", "privilege_escalation") and "no_ownership_check" not in indicators:
        indicators.append("no_ownership_check")
    for ev in record.get("key_evidence") or []:
        ev_type = str(ev.get("type") or "") if isinstance(ev, dict) else str(ev)
        if ev_type == "response_diff" and "response_contains_other_user_data" not in indicators:
            indicators.append("response_contains_other_user_data")
        elif ev_type == "status_code_diff" and "status_code_differs_anonymously" not in indicators:
            indicators.append("status_code_differs_anonymously")
    if not indicators:
        indicators.append("manual_expert_confirmed")
    return indicators[:8]


def _abstract_pattern(record: dict) -> str:
    """确定性生成攻击模式抽象描述。"""
    vuln_type = record.get("vuln_type")
    params = [str(p.get("name")) for p in (record.get("key_params") or []) if isinstance(p, dict) and p.get("name")]
    param_part = f"，关键参数为 {'、'.join(params[:4])}" if params else ""
    conclusions = {
        "confirmed": "经人工确认可稳定复现",
        "suspected": "疑似存在，需进一步复核",
        "false_positive": "经人工研判为误报，作为反向样本沉淀",
    }
    tail = conclusions.get(record.get("conclusion", ""), "")
    return f"通过「{_chain_summary(record.get('attack_chain') or [])}」实现 {vuln_type}（{param_part.strip('，')}）{tail}".replace("（）", "")


def _knowledge_refs(record: dict, matched: list[dict]) -> list[str]:
    """组装知识库引用：CWE + 匹配到的开发者思维模式。"""
    refs = list(VULN_CWE_MAP.get(record.get("vuln_type"), []))
    for m in matched:
        name = m.get("pattern_name")
        if name and f"dev_mindset/{name}" not in refs:
            refs.append(f"dev_mindset/{name}")
    return refs[:8]


def score_signal_quality(record: dict) -> float:
    """信号质量评分 [0,1]（模块五贡献评审复用）：
    攻击链深度、关键参数/证据完备性、结论确定性、补充说明共同决定。"""
    score = 0.0
    chain = record.get("attack_chain") or []
    score += min(len(chain), 3) * 0.15           # 攻击链步骤（最多 0.45）
    if record.get("key_params"):
        score += 0.15
    if record.get("key_evidence"):
        score += 0.15
    if record.get("conclusion") == "confirmed":
        score += 0.15
    elif record.get("conclusion") == "suspected":
        score += 0.08
    notes = str(record.get("expert_notes") or "").strip()
    if len(notes) >= 10:
        score += 0.1
    return round(min(score, 1.0), 4)


async def convert_expert_signal(record: dict) -> dict:
    """人工研判记录 → 结构化训练信号主流程。"""
    started = time.monotonic()
    _validate_record(record)
    vuln_type = record.get("vuln_type")

    matched = await match_patterns(_abstract_pattern(record) + " " + str(record.get("expert_notes") or ""), top_k=3)

    abstract = _abstract_pattern(record)
    indicators = _derive_indicators(record)
    template = TEST_TEMPLATES.get(vuln_type, TEST_TEMPLATES["other"])

    # LLM 增强：润色抽象描述与测试模板（失败保留规则结果，fail-open）
    model = "rule-engine"
    if llm.available:
        prompt = (
            "你是安全知识工程师。把人工研判记录转化为可复用的攻击模式训练信号，只输出 JSON："
            '{"abstract_pattern": "一句话通用化攻击模式（脱敏、不出现真实域名/账号）", '
            '"test_template": "步骤化测试模板（用 → 连接）"}'
        )
        user_prompt = (
            f"漏洞类型：{vuln_type}\n攻击链：{_chain_summary(record.get('attack_chain') or [])}\n"
            f"关键参数：{[p.get('name') for p in (record.get('key_params') or []) if isinstance(p, dict)]}\n"
            f"关键证据：{[e.get('type') for e in (record.get('key_evidence') or []) if isinstance(e, dict)]}"
        )
        async with insight_semaphore:
            raw = await llm.chat_json(prompt, user_prompt)
        if raw:
            new_abstract = str(raw.get("abstract_pattern") or "").strip()
            new_template = str(raw.get("test_template") or "").strip()
            if new_abstract:
                abstract = new_abstract[:500]
            if new_template:
                template = new_template[:500]
            model = settings.llm_model

    expert_signal()
    return {
        "signal_type": SIGNAL_TYPE_MAP.get(vuln_type, "generic_pattern"),
        "vuln_type": vuln_type,
        "abstract_pattern": abstract,
        "key_indicators": indicators,
        "test_template": template,
        "knowledge_refs": _knowledge_refs(record, matched),
        "quality_score": score_signal_quality(record),
        "model": model,
        "fallback": model == "rule-engine",
        "elapsed_ms": int((time.monotonic() - started) * 1000),
    }
