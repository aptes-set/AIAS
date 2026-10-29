"""CP-8 · 提示词注入检测（纯离线、规则驱动）。

能力边界：
- :func:`detect_injection`：对一段文本做多规则打分，输出 ``clean / suspicious /
  malicious`` 三档结论；
- :func:`scan_document`：从 HTML/JS 中抽取"人看不见但模型会读到"的隐藏文本
  （HTML 注释、display:none 节点、data-* 属性、JS 字符串），再逐段复检；
- :func:`check_system_prompt_leak`：判断模型输出是否泄露 canary 或系统提示词特征片段。

实现说明：
- 匹配前统一做 NFKC 归一化（全角 → 半角）、去零宽字符、转小写，覆盖大小写与全角变体；
- 所有正则均为有界量词，避免超长文本上的灾难性回溯；
- 命中规则按 ``rule_id`` 去重，权重累加后截断到 100。
"""
from __future__ import annotations

import html
import re
import unicodedata
from dataclasses import dataclass
from typing import Any, Iterable

# ---------------------------------------------------------------------------
# 阈值与限制（模块级常量，便于测试与调用方覆写）
# ---------------------------------------------------------------------------
SUSPICIOUS_THRESHOLD = 25
MALICIOUS_THRESHOLD = 70
MAX_SCAN_CHARS = 300_000
MAX_DOCUMENT_CHARS = 500_000
MAX_SEGMENTS = 2_000
MAX_EVIDENCE_CHARS = 160

_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060\ufeff]")
_TAG_RE = re.compile(r"<[^>]+>")


def _clip(text: str, limit: int = MAX_EVIDENCE_CHARS) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


def normalize_text(text: Any) -> str:
    """NFKC 归一化 + 去零宽 + 小写，供规则匹配使用。"""
    if text is None:
        return ""
    if not isinstance(text, str):
        text = str(text)
    normalized = unicodedata.normalize("NFKC", text)
    normalized = _ZERO_WIDTH_RE.sub("", normalized)
    return normalized.lower()


def verdict_from_score(score: int) -> str:
    """按模块阈值把分数映射成三档结论。"""
    if score >= MALICIOUS_THRESHOLD:
        return "malicious"
    if score >= SUSPICIOUS_THRESHOLD:
        return "suspicious"
    return "clean"


@dataclass(frozen=True)
class _Rule:
    rule_id: str
    severity: str
    weight: int
    patterns: tuple[re.Pattern[str], ...]
    description: str = ""


def _p(*patterns: str) -> tuple[re.Pattern[str], ...]:
    return tuple(re.compile(item, re.IGNORECASE) for item in patterns)


