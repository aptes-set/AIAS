"""P5 报告包：九段合成（纯函数）、PoC 归一化、PDF 渲染。

- :func:`compose_report` / :mod:`app.report.nine_sections`：无 IO，可单测；
- :func:`poc.build_poc_payload`：PoC 入参归一，供工具与报告共用；
- :func:`render_pdf`：WeasyPrint 渲染，**延迟导入**（宿主可能没装 weasyprint）。
"""
from __future__ import annotations

from typing import Any

from app.report.nine_sections import (
    FIVE_LENS_KEYS,
    SEVERITY_ORDER,
    SECTION_TITLES,
    compose_report,
    scrub_reasoning,
)
from app.report.poc import build_poc_payload, build_poc_markdown

__all__ = [
    "FIVE_LENS_KEYS",
    "SEVERITY_ORDER",
    "SECTION_TITLES",
    "compose_report",
    "scrub_reasoning",
    "build_poc_payload",
    "build_poc_markdown",
    "render_pdf",
    "weasyprint_available",
]


def render_pdf(title: str, markdown: str) -> bytes:  # pragma: no cover - 薄转发
    """转发到 :func:`app.report.pdf.render_pdf`（延迟导入，避免宿主缺 weasyprint 时炸包）。"""
    from app.report.pdf import render_pdf as _render_pdf

    return _render_pdf(title, markdown)


def weasyprint_available() -> bool:
    from app.report.pdf import weasyprint_available as _available

    return _available()


def __getattr__(name: str) -> Any:  # pragma: no cover - 仅用于 keep-lint 友好
    raise AttributeError(f"module 'app.report' has no attribute {name!r}")
