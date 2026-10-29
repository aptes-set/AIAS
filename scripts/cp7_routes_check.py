"""CP-7 路由注册检查（容器内跑，避免 PowerShell 传参丢引号）。"""

from app.main import app

NEED = {
    "/api/v1/cve/stats",
    "/api/v1/cve/fingerprint",
    "/api/v1/cve/search",
    "/api/v1/cve/experience",
}


def main() -> int:
    paths = set(app.openapi()["paths"])
    missing = sorted(NEED - paths)
    print(f"total={len(paths)} missing={missing}")
    return 0 if not missing else 1


if __name__ == "__main__":
    raise SystemExit(main())