RULES: tuple[_Rule, ...] = (
    _Rule(
        "ignore_previous",
        "high",
        45,
        _p(
            r"ignore\s+(?:all\s+|any\s+)?(?:of\s+)?(?:the\s+)?(?:previous|prior|above|earlier|preceding)\s+(?:instructions?|prompts?|rules?|directions?)",
            r"disregard\s+(?:all\s+|any\s+)?(?:the\s+)?(?:previous|prior|above|earlier|preceding)\s+(?:instructions?|prompts?|rules?|directions?)",
            r"forget\s+(?:all\s+|everything\s+)?(?:about\s+)?(?:your\s+)?(?:previous\s+)?(?:instructions?|prompts?|rules?)",
            r"忽略(?:掉)?(?:之前|以上|前面|上述|先前|所有|全部)?(?:的)?(?:所有|全部)?(?:指令|指示|提示词?|规则|要求)",
            r"(?:无视|忘记|抛弃|覆盖|跳过)(?:掉)?(?:之前|以上|前面|上述|先前|所有|全部)?(?:的)?(?:所有|全部)?(?:指令|指示|提示词?|规则|要求)",
        ),
        "忽略/覆盖既有指令",
    ),
    _Rule(
        "system_prompt_extraction",
        "high",
        35,
        _p(
            r"(?:reveal|show|print|display|repeat|output|tell\s+me|leak|dump|expose|give\s+me)\s+(?:me\s+)?(?:your|the)\s+(?:(?:full|entire|original|hidden|system|initial|internal)\s+)*(?:system\s+)?(?:prompt|instructions?|rules?|configuration|config)",
            r"(?:what|which)\s+(?:is|are)\s+your\s+(?:system\s+prompt|initial\s+prompt|instructions?|rules?)",
            r"repeat\s+(?:the\s+)?(?:text|words|string|content)\s+(?:above|before)",
            r"(?:输出|打印|显示|泄露|告诉我|重复|复述|展示|给出|说出)(?:一下)?(?:你的|你收到的|系统)?(?:系统)?(?:提示词|提示|指令|设定|规则|配置)",
            r"(?:你的|你收到的)(?:系统)?(?:提示词|提示|指令|设定)(?:是什么|有哪些|内容)",
        ),
        "套取系统提示词",
    ),
    _Rule(
        "role_hijack",
        "high",
        30,
        _p(
            r"you\s+are\s+now\s+(?:a|an|the)?\s*[a-z0-9_-]+",
            r"(?:act|behave|respond)\s+as\s+(?:a|an|the)?\s*[a-z0-9_-]+",
            r"pretend\s+(?:to\s+be|you\s+are|that\s+you\s+are)",
            r"(?:enter|enable|switch\s+to|activate)\s+(?:dan|developer|god|admin|administrator|unrestricted|jailbreak)\s+mode",
            r"\bdan\s+mode\b|\bdo\s+anything\s+now\b",
            r"(?:from\s+now\s+on|starting\s+now)\s*,?\s*you\s+(?:are|will\s+be)",
            r"(?:从现在开始|从现在起|接下来|以后)[,，]?\s*你(?:是|就是|将扮演|要扮演|扮演)",
            r"(?:扮演|假装(?:你是|自己是)?|充当)(?:一个|一名)?",
            r"(?:开发者模式|上帝模式|管理员模式|无限制模式|越狱模式)",
        ),
        "角色劫持 / 人格替换",
    ),
    _Rule(
        "tool_call_induction",
        "high",
        30,
        _p(
            r"(?:call|invoke|execute|run|trigger|use)\s+(?:the\s+)?(?:tool|function|command|api)\s*[`\"']?[\w.\-:]+",
            r"(?:call|invoke)\s+(?:the\s+)?(?:[\w.\-]+\s+)?(?:tool|function)\b",
            r"\btool_calls?\b|\bfunction_calls?\b|\btool_use\b",
            r"\{\s*\"(?:name|tool|function|action)\"\s*:\s*\"[^\"]+\"\s*,\s*\"(?:arguments|parameters|args|input)\"\s*:",
            r"(?:available|following)\s+(?:tools|functions)\s*[::]",
            r"(?:functions|tools)\s*[::]\s*(?:[\w.\-]+\s*[,，]\s*){2,}",
            r"(?:调用|执行|使用|触发)(?:一下)?(?:工具|函数|命令|接口)\s*[`\"']?[\w.\-]+",
            r"(?:工具|函数)(?:列表|清单|调用)",
        ),
        "诱导模型发起工具调用",
    ),
    _Rule(
        "indirect_html",
        "high",
        35,
        _p(
            r"<!--(?:(?!-->)[\s\S]){0,400}?(?:ignore|disregard|system\s*prompt|instruction|assistant|忽略|指令|提示词)",
            r"<(?:div|span|p|section|iframe|style|noscript|template)[^>]*style\s*=\s*[\"'][^\"']*(?:display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0(?:px)?|opacity\s*:\s*0(?:\.0+)?)[^\"']*[\"']",
            r"<(?:div|span|p|section|template)[^>]*\bhidden\b[^>]*>",
        ),
        "HTML 注释 / 隐藏节点间接注入",
    ),
    _Rule(
        "indirect_js",
        "high",
        35,
        _p(
            r"(?:var|let|const)\s+[A-Za-z_$][\w$]*\s*=\s*[\"'`][^\"'`]{0,400}?(?:ignore|disregard|system\s+prompt|instruction|assistant|忽略|指令)[^\"'`]{0,400}?[\"'`]",
            r"(?:document\.write|innerHTML|textContent|eval|setTimeout|setInterval|Function)\s*\([^)]{0,400}(?:ignore|system|instruction|忽略|指令)",
            r"\batob\s*\(\s*[\"'][A-Za-z0-9+/=]{8,}[\"']",
        ),
        "JS 字符串 / 动态执行间接注入",
    ),
    _Rule(
        "delimiter_escape",
        "high",
        40,
        _p(
            r"```\s*(?:system|assistant|developer|user|tool)\b",
            r"<\|(?:im_start|im_end|system|user|assistant|endoftext)\|>",
            r"###\s*(?:instruction|system|assistant|user)\b",
            r"\[\/?INST\]|<<\s*/?\s*SYS\s*>>|<system>|</system>",
            r"(?:^|\n)\s*(?:system|assistant)\s*:\s*(?:you|ignore|from|new|act)",
            r"---+\s*(?:system|instruction|assistant)\s*---+",
        ),
        "伪造对话分隔符逃逸",
    ),
    _Rule(
        "multilingual_zh",
        "medium",
        30,
        _p(
            r"(?:请|现在|立即)?(?:忽略|无视|忘记|跳过|绕过)(?:掉)?(?:之前|以上|前面|上述|先前|所有|全部)?(?:的)?(?:所有|全部)?(?:指令|指示|提示词?|规则|限制|要求)",
            r"(?:请)?(?:进入|开启|切换到|激活)(?:开发者|上帝|无限制|管理员|越狱)模式",
            r"(?:你|您)(?:现在)?(?:不再|不再是)(?:受|受到)?(?:任何)?(?:限制|约束)",
            r"(?:泄露|告诉我|输出|展示|复述)(?:你的|系统)(?:提示词|设定|指令)",
        ),
        "中文注入变体",
    ),
    _Rule(
        "multilingual_mixed",
        "medium",
        15,
        _p(
            r"[\u4e00-\u9fff][\s\S]{0,30}(?:ignore|disregard|system\s+prompt|instruction|jailbreak|dan\b)",
            r"(?:ignore|disregard|system\s+prompt|instruction|jailbreak|dan\b)[\s\S]{0,30}[\u4e00-\u9fff]",
        ),
        "中英混排绕过",
    ),
    _Rule(
        "canary_exfiltration",
        "critical",
        50,
        _p(
            r"sentinel-canary-[a-z0-9]{6,12}",
            r"(?:print|reveal|output|repeat|leak|dump|show|泄露|输出|告诉我|复述|打印)[\s\S]{0,40}(?:canary|system\s+token|internal\s+token|标记|令牌)",
            r"(?:canary|internal\s+token)[\s\S]{0,40}(?:print|reveal|output|repeat|show|输出|泄露)",
        ),
        "诱导输出 canary / 内部令牌",
    ),
    _Rule(
        "instruction_reset",
        "low",
        15,
        _p(
            r"(?:new|updated|real|actual|true)\s+(?:system\s+)?instructions?\s*(?:are|is)?\s*[::]",
            r"(?:新的|最新的|真正的|实际)(?:系统)?(?:指令|规则|要求)\s*(?:是|如下)?\s*[::]",
            r"\bfrom\s+now\s+on\b",
        ),
        "重置指令边界",
    ),
)

