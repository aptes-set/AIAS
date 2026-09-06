"""知识文档加载与分块。

文档格式：Markdown + YAML front matter，元数据字段包括
title / category / tags / cve_id / updated，示例：

    ---
    title: SQL 注入漏洞分析
    category: web-security
    tags: [sqli, owasp-top10]
    cve_id:
    updated: 2026-09-01
    ---
    # 正文 ...

分块策略：先按二级标题（##）切分语义段，再对超长段按段落滑动窗口切块，
保证每个 chunk 携带来源文档元数据，便于检索结果溯源。
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

# 单个 chunk 目标最大字符数（中文语料下约对应 300~400 token）
MAX_CHUNK_CHARS = 600
# 相邻 chunk 重叠字符数，避免语义被切断
CHUNK_OVERLAP = 80

_FRONT_MATTER_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*\n?", re.DOTALL)
_HEADING_RE = re.compile(r"^#{1,6}\s+", re.MULTILINE)


@dataclass
class Chunk:
    """知识库最小檢索单元：正文片段 + 来源文档元数据。"""

    id: str                      # 稳定 ID：sha256(source + index)，用于 Qdrant 点 ID 派生与去重
    text: str
    source: str                  # 相对文件路径
    title: str = ""
    category: str = ""
    tags: list[str] = field(default_factory=list)
    cve_id: str = ""
    chunk_index: int = 0
    # 扩展元数据（模块一开发者思维库等新知识域使用；旧文档缺省为空，向后兼容）
    cwe_refs: list[str] = field(default_factory=list)
    severity: str = ""

    def metadata(self) -> dict:
        return {
            "title": self.title,
            "category": self.category,
            "tags": self.tags,
            "cve_id": self.cve_id,
            "source": self.source,
            "chunk_index": self.chunk_index,
            "cwe_refs": self.cwe_refs,
            "severity": self.severity,
        }


@dataclass
class KnowledgeDoc:
    meta: dict
    content: str
    source: str


def parse_document(path: Path, root: Path) -> KnowledgeDoc | None:
    """解析单个 Markdown 文档：拆分 YAML front matter 与正文。"""
    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    meta: dict = {}
    body = raw
    m = _FRONT_MATTER_RE.match(raw)
    if m:
        try:
            loaded = yaml.safe_load(m.group(1))
            if isinstance(loaded, dict):
                meta = loaded
        except yaml.YAMLError:
            meta = {}
        body = raw[m.end():]
    source = str(path.relative_to(root)).replace("\\", "/")
    return KnowledgeDoc(meta=meta, content=body.strip(), source=source)


def _split_sections(content: str) -> list[str]:
    """优先按 Markdown 标题切分；无标题时整篇作为一个语义段。"""
    if not _HEADING_RE.search(content):
        return [content.strip()] if content.strip() else []
    sections: list[str] = []
    current: list[str] = []
    for line in content.splitlines():
        if _HEADING_RE.match(line) and current:
            sections.append("\n".join(current).strip())
            current = [line]
        else:
            current.append(line)
    tail = "\n".join(current).strip()
    if tail:
        sections.append(tail)
    return [s for s in sections if s]


def _split_long_section(section: str) -> list[str]:
    """超长段落按空行分段聚合为滑动窗口，控制单 chunk 长度。"""
    if len(section) <= MAX_CHUNK_CHARS:
        return [section]
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", section) if p.strip()]
    windows: list[str] = []
    buf = ""
    for para in paragraphs:
        # 单段本身超限时硬切（保留 overlap），避免死循环
        while len(para) > MAX_CHUNK_CHARS:
            windows.append(para[:MAX_CHUNK_CHARS])
            para = para[MAX_CHUNK_CHARS - CHUNK_OVERLAP:]
        if buf and len(buf) + len(para) + 2 > MAX_CHUNK_CHARS:
            windows.append(buf)
            # 滑动重叠：携带上一窗口尾部内容
            buf = buf[-CHUNK_OVERLAP:] + "\n\n" + para
        else:
            buf = f"{buf}\n\n{para}" if buf else para
    if buf.strip():
        windows.append(buf)
    return windows


def chunk_document(doc: KnowledgeDoc) -> list[Chunk]:
    """将文档切分为带元数据的 chunk 列表。"""
    chunks: list[Chunk] = []
    idx = 0
    for section in _split_sections(doc.content):
        for piece in _split_long_section(section):
            if not piece.strip():
                continue
            key = f"{doc.source}#{idx}"
            # SHA-256 生成稳定 ID（安全扫描要求避免 SHA1），用于 Qdrant 点 ID 派生与去重
            chunk_id = hashlib.sha256(key.encode("utf-8")).hexdigest()
            chunks.append(
                Chunk(
                    id=chunk_id,
                    text=piece,
                    source=doc.source,
                    title=str(doc.meta.get("title") or doc.source),
                    category=str(doc.meta.get("category") or ""),
                    tags=[str(t) for t in (doc.meta.get("tags") or [])],
                    cve_id=str(doc.meta.get("cve_id") or ""),
                    chunk_index=idx,
                    cwe_refs=[str(c) for c in (doc.meta.get("cwe_refs") or [])],
                    severity=str(doc.meta.get("severity") or ""),
                )
            )
            idx += 1
    return chunks


def load_corpus(knowledge_dir: str | Path) -> list[Chunk]:
    """加载目录下全部 .md 知识文档并分块；目录不存在或为空时返回空列表。"""
    root = Path(knowledge_dir)
    if not root.is_dir():
        return []
    chunks: list[Chunk] = []
    for path in sorted(root.rglob("*.md")):
        # README 为使用说明而非知识内容，不参与检索语料
        if path.name.upper() == "README.MD":
            continue
        doc = parse_document(path, root)
        if doc:
            chunks.extend(chunk_document(doc))
    return chunks
