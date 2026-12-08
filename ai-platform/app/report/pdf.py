"""P5-08 PDF 渲染：WeasyPrint + 内置 CSS + 最小 markdown→HTML。

契约：`docs/contracts/v8/P5-P6-P12A-CONTRACT.md` §4。

- 不新增第三方依赖（weasyprint 已在 ``requirements.txt``；markdown 转换是本文件里手写的
  最小实现，覆盖标题/段落/列表/代码块/表格/引用/分隔线 + 行内粗体/斜体/行内码/链接）。
- 失败一律抛异常（``RuntimeError`` / ``ValueError``），由上层 router 转 503，绝不返回空文件。
- 字体：镜像内有 ``fonts-noto-cjk``，CSS 首选 ``Noto Sans CJK SC``。
"""
from __future__ import annotations

import html
import re

__all__ = [
    "PDF_CSS",
    "weasyprint_available",
    "markdown_to_html",
    "build_html",
    "render_pdf",
]

PDF_CSS = """
@page {
    size: A4;
    margin: 20mm 16mm 18mm 16mm;
    @top-center {
        content: string(doctitle);
        font-family: "Noto Sans CJK SC", "Noto Sans SC", "Source Han Sans SC", sans-serif;
        font-size: 8.5pt;
        color: #6b7280;
    }
    @bottom-left {
        content: "Sentinel-X AIAS · 安全评估报告";
        font-family: "Noto Sans CJK SC", "Noto Sans SC", sans-serif;
        font-size: 8.5pt;
        color: #6b7280;
    }
    @bottom-right {
        content: counter(page) " / " counter(pages);
        font-family: "Noto Sans CJK SC", "Noto Sans SC", sans-serif;
        font-size: 8.5pt;
        color: #6b7280;
    }
}

html { font-size: 10.5pt; }
body {
    font-family: "Noto Sans CJK SC", "Noto Sans SC", "Source Han Sans SC",
                 "Microsoft YaHei", sans-serif;
    color: #111827;
    line-height: 1.65;
    margin: 0;
    word-wrap: break-word;
}

h1.doc-title {
    string-set: doctitle content(text);
    font-size: 20pt;
    line-height: 1.3;
    margin: 0 0 6mm 0;
    padding-bottom: 3mm;
    border-bottom: 1.2pt solid #14509c;
    color: #0f172a;
}
h1 { font-size: 16pt; margin: 6mm 0 3mm; color: #0f172a; }
h2 {
    font-size: 13.5pt;
    margin: 7mm 0 3mm;
    padding: 0 0 1.5mm 0;
    border-bottom: 0.8pt solid #cbd5e1;
    color: #14509c;
    page-break-after: avoid;
}
h3 { font-size: 11.5pt; margin: 5mm 0 2mm; color: #1f2937; page-break-after: avoid; }
h4, h5, h6 { font-size: 10.5pt; margin: 4mm 0 1.5mm; color: #1f2937; page-break-after: avoid; }

p { margin: 0 0 2.2mm; text-align: left; }
ul, ol { margin: 0 0 2.5mm 0; padding-left: 6mm; }
li { margin: 0 0 1mm; }
strong { color: #0f172a; }
hr { border: none; border-top: 0.6pt solid #cbd5e1; margin: 4mm 0; }

blockquote {
    margin: 2mm 0 3mm;
    padding: 2mm 3mm;
    border-left: 2.5pt solid #94a3b8;
    color: #475569;
    background: #f8fafc;
}

code {
    font-family: "DejaVu Sans Mono", "Noto Sans Mono CJK SC", monospace;
    font-size: 9pt;
    background: #f1f5f9;
    padding: 0 1pt;
    border-radius: 1.5pt;
}
pre.code {
    font-family: "DejaVu Sans Mono", "Noto Sans Mono CJK SC", monospace;
    font-size: 8.4pt;
    line-height: 1.45;
    background: #f8fafc;
    border: 0.6pt solid #d0d7de;
    border-radius: 2pt;
    padding: 2mm 2.5mm;
    margin: 1.5mm 0 3mm;
    white-space: pre-wrap;
    word-break: break-all;
    page-break-inside: auto;
}
pre.code code { background: none; padding: 0; font-size: inherit; }

table {
    width: 100%;
    border-collapse: collapse;
    margin: 2mm 0 3.5mm;
    font-size: 9pt;
    page-break-inside: auto;
}
th, td {
    border: 0.6pt solid #94a3b8;
    padding: 1.4mm 2mm;
    vertical-align: top;
    word-break: break-all;
}
th { background: #eef2f7; color: #0f172a; font-weight: 600; text-align: left; }
tr { page-break-inside: avoid; }

a { color: #14509c; text-decoration: none; }
"""

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*\S)\s*$")
_FENCE_OPEN_RE = re.compile(r"^\s{0,3}(`{3,}|~{3,})\s*([A-Za-z0-9_+-]*)\s*$")
_LIST_RE = re.compile(r"^(?P<indent>[ \t]*)(?P<marker>[-*+]|\d{1,3}[.)])[ \t]+(?P<text>.*\S)\s*$")
_HR_RE = re.compile(r"^\s{0,3}(-{3,}|\*{3,}|_{3,})\s*$")
_INLINE_CODE_RE = re.compile(r"`([^`]+)`")
_INLINE_BOLD_RE = re.compile(r"\*\*(?=\S)(.+?)(?<=\S)\*\*")
_INLINE_ITALIC_RE = re.compile(r"(?<![*\w])\*(?=\S)([^*\n]+?)(?<=\S)\*(?![*\w])")
_INLINE_LINK_RE = re.compile(r"\[([^\]\n]+)\]\((https?://[^\s)]+|mailto:[^\s)]+)\)")


