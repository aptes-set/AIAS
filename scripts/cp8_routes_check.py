"""CP-8 路由注册检查（容器内跑）。"""

from app.main import app

NEED = {
    "/api/v1/ai-security/detect",
    "/api/v1/ai-security/document",
    "/api/v1/ai-security/redact",
    "/api/v1/ai-security/guard",
    "/api/v1/ai-security/scan",
}


def main() -> int:
    paths = set(app.openapi()["paths"])
    missing = sorted(NEED - paths)
    print(f"total={len(paths)} missing={missing}")
    return 0 if not missing else 1


if __name__ == "__main__":
    raise SystemExit(main())
