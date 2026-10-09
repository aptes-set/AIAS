# syntax=docker/dockerfile:1
# =============================================================
# Sentinel-X 扫描引擎（Python 3.11）镜像
# 构建上下文由 docker-compose.yml 的 additional_contexts 提供：
#   project = ./sentinel-x-engine
# =============================================================

FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# 先装依赖，利用层缓存
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple

# 复制引擎代码与数据文件（venv / __pycache__ 等由 .dockerignore 排除）
COPY main.py config.py ./
COPY core ./core
COPY utils ./utils
COPY plugins ./plugins
COPY data ./data
COPY fingerprints.json subdomain_dict.txt ./

# 非 root 用户运行；scapy 原始套件扫描依赖容器默认的 NET_RAW 能力
RUN groupadd --gid 10002 sentinel \
 && useradd --uid 10002 --gid sentinel --create-home --shell /usr/sbin/nologin sentinel \
 && mkdir -p /app/data /app/logs \
 && chown -R sentinel:sentinel /app

USER sentinel

CMD ["python", "main.py"]
