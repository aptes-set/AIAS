#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Sentinel-X V4.0 项目结构检查脚本

检查项：目录完整性（源码仓库标准布局）/ 关键文件 / 配置有效性 / 依赖清单
输出：逐项 PASS / FAIL，全部通过退出码 0。
用法：python scripts/check_project.py
      根目录自动探测（当前目录 -> 上级目录 -> 同级 sentinel-projects）
"""
import json
import os
import sys

results = []
SOURCE_DIRS = [
    "engine", "ai-platform", "backend", "frontend",
    "sentinel-x", "sentinel-x-engine", "sentinel-x-frontend",
    "docs", "migration", "scripts",
]
KEY_FILES = [
    "backend/Dockerfile",
    "engine/Dockerfile",
    "frontend/Dockerfile",
    "frontend/nginx.conf",
    "frontend/entrypoint.sh",
    "ai-platform/Dockerfile",
    "sentinel-x/pom.xml",
    "sentinel-x-engine/main.py",
    "sentinel-x-engine/config.py",
    "sentinel-x-engine/fingerprints.json",
    "sentinel-x-frontend/package.json",
    "sentinel-x-frontend/package-lock.json",
    "sentinel-x-frontend/vite.config.ts",
    "ai-platform/app/main.py",
    "ai-platform/requirements.txt",
    "ai-platform/knowledge",
    "scripts/check_environment.py",
    "scripts/check_project.py",
]
DOCKER_FILES = [
    "docker-compose.yml",
    "docker-compose.monitoring.yml",
    "deploy.sh", "deploy.ps1", "rollback.sh", "health-check.sh",
    "mysql/README.md",   # P0-1: schema 由 backend Flyway 拥有，不再有 init.sql
    "prometheus/prometheus.yml", "prometheus/alerts.yml",
    "nginx/nginx.conf", "env/.env.example", "README.md",
]


def record(name, ok, detail=""):
    results.append((bool(ok), name, detail))
    mark = "[PASS]" if ok else "[FAIL]"
    print(f"{mark} {name}" + (f" —— {detail}" if detail else ""))
    return ok


def normalize(path):
    """规范化绝对路径，消除符号链接与相对成分。"""
    return os.path.realpath(os.path.abspath(path))


def detect_root():
    """探测源码仓库根目录：当前目录 -> 上级目录 -> 同级 sentinel-projects。"""
    cwd = normalize(os.getcwd())
    parent = os.path.dirname(cwd)
    candidates = (
        cwd,
        parent,
        normalize(os.path.join(parent, "sentinel-projects")),
        normalize(os.path.join(cwd, "sentinel-projects")),
    )
    for cand in candidates:
        if os.path.isfile(os.path.join(cand, "sentinel-x", "pom.xml")):
            return cand
    return cwd


def find_docker_root(root):
    """定位 Docker 部署仓库：源码仓库内嵌或同级目录。"""
    parent = os.path.dirname(root)
    for cand in (
        normalize(os.path.join(root, "sentinel-docker")),
        normalize(os.path.join(parent, "sentinel-docker")),
    ):
        if os.path.isdir(cand):
            return cand
    return None


def main():
    root = detect_root()
    print("=" * 60)
    print(f"Sentinel-X V4.0 项目结构检查（根目录: {root}）")
    print("=" * 60)

    # ---- 1. 目录完整性 ----
    print("---- 目录完整性 ----")
    for d in SOURCE_DIRS:
        p = os.path.join(root, d)
        record(f"目录 {d}/", os.path.isdir(p), "" if os.path.isdir(p) else "缺失")

    # ---- 2. 关键文件 ----
    print("---- 关键文件 ----")
    for f in KEY_FILES:
        p = os.path.join(root, f)
        record(f"文件 {f}", os.path.exists(p), "" if os.path.exists(p) else "缺失")

    # 迁移文件（禁止删除项）
    migration_dir = os.path.join(root, "migration")
    migrations = sorted(
        f for f in os.listdir(migration_dir) if f.lower().endswith(".sql")
    ) if os.path.isdir(migration_dir) else []
    record("数据库迁移脚本 >= 5 个", len(migrations) >= 5,
           f"当前 {len(migrations)} 个: {', '.join(migrations) if migrations else '无'}")

    # 源码子目录抽查
    src_checks = [
        ("sentinel-x/src/main", "后端 Java 源码"),
        ("sentinel-x-engine/core", "引擎核心代码"),
        ("sentinel-x-engine/plugins", "引擎插件目录"),
        ("sentinel-x-engine/utils", "引擎工具代码"),
        ("sentinel-x-frontend/src", "前端源码"),
        ("ai-platform/app/routers", "AI 平台路由"),
        ("ai-platform/app/services", "AI 平台服务"),
    ]
    for d, desc in src_checks:
        p = os.path.join(root, d)
        record(f"{desc}（{d}/）", os.path.isdir(p), "" if os.path.isdir(p) else "缺失")

    # ---- 3. 配置检查 ----
    print("---- 配置检查 ----")
    docker_root = find_docker_root(root)
    compose_path = os.path.join(docker_root, "docker-compose.yml") if docker_root else None
    if compose_path and os.path.isfile(compose_path):
        record("Docker 编排文件存在", True, compose_path)
        with open(compose_path, "r", encoding="utf-8", errors="replace") as fh:
            content = fh.read()
        record("编排文件含 services 定义", "services:" in content)
        record("镜像版本为 4.0", ":4.0" in content, "image: sentinel-x/*:4.0")
        record("编排引用源码目录变量", "SOURCE_DIR" in content,
               "build context 应使用 SOURCE_DIR 变量")
    else:
        record("Docker 编排文件存在", False, "未找到 sentinel-docker/docker-compose.yml")

    env_example = os.path.join(docker_root, "env", ".env.example") if docker_root else None
    if env_example and os.path.isfile(env_example):
        with open(env_example, "r", encoding="utf-8", errors="replace") as fh:
            env_content = fh.read()
        record("环境变量模板存在", True, env_example)
        for key in ("MYSQL_DATABASE", "REDIS_PASSWORD", "JWT_SECRET", "SOURCE_DIR"):
            record(f"模板包含 {key}", f"{key}=" in env_content)
    else:
        record("环境变量模板存在", False, "未找到 env/.env.example")

    # ---- 4. 依赖清单 ----
    print("---- 依赖清单 ----")
    pom = os.path.join(root, "sentinel-x", "pom.xml")
    if os.path.isfile(pom):
        with open(pom, "r", encoding="utf-8", errors="replace") as fh:
            pom_content = fh.read()
        record("Maven pom.xml 有效（含 artifactId/spring-boot）",
               "<artifactId>" in pom_content and ("spring-boot" in pom_content or "<parent>" in pom_content))
    else:
        record("Maven pom.xml 有效", False, "sentinel-x/pom.xml 缺失")

    pkg = os.path.join(root, "sentinel-x-frontend", "package.json")
    if os.path.isfile(pkg):
        try:
            with open(pkg, "r", encoding="utf-8", errors="replace") as fh:
                data = json.load(fh)
            record("前端 package.json 可解析", True,
                   f"name={data.get('name', '?')}, scripts={len(data.get('scripts', {}))} 个")
        except (ValueError, OSError) as e:
            record("前端 package.json 可解析", False, str(e))
    else:
        record("前端 package.json 可解析", False, "package.json 缺失")

    for req in ("sentinel-x-engine/requirements.txt", "ai-platform/requirements.txt"):
        p = os.path.join(root, req)
        if os.path.isfile(p):
            with open(p, "r", encoding="utf-8", errors="replace") as fh:
                lines = [ln.strip() for ln in fh if ln.strip() and not ln.startswith("#")]
            record(f"依赖清单 {req}", len(lines) > 0, f"{len(lines)} 个依赖")
        else:
            record(f"依赖清单 {req}", False, "缺失")

    # ---- Docker 部署仓库完整性 ----
    print("---- Docker 部署仓库 ----")
    if docker_root:
        for f in DOCKER_FILES:
            p = os.path.join(docker_root, f)
            record(f"部署文件 {f}", os.path.exists(p), "" if os.path.exists(p) else "缺失")
    else:
        record("Docker 部署仓库", False, "未找到 sentinel-docker/ 目录")

    # ---- 汇总 ----
    print("=" * 60)
    fail = [r for r in results if not r[0]]
    print(f"结果: 通过 {len(results) - len(fail)} / 失败 {len(fail)}")
    if fail:
        print("未通过项：")
        for _, name, detail in fail:
            print(f"  - {name}" + (f"（{detail}）" if detail else ""))
        print("结论: FAIL")
        return 1
    print("结论: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
