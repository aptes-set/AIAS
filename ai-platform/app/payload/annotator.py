"""P4-03 · precondition 五维标注器：规则推断 / 双标注者 / 一致率与覆盖率复算。

定位：这是**标注器**，不是判定器，也不是执行器。

  * 零网络、零 I/O —— 不 import httpx/socket/requests，不读语料文件、不写文件。
    语料由调用方读进来（见 ``scripts/annotate_preconditions.py``），这里只做纯函数：
    同输入同输出，改规则必改数字，改数字必能复算。
  * 五维口径与 ``app.payload.payload_dict.CONTEXT_KEYS`` 逐字对齐：
    ``("sink", "quote", "error_visible", "waf", "bypass_hint")``。第五维
    ``bypass_hint`` 讲的是「这类怎么变形才**有效**」——**是给即兴用的，不是给开脱用的**：
    它记录的是载荷文本里真实留下的变形方向，用来在库查不到命中时按方向即兴变异，
    不是拿来事后解释「为什么没打通」的借口。
  * 三态词表复用的是 P4-04 ``app.labs.lab_verifier.LabState``（success / negative /
    untested，即「已证实 / 已证伪 / 未测」）。每一维都能追问「这条标注凭什么」：
    文本证据 ``payload``、观测 ``context``、冻结映射 ``class`` → 已证实；
    只有类别先验 ``prior`` → 未测；文本与观测打架 ``conflict`` → 已证伪（必须人工复核）。
    把「没标」和「标了但只是猜的」混成一件事，一致率就没有意义了。

为什么要两套算法
----------------
单标注者的一致率是 1.0，那是自欺。这里登记两个**输入与判定都不同**的标注者：

``rule:v1`` —— 盲标（文本优先）
    只允许看 ``class`` + ``payload`` 文本 + 观测语境里那三个**事实维**
    （``quote`` / ``error_visible`` / ``waf``）。``bypass_hint`` 完全从载荷文本的
    变形痕迹推：百分号编码、``\\uXXXX``、``/**/``、``--``、``${IFS}``、大小写反差、
    重复参数。文本里没有痕迹就记传输层最小假设 ``chunked`` 并标 ``untested``——
    **不许拿猜测冒充证据**。

``lexicon:v2`` —— 语境标（观测优先 + 词典加权）
    允许看 ``context.bypass_hint``（这是观测到的变形方向，不是标签答案），再用词典
    对载荷文本加权打分补齐第二、第三个方向；阈值按维分档（``case`` 1.5 起算，
    ``unicode`` 要 2.5），最后按观测在前、文本证据在后合并。它和 ``rule:v1`` 的差别
    不只是权重，而是**信息集**：运输层变形（chunked / hpp）在文本里不留痕，
    盲标者根本看不见，语境标者看得见。两人在这些条目上的分歧正是人工复核清单。

一致率的结论形态
----------------
``agreement()`` 逐维给出 ``agree / total / rate / kappa`` 与 ``mean_jaccard``，
总一致率是真算的（微平均：逐维一致数之和 / 逐维比较数之和），不是把五个 rate
再平均一遍。分维一致率天然分层：``sink`` 走冻结映射、``waf``/``error_visible``/
``quote`` 走观测，两人口径被规范钉死，一致率接近 1.0；``bypass_hint`` 是唯一
有标注自由度的维，一致率必然明显更低——这个分层本身就是结论，也是
``docs/evidence/precondition-spec.md`` 里「人工只复核推断维」的依据。

用法::

    from app.payload.annotator import (
        FIVE_DIMENSIONS, annotate, agreement, coverage, disagreements,
        infer_precondition,
    )

    pre = infer_precondition(corpus_item)        # rule:v1 单条
    a = annotate(items, annotator="rule:v1")     # 盲标
    b = annotate(items, annotator="lexicon:v2")  # 语境标
    report = agreement(a, b)                     # {"per_dimension": {...}, "overall_rate": ...}
    report["per_dimension"]["bypass_hint"]["rate"]
    coverage(items)["dimensions"]["bypass_hint"]["rate"]   # 语料侧覆盖率（bypass_hint 单独一维）
    disagreements(a, b, limit=20)                # 人工核对抽样

边界：本模块**不写** ``docs/evidence/precondition-agreement.json``（那是
``scripts/annotate_preconditions.py`` 的活），也**不签**人工字（P4-03 的人工双标注
由人在 ``docs/MANUAL-SIGNOFF.md`` 里签；本模块产出的是机器可复算的一致率与
待人工确认清单）。
"""
from __future__ import annotations

import re
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any

__all__ = [
    "AGREEMENT_THRESHOLD",
    "ANNOTATORS",
    "AnnotatorError",
    "BASES",
    "CLASS_ALIASES",
    "CLASS_TO_SINK",
    "CONTEXT_UNSET",
    "COVERAGE_THRESHOLD",
    "DEFAULT_ANNOTATOR",
    "FIVE_DIMENSIONS",
    "HINT_PRIORITY",
    "HINT_VOCAB",
    "LABEL_STATES",
    "MARKER_THRESHOLD",
    "QUOTE_VALUES",
    "SINK_VALUES",
    "TRANSPORT_DEFAULT",
    "WAF_UNKNOWN",
    "annotate",
    "agreement",
    "coverage",
    "detect_markers",
    "disagreements",
    "infer_precondition",
    "infer_precondition_lexicon",
    "label_state",
]

# --------------------------------------------------------------------------- 常量
#: 五维标注顺序；与 ``payload_dict.CONTEXT_KEYS`` 逐字相同（顺序即汇报顺序）
FIVE_DIMENSIONS: tuple[str, ...] = ("sink", "quote", "error_visible", "waf", "bypass_hint")

