"""CP-4 路由注册检查（容器内运行，退出码 0 = 全部注册）。

注意：当前 FastAPI 版本用 `_IncludedRouter` 惰性挂载，`app.routes` 顶层不展开，
必须走 `app.openapi()["paths"]` 才能看到 include_router 进来的真实路径。
"""
from __future__ import annotations

import json
import sys

REQUIRED = (
    "/api/v1/agent/users/{user_id}/pentest/plan",
    "/api/v1/agent/users/{user_id}/pentest/jwt/analyze",
    "/api/v1/agent/users/{user_id}/pentest/reflection",
    "/api/v1/agent/users/{user_id}/pentest/attack-chain",
    "/api/v1/agent/users/{user_id}/pentest/business/analyze",
    "/api/v1/agent/users/{user_id}/pentest/{task_id}/dag",
)


def main() -> int:
    from app.main import app

    paths = set(app.openapi().get("paths", {}))
    missing = [p for p in REQUIRED if p not in paths]
    print(json.dumps({
        "total_paths": len(paths),
        "pentest_routes": sorted(p for p in paths if "pentest" in p),
        "missing": missing,
    }, ensure_ascii=False))
    return 0 if not missing else 1


if __name__ == "__main__":
    sys.exit(main())
