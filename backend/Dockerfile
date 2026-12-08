# syntax=docker/dockerfile:1
# =============================================================
# Sentinel-X 后端（Spring Boot 3.x / Java 17）生产镜像
# 构建上下文由 docker-compose.yml 的 additional_contexts 提供：
#   project = ./sentinel-x
# =============================================================

# ---------- 阶段 1：Maven 构建 ----------
FROM maven:3.9-eclipse-temurin-17 AS build
WORKDIR /build

# 先复制 pom.xml 单独解析依赖，利用 Docker 层缓存加速重复构建
COPY pom.xml ./
RUN mvn -B -q dependency:go-offline || true

COPY src ./src
RUN mvn -B -DskipTests package

# ---------- 阶段 2：精简运行时 ----------
FROM eclipse-temurin:17-jre-jammy

# curl 供容器健康检查使用；libbrotli1 显式升级到 Ubuntu 安全修复版
# （CVE-2026-111497，fixed 1.0.9-2ubuntu0.1）
#
# P5-09：镜像里补 fonts-noto-cjk 作为 PDF 中文兜底字体（契约 §4 要求 backend 镜像也装）。
# PDF 实际由 AI 服务的 WeasyPrint 渲染，这里只做兜底，因此字体安装失败不允许阻断构建：
#   1) 第一次尝试带 fonts-noto-cjk；
#   2) 第二次无条件补齐 curl / libbrotli1（字体装不上也要保证容器健康检查可用）。
RUN apt-get update \
 && (apt-get install -y --no-install-recommends curl libbrotli1 fonts-noto-cjk \
     || echo "WARN: fonts-noto-cjk install failed (PDF CJK fallback font missing; AI renderer is the main path)") \
 && (apt-get install -y --no-install-recommends curl libbrotli1 \
     || echo "WARN: curl/libbrotli1 install failed") \
 && rm -rf /var/lib/apt/lists/* \
 && groupadd --gid 10001 sentinel \
 && useradd --uid 10001 --gid sentinel --create-home --shell /usr/sbin/nologin sentinel

WORKDIR /app
COPY --from=build /build/target/sentinel-x-*.jar /app/app.jar

RUN mkdir -p /app/logs /app/tmp \
 && chown -R sentinel:sentinel /app

# 非 root 用户运行
USER sentinel

EXPOSE 8080

ENV JAVA_OPTS="-XX:MaxRAMPercentage=75.0 -XX:+UseG1GC -Djava.io.tmpdir=/app/tmp"

ENTRYPOINT ["sh", "-c", "exec java $JAVA_OPTS -jar /app/app.jar"]
