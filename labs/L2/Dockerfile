# syntax=docker/dockerfile:1
#
# AIAS L2 内网靶场镜像（edge / app / db 三个容器共用，靠 command 区分进程）。
# 故意保留"登录后可见的代理入口"，只用于本地 + sentinel-net 验收。
#
# 构建：docker compose -f docker-compose.lab-l2.yml build
# 国内网络可用 build arg 换源：
#   docker compose build --build-arg PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
FROM python:3.11-slim

ARG PIP_INDEX_URL=https://pypi.org/simple

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    LAB_INTERNAL_CIDR=172.30.77.0/24

# curl 只用于 HEALTHCHECK（docker inspect 依赖它）
RUN apt-get update \
 && apt-get install -y --no-install-recommends curl \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /lab
COPY requirements.txt /lab/requirements.txt
RUN pip install --no-cache-dir -i "${PIP_INDEX_URL}" -r /lab/requirements.txt

COPY edge.py /lab/edge.py
COPY app_internal.py /lab/app_internal.py
COPY db_internal.py /lab/db_internal.py

CMD ["uvicorn", "edge:app", "--host", "0.0.0.0", "--port", "18200", "--log-level", "info"]