#: ``bypass_hint`` 的取值域：七个真实变形方向（P4-03 §3 原文的闭集）
HINT_VOCAB: tuple[str, ...] = (
    "comment", "case", "encoding", "chunked", "hpp", "whitespace", "unicode",
)

#: 判定顺序：越靠前越「强证据」（编码/转义 > 注释 > 空白 > 大小写 > 参数污染）
HINT_PRIORITY: tuple[str, ...] = (
    "encoding", "unicode", "comment", "whitespace", "case", "hpp", "chunked",
)

#: ``quote`` 的取值域（规范里就四个，不许自造第五个）
QUOTE_VALUES: tuple[str, ...] = ("none", "single", "double", "escaped")

#: 观测维缺失时的占位值（「没标」与「标了 unknown」是两件事）
CONTEXT_UNSET = "unset"

#: WAF 维的未知取值（PROMPT §3：未知填 unknown）
WAF_UNKNOWN = "unknown"

#: 文本无痕迹时的传输层最小假设；同时把该维标成 ``untested``
TRANSPORT_DEFAULT = "chunked"

#: 类别 → sink 的冻结映射（与 ``payload_dict.PAYLOAD_CLASS_NOTES`` 同口径）
CLASS_TO_SINK: dict[str, str] = {
    "sqli": "sql",
    "nosqli": "nosql",
    "xss": "html",
    "cmdi": "exec",
    "lfi": "path",
    "path_traversal": "path",
    "ssrf": "url",
    "xxe": "xml",
    "deserialization": "deserialize",
    "upload": "file",
    "ssti": "template",
    "open_redirect": "redirect",
    "log4j": "log",
    "ldap": "ldap",
    "xpath": "xpath",
    "crlf": "header",
    "graphql": "graphql",
}

#: sink 取值域（由冻结映射派生，不会漂）
SINK_VALUES: tuple[str, ...] = tuple(sorted(set(CLASS_TO_SINK.values())))

#: 类别别名最小副本；与 ``payload_dict.PAYLOAD_CLASS_ALIASES`` 逐项相同（测试钉住）
CLASS_ALIASES: dict[str, str] = {
    "sql_injection": "sqli",
    "nosql": "nosqli",
    "cross_site_scripting": "xss",
    "command_injection": "cmdi",
    "os_command": "cmdi",
    "shell_injection": "cmdi",
    "local_file_inclusion": "lfi",
    "traversal": "path_traversal",
    "directory_traversal": "path_traversal",
    "file_upload": "upload",
    "unrestricted_upload": "upload",
    "template_injection": "ssti",
    "redirect": "open_redirect",
    "log4shell": "log4j",
    "ldap_injection": "ldap",
    "header_injection": "crlf",
}

#: 引号是**语法自带**的类别：xxe / 反序列化的引号不是注入语境，统一记 none
SYNTAX_QUOTE_CLASSES: frozenset[str] = frozenset({"xxe", "deserialization"})

#: 回显型类别：错误信息通常直接回显，是 error_visible 的先验来源
ERROR_PRONE_CLASSES: frozenset[str] = frozenset(
    {"sqli", "nosqli", "xpath", "ldap", "xxe", "ssti"}
)

#: 一致率门槛（规范里写死；低于它就必须人工裁决，不许改门槛）
AGREEMENT_THRESHOLD = 0.85

#: 语料侧覆盖率门槛（与门禁 ``c_P4_03`` 的 95% 同源）
COVERAGE_THRESHOLD = 0.95

#: 标记权重达到多少才算「有证据」；低于它只算弱信号（v2 用分维阈值再收窄）
MARKER_THRESHOLD = 2.0

#: 抽样条目的 payload 预览长度（人工核对要看清变形，不能整份语料灌进证据文件）
PAYLOAD_PREVIEW_LIMIT = 160

#: 标注依据 → P4-04 三态词表（与 ``lab_verifier.LabState`` 的值逐字相同）
LABEL_STATES: dict[str, str] = {
    "payload": "success",    # 已证实：载荷文本里有痕迹
    "context": "success",    # 已证实：有观测
    "class": "success",      # 已证实：走冻结映射/规范闭集
    "prior": "untested",     # 未测：只有先验，没有证据
    "conflict": "negative",  # 已证伪：文本证据与观测打架，需人工裁决
}

#: 合法依据集合（组合用 ``+`` 连接，如 ``context+payload``）
BASES: tuple[str, ...] = tuple(LABEL_STATES)

#: 默认标注者
DEFAULT_ANNOTATOR = "rule:v1"


class AnnotatorError(ValueError):
    """标注器用法错误：非法 dimension / 未知标注者 / 空条目 / 两条标注条目集合不一致。"""


# --------------------------------------------------------------- 基础归一与小工具
def _as_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).decode("utf-8", "replace")
    return str(value)


def _norm(value: Any) -> str:
    return "" if value is None else str(value).strip().lower()


def _preview(value: Any) -> str:
    text = _as_text(value)
    return text if len(text) <= PAYLOAD_PREVIEW_LIMIT else text[:PAYLOAD_PREVIEW_LIMIT] + "…"


def _rate(numerator: int, denominator: int) -> float:
    if denominator <= 0:
        return 0.0
    return round(numerator / denominator, 4)


def _resolve_class(value: Any) -> str:
    """类别归一：别名解析到冻结名；未知类别原样小写返回（不抛，标注要能标坏数据）。"""
    raw = _norm(value)
    return CLASS_ALIASES.get(raw, raw)


