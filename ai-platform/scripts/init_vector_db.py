"""Qdrant 业务集合初始化脚本（幂等，可重复执行）。

用法（在 ai-platform 目录）：
    python scripts/init_vector_db.py

创建四个业务集合：
    sentinel_vulnerability / sentinel_cve /
    sentinel_scan_history / sentinel_code_pattern
（QDRANT_URL 未配置或服务不可达时输出提示并以非零码退出。）
"""
import sys

sys.path.insert(0, ".")

from app.vector.collection_manager import COLLECTIONS, CollectionManager  # noqa: E402
from app.vector.qdrant_client import get_qdrant_client  # noqa: E402


def main() -> int:
    client = get_qdrant_client()
    if client is None:
        print("[FAIL] Qdrant 不可用：请检查 QDRANT_URL（如 http://qdrant:6333）与服务状态")
        return 1
    manager = CollectionManager(client)
    results = manager.ensure_all()
    print("---- 业务向量集合初始化结果 ----")
    for spec in COLLECTIONS:
        print(f"[{results.get(spec.name, '?').upper():>8}] {spec.name} — {spec.description}")
    stats = manager.stats()
    print("---- 集合点数统计 ----")
    for name, count in stats.items():
        print(f"{name}: {count if count is not None else 'N/A'}")
    print("RESULT: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
