#!/bin/sh
# B17: 在 CI 同款容器（python:3.11-slim）里装一遍 requirements.txt 并验证可 import。
# 与 .github/workflows/skills.yml 的「安装依赖」步骤同一行命令，只是换成固定镜像、
# 脱离本机 Python（本机只有 3.10 / 3.13：3.10 装不上 pillow>=13，3.13 没有 greenlet<4 的 wheel）。
#
# 超时/重试：容器内下载 files.pythonhosted.org 可能很慢，给足超时；可用 PIP_INDEX_URL 换源。
set -eu
python -V
python -m pip install --upgrade pip >/dev/null || true
python -m pip install --no-cache-dir \
  --default-timeout="${PIP_TIMEOUT:-300}" --retries 3 -r requirements.txt
python - <<'PY'
# 只 import requirements.txt 里真的有的包（第一次写成含 pandas → 明明装成功却报
# ModuleNotFoundError，是清单写错不是安装失败）。
import importlib
for name in ("fastapi", "uvicorn", "httpx", "pydantic", "yaml", "redis",
             "playwright", "cryptography", "pymysql", "pytest"):
    mod = importlib.import_module(name)
    print(f"IMPORT-OK {name} {getattr(mod, '__version__', '?')}")
PY