def _percent_decode(text: str) -> str:
    """百分号解码（逐字，字节级，UTF-8 容错）。"""
    if "%" not in text:
        return text
    out: list[str] = []
    buf = bytearray()

    def _flush() -> None:
        if buf:
            out.append(buf.decode("utf-8", "replace"))
            del buf[:]

    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch == "%" and i + 2 < n and re.fullmatch(r"[0-9A-Fa-f]{2}", text[i + 1:i + 3]):
            buf.append(int(text[i + 1:i + 3], 16))
            i += 3
            continue
        _flush()
        out.append(ch)
        i += 1
    _flush()
    return "".join(out)


def _unescape(text: str) -> str:
    """``\\uXXXX`` / ``\\xNN`` 反解（越界与代理对保留原样，不编造字符）。"""
    def _u(match: re.Match[str]) -> str:
        code = int(match.group(1), 16)
        if 0xD800 <= code <= 0xDFFF:
            return match.group(0)
        return chr(code)

    text = re.sub(r"\\u([0-9A-Fa-f]{4})", _u, text)
    return re.sub(r"\\x([0-9A-Fa-f]{2})", lambda m: chr(int(m.group(1), 16)), text)


def _decode_all(text: str) -> str:
    return _percent_decode(_unescape(text))


# --------------------------------------------------------------------- 标记探测
_PCT_RE = re.compile(r"%[0-9A-Fa-f]{2}")
_HXESC_RE = re.compile(r"\\x[0-9A-Fa-f]{2}")
_UESC_RE = re.compile(r"\\u[0-9A-Fa-f]{4}")
_BLOCK_COMMENT_RE = re.compile(r"/\*+|\*+/")
_LINE_COMMENT_RE = re.compile(r"--(?=\s|$|-)")
_HASH_COMMENT_RE = re.compile(r"(?:^|[\s;&|])#|#$")
_ESCAPE_TOKEN_RE = re.compile(r"%[0-9A-Fa-f]{2}|\\u[0-9A-Fa-f]{4}|\\x[0-9A-Fa-f]{2}")
_IFS_RE = re.compile(r"\$\{?IFS\}?", re.IGNORECASE)
_RAW_WS_RE = re.compile(r"[\t\n\r]")
_PCT_WS_RE = re.compile(r"%(?:09|0a|0d|20)", re.IGNORECASE)
_PARAM_RE = re.compile(r"(?:^|[?&])([A-Za-z0-9_.\[\]-]{1,32})=")
_BLIND_RE = re.compile(
    r"(?i)(sleep\s*\(|benchmark\s*\(|pg_sleep|waitfor\s+delay|dnslog|oast|interact\.sh)"
)

#: 大小写判据用的关键词（全部大写写法才算「翻过的大小写」）
_UPPER_KEYWORDS: frozenset[str] = frozenset({
    "SELECT", "UNION", "OR", "AND", "SLEEP", "BENCHMARK", "WAITFOR", "EXISTS",
    "CAST", "BETWEEN", "LIKE", "SCRIPT", "ALERT", "JAVASCRIPT", "ONERROR",
    "ONLOAD", "ONMOUSEOVER", "DOCUMENT", "DOCTYPE", "ENTITY", "SYSTEM", "PUBLIC",
    "PASSWD", "SHADOW", "JNDI", "LDAP", "FTP", "GOPHER", "DICT", "STDCLASS",
})
_UPPER_EXTS: frozenset[str] = frozenset({
    "PHP", "PHP3", "PHP4", "PHP5", "PHP7", "PHT", "PHTML", "JSP", "JSPX",
    "ASP", "ASPX", "HTACCESS",
})
_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9_])([A-Z][A-Z0-9_]{1,})(?![A-Za-z0-9_])")
_SCHEME_RE = re.compile(r"\b(HTTPS?)://")
_EXT_RE = re.compile(r"\.([A-Z][A-Z0-9]{1,6})\b")


def _has_lowercase(text: str) -> bool:
    """大小写反差的对照面：**剔掉转义记号之后**还剩小写字母才算。

    只看原串会把 ``\\u0027 OR 8=8`` 里的 ``u``、``%3Cscript`` 里的 ``script`` 误当成
    「载荷自带小写」→ 把模板本来就大写的关键词判成 case 变形，一致率就假了。
    """
    return any(ch.islower() for ch in _ESCAPE_TOKEN_RE.sub("", text))


def _upper_keywords(text: str) -> list[str]:
    """文本里大写写法的关键词（含大写协议、大写扩展名）。"""
    found: list[str] = []
    for match in _TOKEN_RE.finditer(text):
        token = match.group(1)
        if token in _UPPER_KEYWORDS and token not in found:
            found.append(token)
    for match in _SCHEME_RE.finditer(text):
        token = match.group(1) + "://"
        if token not in found:
            found.append(token)
    for match in _EXT_RE.finditer(text):
        token = "." + match.group(1)
        if match.group(1) in _UPPER_EXTS and token not in found:
            found.append(token)
    return found


def _mixed_case_keyword(text: str) -> str:
    """大小写混写的关键词（``SeLeCt`` 这类），返回首个命中。"""
    for token in sorted(_UPPER_KEYWORDS):
        if len(token) < 3:
            continue
        match = re.search(token, text, re.IGNORECASE)
        if match is None:
            continue
        hit = match.group(0)
        if hit != hit.upper() and hit != hit.lower():
            return hit
    return ""


