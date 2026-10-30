"""解析：HTML / 纯文本 → 可引用的正文。

不引入 readability 依赖（体积大、行为不稳定），用规则做"够用的抽取"：
- 去掉 script/style/nav/footer 等噪音块；
- 标题取 <title> 或第一个 <h1>；
- 正文按块合并、压缩空白。
"""
from __future__ import annotations

import html
import re
from dataclasses import dataclass

_NOISE_BLOCKS = re.compile(
    r"<(script|style|noscript|nav|footer|header|aside|form|svg)\b[^>]*>.*?</\1>",
    re.I | re.S,
)
_COMMENT = re.compile(r"<!--.*?-->", re.S)
_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"[ \t\r\f\v]+")
_BLANK_LINES = re.compile(r"\n{3,}")
_TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
_H1 = re.compile(r"<h1[^>]*>(.*?)</h1>", re.I | re.S)


@dataclass
class ParsedDoc:
    title: str
    text: str
    lang: str = ""
    length: int = 0

    def as_dict(self) -> dict:
        return {"title": self.title, "text": self.text, "lang": self.lang, "length": self.length}


def _clean_text(raw: str) -> str:
    text = html.unescape(raw)
    text = _WS.sub(" ", text)
    text = "\n".join(line.strip() for line in text.split("\n"))
    return _BLANK_LINES.sub("\n\n", text).strip()


def detect_lang(text: str) -> str:
    """粗判语言：中文占比 > 8% 视为 zh，否则 en。够用于引用展示。"""
    if not text:
        return ""
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    return "zh" if cjk / max(1, len(text)) > 0.08 else "en"


def parse_html(raw: str, *, max_chars: int = 20000) -> ParsedDoc:
    if not raw:
        return ParsedDoc(title="", text="", lang="", length=0)
    body = _COMMENT.sub(" ", raw)
    body = _NOISE_BLOCKS.sub(" ", body)

    title = ""
    match = _TITLE.search(body) or _H1.search(body)
    if match:
        title = _clean_text(_TAG.sub(" ", match.group(1)))

    # 块级标签换行，行内标签变空格
    body = re.sub(r"</(p|div|li|tr|h[1-6]|section|article|br)\s*>", "\n", body, flags=re.I)
    body = re.sub(r"<br\s*/?>", "\n", body, flags=re.I)
    body = _TAG.sub(" ", body)
    text = _clean_text(body)[:max_chars]
    return ParsedDoc(title=title, text=text, lang=detect_lang(text), length=len(text))


def parse_text(raw: str, *, title: str = "", max_chars: int = 20000) -> ParsedDoc:
    text = _clean_text(raw or "")[:max_chars]
    return ParsedDoc(title=title, text=text, lang=detect_lang(text), length=len(text))


def snippet(text: str, keywords: list[str], *, width: int = 200) -> str:
    """按关键词定位一段上下文，作为引用短句。找不到就取开头。"""
    if not text:
        return ""
    low = text.lower()
    for kw in keywords or []:
        pos = low.find(kw.lower())
        if pos >= 0:
            start = max(0, pos - width // 3)
            return text[start:start + width].strip()
    return text[:width].strip()
