"""
V4 Knowledge Loader

职责：

1. Markdown知识加载
2. Front Matter解析（tags 解析为真实 list，title/category 优先取 front matter）
3. 文档切片（按 Markdown # / ## / ### 标题切块，超长再按长度切）
4. 元数据标准化
5. V4知识体系支持


支持:

knowledge/

    vulnerability

    dev_mindset

    psychology

    security_pattern

    expert_signal


输出:

KnowledgeDocument / Chunk

"""


from __future__ import annotations


import re
import hashlib


from dataclasses import dataclass, field
from pathlib import Path

from typing import Any

from app.kb.governance import (
    DEFAULT_TENANT,
    TRUST_DEFAULT,
    KnowledgeMeta,
    normalize_acl,
)


# 单块默认最大长度
DEFAULT_CHUNK_SIZE = 1200

_HEADING_RE = re.compile(r"^(#{1,3})\s+")


def _parse_scalar(value: str) -> Any:
    """将 front matter 标量解析为 list/str（YAML 行内语法子集）。"""
    value = value.strip()
    if value.startswith("[") and value.endswith("]"):
        inner = value[1:-1].strip()
        if not inner:
            return []
        return [item.strip().strip("'\"") for item in inner.split(",") if item.strip()]
    return value


# =====================================================
# Data Model
# =====================================================


@dataclass
class KnowledgeDocument:


    id:str


    content:str


    metadata:dict[str,Any]=field(
        default_factory=dict
    )


    category:str="general"


    chunk_id:str|None=None


    @property
    def source(self):

        return self.metadata.get(
            "source",
            ""
        )

@dataclass
class Chunk:
    """
    V3 Chunk compatibility model

    V4 internally uses KnowledgeDocument.
    """

    id: str

    text: str

    source: str = ""

    title: str = ""

    category: str = ""

    tags: list[str] = field(
        default_factory=list
    )

    cve_id: str = ""

    chunk_index: int = 0

    cwe_refs: list[str] = field(
        default_factory=list
    )

    severity: str = ""

    # ---- P8 治理字段（见 docs/contracts/v8/P8-CONTRACT.md §1）----
    # 缺省值即"老文档迁移值"：trust 50 / 无 TTL / public 租户 / version 1 / 未分组。
    doc_id: str = ""

    trust_level: int = TRUST_DEFAULT

    expires_at: str = ""

    tenant: str = DEFAULT_TENANT

    acl: dict = field(
        default_factory=lambda: {"users": [], "roles": [], "tenants": []}
    )

    version: int = 1

    conflict_group: str = ""


    def metadata(self):

        return {
            "source": self.source,
            "title": self.title,
            "category": self.category,
            "tags": list(self.tags),
            "cve_id": self.cve_id,
            "chunk_index": self.chunk_index,
            "cwe_refs": list(self.cwe_refs),
            "severity": self.severity,
            # 治理字段直接进 payload：写入即可读出，读出即可过滤
            "doc_id": self.doc_id or self.id,
            "trust_level": self.trust_level,
            "expires_at": self.expires_at,
            "tenant": self.tenant,
            "acl": normalize_acl(self.acl),
            "version": self.version,
            "conflict_group": self.conflict_group,
        }



# =====================================================
# Markdown Loader
# =====================================================


