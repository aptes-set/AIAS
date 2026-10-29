# syntax=docker/dockerfile:1
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    NUCLEI_TEMPLATES_DIR=/app/nuclei-templates

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates curl wget unzip \
        sqlmap \
        nmap \
        perl \
        libnet-ssleay-perl \
    && rm -rf /var/lib/apt/lists/*

# Debian trixie 已移除 nikto 包，改从上游源码安装（Perl 脚本）
ARG NIKTO_REF=master
RUN wget -q "https://github.com/sullo/nikto/archive/refs/heads/${NIKTO_REF}.tar.gz" -O /tmp/nikto.tgz \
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

RUN export http_proxy="${HTTP_PROXY:-}" https_proxy="${HTTPS_PROXY:-}" ; \
    nuclei -update-templates -ud /app/nuclei-templates -silent || true

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt --index-url https://pypi.org/simple

# CP-3：impacket（RDP NLA/CredSSP 凭据校验、SMB 兜底）、pysnmp（SNMP 备选）、python-tds
RUN pip install --no-cache-dir impacket pysnmp python-tds --index-url https://pypi.org/simple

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