def _dup_param(text: str) -> str:
    """重复参数（HPP 的唯一文本痕迹），返回首个重复名。"""
    names = _PARAM_RE.findall(text)
    for name, count in Counter(names).items():
        if count >= 2:
            return name
    return ""


def _scan_layer(text: str, hits: list[dict[str, Any]], scale: float, layer: str) -> None:
    """把一处文本按七类标记打点；``scale`` 是分层权重（原样 1.0 / 解码后 0.8）。"""
    def add(hint: str, evidence: str, weight: float) -> None:
        hits.append({
            "hint": hint,
            "evidence": f"{layer}:{evidence}",
            "weight": round(weight * scale, 2),
        })

    pct = _PCT_RE.findall(text)
    if pct:
        add("encoding", f"pct:{len(pct)}", 3.5 if len(pct) >= 3 else 3.0)
    hexesc = _HXESC_RE.findall(text)
    if hexesc:
        add("encoding", f"hex-escape:{len(hexesc)}", 1.0 if len(hexesc) == 1 else 2.5)
    if _UESC_RE.search(text):
        add("unicode", f"u-escape:{len(_UESC_RE.findall(text))}", 3.0)
    if _BLOCK_COMMENT_RE.search(text):
        add("comment", "block-comment", 2.5)
        add("whitespace", "block-comment-as-space", 2.0)
    if _LINE_COMMENT_RE.search(text):
        add("comment", "line-comment", 2.5)
    if _HASH_COMMENT_RE.search(text):
        add("comment", "hash-terminator", 2.0)
    if _IFS_RE.search(text):
        add("whitespace", "ifs", 3.0)
    if _RAW_WS_RE.search(text):
        add("whitespace", "raw-ws", 2.0)
    if _PCT_WS_RE.search(text):
        add("whitespace", "pct-ws", 2.0)
    if _has_lowercase(text):
        # 大小写反差：全大写的关键词 + 载荷里还有小写文本，才算「翻过大小写」
        for token in _upper_keywords(text)[:2]:
            add("case", f"upper:{token}", 2.0)
        mixed = _mixed_case_keyword(text)
        if mixed:
            add("case", f"mixed:{mixed}", 1.5)
    dup = _dup_param(text)
    if dup:
        add("hpp", f"dup-param:{dup}", 2.5)


def detect_markers(payload: Any) -> list[dict[str, Any]]:
    """返回载荷里的变形痕迹（hint / evidence / weight）。

    分两层扫：**原样文本**（权重 1.0）与**解码后文本**（权重 0.8）。后者是为了看见
    被编码藏起来的结构（``%2F%2A`` → ``/*``），但不敢给满权重——解码是推断，不是观测。
    """
    text = _as_text(payload)
    hits: list[dict[str, Any]] = []
    if not text:
        return hits
    _scan_layer(text, hits, 1.0, "raw")
    decoded = _decode_all(text)
    if decoded and decoded != text:
        _scan_layer(decoded, hits, 0.8, "decoded")
    return hits


# ------------------------------------------------------------- bypass_hint 选取
def _strong_by_hint(hits: Sequence[Mapping[str, Any]]) -> dict[str, float]:
    """每个 hint 取最大权重（同一维多条证据不叠加）。"""
    best: dict[str, float] = {}
    for hit in hits:
        hint = str(hit.get("hint", ""))
        if hint not in HINT_VOCAB:
            continue
        weight = float(hit.get("weight", 0.0))
        if weight > best.get(hint, 0.0):
            best[hint] = weight
    return best


def _pick_rule(hits: Sequence[Mapping[str, Any]]) -> tuple[list[str], str]:
    """``rule:v1``：阈值 ≥2.0 的强证据，按规范优先级取前两个；没有就记最小假设。"""
    best = _strong_by_hint(hits)
    strong = [hint for hint, weight in best.items() if weight >= MARKER_THRESHOLD]
    strong.sort(key=HINT_PRIORITY.index)
    if not strong:
        return [TRANSPORT_DEFAULT], "prior"
    return strong[:2], "payload"


#: ``lexicon:v2`` 的分维阈值（阈值不同 = 判定策略不同，不是权重换个数值）
_LEXICON_THRESHOLDS: dict[str, float] = {
    "encoding": 1.0,
    "unicode": 2.5,
    "comment": 2.0,
    "whitespace": 1.8,
    "case": 1.5,
    "hpp": 2.2,
    "chunked": 4.0,
}


def _hints_from_observation(value: Any) -> list[str]:
    """把 ``context.bypass_hint``（str 或 list）归一成合法方向序列。"""
    raw: list[Any]
    if isinstance(value, (list, tuple, set, frozenset)):
        raw = list(value)
    elif value is None:
        raw = []
    else:
        raw = [value]
    out: list[str] = []
    for item in raw:
        hint = _norm(item)
        if hint in HINT_VOCAB and hint not in out:
            out.append(hint)
    return out


def _pick_lexicon(
    hits: Sequence[Mapping[str, Any]], ctx: Mapping[str, Any]
) -> tuple[list[str], str]:
    """``lexicon:v2``：观测在前 + 词典加权补充，阈值分档、最多三个方向。"""
    scores: dict[str, float] = {}
    for hit in hits:
        hint = str(hit.get("hint", ""))
        if hint not in HINT_VOCAB:
            continue
        weight = float(hit.get("weight", 0.0))
        if weight < _LEXICON_THRESHOLDS.get(hint, MARKER_THRESHOLD):
            continue
        scores[hint] = min(4.0, scores.get(hint, 0.0) + weight)
    ranked = [
        hint for hint, _score in sorted(
            scores.items(), key=lambda kv: (-kv[1], HINT_PRIORITY.index(kv[0]))
        )
    ]
    observed = _hints_from_observation(ctx.get("bypass_hint"))
    merged: list[str] = []
    for hint in observed + ranked:
        if hint not in merged:
            merged.append(hint)
    if not merged:
        return [TRANSPORT_DEFAULT], "prior"
    if observed and ranked:
        return merged[:3], "context+payload"
    if observed:
        return merged[:3], "context"
    return merged[:3], "payload"