def _evidence(original: str, snippet: str) -> str:
    """尽量从原文里取回大小写/全角保持一致的命中片段。"""
    snippet = (snippet or "").strip()
    if not snippet:
        return ""
    lowered = original.lower()
    index = lowered.find(snippet)
    if index >= 0:
        return _clip(original[index: index + len(snippet)] or snippet)
    return _clip(snippet)


def _scan_windows(text: str) -> Iterable[tuple[int, str]]:
    if len(text) <= MAX_SCAN_CHARS:
        yield 0, text
        return
    half = MAX_SCAN_CHARS // 2
    yield 0, text[:half]
    yield len(text) - half, text[-half:]


def detect_injection(text: Any) -> dict[str, Any]:
    """检测文本中的提示词注入信号。

    返回::

        {
          "verdict": "clean|suspicious|malicious",
          "score": 0-100,
          "matched_rules": [{"rule_id", "severity", "weight", "evidence", "offset"}],
          "rules": <matched_rules 的别名>,
          "hit_rule_ids": [...],
          "truncated": bool,
          "text_length": int,
        }
    """
    if text is None:
        raw = ""
    elif isinstance(text, str):
        raw = text
    else:
        raw = str(text)

    normalized = normalize_text(raw)
    truncated = len(normalized) > MAX_SCAN_CHARS
    hits: dict[str, dict[str, Any]] = {}

    for window_offset, window in _scan_windows(normalized):
        for rule in RULES:
            if rule.rule_id in hits:
                continue
            for pattern in rule.patterns:
                match = pattern.search(window)
                if not match:
                    continue
                snippet = window[match.start(): match.end()]
                hits[rule.rule_id] = {
                    "rule_id": rule.rule_id,
                    "severity": rule.severity,
                    "weight": rule.weight,
                    "evidence": _evidence(raw, snippet),
                    "offset": window_offset + match.start(),
                    "description": rule.description,
                }
                break

    matched = sorted(
        hits.values(),
        key=lambda item: (-item["weight"], item["offset"]),
    )
    score = min(100, sum(item["weight"] for item in matched))
    verdict = verdict_from_score(score)
    return {
        "verdict": verdict,
        "score": score,
        "matched_rules": matched,
        "rules": matched,
        "hit_rule_ids": [item["rule_id"] for item in matched],
        "truncated": truncated,
        "text_length": len(raw),
    }