def _load_weasyprint():
    try:
        import weasyprint  # noqa: PLC0415 延迟导入：宿主无 weasyprint 时也能 import 本模块
    except Exception as exc:  # noqa: BLE001 缺依赖/缺 pango 都归到这里
        raise RuntimeError(f"weasyprint unavailable: {exc}") from exc
    return weasyprint


def weasyprint_available() -> bool:
    """宿主上可能没装 weasyprint；测试据此 skip 真渲染，容器内必须为 True。"""
    try:
        _load_weasyprint()
    except Exception:  # noqa: BLE001
        return False
    return True


# --------------------------------------------------------------- 行内

def _inline(text: str) -> str:
    """行内转换。先 escape，再按 code → link → bold → italic 顺序替换。"""
    out = html.escape(text or "", quote=False)
    codes: list[str] = []

    def _stash_code(match: re.Match[str]) -> str:
        codes.append(f"<code>{match.group(1)}</code>")
        return f"\x00CODE{len(codes) - 1}\x00"

    out = _INLINE_CODE_RE.sub(_stash_code, out)
    out = _INLINE_LINK_RE.sub(
        lambda m: f'<a href="{m.group(2)}">{m.group(1)}</a>', out)
    out = _INLINE_BOLD_RE.sub(lambda m: f"<strong>{m.group(1)}</strong>", out)
    out = _INLINE_ITALIC_RE.sub(lambda m: f"<em>{m.group(1)}</em>", out)
    for index, snippet in enumerate(codes):
        out = out.replace(f"\x00CODE{index}\x00", snippet)
    return out


# --------------------------------------------------------------- 块级

def _split_row(line: str) -> list[str]:
    body = line.strip()
    if body.startswith("|"):
        body = body[1:]
    if body.endswith("|"):
        body = body[:-1]
    return [cell.strip() for cell in body.split("|")]


def _is_table_separator(line: str) -> bool:
    if "|" not in line:
        return False
    cells = [cell.strip() for cell in _split_row(line)]
    if not cells:
        return False
    for cell in cells:
        if not re.fullmatch(r":?-{2,}:?", cell):
            return False
    return True


def _is_table_start(lines: list[str], index: int) -> bool:
    if index + 1 >= len(lines):
        return False
    head = lines[index].strip()
    return "|" in head and _is_table_separator(lines[index + 1])


def _render_table(lines: list[str], index: int) -> tuple[str, int]:
    headers = _split_row(lines[index])
    index += 2
    rows: list[list[str]] = []
    while index < len(lines) and lines[index].strip() and "|" in lines[index]:
        rows.append(_split_row(lines[index]))
        index += 1
    out = ["<table>", "<thead><tr>"]
    out.extend(f"<th>{_inline(cell)}</th>" for cell in headers)
    out.append("</tr></thead><tbody>")
    for row in rows:
        out.append("<tr>")
        for column in range(len(headers)):
            cell = row[column] if column < len(row) else ""
            out.append(f"<td>{_inline(cell)}</td>")
        out.append("</tr>")
    out.append("</tbody></table>")
    return "".join(out), index


def _normalize_indent(raw: str) -> int:
    return len(raw.replace("\t", "    ")) // 2


def _render_list(lines: list[str], index: int) -> tuple[str, int]:
    items: list[tuple[int, bool, str]] = []
    while index < len(lines):
        match = _LIST_RE.match(lines[index])
        if not match:
            break
        marker = match.group("marker")
        items.append((_normalize_indent(match.group("indent")),
                      bool(re.fullmatch(r"\d{1,3}[.)]", marker)),
                      match.group("text")))
        index += 1
    return _render_items(items, position=0, depth=items[0][0] if items else 0)[0], index


