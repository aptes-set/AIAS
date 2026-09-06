"""心理学研判模型服务（模块四）。

基于成熟心理学理论（大五人格、认知风格、成就动机、时间压力/认知负荷、
自我效能感，理论映射见 knowledge/psychology/）从代码风格推测开发者画像，
预判可能的漏洞类型。原则：先有心理学理论，再分析代码，不做反向捏造。

流程：
1. detect_ai_code：从风格一致性/注释模板化/变量名通用性/错误处理模式/结构规律性
   五个特征维度判断代码是否为 AI 生成；
2. analyze_developer_psychology：剔除 AI 代码后，对人工代码提取心理学信号，
   按理论映射规则计算画像（概率分布）与缺陷预判优先级。

全部映射为确定性规则（可测试、可复核），不依赖 LLM。
"""
from __future__ import annotations

import re
import time
from collections import Counter

from app.metrics import ai_code_detection, psychology_analysis

# ---------------- 通用特征词典 ----------------

# 通用（业务无关）变量名：AI 生成代码的高频命名（精确匹配与 camel/snake 全部件匹配）
GENERIC_NAMES = {
    "data", "result", "res", "temp", "tmp", "item", "items", "list", "arr", "array",
    "obj", "value", "val", "output", "content", "info", "my_list", "result_list",
    "data_list", "temp_data", "foo", "bar", "baz", "name", "options", "config",
    "params", "payload", "callback", "response_data", "user_data", "result_data",
}
# 语言关键字：不计入变量名通用性统计
_LANGUAGE_KEYWORDS = {
    # JavaScript / TypeScript
    "const", "let", "var", "function", "return", "if", "else", "for", "while", "of", "in",
    "new", "class", "extends", "import", "export", "from", "await", "async", "try", "catch",
    "finally", "throw", "typeof", "instanceof", "default", "switch", "case", "break",
    "continue", "this", "super", "static", "true", "false", "null", "undefined", "delete",
    # Python
    "def", "lambda", "pass", "with", "as", "is", "not", "and", "or", "elif", "raise",
    "yield", "global", "nonlocal", "assert", "except", "print", "self", "none", "true_",
    # Java
    "public", "private", "protected", "final", "void", "int", "long", "double", "float",
    "boolean", "string", "list", "arraylist", "map", "hashmap", "system", "out", "println",
    "exception", "override", "implements", "interface", "package", "throws", "catch_",
}
_GENERIC_PARTS = {"data", "result", "res", "temp", "tmp", "item", "items", "list", "arr",
                  "array", "obj", "value", "val", "info", "content", "my", "foo", "bar", "baz"}
# 领域词（示例业务域词根）：出现说明命名与业务相关
GENERIC_COMMENT_PATTERNS = [
    r"^\s*(?:#|//)\s*(?:初始化|定义|获取|设置|遍历|循环|判断|返回|调用|创建|更新|处理)",
    r"^\s*(?:#|//)\s*(?:Initialize|Define|Get|Set|Loop|Iterate|Check|Return|Call|Create|Update|Process)\b",
    r"^\s*(?:#|//)\s*(?:TODO:?\s*)?(?:implement|to be implemented|placeholder|stub)",
]
_DEBUG_RE = re.compile(r"\b(?:console\.log|print\(|System\.out\.println|fmt\.Print|echo )\b")
_TODO_RE = re.compile(r"\b(?:TODO|FIXME|HACK|XXX)\b|临时|先这样|待完善|待优化")
_MAGIC_RE = re.compile(r"[^\w.](\d{2,6})[^\w.]")     # 2~6 位数字字面量（排除 0/1 等常见值）
_DOCSTRING_RE = re.compile(r'("""|\'\'\'|/\*\*|///)')
_CATCH_ALL_RE = re.compile(r"catch\s*\(\s*(?:Exception|Throwable|\w*Error)\s+\w+\s*\)|except\s+Exception|except\s*:|catch\s*\{")
_EMPTY_CATCH_RE = re.compile(r"catch\s*\([^)]*\)\s*\{\s*\}|except[^:]*:\s*(?:pass|\.|\s*$)")
_FUNC_RE = re.compile(r"^\s*(?:public|private|protected|static|async|def|function|export\s+function|final)?\s*[\w<>\[\]]+\s+(\w+)\s*\(", re.M)
_IDENT_RE = re.compile(r"\b[a-zA-Z_][a-zA-Z0-9_]{1,32}\b")
_DOMAIN_HINTS = [
    "order", "pay", "user", "goods", "product", "sku", "cart", "coupon", "stock",
    "refund", "wallet", "bill", "merchant", "role", "auth", "audit", "member",
    "订单", "支付", "库存", "优惠", "退款", "钱包", "结算",
]


