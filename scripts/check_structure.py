#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Sentinel 4.0 仓库结构检查脚本

检查项：
  1. sentinel-docker 是否为独立部署仓库（位于 projects 之外、自带 .git、未被源码仓库跟踪）
  2. projects 顶层目录结构是否正确
  3. 关键模块与关键文件是否存在
  4. 垃圾目录/文件是否已清空（__pycache__ / venv / node_modules / target / .mimosa 等）

输出：每项 PASS / FAIL，末尾汇总 RESULT: PASS 或 RESULT: FAIL。
用法：python scripts/check_structure.py
退出码：0 = 全部通过，1 = 存在失败项。
"""
import os
import subprocess
import sys

PROJECTS_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEPLOY_ROOT = os.path.dirname(PROJECTS_ROOT)

JUNK_DIRS = {
    "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache",
    "node_modules", "target", "dist", "build", "logs", "tmp", "cache",
    "venv", ".venv", ".vite", ".mimosa",
}
JUNK_FILE_SUFFIXES = (".pyc", ".pyo")

results = []


def check(name, ok, detail=""):
    results.append((name, ok, detail))


# ------------------------------------------------------------------
# 1. sentinel-docker 独立性
# ------------------------------------------------------------------
def check_docker_repo():
    deploy = os.path.join(DEPLOY_ROOT, "sentinel-docker")
    check("D1 sentinel-docker 位于 projects 之外", os.path.isdir(deploy), deploy)
    check("D2 sentinel-docker 拥有独立 .git", os.path.isdir(os.path.join(deploy, ".git")))
    check("D3 projects 内不再存在 sentinel-docker",
          not os.path.exists(os.path.join(PROJECTS_ROOT, "sentinel-docker")))

    tracked = None
    try:
        out = subprocess.run(
            ["git", "ls-files", "sentinel-docker/"],
            cwd=PROJECTS_ROOT, capture_output=True, text=True, timeout=30,
        )
        if out.returncode == 0:
            tracked = out.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        pass
    if tracked is not None:
        check("D4 源码仓库未跟踪 sentinel-docker/", tracked == "", tracked[:200] or "(空)")
    else:
        gi = os.path.join(PROJECTS_ROOT, ".gitignore")
        try:
            with open(gi, encoding="utf-8") as f:
                has_rule = "sentinel-docker" in f.read()
            check("D4 源码仓库 .gitignore 含 sentinel-docker 规则(git 不可用,降级检查)", has_rule)
        except OSError:
            check("D4 无法验证 sentinel-docker 未被跟踪", False, "git 与 .gitignore 均不可用")

    deploy_key = [
        "docker-compose.yml", "docker-compose.monitoring.yml",
        "deploy.sh", "deploy.ps1", "rollback.sh", "health-check.sh",
        os.path.join("mysql", "README.md"),   # P0-1: schema 由 backend Flyway 拥有
        os.path.join("env", ".env.example"),
        "prometheus", "nginx", "README.md", ".gitignore",
    ]
    missing = []
    for rel in deploy_key:
        p = os.path.join(deploy, rel)
        if os.path.isdir(p):
            continue
        if not os.path.isfile(p):
            missing.append(rel)
    check("D5 部署仓库关键文件齐全", not missing, "缺失: " + ", ".join(missing) if missing else "")


# ------------------------------------------------------------------
# 2. projects 顶层结构
# ------------------------------------------------------------------
def check_projects_layout():
    required_dirs = [
        "ai-platform", "backend", "engine", "frontend",
        "sentinel-x", "sentinel-x-engine", "sentinel-x-frontend",
        "migration", "scripts",
        os.path.join("docs", "architecture"),
        os.path.join("docs", "api"),
        os.path.join("docs", "upgrade"),
        os.path.join("docs", "developer"),
    ]
    missing_dirs = [d for d in required_dirs if not os.path.isdir(os.path.join(PROJECTS_ROOT, d))]
    check("P1 顶层模块目录齐全", not missing_dirs, "缺失: " + ", ".join(missing_dirs) if missing_dirs else "")

    required_files = ["README.md", ".gitignore"]
    missing_files = [f for f in required_files if not os.path.isfile(os.path.join(PROJECTS_ROOT, f))]
    check("P2 顶层文件齐全", not missing_files, "缺失: " + ", ".join(missing_files) if missing_files else "")


# ------------------------------------------------------------------
# 3. 关键模块
# ------------------------------------------------------------------
def check_key_modules():
    module_files = [
        (os.path.join("sentinel-x", "pom.xml"), "sentinel-x Maven 工程"),
        (os.path.join("sentinel-x", "src"), "sentinel-x 源码"),
        (os.path.join("sentinel-x-engine", "main.py"), "引擎入口"),
        (os.path.join("sentinel-x-engine", "config.py"), "引擎配置"),
        (os.path.join("sentinel-x-engine", "core"), "引擎 core"),
        (os.path.join("sentinel-x-engine", "plugins"), "引擎插件"),
        (os.path.join("sentinel-x-engine", "requirements.txt"), "引擎依赖"),
        (os.path.join("ai-platform", "app"), "AI 中台 app"),
        (os.path.join("ai-platform", "requirements.txt"), "AI 中台依赖"),
        (os.path.join("sentinel-x-frontend", "package.json"), "前端工程"),
        (os.path.join("sentinel-x-frontend", "src"), "前端源码"),
        (os.path.join("frontend", "Dockerfile"), "前端镜像 Dockerfile"),
        (os.path.join("backend", "Dockerfile"), "后端镜像 Dockerfile"),
        (os.path.join("engine", "Dockerfile"), "引擎镜像 Dockerfile"),
    ]
    missing = [label for rel, label in module_files
               if not os.path.exists(os.path.join(PROJECTS_ROOT, rel))]
    check("M1 关键模块文件齐全", not missing, "缺失: " + ", ".join(missing) if missing else "")

    migration_dir = os.path.join(PROJECTS_ROOT, "migration")
    sqls = [f for f in os.listdir(migration_dir)
            if f.endswith(".sql")] if os.path.isdir(migration_dir) else []
    check("M2 数据库迁移脚本存在(禁止删除)", len(sqls) >= 1, "%d 个 SQL" % len(sqls))


# ------------------------------------------------------------------
# 4. 垃圾残留
# ------------------------------------------------------------------
def check_junk():
    junk_found = []
    skip_names = {".git"}
    for dirpath, dirnames, filenames in os.walk(PROJECTS_ROOT):
        dirnames[:] = [d for d in dirnames if d not in skip_names]
        for d in dirnames:
            if d in JUNK_DIRS:
                junk_found.append(os.path.relpath(os.path.join(dirpath, d), PROJECTS_ROOT))
        for f in filenames:
            if f.endswith(JUNK_FILE_SUFFIXES):
                junk_found.append(os.path.relpath(os.path.join(dirpath, f), PROJECTS_ROOT))
    check("J1 无垃圾目录/文件残留", not junk_found,
          "发现: " + ", ".join(junk_found[:15]) if junk_found else "")


def main():
    print("=" * 60)
    print("Sentinel 4.0 Repository Structure Check")
    print("projects : %s" % PROJECTS_ROOT)
    print("deploy   : %s" % os.path.join(DEPLOY_ROOT, "sentinel-docker"))
    print("=" * 60)

    check_docker_repo()
    check_projects_layout()
    check_key_modules()
    check_junk()

    failed = 0
    for name, ok, detail in results:
        status = "PASS" if ok else "FAIL"
        if not ok:
            failed += 1
        line = "[%s] %s" % (status, name)
        if detail:
            line += "  -- %s" % detail
        print(line)

    print("-" * 60)
    print("RESULT: %s (%d/%d checks passed)" % (
        "PASS" if failed == 0 else "FAIL", len(results) - failed, len(results)))
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