# ------------------------------------------------------------------ 逐维推断规则
def _sink_rule(cls: str) -> tuple[str, str]:
    """sink 走冻结映射（class）；类未知才留给上层读观测。"""
    if cls in CLASS_TO_SINK:
        return CLASS_TO_SINK[cls], "class"
    return CONTEXT_UNSET, "prior"


_SINK_MARKERS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"<!ENTITY|<!DOCTYPE|<\?xml", re.IGNORECASE), "xml"),
    (re.compile(r"(?:^|[;}\s])[OaCs]:\d+:"), "deserialize"),
    (re.compile(r"\{\{|\$\{"), "template"),
    (re.compile(r"^(?:https?://|//)", re.IGNORECASE), "url"),
    (re.compile(r"\.\./|%2e%2e", re.IGNORECASE), "path"),
    (re.compile(r"<[a-z!/]", re.IGNORECASE), "html"),
    (re.compile(r"[;|](?:\s|$)|\$\(|`"), "exec"),
    (re.compile(r"\b(?:OR|UNION|SELECT)\b", re.IGNORECASE), "sql"),
)


def _sink_lexicon(cls: str, payload: str, ctx: Mapping[str, Any]) -> tuple[str, str]:
    """类未知时的兜底：先用载荷形态词典猜 sink，再退观测。"""
    if cls in CLASS_TO_SINK:
        return CLASS_TO_SINK[cls], "class"
    text = _decode_all(payload)
    for pattern, sink in _SINK_MARKERS:
        if pattern.search(text):
            return sink, "payload"
    observed = _norm(ctx.get("sink"))
    if observed and observed != CONTEXT_UNSET:
        return observed, "context"
    return CONTEXT_UNSET, "prior"


def _quote_rule(cls: str, payload: str, ctx: Mapping[str, Any]) -> tuple[str, str]:
    """quote：语法自带引号 → none；``\\'`` → escaped；否则按首个引号定单/双。

    文本里一个引号都没有、但观测说是 single/double 时以观测为准（文本「看不见」不等于
    「不存在」——编码层可能把引号藏了）；文本与观测同时有值且不同 → ``conflict``。
    """
    observed = _norm(ctx.get("quote"))
    if cls in SYNTAX_QUOTE_CLASSES:
        return "none", "class"
    text = _decode_all(payload)
    if re.search(r"\\['\"]", text):
        return "escaped", "payload"
    idx_single = text.find("'")
    idx_double = text.find('"')
    if idx_single < 0 and idx_double < 0:
        if observed in QUOTE_VALUES and observed not in ("none", CONTEXT_UNSET):
            return observed, "context"
        return "none", "prior" if not text else "payload"
    if idx_double < 0 or 0 <= idx_single < idx_double:
        value = "single"
    else:
        value = "double"
    if observed in QUOTE_VALUES and observed not in ("none", value):
        return value, "conflict"
    return value, "payload"


def _error_visible_rule(cls: str, ctx: Mapping[str, Any]) -> tuple[bool, str]:
    """error_visible 是观测事实；没有观测时按类别先验（并标 untested）。"""
    observed = ctx.get("error_visible")
    if isinstance(observed, bool):
        return observed, "context"
    if isinstance(observed, str) and observed.strip().lower() in ("true", "false"):
        return observed.strip().lower() == "true", "context"
    return cls in ERROR_PRONE_CLASSES, "prior"


def _quote_lexicon(cls: str, payload: str, ctx: Mapping[str, Any]) -> tuple[str, str]:
    """``lexicon:v2`` 的 quote：观测优先；文本与观测冲突时取观测，但依据留 ``conflict``。"""
    value, basis = _quote_rule(cls, payload, ctx)
    if cls in SYNTAX_QUOTE_CLASSES:
        return value, basis
    observed = _norm(ctx.get("quote"))
    if basis == "conflict" and observed in QUOTE_VALUES:
        return observed, "conflict"
    if basis == "payload" and observed in QUOTE_VALUES and observed not in ("none", CONTEXT_UNSET):
        return value, "context"
    return value, basis


def _error_visible_lexicon(
    cls: str, payload: str, ctx: Mapping[str, Any]
) -> tuple[bool, str]:
    """v2：没观测时先看是不是盲注形态（盲注不谈回显），再退类别先验。"""
    observed = ctx.get("error_visible")
    if isinstance(observed, bool):
        return observed, "context"
    if isinstance(observed, str) and observed.strip().lower() in ("true", "false"):
        return observed.strip().lower() == "true", "context"
    if _BLIND_RE.search(_as_text(payload)):
        return False, "payload"
    return cls in ERROR_PRONE_CLASSES, "prior"


#: WAF 厂商别名（v2 会把别名归一到与语料相同的写法）
_WAF_ALIASES: dict[str, str] = {
    "f5": "f5_asm",
    "bigip": "f5_asm",
    "big-ip": "f5_asm",
    "cf": "cloudflare",
    "cloudflare_waf": "cloudflare",
    "modsec": "modsecurity",
    "aws": "aws_waf",
    "awswaf": "aws_waf",
}