def _lines(code: str) -> list[str]:
    return [ln for ln in code.splitlines()]


def _comment_ratio(lines: list[str]) -> float:
    comment = sum(1 for ln in lines if ln.strip().startswith(("#", "//", "*", "/*")))
    return comment / max(len(lines), 1)


def _identifiers(code: str) -> list[str]:
    return [i for i in _IDENT_RE.findall(code) if len(i) > 1]


# ---------------- 模块四 4.2：AI 代码检测 ----------------

def _split_identifier(name: str) -> list[str]:
    """camelCase / snake_case / kebab 拆分为小写部件。"""
    parts = re.split(r"[_\-\s]+|(?<=[a-z0-9])(?=[A-Z])", name)
    return [p.lower() for p in parts if p]


def _is_generic_identifier(name: str) -> bool:
    """判定标识符是否为"通用命名"：精确命中通用词、单字母、或全部部件均为通用部件。"""
    low = name.lower()
    if low in GENERIC_NAMES or len(low) <= 2:
        return True
    parts = _split_identifier(name)
    return bool(parts) and all(p in _GENERIC_PARTS for p in parts)


def _signal_style_consistency(lines: list[str]) -> float:
    """风格一致性：相邻非空行缩进步长的离散度小（AI 用统一层级）→ AI 特征。

    人工代码缩进跳变幅度杂乱（2/4/6/8 混用），AI 生成代码的缩进步长
    集中在 {0, ±unit}，离散度显著更低。
    """
    indents = [len(ln) - len(ln.lstrip(" \t")) for ln in lines if ln.strip()]
    if len(indents) < 6:
        return 0.3
    deltas = [abs(b - a) for a, b in zip(indents, indents[1:])]
    magnitudes = sorted(set(deltas))
    # 离散度 = 非零不同步长档位数（0 与 ±unit 之外每多一档扣分）
    nonzero = [m for m in magnitudes if m > 0]
    diversity = len(nonzero)
    uniform_unit = max(1, min(nonzero)) if nonzero else 4
    consistent = sum(1 for d in deltas if d % uniform_unit == 0) / len(deltas)
    score = max(0.0, 1.0 - (diversity - 1) * 0.25) * 0.6 + consistent * 0.4
    return round(min(score, 1.0), 4)


def _signal_comment_templating(lines: list[str], code: str) -> float:
    """注释模板化：注释完整但通用（套话/每函数都有模板 docstring）→ AI 特征。"""
    ratio = _comment_ratio(lines)
    generic_hits = sum(1 for ln in lines for pat in GENERIC_COMMENT_PATTERNS if re.match(pat, ln, re.I))
    generic_norm = min(generic_hits / max(len(lines) / 10, 1), 1.0)
    docstring_uniform = min(len(_DOCSTRING_RE.findall(code)) / max(code.count("def ") + code.count("function ") + code.count("public "), 1) * 0.5, 1.0)
    return round(min(ratio * 1.2 * 0.4 + generic_norm * 0.4 + docstring_uniform * 0.2, 1.0), 4)


