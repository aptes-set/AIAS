# syntax=docker/dockerfile:1

# ==========================================================================
# N-20：trivy 漏洞库烘焙（builder stage，必须先于运行镜像声明）
# ==========================================================================
# 为什么单独 stage：下载 db 只需要 trivy + wget，没必要让最终镜像背着构建期的
# apt 列表/临时文件；运行镜像只 COPY ``/root/.cache/trivy/db`` 这一份数据。
#
# 为什么失败必须让 build 失败：镜像"装了 trivy 但没有库"时，运行时只剩
# ``--skip-db-update`` 一条路 —— 扫镜像只能列层、给不出 CVE，历史上被模型当成
# "0 漏洞"（N-20）。所以这里两条硬线：
#   1. ``|| exit 1``：下载失败立即失败，绝不"装好就过"；
#   2. ``test -s``：下完校验文件真的落盘（0 字节也算失败）。
FROM python:3.13-slim AS trivy-db

ARG TRIVY_VERSION=0.77.0

RUN export http_proxy="${HTTP_PROXY:-}" https_proxy="${HTTPS_PROXY:-}" \
           HTTP_PROXY="${HTTP_PROXY:-}" HTTPS_PROXY="${HTTPS_PROXY:-}" ; \
    apt-get update && apt-get install -y --no-install-recommends ca-certificates wget \
    && rm -rf /var/lib/apt/lists/*

RUN export http_proxy="${HTTP_PROXY:-}" https_proxy="${HTTPS_PROXY:-}" \
           HTTP_PROXY="${HTTP_PROXY:-}" HTTPS_PROXY="${HTTPS_PROXY:-}" ; \
    wget -q "https://github.com/aquasecurity/trivy/releases/download/v${TRIVY_VERSION}/trivy_${TRIVY_VERSION}_Linux-64bit.tar.gz" -O /tmp/trivy.tgz \
 && tar -xzf /tmp/trivy.tgz -C /usr/local/bin trivy \
 && chmod +x /usr/local/bin/trivy \
 && rm -f /tmp/trivy.tgz \
 && trivy --version

# 离线漏洞库快照（传输约 150MB / 落盘后 ~2GB，含 metadata.json）
RUN export http_proxy="${HTTP_PROXY:-}" https_proxy="${HTTPS_PROXY:-}" \
           HTTP_PROXY="${HTTP_PROXY:-}" HTTPS_PROXY="${HTTPS_PROXY:-}" ; \
    trivy image --download-db-only --cache-dir /root/.cache/trivy \
    || { echo "FATAL N-20: trivy db download failed" >&2; exit 1; } ; \
    test -s /root/.cache/trivy/db/trivy.db \
    || { echo "FATAL N-20: /root/.cache/trivy/db/trivy.db missing after download" >&2; exit 1; } ; \
    ls -l /root/.cache/trivy/db

# ==========================================================================
# 运行镜像（trivy/kube-bench 侧车，也是 engine 本体）
# ==========================================================================
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    NUCLEI_TEMPLATES_DIR=/app/nuclei-templates \
    KUBE_BENCH_NODE_REPORT=/app/data/kube-bench/node-report.json \
    TRIVY_CACHE_DIR=/app/.trivy-cache

WORKDIR /app

RUN export http_proxy="${HTTP_PROXY:-}" https_proxy="${HTTPS_PROXY:-}" \
           HTTP_PROXY="${HTTP_PROXY:-}" HTTPS_PROXY="${HTTPS_PROXY:-}" ; \
    apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates curl wget unzip \
        sqlmap \
        nmap \
        perl \
        libnet-ssleay-perl \
    && rm -rf /var/lib/apt/lists/*

# Debian trixie 已移除 nikto 包，改从上游源码安装（Perl 脚本）
ARG NIKTO_REF=master
RUN export http_proxy="${HTTP_PROXY:-}" https_proxy="${HTTPS_PROXY:-}" \
           HTTP_PROXY="${HTTP_PROXY:-}" HTTPS_PROXY="${HTTPS_PROXY:-}" ; \
    wget -q "https://github.com/sullo/nikto/archive/refs/heads/${NIKTO_REF}.tar.gz" -O /tmp/nikto.tgz \
 && mkdir -p /opt/nikto \
 && tar -xzf /tmp/nikto.tgz -C /opt/nikto --strip-components=1 \
 && chmod +x /opt/nikto/program/nikto.pl \
 && ln -sf /opt/nikto/program/nikto.pl /usr/local/bin/nikto \
 && rm /tmp/nikto.tgz

ARG NUCLEI_VERSION=3.3.7
ARG FFUF_VERSION=2.1.0

RUN export http_proxy="${HTTP_PROXY:-}" https_proxy="${HTTPS_PROXY:-}" ; \
    wget -q "https://github.com/projectdiscovery/nuclei/releases/download/v${NUCLEI_VERSION}/nuclei_${NUCLEI_VERSION}_linux_amd64.zip" -O /tmp/nuclei.zip \
    && unzip -q /tmp/nuclei.zip -d /usr/local/bin/ \
    && chmod +x /usr/local/bin/nuclei \
    && rm /tmp/nuclei.zip

RUN export http_proxy="${HTTP_PROXY:-}" https_proxy="${HTTPS_PROXY:-}" ; \
    wget -q "https://github.com/ffuf/ffuf/releases/download/v${FFUF_VERSION}/ffuf_${FFUF_VERSION}_linux_amd64.tar.gz" -O /tmp/ffuf.tar.gz \
    && tar -xzf /tmp/ffuf.tar.gz -C /usr/local/bin/ ffuf \
    && chmod +x /usr/local/bin/ffuf \
    && rm /tmp/ffuf.tar.gz

# P12-D：云原生扫描器（trivy / kube-bench）。
# docker build 不继承系统代理：必须显式 --build-arg HTTP_PROXY=... --build-arg HTTPS_PROXY=...
# （compose 侧 build.args 已接好）。装完当场 --version 自证，缺二进制直接构建失败。
ARG TRIVY_VERSION=0.77.0
ARG KUBE_BENCH_VERSION=0.16.0

RUN export http_proxy="${HTTP_PROXY:-}" https_proxy="${HTTPS_PROXY:-}" \
           HTTP_PROXY="${HTTP_PROXY:-}" HTTPS_PROXY="${HTTPS_PROXY:-}" ; \
    wget -q "https://github.com/aquasecurity/trivy/releases/download/v${TRIVY_VERSION}/trivy_${TRIVY_VERSION}_Linux-64bit.tar.gz" -O /tmp/trivy.tgz \
 && tar -xzf /tmp/trivy.tgz -C /usr/local/bin trivy \
 && chmod +x /usr/local/bin/trivy \
 && ln -sf /usr/local/bin/trivy /usr/bin/trivy \
 && rm -f /tmp/trivy.tgz \
 && trivy --version

# N-20：把 builder stage 下好的漏洞库搬进运行镜像（单层 COPY，不做 cp 以免翻倍）。
# 库落在 trivy 的 ``--cache-dir`` 语义位置：/app/.trivy-cache/db/trivy.db。
# 数字 uid/gid = 后面 useradd 创建的 sentinel（10002），避免 COPY 后还要 chown。
COPY --from=trivy-db --chown=10002:10002 /root/.cache/trivy/db /app/.trivy-cache/db

# 落盘自证：库没进来就让 build 失败（"装了 trivy 没库"= N-20 的假成功）
RUN test -s /app/.trivy-cache/db/trivy.db \
 && echo "N-20 trivy db baked:" \
 && ls -l /app/.trivy-cache/db/*.db /app/.trivy-cache/db/metadata.json

RUN export http_proxy="${HTTP_PROXY:-}" https_proxy="${HTTPS_PROXY:-}" \
           HTTP_PROXY="${HTTP_PROXY:-}" HTTPS_PROXY="${HTTPS_PROXY:-}" ; \
    wget -q "https://github.com/aquasecurity/kube-bench/releases/download/v${KUBE_BENCH_VERSION}/kube-bench_${KUBE_BENCH_VERSION}_linux_amd64.tar.gz" -O /tmp/kube-bench.tgz \
 && mkdir -p /tmp/kb \
 && tar -xzf /tmp/kube-bench.tgz -C /tmp/kb \
 && install -m 0755 /tmp/kb/kube-bench /usr/local/bin/kube-bench \
 && ln -sf /usr/local/bin/kube-bench /usr/bin/kube-bench \
 && mkdir -p /etc/kube-bench \
 && cp -r /tmp/kb/cfg /etc/kube-bench/cfg \
 && rm -rf /tmp/kb /tmp/kube-bench.tgz \
 && kube-bench version

RUN export http_proxy="${HTTP_PROXY:-}" https_proxy="${HTTPS_PROXY:-}" ; \
    nuclei -update-templates -ud /app/nuclei-templates -silent || true

COPY requirements.txt ./
RUN export http_proxy="${HTTP_PROXY:-}" https_proxy="${HTTPS_PROXY:-}" \
           HTTP_PROXY="${HTTP_PROXY:-}" HTTPS_PROXY="${HTTPS_PROXY:-}" ; \
    pip install --no-cache-dir -r requirements.txt --index-url https://pypi.org/simple

# CP-3：impacket（RDP NLA/CredSSP 凭据校验、SMB 兜底）、pysnmp（SNMP 备选）、python-tds
RUN export http_proxy="${HTTP_PROXY:-}" https_proxy="${HTTPS_PROXY:-}" \
           HTTP_PROXY="${HTTP_PROXY:-}" HTTPS_PROXY="${HTTPS_PROXY:-}" ; \
    pip install --no-cache-dir impacket pysnmp python-tds --index-url https://pypi.org/simple

COPY main.py config.py ./
COPY core ./core
COPY utils ./utils
COPY plugins ./plugins
COPY data ./data
COPY fingerprints.json subdomain_dict.txt ./

RUN groupadd --gid 10002 sentinel \
 && useradd --uid 10002 --gid sentinel --create-home --shell /usr/sbin/nologin sentinel \
 && mkdir -p /app/data /app/logs /app/nuclei-templates \
 && chown -R sentinel:sentinel /app

USER sentinel

EXPOSE 8081

CMD ["python", "main.py"]