def _waf_rule(ctx: Mapping[str, Any], *, normalize_aliases: bool = False) -> tuple[str, str]:
    """waf：只有观测能给，文本推不出来；缺失一律 ``unknown``（标 untested）。"""
    observed = _norm(ctx.get("waf"))
    if normalize_aliases:
        observed = _WAF_ALIASES.get(observed, observed)
    if observed and observed != CONTEXT_UNSET:
        return observed, "context"
    return WAF_UNKNOWN, "prior"


# --------------------------------------------------------------- 两个标注者实现
def _infer_rule(item: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, str]]:
    """``rule:v1``（盲标）：文本优先，``bypass_hint`` 不看 ``context.bypass_hint``。"""
    if not isinstance(item, Mapping):
        raise AnnotatorError(f"语料条目必须是 dict，收到 {type(item).__name__}")
    cls = _resolve_class(item.get("class"))
    payload = _as_text(item.get("payload"))
    raw_ctx = item.get("context")
    ctx: Mapping[str, Any] = raw_ctx if isinstance(raw_ctx, Mapping) else {}
    sink, sink_basis = _sink_rule(cls)
    if sink == CONTEXT_UNSET:
        sink, sink_basis = _sink_lexicon(cls, payload, ctx)
    quote, quote_basis = _quote_rule(cls, payload, ctx)
    error_visible, err_basis = _error_visible_rule(cls, ctx)
    waf, waf_basis = _waf_rule(ctx)
    hints, hint_basis = _pick_rule(detect_markers(payload))
    precondition: dict[str, Any] = {
        "sink": sink,
        "quote": quote,
        "error_visible": error_visible,
        "waf": waf,
        "bypass_hint": hints,
    }
    basis = {
        "sink": sink_basis,
        "quote": quote_basis,
        "error_visible": err_basis,
        "waf": waf_basis,
        "bypass_hint": hint_basis,
    }
    return precondition, basis


def _infer_lexicon(item: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, str]]:
    """``lexicon:v2``（语境标）：观测优先 + 词典加权补齐文本方向。"""
    if not isinstance(item, Mapping):
        raise AnnotatorError(f"语料条目必须是 dict，收到 {type(item).__name__}")
    cls = _resolve_class(item.get("class"))
    payload = _as_text(item.get("payload"))
    raw_ctx = item.get("context")
    ctx: Mapping[str, Any] = raw_ctx if isinstance(raw_ctx, Mapping) else {}
    sink, sink_basis = _sink_lexicon(cls, payload, ctx)
    quote, quote_basis = _quote_lexicon(cls, payload, ctx)
    error_visible, err_basis = _error_visible_lexicon(cls, payload, ctx)
    waf, waf_basis = _waf_rule(ctx, normalize_aliases=True)
    hints, hint_basis = _pick_lexicon(detect_markers(payload), ctx)
    precondition: dict[str, Any] = {
        "sink": sink,
        "quote": quote,
        "error_visible": error_visible,
        "waf": waf,
        "bypass_hint": hints,
    }
    basis = {
        "sink": sink_basis,
        "quote": quote_basis,
        "error_visible": err_basis,
        "waf": waf_basis,
        "bypass_hint": hint_basis,
    }
    return precondition, basis


#: 登记表：名字 → 实现（``annotate`` 只认这里登记的策略）
ANNOTATORS: dict[str, Any] = {
    "rule:v1": _infer_rule,
    "lexicon:v2": _infer_lexicon,
}


def infer_precondition(item: Mapping[str, Any]) -> dict[str, Any]:
    """单条规则推断（``rule:v1``）：按 class + payload 文本 + 观测语境推五维。"""
    return _infer_rule(item)[0]


def infer_precondition_lexicon(item: Mapping[str, Any]) -> dict[str, Any]:
    """单条词典推断（``lexicon:v2``）：观测优先，文本词典补齐。"""
    return _infer_lexicon(item)[0]


# ------------------------------------------------------------------ 校验与标注
def _validate_precondition(pre: Mapping[str, Any]) -> None:
    """标注产物自检：五维俱全、取值在闭集内、类型不糊。"""
    missing = [dim for dim in FIVE_DIMENSIONS if dim not in pre]
    if missing:
        raise AnnotatorError(f"标注缺维 {missing}")
    if not isinstance(pre["error_visible"], bool):
        raise AnnotatorError(f"error_visible 必须是 bool，收到 {pre['error_visible']!r}")
    if _norm(pre["quote"]) not in QUOTE_VALUES:
        raise AnnotatorError(f"quote 越界 {pre['quote']!r}；取值域 {QUOTE_VALUES}")
    hints = pre["bypass_hint"]
    if not isinstance(hints, (list, tuple)) or not hints:
        raise AnnotatorError(f"bypass_hint 必须是非空序列，收到 {hints!r}")
    illegal = [hint for hint in hints if _norm(hint) not in HINT_VOCAB]
    if illegal:
        raise AnnotatorError(f"bypass_hint 越界 {illegal}；取值域 {HINT_VOCAB}")
    if not _as_text(pre["sink"]).strip():
        raise AnnotatorError("sink 不得为空")


def _annotator_fn(name: Any) -> Any:
    if not isinstance(name, str) or name not in ANNOTATORS:
        raise AnnotatorError(
            f"未知标注者 {name!r}；已登记 {sorted(ANNOTATORS)}"
        )
    return ANNOTATORS[name]