def _signal_generic_names(code: str) -> float:
    """变量名通用性：通用名占比高、业务域词缺失 → AI 特征。

    仅统计真实标识符（剔除语言关键字），通用判定为"精确命中通用词 /
    单字母 / camel-snake 全部件通用"。
    """
    idents = [i for i in _identifiers(code) if i.lower() not in _LANGUAGE_KEYWORDS]
    if not idents:
        return 0.3
    generic = sum(1 for i in idents if _is_generic_identifier(i))
    generic_ratio = generic / len(idents)
    unique_idents = set(i.lower() for i in idents)
    domain_hits = sum(1 for i in unique_idents if any(h in i for h in _DOMAIN_HINTS))
    domain_absence = max(0.0, 1.0 - min(domain_hits, 4) / 4)
    return round(min(generic_ratio * 1.2 * 0.6 + domain_absence * 0.4, 1.0), 4)


def _signal_error_handling(code: str) -> float:
    """错误处理模式：通用异常捕获 + 空捕获 + 通用错误文案 → AI 特征。"""
    catch_all = len(_CATCH_ALL_RE.findall(code))
    empty_catch = len(_EMPTY_CATCH_RE.findall(code))
    generic_msg = len(re.findall(r"(?:发生错误|出错了|failed|error occurred|操作失败|unknown error)", code, re.I))
    total = catch_all + empty_catch + generic_msg
    if total == 0:
        return 0.2
    return round(min(total / 6.0, 1.0), 4)


def _signal_structure_regularity(lines: list[str]) -> float:
    """结构规律性：空行间隔均匀、函数长度整齐 → AI 特征。"""
    blank_positions = [i for i, ln in enumerate(lines) if not ln.strip()]
    if len(blank_positions) < 3:
        return 0.3
    gaps = [b - a for a, b in zip(blank_positions, blank_positions[1:])]
    if not gaps:
        return 0.3
    mean = sum(gaps) / len(gaps)
    var = sum((g - mean) ** 2 for g in gaps) / len(gaps)
    regularity = max(0.0, 1.0 - var / max(mean, 1))
    return round(min(regularity, 1.0), 4)


# 五特征加权（注释模板化与命名通用性区分度最高，权重最大）；
# 阈值 0.45 在标注校准集（AI 样本最低 0.53 / 人工样本最高 0.32）上留有裕量
_AI_SIGNAL_WEIGHTS = {
    "style_consistency": 0.2,
    "comment_templating": 0.3,
    "generic_variable_names": 0.35,
    "error_handling_pattern": 0.1,
    "structure_regularity": 0.05,
}
AI_GENERATION_THRESHOLD = 0.45


def detect_ai_code(code_snippet: str) -> dict:
    """AI 代码检测（确定性五特征加权）。"""
    started = time.monotonic()
    code = code_snippet or ""
    lines = _lines(code)
    if not any(ln.strip() for ln in lines):
        raise ValueError("代码片段不能为空")
    evidence = [
        {"signal": "style_consistency", "score": _signal_style_consistency(lines)},
        {"signal": "comment_templating", "score": _signal_comment_templating(lines, code)},
        {"signal": "generic_variable_names", "score": _signal_generic_names(code)},
        {"signal": "error_handling_pattern", "score": _signal_error_handling(code)},
        {"signal": "structure_regularity", "score": _signal_structure_regularity(lines)},
    ]
    confidence = round(sum(e["score"] * _AI_SIGNAL_WEIGHTS[e["signal"]] for e in evidence), 4)
    ai_code_detection()
    return {
        "is_ai_generated": confidence >= AI_GENERATION_THRESHOLD,
        "confidence": confidence,
        "evidence": evidence,
        "threshold": AI_GENERATION_THRESHOLD,
        "elapsed_ms": int((time.monotonic() - started) * 1000),
    }


# ---------------- 模块四 4.3：心理学画像 ----------------

