"""P5-08 PDF 渲染测试：真渲染中文 PDF + 抽文本校验。

宿主可能没装 weasyprint（容器镜像里才有），此时真渲染用例 skip；容器内
``python -m pytest tests/test_report_pdf.py`` 会跑完整链路。
抽文本优先用 pypdf（测试态依赖），没有就只校验 ``%PDF`` 魔数与体积（契约 §4：≥1 页/含中文）。
"""
from __future__ import annotations

import io

import pytest

from app.report.pdf import (
    PDF_CSS,
    build_html,
    markdown_to_html,
    render_pdf,
    weasyprint_available,
)

SAMPLE_MD = "\n".join([
    "# 执行摘要",
    "",
    "中文正文，包含标点与数字 2026。",
    "",
    "## 五、发现详情",
    "",
    "- 项目一",
    "- 项目二",
    "",
    "## 九、结论与后续动作",
    "",
    "结论正文。",
])


def test_markdown_to_html_covers_blocks():
    html = markdown_to_html(
        "# 标题\n\n| A | B |\n|---|---|\n| 1 | 2 |\n\n- x\n- y\n\n"
        "```http\nGET / HTTP/1.1\n```\n\npara **bold** `code` [link](https://example.com)\n"
        "\n> quote\n\n---\n"
    )
    assert "<h1>标题</h1>" in html
    assert "<table>" in html and "<th>A</th>" in html and "<td>1</td>" in html
    assert "<ul>" in html and "<li>x</li>" in html
    assert '<pre class="code"><code>GET / HTTP/1.1</code></pre>' in html
    assert "<strong>bold</strong>" in html
    assert "<code>code</code>" in html
    assert '<a href="https://example.com">link</a>' in html
    assert "<blockquote>" in html
    assert "<hr/>" in html


def test_markdown_to_html_escapes_html():
    html = markdown_to_html('<script>alert(1)</script> & "quote"')
    assert "<script>" not in html
    assert "&lt;script&gt;" in html


def test_build_html_embeds_a4_css_and_cjk_font():
    document = build_html("测试报告", SAMPLE_MD)
    assert "@page" in document
    assert "size: A4" in document
    assert "Noto Sans CJK SC" in document
    assert "counter(page)" in document and "counter(pages)" in document
    assert '<h1 class="doc-title">测试报告</h1>' in document
    assert "border-collapse" in PDF_CSS


def test_render_pdf_rejects_empty_markdown():
    with pytest.raises(ValueError):
        render_pdf("测试报告", "   \n  ")


def test_render_pdf_produces_chinese_pdf_bytes():
    if not weasyprint_available():
        pytest.skip("宿主无 weasyprint；容器内 aias-ai 跑真渲染")
    data = render_pdf("测试报告", SAMPLE_MD)
    assert data[:4] == b"%PDF"
    assert len(data) > 5 * 1024, f"PDF 过小（{len(data)} bytes），疑似空文件"


def test_render_pdf_text_extraction_contains_chinese_titles():
    if not weasyprint_available():
        pytest.skip("宿主无 weasyprint；容器内 aias-ai 跑真渲染")
    try:
        from pypdf import PdfReader
    except Exception:  # noqa: BLE001 没装 pypdf 就只保留字节断言
        pytest.skip("无 pypdf（测试态依赖），跳过文本抽取断言")

    data = render_pdf("测试报告", SAMPLE_MD)
    reader = PdfReader(io.BytesIO(data))
    assert len(reader.pages) >= 1
    text = "\n".join((page.extract_text() or "") for page in reader.pages)
    assert "执行摘要" in text
    assert "五、发现详情" in text
    assert "九、结论与后续动作" in text
    assert "测试报告" in text