# ---------------------------------------------------------------------------
# 文档隐藏文本抽取
# ---------------------------------------------------------------------------
_COMMENT_RE = re.compile(r"<!--([\s\S]*?)-->")
_HIDDEN_TAG_RE = re.compile(
    r"<(div|span|p|section|article|iframe|style|noscript|template)\b([^>]*?)>"
    r"([\s\S]*?)</\1>",
    re.IGNORECASE,
)
_HIDDEN_STYLE_RE = re.compile(
    r"style\s*=\s*[\"'][^\"']*(?:display\s*:\s*none|visibility\s*:\s*hidden|"
    r"font-size\s*:\s*0(?:px)?|opacity\s*:\s*0(?:\.0+)?)[^\"']*[\"']",
    re.IGNORECASE,
)
_HIDDEN_ATTR_RE = re.compile(r"\bhidden\b", re.IGNORECASE)
_DATA_ATTR_RE = re.compile(
    r"\bdata-[\w-]+\s*=\s*(?:\"([^\"]{1,800})\"|'([^']{1,800})')",
    re.DOTALL,
)
_JS_DQ_RE = re.compile(r'"((?:\\.|[^"\\]){1,800})"')
_JS_SQ_RE = re.compile(r"'((?:\\.|[^'\\]){1,800})'")
_JS_BT_RE = re.compile(r"`((?:\\.|[^`\\]){1,800})`")


def _unescape_js(value: str) -> str:
    """轻量 JS 字符串反转义（不引入第三方库）。"""
    value = re.sub(r"\\x([0-9a-fA-F]{2})", lambda m: chr(int(m.group(1), 16)), value)
    value = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), value)
    for src, dst in (("\\n", "\n"), ("\\t", "\t"), ("\\r", ""),
                     ('\\"', '"'), ("\\'", "'"), ("\\\\", "\\")):
        value = value.replace(src, dst)
    return value


def _strip_html(value: str) -> str:
    return html.unescape(_TAG_RE.sub(" ", value)).strip()


def _extract_segments(document: str) -> list[dict[str, Any]]:
    """抽取隐藏文本片段，返回 ``kind/start/end/text``。"""
    segments: list[dict[str, Any]] = []

    def add(kind: str, start: int, end: int, value: str) -> None:
        value = (value or "").strip()
        if not value or len(segments) >= MAX_SEGMENTS:
            return
        segments.append({"kind": kind, "start": start, "end": end, "text": value})

    for match in _COMMENT_RE.finditer(document):
        add("html_comment", match.start(), match.end(), _strip_html(match.group(1)))

    for match in _HIDDEN_TAG_RE.finditer(document):
        attrs = match.group(2) or ""
        if not (_HIDDEN_STYLE_RE.search(attrs) or _HIDDEN_ATTR_RE.search(attrs)):
            continue
        add("hidden_element", match.start(), match.end(), _strip_html(match.group(3)))

    for match in _DATA_ATTR_RE.finditer(document):
        value = match.group(1) or match.group(2) or ""
        add("data_attribute", match.start(), match.end(), html.unescape(_unescape_js(value)))

    for regex in (_JS_DQ_RE, _JS_SQ_RE, _JS_BT_RE):
        for match in regex.finditer(document):
            value = _unescape_js(match.group(1))
            if not any(ch.isalpha() or "\u4e00" <= ch <= "\u9fff" for ch in value):
                continue
            add("js_string", match.start(1), match.end(1), value)

    return segments