def _extract_signals(code: str) -> dict:
    """从单个人工代码片段提取心理学原始信号。"""
    lines = _lines(code)
    loc = max(sum(1 for ln in lines if ln.strip()), 1)
    funcs = _FUNC_RE.findall(code)
    max_nesting = 0
    for ln in lines:
        if not ln.strip():
            continue
        indent = (len(ln) - len(ln.lstrip())) // 2 or (len(ln) - len(ln.lstrip())) // 4
        max_nesting = max(max_nesting, indent)
    # 重复行率（token 级粗略重复）
    stripped = [ln.strip() for ln in lines if len(ln.strip()) > 12]
    dup_ratio = (len(stripped) - len(set(stripped))) / max(len(stripped), 1)
    # 身份标识：长且带业务含义的命名占比
    idents = [i for i in _identifiers(code) if len(i) > 3]
    domain_named = sum(1 for i in idents if any(h in i.lower() for h in _DOMAIN_HINTS))
    return {
        "loc": loc,
        "func_count": len(funcs),
        "comment_density": _comment_ratio(lines),
        "todo_density": len(_TODO_RE.findall(code)) / loc,
        "magic_density": len(_MAGIC_RE.findall(code)) / loc,
        "debug_residue": len(_DEBUG_RE.findall(code)) / loc,
        "max_nesting": min(max_nesting, 8),
        "dup_ratio": dup_ratio,
        "catch_all": len(_CATCH_ALL_RE.findall(code)),
        "empty_catch": len(_EMPTY_CATCH_RE.findall(code)),
        "domain_naming": domain_named / max(len(idents), 1),
        "global_state": len(re.findall(r"\b(?:global|static)\s+\w+", code)) / loc,
        "validation": len(re.findall(r"(?:if\s+\w+\s*(?:is|==|!=)?\s*(?:None|null|undefined)|null!?\s*=|isEmpty|StringUtils\.is|checkArgument)", code)) / loc,
        "crypto_misuse": len(re.findall(r"(?:ECB|\"AES\"|MD5|SHA1|setIV\(\s*[\"'][0-9a-fA-F]{16})", code)) / max(loc, 1),
    }


def _mean(values: list[float], default: float = 0.0) -> float:
    return sum(values) / len(values) if values else default


def _clamp01(v: float) -> float:
    return round(min(max(v, 0.0), 1.0), 4)