class KnowledgeLoader:



    def __init__(
            self,
            knowledge_dir:str="knowledge"
    ):


        self.knowledge_dir = Path(
            knowledge_dir
        )



    # -------------------------------------------------
    # hash
    # -------------------------------------------------

    def _hash(
            self,
            text:str
    ):


        return hashlib.sha256(

            text.encode(
                errors="ignore"
            )

        ).hexdigest()[:32]




    # -------------------------------------------------
    # front matter parser
    # -------------------------------------------------

    def parse_frontmatter(
            self,
            content:str
    ):


        metadata={}



        if not content.startswith(
            "---"
        ):

            return metadata,content



        parts=content.split(

            "---",

            2

        )



        if len(parts)<3:

            return metadata,content



        raw_meta=parts[1]
        body=parts[2]



        for line in raw_meta.splitlines():


            if ":" not in line:

                continue


            key,value=line.split(
                ":",
                1
            )

            key=key.strip()

            if not key:

                continue

            metadata[key]=_parse_scalar(value)


        return metadata,body




    # -------------------------------------------------
    # category detect
    # -------------------------------------------------

    def detect_category(
            self,
            path:Path
    ):


        parts=[

            x.lower()

            for x in path.parts

        ]



        categories=[

            "vulnerability",

            "dev_mindset",

            "psychology",

            "security_pattern",

            "expert_signal"

        ]



        for item in categories:


            if item in parts:

                return item


        return "general"




    # -------------------------------------------------
    # chunk split
    # -------------------------------------------------

    def split_chunks(
            self,
            text:str,
            size:int=DEFAULT_CHUNK_SIZE
    ):


        """
        先按 Markdown # / ## / ### 标题切块，
        单块超过 size 再按长度切分。
        """


        chunks=[]

        current=""


        for line in text.splitlines():


            if _HEADING_RE.match(line.strip()):


                if current.strip():

                    chunks.append(current.strip())

                current=line

            else:

                current += "\n"+line


            # 单块超长时按长度切分
            while len(current) > size:

                chunks.append(current[:size].strip())

                current = current[size:]


        if current.strip():

            chunks.append(current.strip())


        return chunks




    # -------------------------------------------------
    # single file load
    # -------------------------------------------------

    def load_file(
            self,
            path:Path
    ):


        text=path.read_text(
            encoding="utf-8"
        )



        metadata,body=self.parse_frontmatter(
            text
        )



        # category 优先取 front matter，否则按路径探测
        category=(
            metadata.get("category")
            or self.detect_category(path)
        )

        title=str(metadata.get("title", "") or "")

        tags=metadata.get("tags") if isinstance(metadata.get("tags"), list) else []

        cwe_refs=metadata.get("cwe_refs") if isinstance(metadata.get("cwe_refs"), list) else []

        # P8：同一文件的多个分块共用一个 doc_id（治理口径），chunk.id 保持旧算法不变
        doc_key = self._hash(str(path))

        meta = KnowledgeMeta.from_frontmatter(
            metadata,
            doc_id=doc_key,
            source=path.name,
        )

        documents=[]



        chunks=self.split_chunks(
            body
        )



        for index,chunk in enumerate(chunks):


            doc_id=self._hash(
                str(path)
                +
                str(index)
            )



            documents.append(
                KnowledgeDocument(
                    id=doc_id,


                    chunk_id=
                        f"{doc_id}_{index}",


                    content=chunk,


                    category=category,


                    metadata={
                        **metadata,


                        "source":
                            path.name,


                        "category":
                            category,

                        "title":
                            title,

                        "tags":
                            tags,

                        "cwe_refs":
                            cwe_refs,

                        "chunk_index":
                            index,

                        # 治理字段（老文件无 front matter 时即默认值）
                        **meta.as_payload(),
                    }
                )
            )



        return documents








    # -------------------------------------------------
    # load all
    # -------------------------------------------------

    def load_all(self):


        documents=[]


        if not self.knowledge_dir.exists():

            return []



        for path in self.knowledge_dir.rglob(
            "*.md"
        ):

            try:


                docs=self.load_file(
                    path
                )

                documents.extend(
                    docs
                )

            except Exception:

                continue



        # 转换 KnowledgeDocument -> Chunk
        chunks = []
        for doc in documents:
            meta = KnowledgeMeta.from_payload(doc.metadata, default_doc_id=doc.id)
            chunks.append(
                Chunk(
                    id=doc.id,
                    text=doc.content,
                    source=doc.metadata.get("source", ""),
                    title=doc.metadata.get("title", ""),
                    category=doc.category,
                    chunk_index=doc.metadata.get("chunk_index", 0),
                    tags=doc.metadata.get("tags", []) if isinstance(doc.metadata.get("tags"), list) else [],
                    cve_id=str(doc.metadata.get("cve_id", "") or ""),
                    cwe_refs=doc.metadata.get("cwe_refs", []) if isinstance(doc.metadata.get("cwe_refs"), list) else [],
                    severity=doc.metadata.get("severity", ""),
                    doc_id=meta.doc_id,
                    trust_level=meta.trust_level,
                    expires_at=meta.expires_at,
                    tenant=meta.tenant,
                    acl=meta.acl,
                    version=meta.version,
                    conflict_group=meta.conflict_group,
                )
            )
        return chunks










# =====================================================
# Singleton
# =====================================================


knowledge_loader = KnowledgeLoader()



# =====================================================
# Compatibility Layer
# V3 test compatibility
# =====================================================


def parse_frontmatter(content: str):
    """模块级兼容入口：解析 front matter（tags 解析为 list）。"""
    return knowledge_loader.parse_frontmatter(content)


def detect_category(path) -> str:
    """模块级兼容入口：按路径探测知识分类。"""
    return knowledge_loader.detect_category(Path(path))


def split_chunks(text: str, size: int = DEFAULT_CHUNK_SIZE):
    """模块级兼容入口：按 Markdown 标题切块，超长再按长度切。"""
    return knowledge_loader.split_chunks(text, size)


def load_file(path) -> list[KnowledgeDocument]:
    """模块级兼容入口：加载单个 Markdown 文件为分块文档列表。"""
    return knowledge_loader.load_file(Path(path))


def load_all() -> list[Chunk]:
    """模块级兼容入口：加载默认知识目录并输出 Chunk 列表。"""
    return knowledge_loader.load_all()


def load_corpus(
        knowledge_dir: str = "knowledge"
):
    """
    兼容旧版本接口。

    V4:
        knowledge_loader.load_all()

    V3:
        load_corpus()
    """

    loader = KnowledgeLoader(
        knowledge_dir
    )

    return loader.load_all()
