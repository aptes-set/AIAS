# syntax=docker/dockerfile:1
# =============================================================
# Sentinel-X 前端（Vue3 + Vite + TypeScript）多阶段构建
# 构建上下文由 docker-compose.yml 的 additional_contexts 提供：
#   project = ./sentinel-x-frontend
#
# 说明：项目使用 Vite 8，官方要求 Node >= 20.19，因此构建阶段
# 使用 node:22-alpine（Node 18 无法完成 vue-tsc/vite 构建）。
# =============================================================

# ---------- 阶段 1：Node 构建 ----------
FROM node:22-alpine AS build
WORKDIR /build

# 显式复制构建所需文件，避免把本地 node_modules 带进镜像
COPY package.json package-lock.json ./
RUN npm ci --registry=https://registry.npmjs.org --no-audit --no-fund

COPY index.html vite.config.ts tsconfig.json tsconfig.app.json tsconfig.node.json ./
COPY public ./public
COPY src ./src

RUN npm run build

# ---------- 阶段 2：Nginx 1.25 运行 ----------
FROM nginx:1.25-alpine

RUN apk add --no-cache openssl bash

COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY entrypoint.sh /entrypoint.sh
RUN sed -i 's/\r$//' /entrypoint.sh /etc/nginx/conf.d/default.conf
RUN chmod +x /entrypoint.sh

COPY --from=build /build/dist /usr/share/nginx/html

EXPOSE 80 443

# entrypoint 会在 certs 目录缺失证书时生成自签名证书，然后启动 nginx
ENTRYPOINT ["/entrypoint.sh"]
