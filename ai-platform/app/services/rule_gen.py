"""检测规则辅助编写服务（模块九）。

根据漏洞描述生成扫描规则草案（regex / ast / semantic 三类），
LLM 生成 → 规则校验（regex 类型执行编译验证）→ 降级模板。
rule_content 统一为 JSON 字符串，便于扫描引擎消费：
regex 类：{"pattern": "...", "flags": "i", "target": "body|header|url"}
"""
from __future__ import annotations

import json
import re
import time

from app.concurrency import analyze_semaphore
from app.config import settings
from app.llm import llm

RULE_GENERATION_PROMPT = """你是漏洞检测规则工程师。根据漏洞描述为目标类型编写检测规则草案，只输出 JSON：
{
  "rule_name": "规则名称（英文短横线命名，如 unauthorized-redis-access）",
  "rule_type": "regex|ast|semantic 之一",
  "rule_content": "规则内容：regex 类型必须是 JSON 字符串 {\\"pattern\\": \\"...\\", \\"flags\\": \\"i\\", \\"target\\": \\"body|header|url\\"}；ast/semantic 类型为 JSON 字符串描述匹配结构",
  "explanation": "规则说明（中文：匹配什么、为什么能检测、误报注意事项）"
}
要求：pattern 语法必须是合法正则；避免过度宽泛造成误报。不要输出 JSON 以外内容。"""

RULE_TYPES = ("regex", "ast", "semantic")

# 降级用：常见漏洞描述 → 规则草案模板（pattern 中不含凭据样式的真实值）
_RULE_TEMPLATES: list[tuple[str, str, str]] = [
    (r"redis|6379", "unauthorized-redis-probe", r"(?:-ERR|REDIS\d?|redis_version|\+\s?OK)"),
    (r"未授权|unauthorized|无鉴权", "unauthorized-access-probe", r"(?i)(dashboard|metrics|env|actuator|swagger|druid)"),
    (r"硬编码|密钥|api\s*key|accesskey", "hardcoded-secret-detect", r"(?i)(?:api[_-]?key|access[_-]?key|secret)\s*[:=]\s*['\"][A-Za-z0-9_\-]{16,}['\"]"),
    (r"sql\s*注入|sqli", "sqli-error-based", r"(?i)(?:SQL syntax|ORA-\d{5}|MySQLSyntaxError|unclosed quotation)"),
    (r"路径穿越|任意文件|traversal", "path-traversal-reflection", r"(?i)(?:root:[x*]:0:0:|\.\.[\\/]\.\.[\\/])"),
]


def _fallback_rule(vuln_description: str, target_type: str) -> dict:
    """LLM 不可用时：按关键词匹配规则模板生成草案。"""
    for pattern, name, regex in _RULE_TEMPLATES:
        if re.search(pattern, vuln_description, re.IGNORECASE):
            return {
                "rule_name": name,
                "rule_type": "regex",
                "rule_content": json.dumps(
                    {"pattern": regex, "flags": "i", "target": target_type or "body"},
                    ensure_ascii=False,
                ),
                "explanation": "【规则引擎草案】基于常见漏洞特征的关键词模板，需人工确认后再接入扫描引擎。",
            }
    return {
        "rule_name": "custom-keyword-rule",
        "rule_type": "semantic",
        "rule_content": json.dumps(
            {"description": vuln_description[:200], "target": target_type or "response", "match": "semantic-similarity"},
            ensure_ascii=False,
        ),
        "explanation": "【规则引擎草案】未匹配到已知模板，生成语义类规则占位草案，建议补充特征描述后重新生成。",
    }


def validate_regex(rule_content: str) -> tuple[bool, str]:
    """校验 regex 规则：必须是 JSON 字符串、含 pattern 与 target 字段、pattern 可编译。"""
    try:
        parsed = json.loads(rule_content)
    except (json.JSONDecodeError, TypeError) as exc:
        return False, f"规则无效：{exc}"
    if not isinstance(parsed, dict) or "pattern" not in parsed or "target" not in parsed:
        return False, "规则无效：缺少 pattern 或 target 字段"
    try:
        re.compile(str(parsed["pattern"]))
    except re.error as exc:
        return False, f"正则不可编译：{exc}"
    return True, "正则编译通过"


async def generate_rule(
    vuln_type: str,
    description: str,
    evidence=None,
    context: dict | None = None,
) -> dict:
    """规则生成主入口（模块九契约）。

    服务负责补齐全部响应字段：target_type 等请求辅助信息经 context 透传，
    evidence 为可选的结构化佐证（dict/str），存在时并入 LLM 提示。
    """
    started = time.monotonic()
    context = context or {}
    target_type = str(context.get("target_type") or "")
    result: dict | None = None
    fallback = False

    if llm.available:
        payload = {
            "漏洞描述": description,
            "漏洞类型": vuln_type or "unknown",
            "目标类型": target_type or "未指定（http 响应/JS 代码/配置文件）",
        }
        if evidence:
            payload["佐证材料"] = str(evidence)[:1000]
        async with analyze_semaphore:
            raw = await llm.chat_json(RULE_GENERATION_PROMPT, payload)
        if raw is not None:
            rule_type = str(raw.get("rule_type") or "").strip().lower()
            rule_name = str(raw.get("rule_name") or "").strip()
            rule_content = str(raw.get("rule_content") or "").strip()
            explanation = str(raw.get("explanation") or "").strip()
            if rule_type in RULE_TYPES and rule_name and rule_content and explanation:
                result = {
                    "rule_name": rule_name,
                    "rule_type": rule_type,
                    "rule_content": rule_content,
                    "explanation": explanation,
                }
        if result is None:
            fallback = True
    else:
        fallback = True

    # regex 类型执行编译校验；校验失败（JSON 非法/缺 pattern/target/正则不可编译）即整体降级
    regex_valid = None
    if result is not None and result["rule_type"] == "regex":
        regex_valid, note = validate_regex(result["rule_content"])
        result["explanation"] = f"{result['explanation']}（校验：{note}）"
        if not regex_valid:
            result = None
            fallback = True

    if result is None:
        result = _fallback_rule(description, target_type)
        fallback = True
        if result["rule_type"] == "regex":
            regex_valid, note = validate_regex(result["rule_content"])
            result["explanation"] = f"{result['explanation']}（校验：{note}）"

    payload_out = {
        **result,
        "target_type": target_type,
        "regex_valid": regex_valid,
        "model": settings.llm_model if not fallback else "rule-engine",
        "fallback": fallback,
        "elapsed_ms": int((time.monotonic() - started) * 1000),
    }
    return payload_out
