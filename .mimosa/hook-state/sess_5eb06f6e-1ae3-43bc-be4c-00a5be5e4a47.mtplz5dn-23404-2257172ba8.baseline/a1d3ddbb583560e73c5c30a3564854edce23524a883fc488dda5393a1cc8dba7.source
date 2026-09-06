"""规则兜底分析引擎（LLM 不可用或失败时的降级判断）。

基于代码特征正则启发式识别常见业务逻辑漏洞类型，输出与 LLM 相同的
JSON 结构（risk_type / confidence / explanation / fix_suggestion），
保证下游（后端代理、前端展示）在降级场景下契约不变。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

RISK_TYPES = ("idor", "privilege_escalation", "hidden_api", "logic_bypass", "insecure_crypto", "other")

_FIX_SUGGESTIONS: dict[str, str] = {
    "idor": "服务端对每个对象访问强制执行归属校验（当前会话身份 vs 资源所有者），优先使用不可枚举的资源标识（UUIDv4），并在统一网关或服务层封装授权检查。",
    "privilege_escalation": "服务端接口显式声明所需权限并在统一中间件强制校验；使用白名单 DTO 接收参数，禁止客户端提交 role、isAdmin 等敏感字段。",
    "hidden_api": "所有管理/内部接口纳入统一鉴权中间件（deny by default），移除生产包中的调试接口与死代码路径，网关层限制敏感路径前缀仅内网可达。",
    "logic_bypass": "金额、库存、状态机等业务事实以服务端计算与存储为准；关键操作增加服务端幂等键与频率限制，不信任客户端提交的状态字段。",
    "insecure_crypto": "立即轮换已泄露密钥并从源码移除；密钥仅保存在服务端环境变量或密钥管理服务，前端通过自有后端代理访问第三方；启用密钥扫描门禁。",
    "other": "人工复核该代码片段，结合调用链与上下文确认风险，并参考对应安全基线修复。",
}


@dataclass
class RuleMatch:
    risk_type: str
    confidence: float
    explanation: str


def _matched(code: str, ctx: str, pattern: str) -> bool:
    return re.search(pattern, code, re.IGNORECASE) is not None or (
        ctx and re.search(pattern, ctx, re.IGNORECASE) is not None
    )


def _dynamic_confidence(base: float, match_count: int, kb_similarity: float | None) -> float:
    """动态置信度计算（生产化）：
    - 多特征印证加成：独立特征命中数 ≥2 时 +5%；
    - 知识库相似度调权：sim ∈ [0,1] 时乘 (0.75 + 0.5*sim)，使置信度反映知识库语义支持度；
    - 封顶 0.9，保留降级结论与 LLM 结论的区分度。"""
    factor = 1.0
    if match_count >= 2:
        factor += 0.05
    if kb_similarity is not None:
        sim = min(max(kb_similarity, 0.0), 1.0)
        factor *= 0.75 + 0.5 * sim
    return round(min(base * factor, 0.9), 4)


def rule_analyze(code_snippet: str, file_path: str = "", line_number: int | None = None, context: str = "",
                 kb_similarity: float | None = None) -> dict:
    """对 JS 片段执行规则匹配，返回与 LLM 相同结构的结果（含 fallback 标记）。

    动态置信度（生产化调整）：
    - base：各规则的基础置信度；
    - 多特征印证：独立命中特征 ≥2 时小幅加成；
    - 知识库相似度调权：kb_similarity ∈ [0,1] 时按 (0.75 + 0.5 * sim) 缩放，
      使降级结论与知识库语义证据保持一致；无知识库数据时保持 base。
    - 规则引擎最终置信度封顶 0.9（保留与 LLM 结论的区分度）。
    """
    code, ctx = code_snippet or "", context or ""
    matches: list[RuleMatch] = []

    # ---- 硬编码密钥 / 不安全加密 ----
    if _matched(code, ctx, r"(AKIA[0-9A-Z]{16}|sk-[A-Za-z0-9]{20,}|-----BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY-----|api[_-]?key\s*[:=]\s*['\"][A-Za-z0-9_\-]{16,})"):
        matches.append(RuleMatch("insecure_crypto", 0.92,
                                 "代码片段中检测到疑似硬编码密钥（云厂商 AccessKey / API Key / 私钥字面量），前端 JS 中的密钥等同于向所有访问者公开。"))
    elif _matched(code, ctx, r"\b(md5|sha1)\s*\(|Math\.random\(\).*(token|secret|salt)|(password|secret|token)\s*[:=]\s*['\"][^'\"]{8,}['\"]"):
        matches.append(RuleMatch("insecure_crypto", 0.72,
                                 "检测到弱哈希算法（MD5/SHA1）、Math.random 参与凭据生成或明文密码字面量，均不适合用于安全场景。"))

    # ---- IDOR：路径拼接资源 ID 且缺少归属校验 ----
    if _matched(code, ctx, r"(fetch|axios|ajax|request)\s*\(\s*[`'\"]?[^`'\")]*/(api|v\d)/[^`'\")]*(\$\{[^}]*\b(id|uid|userId|orderId|assetId|accountId)\b[^}]*\}|['\"]\s*\+\s*\w*(id|Id|ID))"):
        matches.append(RuleMatch("idor", 0.78,
                                 "前端将可枚举的资源 ID 直接拼接到 API 路径（如 /api/orders/${orderId}），若服务端未校验资源归属，攻击者遍历 ID 即可越权读取或修改他人数据（IDOR）。"))

    # ---- 权限提升 ----
    if _matched(code, ctx, r"(role|isAdmin|is_admin|permission)\s*[:=]\s*['\"]?admin|/admin/|adminOnly|hasRole\(['\"]admin"):
        matches.append(RuleMatch("privilege_escalation", 0.7,
                                 "代码中存在基于前端角色的权限判断或对管理端接口的直接调用；若服务端缺少对应校验，低权限用户可伪造请求实现垂直越权。"))

    # ---- 隐藏 API ----
    if _matched(code, ctx, r"/(internal|debug|private|manage)/|/api/admin"):
        matches.append(RuleMatch("hidden_api", 0.65,
                                 "代码引用了内部/调试/管理类接口路径，此类接口若未纳入服务端统一鉴权，仅靠前端隐藏无法阻止未授权访问。"))

    # ---- 业务逻辑绕过：前端计算敏感值 / 前端限流 ----
    if _matched(code, ctx, r"(price|amount|total|discount|coupon)\s*[:=][^;\n]{0,40}[\+\*]|localStorage\.(get|set)Item\(['\"](paid|verified|claimed|audit)"):
        matches.append(RuleMatch("logic_bypass", 0.7,
                                 "敏感业务数值（价格/折扣/优惠）由前端计算或业务状态（已支付/已审核）由前端本地存储标记，攻击者可通过改包、重放或直接调用 API 绕过限制。"))

    if matches:
        # 取置信度最高的规则作为结论，并按动态因子调权
        best = max(matches, key=lambda m: m.confidence)
        result = {
            "risk_type": best.risk_type,
            "confidence": _dynamic_confidence(best.confidence, len(matches), kb_similarity),
            "explanation": best.explanation,
            "fix_suggestion": _FIX_SUGGESTIONS[best.risk_type],
        }
        if len(matches) > 1:
            others = "、".join(sorted({m.risk_type for m in matches} - {best.risk_type}))
            result["explanation"] += f"（另检测到疑似 {others} 特征，建议综合复核）"
    else:
        result = {
            "risk_type": "other",
            "confidence": _dynamic_confidence(0.3, 0, kb_similarity),
            "explanation": "规则引擎未匹配到已知业务逻辑漏洞特征，需人工结合调用链与上下文复核。",
            "fix_suggestion": _FIX_SUGGESTIONS["other"],
        }

    where = f"（{file_path}:{line_number}）" if file_path and line_number else (f"（{file_path}）" if file_path else "")
    result["explanation"] = f"【规则引擎判断{where}】{result['explanation']}"
    result["model"] = "rule-engine"
    result["fallback"] = True
    return result
