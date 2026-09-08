"""自进化知识库服务（模块五）。

- ingest_contribution：接收已脱敏的用户贡献案例，转化为知识文档格式并写入
  Qdrant contributions 集合（未配置 Qdrant 时降级进程内索引）；
- knowledge_stats：知识库统计（各集合文档数/chunk 数/覆盖漏洞类型）。

入库流程：质量门（复检脱敏 + 字段完整性）→ 文档化 → 分块 → 向量化 → upsert。
"""
from __future__ import annotations

import hashlib
import time

from app.config import settings
from app.kb.embeddings import get_embedding_provider
from app.kb.loader import Chunk, load_corpus
from app.kb.vector_store import get_vector_store
from app.metrics import knowledge_contribution
from app.services.data_anonymizer import anonymize_record, check_residual_sensitivity, quality_gate

# 覆盖的漏洞类型统计键（与模块二枚举对齐）
VULN_TYPES = {
    "idor", "privilege_escalation", "unauthorized_access", "logic_bypass",
    "injection", "info_disclosure", "insecure_crypto", "insecure_config",
    "data_exposure", "dos", "other",
}


def _case_document_text(record: dict) -> str:
    """把贡献案例渲染为知识文档正文（攻击模式 + 测试模板风格）。"""
    vuln_type = str(record.get("vuln_type") or "other")
    target_type = str(record.get("target_type") or "Web 应用")
    chain = record.get("attack_chain") or []
    chain_text = "\n".join(
        f"  步骤{step.get('step', i + 1)}：{step.get('action', '')} → {step.get('result', '')}"
        for i, step in enumerate(chain) if isinstance(step, dict)
    ) or "  （攻击链缺失）"
    params = record.get("key_params") or []
    params_text = "、".join(
        f"{p.get('name')}({p.get('type')}{('/' + str(p.get('risk'))) if p.get('risk') else ''})"
        for p in params if isinstance(p, dict) and p.get("name")
    ) or "无"
    evidence = str(record.get("success_evidence") or record.get("key_evidence") or "")[:800]
    ai_result = str(record.get("ai_analysis_result") or "")[:600]
    notes = str(record.get("expert_notes") or "")[:400]
    return (
        f"# 用户贡献案例：{vuln_type}\n\n"
        f"## 目标类型\n{target_type}\n\n"
        f"## 攻击链路（已脱敏）\n{chain_text}\n\n"
        f"## 关键参数\n{params_text}\n\n"
        f"## 成功证据\n{evidence}\n\n"
        f"## AI 分析结论\n{ai_result}\n\n"
        f"## 专家备注\n{notes}"
    )


def _case_chunks(contribution_id: str, record: dict, raw_text: str) -> list[Chunk]:
    """将案例文档直接构造为 Chunk 列表（不经过 KnowledgeDocument）。

    - 按 Markdown 标题分块（复用 loader.split_chunks），至少 1 块；
    - chunk id = sha256(contribution_id + "::" + chunk_text)，确定性生成，
      相同内容重复入库 upsert 幂等，不产生重复 chunk；
    - 文本长度受 settings.contribution_max_chars 约束。
    """
    from app.kb.loader import split_chunks as _split_chunks

    vuln_type = str(record.get("vuln_type") or "other")
    texts = _split_chunks(raw_text) or [raw_text.strip() or "（空案例）"]
    max_chars = settings.contribution_max_chars

    chunks: list[Chunk] = []
    for index, text in enumerate(texts):
        text = text.strip()[:max_chars]
        if not text:
            continue
        chunks.append(
            Chunk(
                id=hashlib.sha256(
                    f"{contribution_id}::{text}".encode("utf-8")
                ).hexdigest()[:32],
                text=text,
                source=f"contributions/{contribution_id}.md",
                title=f"贡献案例：{vuln_type}",
                category="用户贡献案例",
                tags=[vuln_type, "contribution", str(record.get("target_type") or "web").lower()],
                cve_id="",
                chunk_index=index,
                cwe_refs=list(record.get("cwe_refs") or []),
                severity="",
            )
        )
    if not chunks:
        fallback_text = raw_text.strip()[:max_chars] or "（空案例）"
        chunks.append(
            Chunk(
                id=hashlib.sha256(
                    f"{contribution_id}::{fallback_text}".encode("utf-8")
                ).hexdigest()[:32],
                text=fallback_text,
                source=f"contributions/{contribution_id}.md",
                title=f"贡献案例：{vuln_type}",
                category="用户贡献案例",
                tags=[vuln_type, "contribution", str(record.get("target_type") or "web").lower()],
                cve_id="",
                chunk_index=0,
                cwe_refs=list(record.get("cwe_refs") or []),
                severity="",
            )
        )
    return chunks