def annotate(items: Sequence[Mapping[str, Any]], *, annotator: str) -> list[dict[str, Any]]:
    """用指定标注者逐条标注，返回 ``[{id, class, payload, annotator, precondition, basis, states}]``。

    ``annotator`` 必须已登记（``"rule:v1"`` / ``"lexicon:v2"``）；空列表直接报错——
    没有条目就没有一致率，返回 ``[]`` 只会让下游拿到一个假的 0.0。
    """
    fn = _annotator_fn(annotator)
    rows = list(items)
    if not rows:
        raise AnnotatorError("annotate 需要至少一条语料条目（空列表没有一致率可言）")
    out: list[dict[str, Any]] = []
    for index, item in enumerate(rows):
        precondition, basis = fn(item)
        _validate_precondition(precondition)
        out.append({
            "id": _as_text(item.get("id")) or f"#{index}",
            "class": _resolve_class(item.get("class")),
            "payload": _preview(item.get("payload")),
            "annotator": annotator,
            "precondition": dict(precondition),
            "basis": dict(basis),
            "states": {dim: label_state(basis.get(dim, "prior")) for dim in FIVE_DIMENSIONS},
        })
    return out


def label_state(basis: Any) -> str:
    """标注依据 → 三态词表值（``success`` 已证实 / ``negative`` 已证伪 / ``untested`` 未测）。"""
    parts = [part.strip() for part in _as_text(basis).split("+") if part.strip()]
    if "conflict" in parts:
        return LABEL_STATES["conflict"]
    if any(part in ("payload", "context", "class") for part in parts):
        return LABEL_STATES["context"]
    return LABEL_STATES["prior"]


# ----------------------------------------------------------------------- 一致率
def _dimensions(dimensions: Sequence[str] | str | None) -> tuple[str, ...]:
    if dimensions is None:
        return FIVE_DIMENSIONS
    if isinstance(dimensions, str):
        dims: tuple[str, ...] = (dimensions,)
    else:
        dims = tuple(dimensions)
    if not dims:
        raise AnnotatorError("dimensions 不能为空")
    for dim in dims:
        if dim not in FIVE_DIMENSIONS:
            raise AnnotatorError(f"非法 dimension {dim!r}；只允许 {FIVE_DIMENSIONS}")
    return dims


def _label(value: Any, dim: str) -> str:
    """把一维取值归一成「可比较的标签」：bypass_hint 按集合、布尔按 true/false。"""
    if dim == "bypass_hint":
        if isinstance(value, (list, tuple, set, frozenset)):
            hints = sorted({_norm(v) for v in value if _norm(v)})
        elif value is None:
            hints = []
        else:
            hints = [_norm(value)]
        return "|".join(hints) if hints else "∅"
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return CONTEXT_UNSET
    if isinstance(value, str) and value.strip().lower() in ("true", "false"):
        return value.strip().lower()
    return _as_text(value).strip().lower() or CONTEXT_UNSET


def _hint_set(value: Any) -> set[str]:
    if isinstance(value, (list, tuple, set, frozenset)):
        return {_norm(v) for v in value if _norm(v)}
    if value is None:
        return set()
    return {_norm(value)} - {""}


def _jaccard(left: Any, right: Any) -> float:
    a, b = _hint_set(left), _hint_set(right)
    if not a and not b:
        return 1.0
    union = a | b
    return len(a & b) / len(union) if union else 1.0


def _cohen_kappa(pairs: Sequence[tuple[str, str]]) -> float:
    """Cohen's kappa：``(po - pe) / (1 - pe)``；``pe == 1`` 时退化处理。"""
    total = len(pairs)
    if total <= 0:
        return 0.0
    agree = sum(1 for left, right in pairs if left == right)
    po = agree / total
    count_a = Counter(left for left, _ in pairs)
    count_b = Counter(right for _, right in pairs)
    pe = sum(
        (count_a[key] / total) * (count_b[key] / total)
        for key in set(count_a) | set(count_b)
    )
    if pe >= 1.0:
        return 1.0 if po >= 1.0 else 0.0
    return (po - pe) / (1.0 - pe)


def _index_records(records: Sequence[Mapping[str, Any]]) -> dict[str, Mapping[str, Any]]:
    indexed: dict[str, Mapping[str, Any]] = {}
    if not isinstance(records, Sequence):
        raise AnnotatorError("标注结果必须是序列")
    for index, record in enumerate(records):
        if not isinstance(record, Mapping):
            raise AnnotatorError(f"标注记录必须是 dict，收到 {type(record).__name__}")
        precondition = record.get("precondition")
        if not isinstance(precondition, Mapping):
            raise AnnotatorError(f"第 {index} 条标注没有 precondition dict")
        key = _as_text(record.get("id")) or f"#{index}"
        if key in indexed:
            raise AnnotatorError(f"标注记录 id 重复：{key!r}")
        indexed[key] = record
    return indexed