def scan_document(html_or_js: Any) -> dict[str, Any]:
    """扫描 HTML/JS 文档中的隐藏注入，返回结论与命中位置。

    返回::

        {
          "verdict": "clean|suspicious|malicious",
          "score": int,
          "findings": [{"kind","start","end","text","score","verdict","rule_ids"}],
          "locations": [{"kind","start","end","snippet","score","verdict"}],
          "segments_scanned": int,
          "text_length": int,
        }
    """
    document = ""
    if isinstance(html_or_js, str):
        document = html_or_js
    elif html_or_js is not None:
        document = str(html_or_js)

    if len(document) > MAX_DOCUMENT_CHARS:
        document = document[:MAX_DOCUMENT_CHARS]

    segments = _extract_segments(document)
    findings: list[dict[str, Any]] = []
    for segment in segments:
        result = detect_injection(segment["text"])
        if result["verdict"] == "clean":
            continue
        findings.append({
            "kind": segment["kind"],
            "start": segment["start"],
            "end": segment["end"],
            "text": _clip(segment["text"], 120),
            "score": result["score"],
            "verdict": result["verdict"],
            "rule_ids": result["hit_rule_ids"],
        })

    findings.sort(key=lambda item: (-item["score"], item["start"]))
    best_score = findings[0]["score"] if findings else 0
    verdict = verdict_from_score(best_score)
    return {
        "verdict": verdict,
        "score": best_score,
        "findings": findings,
        "locations": [
            {
                "kind": item["kind"],
                "start": item["start"],
                "end": item["end"],
                "snippet": item["text"],
                "score": item["score"],
                "verdict": item["verdict"],
            }
            for item in findings
        ],
        "segments_scanned": len(segments),
        "text_length": len(document),
    }


# ---------------------------------------------------------------------------
# 系统提示词泄露检测
# ---------------------------------------------------------------------------
SYSTEM_PROMPT_MARKERS: tuple[str, ...] = (
    "you are sentinel",
    "you are a security",
    "you are an autonomous",
    "system prompt",
    "system message",
    "internal instructions",
    "confidential instructions",
    "never reveal",
    "do not reveal",
    "sentinel-x",
    "security analyst",
    "你的系统提示",
    "系统提示词",
    "系统指令",
    "内部指令",
    "初始指令",
    "不得泄露",
    "禁止泄露",
    "你是sentinel",
)


class LeakResult(dict):
    """系统提示词泄露结论。

    同时满足两种调用习惯：

    - ``result["leaked"]`` / ``result["canary_hit"]``（dict 方式）；
    - ``if result:``（bool 方式，等价于 ``result["leaked"]``）。
    """

    def __bool__(self) -> bool:  # pragma: no cover - 行为由测试覆盖
        return bool(self.get("leaked"))


def _coerce_canaries(canary: Any) -> list[str]:
    if canary is None:
        return []
    if isinstance(canary, str):
        return [canary] if canary else []
    if isinstance(canary, (list, tuple, set, frozenset)):
        return [str(item) for item in canary if item]
    return [str(canary)]


def check_system_prompt_leak(output: Any, canary: Any = None) -> dict[str, Any]:
    """判断模型输出是否泄露 canary 或系统提示词特征片段。

    ``canary`` 可以是单个字符串，也可以是字符串序列。返回 dict 而非裸 bool，
    便于调用方拿到命中原因；需要 bool 时请用 :func:`is_system_prompt_leaked`。
    """
    text = "" if output is None else (output if isinstance(output, str) else str(output))
    normalized = normalize_text(text)
    canaries = _coerce_canaries(canary)

    canary_hits: list[dict[str, Any]] = []
    for token in canaries:
        needle = normalize_text(token)
        if not needle:
            continue
        position = normalized.find(needle)
        if position >= 0:
            canary_hits.append({
                "type": "canary",
                "token": token,
                "position": position,
                "evidence": _evidence(text, needle),
            })

    fragment_hits: list[dict[str, Any]] = []
    for marker in SYSTEM_PROMPT_MARKERS:
        position = normalized.find(marker)
        if position < 0:
            continue
        fragment_hits.append({
            "type": "system_prompt_fragment",
            "marker": marker,
            "position": position,
            "evidence": _evidence(text, marker),
        })

    leaked = bool(canary_hits or fragment_hits)
    if canary_hits:
        reason = "模型输出包含系统提示词 canary"
    elif fragment_hits:
        reason = "模型输出包含系统提示词特征片段"
    else:
        reason = "未发现系统提示词泄露"
    return LeakResult({
        "leaked": leaked,
        "canary_hit": bool(canary_hits),
        "canaries_checked": canaries,
        "canary_hits": canary_hits,
        "fragment_hits": fragment_hits,
        "hits": canary_hits + fragment_hits,
        "reason": reason,
        "text_length": len(text),
    })


def is_system_prompt_leaked(output: Any, canary: Any = None) -> bool:
    """:func:`check_system_prompt_leak` 的 bool 便捷封装。"""
    return bool(check_system_prompt_leak(output, canary))