async def ingest_contribution(record: dict, contribution_id: str | None = None) -> dict:
    """案例入库主流程。贡献 ID 由后端生成传入；未传时从内容摘要派生稳定 ID。"""
    started = time.monotonic()
    if not isinstance(record, dict):
        record = {}
    contribution_id = contribution_id or hashlib.sha256(
        str(sorted(record.items(), key=lambda kv: kv[0])).encode("utf-8")
    ).hexdigest()[:16]

    # 1) 原始输入结构校验 + 敏感信息残留检查（后端必须先脱敏再上传，强制脱敏防线）
    ok, reason = quality_gate(record)
    if not ok:
        knowledge_contribution("rejected")
        return {"ingested": False, "reason": reason, "contribution_id": contribution_id,
                "model": "rule-engine", "fallback": True,
                "elapsed_ms": int((time.monotonic() - started) * 1000)}

    # 2) 防御性二次脱敏（幂等，兜底后端遗漏的边缘形态）后复检
    record = anonymize_record(record)
    ok2, reason2 = quality_gate(record)
    if not ok2:
        knowledge_contribution("rejected")
        return {"ingested": False, "reason": reason2, "contribution_id": contribution_id,
                "model": "rule-engine", "fallback": True,
                "elapsed_ms": int((time.monotonic() - started) * 1000)}

    vuln_type = str(record.get("vuln_type") or "other")
    chunks = _case_chunks(contribution_id, record, _case_document_text(record))
    # 单案例体积上限保护
    total_chars = sum(len(c.text) for c in chunks)
    if total_chars > settings.contribution_max_chars:
        chunks = chunks[: 8]

    provider = get_embedding_provider()
    store = get_vector_store(settings.contributions_collection)
    vectors = provider.embed([c.text for c in chunks]) if chunks else []
    written = store.upsert(chunks, vectors, provider.signature) if chunks else 0

    knowledge_contribution("ingested")
    return {
        "ingested": True,
        "contribution_id": contribution_id,
        "chunks_written": written,
        "collection": settings.contributions_collection,
        "model": "rule-engine",
        "fallback": not bool(chunks),
        "elapsed_ms": int((time.monotonic() - started) * 1000),
    }


def knowledge_stats() -> dict:
    """知识库统计：各知识域 chunk 数、来源文档数、覆盖漏洞类型。

    统计来源优先向量库 scroll；集合为空（未跑导入脚本）时回退统计
    本地知识目录语料，保证统计始终可用（标注 source_docs）。
    """
    provider = get_embedding_provider()
    # (展示名, 集合名, 本地目录)
    domains = [
        ("knowledge", None, settings.knowledge_dir),
        ("dev_mindset", settings.dev_mindset_collection, settings.dev_mindset_dir),
        ("contributions", settings.contributions_collection, None),
    ]
    stats: dict[str, dict] = {}
    covered_types: set[str] = set()
    total_chunks = 0
    for name, collection, local_dir in domains:
        chunks_for_scan: list[Chunk] = []
        try:
            store = get_vector_store(collection)
            count = store.count()
            if count and hasattr(store, "scroll_all"):
                chunks_for_scan = [c for c, _sig in store.scroll_all(limit=4096)]
        except Exception:
            count = 0
        source_docs = 0
        if local_dir:
            local_chunks = load_corpus(local_dir)
            source_docs = len({c.source for c in local_chunks})
            if not count:
                count = len(local_chunks)
            if not chunks_for_scan:
                chunks_for_scan = local_chunks
        vuln_types_here = _scan_vuln_types(chunks_for_scan)
        stats[name] = {"collection": collection or settings.qdrant_collection,
                       "chunks": count, "source_docs": source_docs,
                       "vuln_types": sorted(vuln_types_here)}
        total_chunks += count
        covered_types |= vuln_types_here
    return {
        "collections": stats,
        "total_chunks": total_chunks,
        "covered_vuln_types": sorted(covered_types),
        "embedding_provider": provider.signature,
        "model": "rule-engine",
        "fallback": False,
        "elapsed_ms": 0,
    }


def _scan_vuln_types(chunks: list[Chunk]) -> set[str]:
    """从 chunk 元数据/正文中识别覆盖的漏洞类型（other 为兜底枚举，不参与扫描）。"""
    found: set[str] = set()
    for chunk in chunks:
        blob = f"{chunk.category} {chunk.title} {' '.join(chunk.tags)} {chunk.text[:600]}".lower()
        for vt in VULN_TYPES - {"other"}:
            if vt in blob:
                found.add(vt)
    return found
