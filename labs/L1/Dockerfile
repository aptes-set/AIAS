# syntax=docker/dockerfile:1
#
# AIAS L1 变体靶场（故意有漏洞，仅本地/ sentinel-net 使用）
# 构建：docker compose -f docker-compose.lab-l1.yml build
# 默认走 pypi.org；国内网络可通过 build arg 覆盖：
#   docker compose build --build-arg PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
FROM python:3.11-slim

ARG PIP_INDEX_URL=https://pypi.org/simple

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    LAB_PORT=18100 \
    LAB_DIR=/lab

# curl 只用于 HEALTHCHECK（compose 的 healthcheck 与 docker inspect 都依赖它）
RUN apt-get update \
 && apt-get install -y --no-install-recommends curl \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /lab
COPY requirements.txt /lab/requirements.txt
RUN pip install --no-cache-dir -i "${PIP_INDEX_URL}" -r /lab/requirements.txt

COPY app.py /lab/app.py

EXPOSE 18100
HEALTHCHECK --interval=5s --timeout=3s --start-period=10s --retries=12 \
    CMD curl -fsS http://127.0.0.1:18100/healthz || exit 1

CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "18100", "--log-level", "info"]
