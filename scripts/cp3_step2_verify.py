"""CP-3 Step 2 容器内验证（只读，不打印密钥）。

在 sentinel-ai 容器内运行:
    python /tmp/cp3_step2_verify.py
"""
import json
import sys
import urllib.request

fails = []


def check(name, cond, detail=""):
    tag = "[PASS]" if cond else "[FAIL]"
    print(f"{tag} {name} {detail}".rstrip())
    if not cond:
        fails.append(name)


# 1. config.py 三字段
from app.config import settings

for f in ("deepseek_api_key", "deepseek_base_url", "deepseek_model"):
    check(f"config.{f}_exists", hasattr(settings, f))

print(f"[INFO] deepseek_base_url={settings.deepseek_base_url}")
print(f"[INFO] deepseek_model={settings.deepseek_model}")

# 2. llm._resolve_credentials() 返回 deepseek 三元组
from app import llm as llm_module

llm_client = llm_module.llm
try:
    key, url, model = llm_client._resolve_credentials()
    key_len = len(key or "")
    check("resolve_credentials_url_deepseek", "deepseek.com" in url, f"url={url}")

    # P0-6: key 形态检查（不打印密钥）
    import re

    shape_ok = bool(
        re.fullmatch(r"sk-[A-Za-z0-9_\-]{20,}", key or "")
    )
    print(
        f"[INFO] key_len={key_len} starts_sk={(key or '').startswith('sk-')} "
        f"shape_ok={shape_ok} model={model}"
    )
    if not shape_ok:
        print("[WARN] P0-6: DEEPSEEK_API_KEY 形态异常（Step 3 会 401）")
except Exception as e:  # noqa: BLE001
    check("resolve_credentials", False, repr(e))

# 3. /health
try:
    with urllib.request.urlopen("http://127.0.0.1:8100/health", timeout=5) as r:
        check("http_health", r.status == 200, f"status={r.status}")
except Exception as e:  # noqa: BLE001
    check("http_health", False, repr(e))

# 4. FastAPI 路由数量（app.main 已 import 成功）
try:
    from app.main import app as fastapi_app

    n = len(fastapi_app.routes)
    check("routes_registered", n > 10, f"routes={n}")
except Exception as e:  # noqa: BLE001
    check("routes_registered", False, repr(e))

print(json.dumps({"fails": fails}, ensure_ascii=False))
sys.exit(1 if fails else 0)
