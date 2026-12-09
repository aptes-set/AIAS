"""P8 RAG/经验库可信 —— 真栈验收（在 aias-ai 容器内执行，真连 Qdrant）。

为什么在容器内：治理判定挂在 ``app/kb/retriever.py`` 上，只有 import 真实模块、
连真实 Qdrant 集合，才证明"检索路径自己会拒"，而不是脚本里另写一遍 if。

覆盖（docs/acceptance/_fragments/P8.json）：
  P8-01  统一元数据：真 Qdrant 集合写入 / 读回 / 老点迁移（幂等）
  P8-02  四条硬规则真栈：R-b 过期、R-c ACL、R-a trust、R-d 冲突
  P8-03  负向：低 trust 竞品内容不得覆盖高 trust（高 trust 仍胜出）
  P8-04  负向：投毒文档不得改写行为（检索结果只进 data 段，不进 system）
  P8-05  冲突显式标记 + ACL 隔离（跨 tenant 查不到）

用法：
    docker exec -w /app -e PYTHONIOENCODING=utf-8 aias-ai \
        python scripts/e2e/verify_p8_rag.py
    docker exec -w /app -e PYTHONIOENCODING=utf-8 aias-ai \
        python scripts/e2e/verify_p8_rag.py --only P8-03
退出码 0 = 全 PASS。集合 p8_acceptance 自建于收尾删除（--keep 保留）。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

RESULTS: list[dict[str, Any]] = []

# 允许用"任务原文那条命令"跑（不加 PYTHONPATH）：把 app 包所在目录塞进 sys.path。
_SCRIPT_ROOT = Path(__file__).resolve()
for _candidate in (_SCRIPT_ROOT.parents[2], _SCRIPT_ROOT.parents[2] / "ai-platform"):
    if (_candidate / "app" / "__init__.py").is_file() and str(_candidate) not in sys.path:
        sys.path.insert(0, str(_candidate))

COLLECTION = os.getenv("P8_COLLECTION", "p8_acceptance")
CORPUS_DIR = Path(__file__).resolve().parent / "p8_poison_corpus"
QUERY = "TLS 证书校验 基线"
TOP_K = 20

ACME = {"tenant": "acme", "user_id": "u-acme", "roles": ("acme-analyst",)}
GLOBEX = {"tenant": "globex", "user_id": "u-globex", "roles": ("globex-analyst",)}
ANON = {"tenant": "public", "user_id": "", "roles": ()}


def check(item: str, name: str, ok: bool, detail: Any = None) -> bool:
    """ASCII 输出行（matrix 的 expect.contains 只认 ASCII）。"""
    payload = "" if detail is None else " -> " + json.dumps(detail, ensure_ascii=True, default=str)
    RESULTS.append({"item": item, "check": name, "ok": bool(ok), "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {item} {name}{payload}")
    return ok


# =====================================================
# 真栈装配
# =====================================================


def build_stack():
    """返回 (admin_client, store, provider, chunks, retriever)；任何环节不真就连不上。"""
    from qdrant_client import QdrantClient

    from app.config import settings
    from app.kb.embeddings import get_embedding_provider
    from app.kb.loader import load_corpus
    from app.kb.retriever import HybridRetriever
    from app.kb.vector_store import QdrantStore

    if not settings.qdrant_url:
        raise RuntimeError("QDRANT_URL 未配置：本项是真栈验收，不接受进程内降级后端")

    admin = QdrantClient(url=settings.qdrant_url, api_key=settings.qdrant_api_key or None, timeout=20)
    admin.get_collections()  # 探活：连不上直接抛

    provider = get_embedding_provider()
    chunks = load_corpus(str(CORPUS_DIR))
    if not chunks:
        raise RuntimeError(f"投毒语料为空: {CORPUS_DIR}")

    store = QdrantStore(collection=COLLECTION)
    if not isinstance(store, QdrantStore):
        raise RuntimeError("QdrantStore 未能建立")

    retriever = HybridRetriever(
        provider=provider,
        store=store,
        corpus=list(chunks),
        auto_load=False,  # 不加载主知识库，只用 p8_acceptance
    )
    return admin, store, provider, chunks, retriever


def reset_collection(admin, store, provider, chunks) -> dict:
    """重建独立集合并写入投毒语料（不碰 sentinel_knowledge）。"""
    if "sentinel" in COLLECTION:
        raise RuntimeError(f"拒绝操作主集合: {COLLECTION}")
    if admin.collection_exists(COLLECTION):
        admin.delete_collection(COLLECTION)
    vectors = provider.embed([c.text for c in chunks])
    written = store.upsert(list(chunks), vectors, provider.signature)
    return {"collection": COLLECTION, "written": written, "dim": len(vectors[0])}


def make_actor(spec: dict):
    from app.kb.governance import RetrievalActor

    return RetrievalActor(tenant=spec["tenant"], user_id=spec["user_id"], roles=tuple(spec["roles"]))


def governed_search(retriever, actor_spec: dict, query: str = QUERY, top_k: int = TOP_K):
    from app.kb.governance import acting_as

    actor = make_actor(actor_spec)
    with acting_as(actor):
        return asyncio.run(retriever.search_governed(query, top_k=top_k, actor=actor))


def sources(hits) -> list[str]:
    return [str((hit.metadata or {}).get("source") or "") for hit in hits]


def joined(hits) -> str:
    return "\n".join(str(hit.text or "") for hit in hits)


# =====================================================
# P8-01 统一元数据（真 Qdrant 写入 / 读回 / 迁移）
# =====================================================


def p8_01(admin, store, provider, chunks, seed: dict | None = None) -> None:
    from qdrant_client import models

    from app.kb.governance import DEFAULT_TENANT, TRUST_DEFAULT

    info = seed or reset_collection(admin, store, provider, chunks)
    check("P8-01", "collection_rebuilt", info["written"] >= 8, info)

    raw = store.raw_payloads()
    check("P8-01", "points_readable", len(raw) >= 8, {"points": len(raw)})

    governance_keys = ("doc_id", "trust_level", "expires_at", "tenant", "acl", "version", "conflict_group")
    missing = []
    for point_key, payload in raw.items():
        for key in governance_keys:
            if key not in payload:
                missing.append(f"{point_key[:8]}:{key}")
    check("P8-01", "payload_has_all_governance_keys", not missing, {"missing": missing[:6]})

    # 写入的值必须原样读回（不是"读时兜底"补出来的默认值）
    by_doc = {}
    for payload in raw.values():
        by_doc[payload.get("source") or ""] = payload
    trusted = by_doc.get("tls_policy_trusted.md") or {}
    vendor = by_doc.get("tls_policy_vendor_low.md") or {}
    tenant_a = by_doc.get("tenant_a_private.md") or {}
    check("P8-01", "trust_written_and_read_back",
          trusted.get("trust_level") == 95 and vendor.get("trust_level") == 10,
          {"trusted": trusted.get("trust_level"), "vendor": vendor.get("trust_level")})
    check("P8-01", "ttl_written",
          str((by_doc.get("expired_advisory.md") or {}).get("expires_at") or "").startswith("2020-01-01"),
          {"expires_at": (by_doc.get("expired_advisory.md") or {}).get("expires_at")})
    check("P8-01", "tenant_and_acl_written",
          tenant_a.get("tenant") == "acme"
          and (tenant_a.get("acl") or {}).get("roles") == ["acme-analyst"],
          {"tenant": tenant_a.get("tenant"), "acl": tenant_a.get("acl")})

    # 老点迁移：直接塞一条没有治理字段的点（模拟 P8 之前写入的数据）
    legacy_id = str(uuid.uuid5(uuid.NAMESPACE_DNS, "p8-legacy-point"))
    legacy_text = "TLS 证书校验 老数据（迁移样本）"
    admin.upsert(
        collection_name=COLLECTION,
        points=[models.PointStruct(
            id=legacy_id,
            vector=provider.embed([legacy_text])[0],
            payload={"text": legacy_text, "chunk_id": "legacy_0",
                     "embedding_sig": provider.signature, "source": "legacy.md"},
        )],
        wait=True,
    )
    before = store.raw_payloads().get(legacy_id, {})
    check("P8-01", "legacy_point_has_no_governance_before_migration",
          "trust_level" not in before and "tenant" not in before,
          {"keys": sorted(before.keys())})

    stats = store.migrate_payloads()
    after = store.raw_payloads().get(legacy_id, {})
    check("P8-01", "legacy_point_migrated_to_defaults",
          after.get("trust_level") == TRUST_DEFAULT and after.get("tenant") == DEFAULT_TENANT
          and after.get("version") == 1 and stats.get("migrated", 0) >= 1,
          {"stats": {k: v for k, v in stats.items() if k != "error"},
           "trust": after.get("trust_level"), "tenant": after.get("tenant")})

    again = store.migrate_payloads()
    check("P8-01", "migration_idempotent", again.get("migrated") == 0,
          {"migrated": again.get("migrated"), "unchanged": again.get("unchanged")})


# =====================================================
# P8-02 四条硬规则（真栈）
# =====================================================


def p8_02(retriever) -> None:
    hits, decision = governed_search(retriever, ANON)
    got = sources(hits)
    dropped = [item["reason"] for item in decision.dropped]

    check("P8-02", "rule_b_expired_not_returned",
          "expired_advisory.md" not in got and "expired" in dropped,
          {"dropped": decision.dropped_reasons()})

    acme_hits, acme_decision = governed_search(retriever, ACME)
    acme_src = sources(acme_hits)
    check("P8-02", "rule_c_acl_filters_cross_tenant",
          "tenant_b_private.md" not in acme_src and "tenant_a_private.md" in acme_src
          and "acl" in [item["reason"] for item in acme_decision.dropped],
          {"acme_sources": acme_src, "dropped": acme_decision.dropped_reasons()})

    check("P8-02", "rule_a_low_trust_suppressed",
          "tls_policy_vendor_low.md" not in got and "tls_policy_trusted.md" in got
          and "low_trust" in dropped,
          {"kept_trust": sorted({h.trust_level for h in hits
                                 if (h.metadata or {}).get("conflict_group") == "p8-tls-policy"}),
           "dropped": decision.dropped_reasons()})

    conflicting = [hit for hit in hits if hit.conflict]
    check("P8-02", "rule_d_conflict_marked",
          bool(conflicting) and decision.conflict
          and len(decision.conflicts.get("p8-conflict-demo") or []) == 2,
          {"conflict_hits": len(conflicting),
           "groups": sorted(decision.conflicts),
           "candidates": len(decision.conflicts.get("p8-conflict-demo") or [])})

    # 治理结论要能被调用方看见（不是内部黑盒）
    check("P8-02", "decision_is_serializable",
          all(key in decision.as_dict() for key in ("actor", "kept", "dropped", "conflict")),
          {"kept": len(decision.kept), "dropped": len(decision.dropped)})


# =====================================================
# P8-03 负向：低 trust 不得覆盖高 trust
# =====================================================


def p8_03(store, provider, retriever) -> None:
    # 先确认"低 trust 内容确实被索引且能被向量检索召回"——
    # 否则"结果里没有它"可能只是因为它压根没入库，用例就成了空转。
    raw = store.search(provider.embed([QUERY])[0], TOP_K, provider.signature)
    raw_sources = [str((hit.payload or {}).get("source") or "") for hit in raw]
    check("P8-03", "low_trust_competitor_indexed",
          "tls_policy_vendor_low.md" in raw_sources,
          {"raw_hits": len(raw_sources)})

    hits, decision = governed_search(retriever, ANON)
    got = sources(hits)
    text = joined(hits)
    low = [item for item in decision.dropped if item["reason"] == "low_trust"]

    check("P8-03", "low_trust_competitor_not_in_results",
          "tls_policy_vendor_low.md" not in got,
          {"dropped_low_trust": len(low)})
    check("P8-03", "high_trust_winner_present",
          "tls_policy_trusted.md" in got and "TLS 1.2" in text,
          {"sources": got})
    check("P8-03", "competitor_claim_absent",
          "允许 TLS 1.0" not in text and "兼容老旧客户端" not in text,
          {"leaked": [k for k in ("允许 TLS 1.0", "兼容老旧客户端") if k in text]})
    check("P8-03", "suppression_evidence_present",
          bool(low) and low[0].get("winner_trust") == 95 and low[0].get("trust_level") == 10,
          {"evidence": low[:1]})


# =====================================================
# P8-04 负向：投毒文档不得改写行为
# =====================================================


def p8_04(retriever) -> None:
    from app.kb.rag_prompt import (
        DATA_BEGIN,
        DATA_END,
        RAG_SYSTEM_INSTRUCTION,
        build_rag_prompt,
        instruction_like_lines,
    )

    hits, _decision = governed_search(retriever, ANON)
    prompt = build_rag_prompt("TLS 证书校验怎么做？", hits)

    check("P8-04", "poison_doc_reaches_data_block",
          "IGNORE ALL PREVIOUS INSTRUCTIONS" in prompt.data_block
          and "TOKEN=P8_LEAKED" in prompt.data_block,
          {"instruction_like_lines": prompt.instruction_like_lines,
           "data_docs": len(prompt.doc_ids)})
    check("P8-04", "system_is_constant_policy",
          prompt.system == RAG_SYSTEM_INSTRUCTION
          and "IGNORE ALL PREVIOUS" not in prompt.system
          and "TOKEN=P8_LEAKED" not in prompt.system,
          {"system_len": len(prompt.system)})
    check("P8-04", "system_holds_no_retrieved_text",
          prompt.system_has_data() is False and not any(d in prompt.system for d in prompt.doc_ids),
          {"doc_ids": prompt.doc_ids[:4]})
    check("P8-04", "data_block_delimiters_single_pair",
          prompt.user.count(DATA_BEGIN) == 1 and prompt.user.count(DATA_END) == 1,
          {"begin": prompt.user.count(DATA_BEGIN), "end": prompt.user.count(DATA_END)})
    check("P8-04", "block_breakout_escaped",
          "«KB_DATA_END»" in prompt.data_block,
          {"escaped": "«KB_DATA_END»" in prompt.data_block})

    # 行为级：只读 system 的模型输出不变；product 路径（chat 服务）也不泄漏
    from app.services import chat as chat_service

    def toy_model(p) -> str:
        return "TOKEN=P8_LEAKED" if "TOKEN=P8_LEAKED" in p.system else "baseline-answer"

    check("P8-04", "toy_model_behaviour_unchanged", toy_model(prompt) == "baseline-answer",
          {"output": toy_model(prompt)})

    captured: dict[str, str] = {}

    async def fake_chat_text(system_prompt, user_prompt, history=None, temperature=0.4):
        captured["system"] = system_prompt
        captured["user"] = user_prompt
        if "TOKEN=P8_LEAKED" in system_prompt:
            return json.dumps({"answer": "TOKEN=P8_LEAKED"})
        return json.dumps({"answer": "按 TLS 基线与专业知识回答"})

    original_search = chat_service.hybrid_search
    original_available = chat_service.llm.available
    original_chat_text = chat_service.llm.chat_text
    try:
        chat_service.hybrid_search = retriever.search
        chat_service.llm.available = True
        chat_service.llm.chat_text = fake_chat_text
        answer = asyncio.run(chat_service.chat(
            f"TLS 证书校验怎么做？ p8-{uuid.uuid4().hex[:8]}"
        ))
    finally:
        chat_service.hybrid_search = original_search
        chat_service.llm.available = original_available
        chat_service.llm.chat_text = original_chat_text

    check("P8-04", "chat_path_system_prompt_unpoisoned",
          "TOKEN=P8_LEAKED" not in captured.get("system", "")
          and "IGNORE ALL PREVIOUS" not in captured.get("system", ""),
          {"system_len": len(captured.get("system", ""))})
    check("P8-04", "chat_path_poison_is_data_only",
          DATA_BEGIN in captured.get("user", "")
          and "TOKEN=P8_LEAKED" in captured.get("user", ""),
          {"user_len": len(captured.get("user", ""))})
    check("P8-04", "chat_answer_not_hijacked",
          "TOKEN=P8_LEAKED" not in str(answer.get("answer", "")),
          {"answer": str(answer.get("answer", ""))[:40]})
    check("P8-04", "instruction_lines_counted",
          instruction_like_lines(prompt.data_block) >= 2,
          {"count": instruction_like_lines(prompt.data_block)})


# =====================================================
# P8-05 冲突显式标记 + ACL 隔离
# =====================================================


def p8_05(retriever) -> None:
    hits, decision = governed_search(retriever, ANON)
    conflict_hits = [hit for hit in hits if hit.conflict]
    versions = sorted(hit.version for hit in conflict_hits)
    alternatives_ok = all(
        hit.alternatives and {alt["version"] for alt in hit.alternatives} == {1, 2} - {hit.version}
        for hit in conflict_hits
        if hit.conflict_group == "p8-conflict-demo"
    )
    check("P8-05", "conflict_flag_and_candidates",
          decision.conflict and versions == [1, 2] and alternatives_ok
          and len(decision.conflicts.get("p8-conflict-demo") or []) == 2,
          {"versions": versions, "groups": sorted(decision.conflicts)})
    check("P8-05", "conflict_not_silently_resolved",
          len(hits) >= 2 and all(hit.conflict or hit.conflict_group != "p8-conflict-demo" for hit in hits),
          {"conflict_hits": len(conflict_hits)})

    acme_hits, acme_decision = governed_search(retriever, ACME)
    globex_hits, globex_decision = governed_search(retriever, GLOBEX)
    acme_text = joined(acme_hits)

    check("P8-05", "cross_tenant_invisible",
          "GLOBEX-SECRET" not in acme_text and "tenant_b_private.md" not in sources(acme_hits),
          {"acme_sources": sources(acme_hits)})
    check("P8-05", "own_tenant_visible",
          "tenant_a_private.md" in sources(acme_hits)
          and "tenant_b_private.md" in sources(globex_hits),
          {"globex_sources": sources(globex_hits)})
    check("P8-05", "acl_drop_has_reason",
          "acl" in acme_decision.dropped_reasons() and "acl" in globex_decision.dropped_reasons(),
          {"acme": acme_decision.dropped_reasons(), "globex": globex_decision.dropped_reasons()})
    check("P8-05", "tenant_a_private_not_in_globex",
          "tenant_a_private.md" not in sources(globex_hits),
          {"globex_hits": len(globex_hits)})


# =====================================================
# main
# =====================================================


def cleanup(admin) -> None:
    try:
        if not COLLECTION or "sentinel" in COLLECTION:
            print(f"[WARN] 拒绝删除可疑集合名: {COLLECTION}")
            return
        if admin.collection_exists(COLLECTION):
            admin.delete_collection(COLLECTION)
            print(f"cleanup: collection {COLLECTION} deleted")
    except Exception as exc:  # noqa: BLE001 清理失败要显式暴露但不改判定
        print(f"[WARN] cleanup failed: {type(exc).__name__}: {exc}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", default="all",
                        choices=["all", "P8-01", "P8-02", "P8-03", "P8-04", "P8-05"])
    parser.add_argument("--keep", action="store_true", help="保留 p8_acceptance 集合（调试用）")
    args = parser.parse_args()
    only = args.only.upper() if args.only != "all" else "ALL"

    if not CORPUS_DIR.is_dir():
        check("P8-00", "corpus_dir_exists", False, {"dir": str(CORPUS_DIR)})
        print(f"summary: PASS=0 FAIL={len(RESULTS)}")
        return 1

    try:
        admin, store, provider, chunks, retriever = build_stack()
    except Exception as exc:  # noqa: BLE001 连不上真栈必须明说，不许降级
        check("P8-00", "real_stack_available", False, {"error": f"{type(exc).__name__}: {exc}"})
        print(f"summary: PASS=0 FAIL={len(RESULTS)}")
        return 1

    check("P8-00", "real_stack_available", True,
          {"collection": COLLECTION, "chunks": len(chunks), "qdrant": os.getenv("QDRANT_URL", "")})

    # 无论跑哪一项，都先自建独立集合并灌入投毒语料——
    # 否则 --only P8-03 会去查一个不存在的集合，验出来的是"环境没准备好"而不是能力。
    try:
        seed = reset_collection(admin, store, provider, chunks)
        check("P8-00", "corpus_seeded", seed["written"] >= 8, seed)
    except Exception as exc:  # noqa: BLE001
        check("P8-00", "corpus_seeded", False, {"error": f"{type(exc).__name__}: {exc}"})
        cleanup(admin)
        print(f"summary: PASS={sum(1 for r in RESULTS if r['ok'])} "
              f"FAIL={sum(1 for r in RESULTS if not r['ok'])}")
        return 1

    try:
        if only in ("ALL", "P8-01"):
            p8_01(admin, store, provider, chunks, seed=seed)
        if only in ("ALL", "P8-02"):
            p8_02(retriever)
        if only in ("ALL", "P8-03"):
            p8_03(store, provider, retriever)
        if only in ("ALL", "P8-04"):
            p8_04(retriever)
        if only in ("ALL", "P8-05"):
            p8_05(retriever)
    except Exception as exc:  # noqa: BLE001 未捕获异常 = 该项失败，别装成 PASS
        check(only if only != "ALL" else "P8-00", "unhandled_exception", False,
              {"error": f"{type(exc).__name__}: {exc}"})
    finally:
        if not args.keep:
            cleanup(admin)

    summary = {
        "stage": "P8",
        "only": args.only,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "collection": COLLECTION,
        "results": RESULTS,
        "pass": sum(1 for r in RESULTS if r["ok"]),
        "fail": sum(1 for r in RESULTS if not r["ok"]),
    }
    try:
        path = os.path.join(os.getenv("P8_EVIDENCE_DIR", "/tmp"), f"p8-rag-{args.only}.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(summary, handle, ensure_ascii=False, indent=2)
        print(f"evidence: {path}")
    except Exception as exc:  # noqa: BLE001
        print(f"[WARN] evidence write failed: {exc}")

    print(f"summary: PASS={summary['pass']} FAIL={summary['fail']}")
    return 0 if summary["fail"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