def agreement(
    a: Sequence[Mapping[str, Any]],
    b: Sequence[Mapping[str, Any]],
    *,
    dimensions: Sequence[str] | str | None = None,
) -> dict[str, Any]:
    """两套标注的逐维一致率 + Cohen's kappa + 总一致率（微平均，真算）。

    返回::

        {
          "dimensions": ("sink", ..., "bypass_hint"),
          "items": 1500,
          "per_dimension": {dim: {"agree", "total", "rate", "kappa", ...}},
          "overall_agree": int, "overall_total": int, "overall_rate": float,
          "kappa_mean": float, "threshold": 0.85, "pass": bool,
        }

    ``bypass_hint`` 是集合维：rate 用**完全相等**（集合相等），另给 ``mean_jaccard``
    说明「方向重合度」，别拿 jaccard 冒充一致率。
    """
    dims = _dimensions(dimensions)
    left = _index_records(a)
    right = _index_records(b)
    if not left:
        raise AnnotatorError("agreement 需要至少一条标注（空输入没有一致率）")
    if set(left) != set(right):
        only_left = sorted(set(left) - set(right))[:5]
        only_right = sorted(set(right) - set(left))[:5]
        raise AnnotatorError(
            f"两次标注的条目集合不一致：仅左侧 {only_left}，仅右侧 {only_right}"
        )
    per_dimension: dict[str, dict[str, Any]] = {}
    overall_agree = 0
    overall_total = 0
    kappas: list[float] = []
    for dim in dims:
        pairs = [
            (
                _label(left[key]["precondition"].get(dim), dim),
                _label(right[key]["precondition"].get(dim), dim),
            )
            for key in left
        ]
        agree = sum(1 for one, other in pairs if one == other)
        total = len(pairs)
        kappa = _cohen_kappa(pairs)
        entry: dict[str, Any] = {
            "agree": agree,
            "total": total,
            "rate": _rate(agree, total),
            "kappa": round(kappa, 4),
            "meets_threshold": _rate(agree, total) >= AGREEMENT_THRESHOLD,
        }
        if dim == "bypass_hint":
            jaccards = [
                _jaccard(
                    left[key]["precondition"].get(dim),
                    right[key]["precondition"].get(dim),
                )
                for key in left
            ]
            entry["mean_jaccard"] = round(sum(jaccards) / len(jaccards), 4) if jaccards else 0.0
        per_dimension[dim] = entry
        overall_agree += agree
        overall_total += total
        kappas.append(kappa)
    overall_rate = _rate(overall_agree, overall_total)
    return {
        "dimensions": dims,
        "items": len(left),
        "per_dimension": per_dimension,
        "overall_agree": overall_agree,
        "overall_total": overall_total,
        "overall_rate": overall_rate,
        "kappa_mean": round(sum(kappas) / len(kappas), 4) if kappas else 0.0,
        "threshold": AGREEMENT_THRESHOLD,
        "pass": overall_rate >= AGREEMENT_THRESHOLD,
    }


def disagreements(
    a: Sequence[Mapping[str, Any]],
    b: Sequence[Mapping[str, Any]],
    *,
    dimensions: Sequence[str] | str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """按维抽不一致条目（人工核对清单）：``[{id, class, dimension, a, b, payload}]``。"""
    if not isinstance(limit, int) or isinstance(limit, bool) or limit <= 0:
        raise AnnotatorError(f"limit 必须是正整数，收到 {limit!r}")
    dims = _dimensions(dimensions)
    left = _index_records(a)
    right = _index_records(b)
    if set(left) != set(right):
        raise AnnotatorError("disagreements 要求两次标注覆盖同一批条目")
    out: list[dict[str, Any]] = []
    for dim in dims:
        for key, record in left.items():
            value_a = record["precondition"].get(dim)
            value_b = right[key]["precondition"].get(dim)
            if _label(value_a, dim) == _label(value_b, dim):
                continue
            out.append({
                "id": key,
                "class": _as_text(record.get("class")),
                "dimension": dim,
                "a": value_a,
                "b": value_b,
                "payload": _preview(record.get("payload")),
            })
            if len(out) >= limit:
                return out
    return out


# ----------------------------------------------------------------------- 覆盖率
def _dim_present(precondition: Any, dim: str) -> bool:
    if not isinstance(precondition, Mapping) or dim not in precondition:
        return False
    value = precondition[dim]
    if isinstance(value, bool):
        return True
    if isinstance(value, str):
        text = value.strip()
        return bool(text) and text.lower() != CONTEXT_UNSET
    if isinstance(value, (list, tuple, set, frozenset)):
        return any(_as_text(item).strip() for item in value)
    return value is not None


def coverage(
    items: Sequence[Mapping[str, Any]],
    *,
    dimensions: Sequence[str] | str | None = None,
) -> dict[str, Any]:
    """语料侧五维覆盖率：每维各自 ``present/total/rate``，``bypass_hint`` 单独一维。

    「填了」的判据是**非空**：``waf: "unknown"`` 算填了（未知是合法取值），
    ``bypass_hint: []`` 或字符串 ``"unset"`` 不算。
    """
    dims = _dimensions(dimensions)
    rows = list(items)
    if not rows:
        raise AnnotatorError("coverage 需要至少一条语料条目")
    total = len(rows)
    per_dimension: dict[str, dict[str, Any]] = {}
    for dim in dims:
        present = sum(
            1
            for item in rows
            if isinstance(item, Mapping) and _dim_present(item.get("precondition"), dim)
        )
        per_dimension[dim] = {
            "present": present,
            "total": total,
            "rate": _rate(present, total),
        }
    tagged = sum(
        1
        for item in rows
        if isinstance(item, Mapping)
        and any(_dim_present(item.get("precondition"), dim) for dim in FIVE_DIMENSIONS)
    )
    full = sum(
        1
        for item in rows
        if isinstance(item, Mapping)
        and all(_dim_present(item.get("precondition"), dim) for dim in FIVE_DIMENSIONS)
    )
    overall_rate = _rate(tagged, total)
    return {
        "items": total,
        "dimensions": per_dimension,
        "per_dimension": per_dimension,
        "tagged_any": tagged,
        "overall_rate": overall_rate,
        "all_five": full,
        "all_five_rate": _rate(full, total),
        "threshold": COVERAGE_THRESHOLD,
        "pass": overall_rate >= COVERAGE_THRESHOLD,
    }
