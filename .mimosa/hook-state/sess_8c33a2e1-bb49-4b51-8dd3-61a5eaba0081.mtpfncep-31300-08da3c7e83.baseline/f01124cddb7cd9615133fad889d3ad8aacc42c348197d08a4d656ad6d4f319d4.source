#!/bin/sh
# Sentinel-X 前端容器入口：
# 1. 若 certs 目录没有证书，则生成自签名证书保证开箱可用（生产请替换为正式证书）
# 2. 前台启动 nginx
set -e

CERT_DIR=/etc/nginx/certs

if [ ! -f "$CERT_DIR/fullchain.pem" ] || [ ! -f "$CERT_DIR/privkey.pem" ]; then
    echo "[entrypoint] 未检测到 TLS 证书，正在生成自签名证书（仅供测试，请尽快替换为正式证书）..."
    mkdir -p "$CERT_DIR"
    openssl req -x509 -nodes -newkey rsa:2048 -days 365 \
        -keyout "$CERT_DIR/privkey.pem" \
        -out "$CERT_DIR/fullchain.pem" \
        -subj "/CN=sentinel-x.local" \
        -addext "subjectAltName=DNS:localhost,DNS:sentinel-x.local,IP:127.0.0.1"
    echo "[entrypoint] 自签名证书已生成至 $CERT_DIR"
fi

exec nginx -g 'daemon off;'