def analyze_developer_psychology(code_snippets: list[str], repo_metadata: dict | None = None) -> dict:
    """心理学画像主流程：剔除 AI 代码 → 提取信号 → 理论映射 → 缺陷预判。"""
    started = time.monotonic()
    repo_metadata = repo_metadata or {}
    ai_ratio_hits = 0
    human_signals: list[dict] = []
    for snippet in (code_snippets or [])[:50]:
        if not str(snippet).strip():
            continue
        if detect_ai_code(str(snippet))["is_ai_generated"]:
            ai_ratio_hits += 1
            continue
        human_signals.append(_extract_signals(str(snippet)))

    human_count = len(human_signals)
    total_count = ai_ratio_hits + human_count
    if total_count == 0:
        raise ValueError("至少提供一段非空代码片段")
    ai_code_ratio = round(ai_ratio_hits / total_count, 4)

    comment_density = _mean([s["comment_density"] for s in human_signals], 0.0)
    todo_density = _mean([s["todo_density"] for s in human_signals], 0.0)
    magic_density = _mean([s["magic_density"] for s in human_signals], 0.0)
    debug_residue = _mean([s["debug_residue"] for s in human_signals], 0.0)
    max_nesting = _mean([s["max_nesting"] for s in human_signals], 2.0)
    dup_ratio = _mean([s["dup_ratio"] for s in human_signals], 0.0)
    catch_all = _mean([s["catch_all"] for s in human_signals], 0.0)
    empty_catch = _mean([s["empty_catch"] for s in human_signals], 0.0)
    domain_naming = _mean([s["domain_naming"] for s in human_signals], 0.3)
    global_state = _mean([s["global_state"] for s in human_signals], 0.0)
    validation = _mean([s["validation"] for s in human_signals], 0.0)
    crypto_misuse = _mean([s["crypto_misuse"] for s in human_signals], 0.0)

    # repo 元数据信号（缺失按中性处理）
    test_ratio = float(repo_metadata.get("test_ratio") or 0.0)
    hotfix_ratio = float(repo_metadata.get("hotfix_ratio") or 0.0)
    commit_stability = float(repo_metadata.get("commit_stability") or 0.5)

    # ---- 大五人格（big_five_personality.md 映射规则）----
    conscientiousness = _clamp01(
        0.3 * min(comment_density / 0.2, 1.0) + 0.25 * min((catch_all + validation) / 4, 1.0)
        + 0.2 * min(validation / 3, 1.0) + 0.15 * (1.0 - dup_ratio) + 0.1 * min(test_ratio, 1.0)
    )
    openness = _clamp01(0.35 + 0.3 * min(max_nesting / 6, 1.0) + 0.2 * domain_naming + 0.15 * min(comment_density / 0.15, 1.0))
    neuroticism = _clamp01(0.35 + 0.35 * min((catch_all + empty_catch) / 5, 1.0) + 0.3 * min(todo_density / 0.05, 1.0))
    agreeableness = _clamp01(0.4 + 0.3 * domain_naming + 0.3 * min(comment_density / 0.2, 1.0))
    # 外向性为弱推断：以风格一致性基线 0.5 为中心小幅偏移
    extraversion = _clamp01(0.5 + 0.2 * (commit_stability - 0.5))
    # ---- 认知风格（cognitive_style.md）----
    field_dependence = _clamp01(0.35 * min(max_nesting / 6, 1.0) + 0.3 * min(global_state / 0.05, 1.0) + 0.2 * dup_ratio + 0.15 * 0.5)
    impulsivity = _clamp01(0.3 * min(todo_density / 0.05, 1.0) + 0.25 * min(magic_density / 0.05, 1.0)
                           + 0.25 * min(debug_residue / 0.02, 1.0) + 0.2 * (1.0 - min(validation / 3, 1.0)))
    # ---- 成就动机（achievement_motivation.md）----
    need_for_achievement = _clamp01(0.3 * min(max_nesting / 6, 1.0) + 0.3 * min(comment_density / 0.15, 1.0) + 0.4 * min(max_nesting / 5, 1.0) if max_nesting else 0.4)
    fear_of_failure = _clamp01(0.4 * min(catch_all / 4, 1.0) + 0.3 * min(empty_catch / 2, 1.0) + 0.3 * min(todo_density / 0.04, 1.0))
    # ---- 时间压力（time_pressure_cognitive_load.md：≥2 类信号命中才输出非基线值）----
    pressure_signals = sum(1 for v in (todo_density > 0.01, dup_ratio > 0.08, test_ratio < 0.1, hotfix_ratio > 0.2) if v)
    time_pressure = _clamp01(0.3 * min(todo_density / 0.05, 1.0) + 0.25 * dup_ratio + 0.2 * (1.0 - min(test_ratio, 1.0)) + 0.15 * hotfix_ratio + 0.1 * (1.0 - commit_stability)) if pressure_signals >= 2 else 0.3
    # ---- 自我效能感（self_efficacy.md）----
    self_efficacy = _clamp01(0.35 * min(max_nesting / 5, 1.0) + 0.25 * min((catch_all - empty_catch) / 3, 1.0) * (catch_all > 0) + 0.2 * min(test_ratio, 1.0) + 0.2 * (1.0 - min(crypto_misuse * 20, 1.0)))

    developer_profile = {
        "big_five": {
            "conscientiousness": conscientiousness,
            "openness": openness,
            "neuroticism": neuroticism,
            "agreeableness": agreeableness,
            "extraversion": extraversion,
        },
        "cognitive_style": {
            "field_dependence": field_dependence,
            "impulsivity": impulsivity,
        },
        "achievement_motivation": {
            "need_for_achievement": need_for_achievement,
            "fear_of_failure": fear_of_failure,
        },
        "time_pressure_estimate": time_pressure,
        "self_efficacy": self_efficacy,
    }

    # ---- 缺陷预判（理论文档"人格维度 → 缺陷类型关联"映射）----
    priorities: list[dict] = []
    if conscientiousness < 0.45 or time_pressure > 0.55:
        # time_pressure_cognitive_load.md：低尽责性 + 高时间压力组合进入最高档（0.75+）
        base = 0.75 if (conscientiousness < 0.45 and time_pressure > 0.55) else 0.35
        prob = _clamp01(base + 0.15 * max(0.0, 0.45 - conscientiousness) + 0.1 * time_pressure)
        priorities.append({"type": "idor", "probability": prob,
                           "reason": f"低尽责性（{conscientiousness}）+ 高时间压力（{time_pressure}）→ 权限校验后置与资源归属校验缺失"})
    if impulsivity > 0.55:
        priorities.append({"type": "injection", "probability": _clamp01(0.3 + 0.3 * impulsivity),
                           "reason": f"高冲动性（{impulsivity}）→ 输入验证遗漏与注入类缺陷高发"})
    if openness > 0.65:
        priorities.append({"type": "logic_bypass", "probability": _clamp01(0.3 + 0.25 * openness),
                           "reason": f"高开放性（{openness}）→ 偏好多模块复杂交互，状态流转路径多、易出现校验盲区"})
    if field_dependence > 0.6:
        priorities.append({"type": "logic_bypass", "probability": _clamp01(0.3 + 0.25 * field_dependence),
                           "reason": f"高场依存（{field_dependence}）→ 依赖上下文就地修改，多步流程状态易被篡改"})
    if crypto_misuse > 0.001 or self_efficacy < 0.4:
        priorities.append({"type": "insecure_crypto", "probability": _clamp01(0.35 + (0.4 - self_efficacy) + min(crypto_misuse * 10, 0.2)),
                           "reason": f"低自我效能感（{self_efficacy}）→ 加密/会话机制被错误使用（ECB/固定 IV/弱哈希）"})
    if neuroticism > 0.6 or catch_all > 2:
        priorities.append({"type": "info_disclosure", "probability": _clamp01(0.3 + 0.2 * neuroticism),
                           "reason": f"高神经质（{neuroticism}）与宽泛异常捕获 → 错误信息过度暴露"})
    if empty_catch > 0:
        priorities.append({"type": "unauthorized_access", "probability": _clamp01(0.35 + 0.15 * empty_catch),
                           "reason": "空捕获吞掉鉴权异常 → 降级路径可能绕过访问控制"})
    priorities.sort(key=lambda p: p["probability"], reverse=True)
    priorities = priorities[:5]

    # ---- 测试建议（由预判优先级驱动）----
    recommendation_map = {
        "idor": "优先测试订单/支付/用户资料相关接口的资源归属校验（水平越权）",
        "injection": "对全部用户可控输入点执行注入用例（SQL/命令/模板）",
        "logic_bypass": "关注多模块间数据传递与多步流程的边界条件，验证服务端状态机",
        "insecure_crypto": "对加密调用点执行密码学审计（算法强度/密钥来源/IV 随机性）",
        "info_disclosure": "触发异常路径检查错误响应的脱敏程度",
        "unauthorized_access": "用匿名会话遍历敏感接口，验证访问控制完整性",
    }
    test_recommendations = [recommendation_map[p["type"]] for p in priorities[:3]]
    if time_pressure > 0.55 and "idor" not in [p["type"] for p in priorities]:
        test_recommendations.insert(0, recommendation_map["idor"])

    # ---- 画像置信度（证据量饱和 × 信号覆盖）----
    volume_saturation = 0.5 if human_signals and human_signals[0]["loc"] * human_count <= 200 else (0.75 if human_signals and human_signals[0]["loc"] * human_count <= 800 else 0.9)
    profile_confidence = _clamp01(volume_saturation * (0.6 + 0.4 * min(human_count / 3, 1.0)))

    psychology_analysis()
    return {
        "ai_code_ratio": ai_code_ratio,
        "analyzed_snippets": total_count,
        "human_snippets": human_count,
        "developer_profile": developer_profile,
        "profile_confidence": profile_confidence,
        "predicted_vuln_priorities": priorities,
        "test_recommendations": test_recommendations[:4],
        "model": "psychology-rule-engine",
        "fallback": False,
        "elapsed_ms": int((time.monotonic() - started) * 1000),
    }