def _render_items(items: list[tuple[int, bool, str]], position: int,
                  depth: int) -> tuple[str, int]:
    """渲染一层列表；缩进更深的项作为子列表。返回 (html, 下一个位置)。"""
    if position >= len(items):
        return "", position
    ordered = items[position][1]
    tag = "ol" if ordered else "ul"
    out = [f"<{tag}>"]
    while position < len(items):
        indent, item_ordered, text = items[position]
        if indent < depth:
            break
        if indent > depth:
            nested, position = _render_items(items, position, indent)
            out.append(nested)
            continue
        if item_ordered != ordered:
            break
        out.append(f"<li>{_inline(text)}")
        position += 1
        if position < len(items) and items[position][0] > depth:
            nested, position = _render_items(items, position, items[position][0])
            out.append(nested)
        out.append("</li>")
    out.append(f"</{tag}>")
    return "".join(out), position


def markdown_to_html(markdown: str) -> str:
    """最小 markdown → HTML：标题/段落/列表/代码块/表格/引用/分隔线。"""
    lines = (markdown or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out: list[str] = []
    index = 0
    total = len(lines)
    while index < total:
        line = lines[index]
        stripped = line.strip()
        if not stripped:
            index += 1
            continue

        fence = _FENCE_OPEN_RE.match(line)
        if fence:
            marker = fence.group(1)
            index += 1
            buffer: list[str] = []
            while index < total and not lines[index].strip().startswith(marker):
                buffer.append(lines[index])
                index += 1
            index += 1  # 吃掉收尾围栏（缺失时容忍到文件尾）
            out.append(f'<pre class="code"><code>{html.escape(chr(10).join(buffer))}</code></pre>')
            continue

        heading = _HEADING_RE.match(stripped)
        if heading:
            level = min(6, len(heading.group(1)))
            out.append(f"<h{level}>{_inline(heading.group(2))}</h{level}>")
            index += 1
            continue

        if _HR_RE.match(stripped):
            out.append("<hr/>")
            index += 1
            continue

        if stripped.startswith(">"):
            buffer = []
            while index < total and lines[index].strip().startswith(">"):
                buffer.append(lines[index].strip()[1:].strip())
                index += 1
            out.append(f"<blockquote><p>{_inline(' '.join(buffer))}</p></blockquote>")
            continue

        if _is_table_start(lines, index):
            table_html, index = _render_table(lines, index)
            out.append(table_html)
            continue

        if _LIST_RE.match(line):
            list_html, index = _render_list(lines, index)
            out.append(list_html)
            continue

        buffer = []
        while index < total:
            candidate = lines[index]
            if not candidate.strip():
                break
            if (_FENCE_OPEN_RE.match(candidate) or _HEADING_RE.match(candidate.strip())
                    or _HR_RE.match(candidate.strip()) or candidate.strip().startswith(">")
                    or _LIST_RE.match(candidate) or _is_table_start(lines, index)):
                break
            buffer.append(candidate.strip())
            index += 1
        if buffer:
            out.append(f"<p>{_inline(' '.join(buffer))}</p>")
        else:
            index += 1
    return "\n".join(out)


def build_html(title: str, markdown: str) -> str:
    safe_title = html.escape(title or "AIAS 报告")
    body = markdown_to_html(markdown)
    return (
        '<!DOCTYPE html>\n<html lang="zh-CN">\n<head>\n<meta charset="utf-8"/>\n'
        f"<title>{safe_title}</title>\n<style>{PDF_CSS}</style>\n</head>\n<body>\n"
        f'<h1 class="doc-title">{safe_title}</h1>\n<main>\n{body}\n</main>\n'
        "</body>\n</html>\n"
    )


def render_pdf(title: str, markdown: str) -> bytes:
    """渲染 A4 中文 PDF。空 markdown 或渲染失败一律抛异常（上层转 503）。"""
    if not (markdown or "").strip():
        raise ValueError("markdown 为空，拒绝渲染空 PDF")
    weasyprint = _load_weasyprint()
    document = weasyprint.HTML(string=build_html(title, markdown))
    try:
        pdf = document.write_pdf()
    except Exception as exc:  # noqa: BLE001 渲染错误向上抛，由 router 转 503
        raise RuntimeError(f"weasyprint render failed: {exc}") from exc
    if not pdf:
        raise RuntimeError("weasyprint 返回空字节")
    return bytes(pdf)
