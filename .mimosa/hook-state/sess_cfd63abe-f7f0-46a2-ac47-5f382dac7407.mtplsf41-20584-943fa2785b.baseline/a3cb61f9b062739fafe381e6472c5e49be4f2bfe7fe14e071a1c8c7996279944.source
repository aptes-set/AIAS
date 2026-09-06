"""知识库导入脚本（模块二 + 模块一/四/五扩展）。

从知识目录读取 Markdown + YAML front matter 文档，分块、向量化并写入
Qdrant（未配置 QDRANT_URL 时写入本地索引 data/local_index.json）。

用法：
    python scripts/import_knowledge.py                        # 默认主知识库目录
    python scripts/import_knowledge.py --dir ./knowledge      # 指定目录
    python scripts/import_knowledge.py --collection dev_mindset --dir ./knowledge/dev_mindset
    python scripts/import_knowledge.py --all                  # 一次导入全部知识域：
                                                              #   knowledge           -> QDRANT_COLLECTION
                                                              #   knowledge/dev_mindset -> dev_mindset
                                                              #   knowledge/psychology  -> psychology
    python scripts/import_knowledge.py --show-sample          # 导入后打印示例检索结果

导入完成后建议重启 AI 服务（或调用导入接口触发 retriever.invalidate()）以刷新索引。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# 保证以 `python scripts/import_knowledge.py` 从项目根运行时可导入 app 包
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import settings                      # noqa: E402
from app.kb.embeddings import get_embedding_provider  # noqa: E402
from app.kb.loader import load_corpus                 # noqa: E402
from app.kb.vector_store import ensure_data_dir, get_vector_store  # noqa: E402


def import_dir(dir_path: str, collection: str | None, provider, show_sample: bool) -> int:
    """导入单个知识目录到指定集合，返回导入的 chunk 数（0 表示无可导入内容）。"""
    chunks = load_corpus(dir_path)
    if not chunks:
        print(f"[导入失败] 目录 {dir_path} 中未找到任何有效 Markdown 知识文档")
        return 0

    store = get_vector_store(collection)

    # 分批嵌入，控制单次请求体积
    batch_size = 32
    vectors: list[list[float]] = []
    for i in range(0, len(chunks), batch_size):
        batch = chunks[i:i + batch_size]
        vectors.extend(provider.embed([c.text for c in batch]))
        print(f"[嵌入] {min(i + batch_size, len(chunks))}/{len(chunks)}")

    written = store.upsert(chunks, vectors, provider.signature)

    # 未配置 Qdrant 时，将索引落盘为本地 JSON，便于检查与跨进程加载
    backend = type(store).__name__
    if backend == "InMemoryStore":
        suffix = f"_{collection}" if collection else ""
        out = ensure_data_dir() / f"local_index{suffix}.json"
        payload = {
            "signature": provider.signature,
            "collection": collection or settings.qdrant_collection,
            "chunks": [
                {"id": c.id, "text": c.text, **c.metadata(), "vector": v}
                for c, v in zip(chunks, vectors)
            ],
        }
        out.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        print(f"[本地索引] 已写入 {out}")

    print(f"[完成] {dir_path} -> 集合[{collection or settings.qdrant_collection}] 分块 {len(chunks)} 个，"
          f"写入 {backend} {written} 条（provider={provider.signature}）")

    if show_sample:
        from app.kb.retriever import HybridRetriever

        demo = HybridRetriever(provider=provider, store=store, corpus=chunks)
        sample_queries = {
            "dev_mindset": ("权限校验后置会导致什么漏洞", "哪些代码特征说明存在硬编码密钥"),
            "psychology": ("低尽责性对应哪些缺陷", "时间压力如何影响代码质量"),
        }.get(collection or "", ("什么是 SQL 注入", "如何防止越权访问"))
        for q in sample_queries:
            hits = demo.search_sync(q, top_k=2)
            print(f"\n[示例检索] {q}")
            for h in hits:
                print(f"  score={h.score} title={h.metadata.get('title')} source={h.metadata.get('source')}")
    return len(chunks)


def main() -> int:
    parser = argparse.ArgumentParser(description="导入 Markdown 知识文档到向量库（支持多知识域集合）")
    parser.add_argument("--dir", default=settings.knowledge_dir, help="知识文档目录（默认取 KNOWLEDGE_DIR 或 ./knowledge）")
    parser.add_argument("--collection", default=None, help="目标 Qdrant 集合名（默认取 QDRANT_COLLECTION）")
    parser.add_argument("--all", action="store_true", help="一次导入全部知识域（主库 + dev_mindset + psychology）")
    parser.add_argument("--show-sample", action="store_true", help="导入后执行一次示例检索")
    args = parser.parse_args()

    provider = get_embedding_provider()

    if args.all:
        # 全知识域导入：目录 -> 集合 映射（psychology 无独立集合配置时与主库同名隔离）
        psychology_collection = getattr(settings, "psychology_collection", None) or "psychology"
        targets = [
            (settings.knowledge_dir, None),
            (settings.dev_mindset_dir, settings.dev_mindset_collection),
            (settings.psychology_dir, psychology_collection),
        ]
        total = 0
        for dir_path, collection in targets:
            total += import_dir(dir_path, collection, provider, args.show_sample)
        return 0 if total else 1

    if import_dir(args.dir, args.collection, provider, args.show_sample) == 0:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
