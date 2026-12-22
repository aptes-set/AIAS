# Sentinel-X AI platform image (python slim, non-root)
# 2026-12-10 (L6 9 B2): Python version parameterized; default stays 3.11.
# NOTE: this host cannot reach registry (docker pull times out), so B2 uses the
# locally available python:3.13-slim; 3.12 would need an offline image import.
ARG PYTHON_VERSION=3.11
FROM python:${PYTHON_VERSION}-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PLAYWRIGHT_BROWSERS_PATH=/app/ms-playwright

WORKDIR /app

# P6: WeasyPrint 系统依赖（PDF 渲染）
RUN apt-get update && apt-get install -y --no-install-recommends \
        libpango-1.0-0 \
        libpangoft2-1.0-0 \
        libcairo2 \
        libgdk-pixbuf-2.0-0 \
        libffi-dev \
        shared-mime-info \
        fonts-noto-cjk \
        libnss3 \
        libnspr4 \
        libatk1.0-0 \
        libatk-bridge2.0-0 \
        libcups2 \
        libdrm2 \
        libxkbcommon0 \
        libxcomposite1 \
        libxdamage1 \
        libxfixes3 \
        libxrandr2 \
        libgbm1 \
        libasound2 \
        libdbus-1-3 \
    && rm -rf /var/lib/apt/lists/*

# 先装依赖再拷贝源码，充分利用 Docker 层缓存
# 镜像源可用 build-arg 覆盖（默认 PyPI；国内可传阿里/清华）
ARG PIP_INDEX_URL=https://pypi.org/simple
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt -i ${PIP_INDEX_URL}

# M6: 预下载 Chromium 到 /app/ms-playwright（最后 chown 给 appuser）
# 说明：playwright 的 azureedge 下载域名已下线（返回 400 GatewayExceptionResponse），
# 必须用 cdn.playwright.dev；国内网络可通过 build-arg 覆盖成镜像站。
ARG PLAYWRIGHT_DOWNLOAD_HOST=https://cdn.playwright.dev
RUN PLAYWRIGHT_DOWNLOAD_HOST=${PLAYWRIGHT_DOWNLOAD_HOST} \
    python -m playwright install chromium

COPY app ./app
COPY services ./services
# 预置示例知识文档，容器内可直接运行导入脚本填充 Qdrant
COPY knowledge ./knowledge
COPY reference ./reference

# 非 root 运行，缩小容器攻击面
RUN useradd --create-home --shell /usr/sbin/nologin appuser \
    && chown -R appuser:appuser /app
USER appuser

EXPOSE 8100

# 容器内自检：/health 返回 200 视为存活（仅访问自身回环地址）
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8100/health', timeout=3).status == 200 else 1)"

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8100"]
