#!/usr/bin/env bash
# =============================================================
# Sentinel-X V4.0 仓库重构清理与提交脚本
#
# 用途：完成 3.0 -> 4.0 工程化重构后，一次性完成 Git 收尾：
#   1. 从索引清除历史垃圾（工具缓存 / 构建产物 / 旧位置部署文件）
#   2. 将全部业务源码（含原嵌套仓库 sentinel-x-engine）纳入版本控制
#   3. 以统一提交信息记录本次重构
#
# 本脚本幂等，可重复执行；已完成的步骤自动跳过。
# 提交信息：refactor: separate docker deployment from source repository
#
# 清理记录（2026-09-09 重构执行）：
#   - 物理删除（不入库）：.mimosa/（约 1.3 万个工具状态文件）、.tmp_docs/、
#     .idea/、backups/、ai-platform.zip、ai-platform_backup_S7/、
#     各子项目 node_modules / __pycache__ / .pytest_cache / target / dist、
#     echo.bat 与 result.txt（源码导出脚本的临时产物）
#   - 嵌套仓库：移除 sentinel-x-engine/.git（完整历史已导出至
#     ../sentinel-x-engine-git-backup.bundle；该仓库 master 末梢 e1e1c33，
#     远端 origin/main 存在 1 个本地未含提交，如需找回请用 bundle 克隆）
#   - 部署资产迁移：docker-compose*.yml / init.sql / prometheus/ /
#     .env.example -> sentinel-docker/（经 git mv 保留历史）
# =============================================================
set -euo pipefail

cd "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

info(){ echo "[git-cleanup] $*"; }

# ---------------- 1. 清除索引中的历史垃圾 ----------------
# 物理文件已在重构时删除，此处确保索引同步（--ignore-unmatch 幂等）
git rm -r -q --cached --ignore-unmatch .mimosa .tmp_docs 2>/dev/null || true

# 旧位置的部署脚本（已迁移至 sentinel-docker/）：从索引与工作区一并移除
git rm -q -f --ignore-unmatch deploy.sh deploy.ps1 2>/dev/null || true
git rm -q -f --ignore-unmatch mysql-init/90-admin-user.sh 2>/dev/null || true
rmdir mysql-init 2>/dev/null || true

# 嵌套仓库 gitlink（.git 已移除，源码改由本仓库直接追踪）
git rm -q -r --cached --ignore-unmatch sentinel-x-engine 2>/dev/null || true

# sentinel-x 源码树深层的工具缓存与源码导出产物
git rm -q -r --cached --ignore-unmatch \
  "sentinel-x/src/main/java/com/sentinel/sentinel_x/.mimosa" \
  "sentinel-x/src/test/java/com/sentinel/sentinel_x/controller/.mimosa" 2>/dev/null || true
git rm -q -f --ignore-unmatch \
  sentinel-x/echo.bat \
  "sentinel-x/src/main/java/com/sentinel/echo.bat" \
  "sentinel-x/src/main/java/com/sentinel/result.txt" 2>/dev/null || true

# 部署文件曾随 git mv 进入 sentinel-docker/ 而被本仓库追踪：
# 部署仓库独立后，此处从本仓库索引移除（物理文件保留，归 sentinel-docker 仓库管理）
git rm -q -r --cached --ignore-unmatch sentinel-docker 2>/dev/null || true

# ---------------- 2. 全量暂存（遵循新版 .gitignore） ----------------
git add -A

# 部署类 shell 脚本保留可执行位（Windows 环境提交时需显式声明）
for f in git-cleanup.sh sentinel-docker/deploy.sh sentinel-docker/health-check.sh sentinel-docker/rollback.sh sentinel-docker/mysql/90-admin-user.sh; do
  [ -f "$f" ] && git update-index --chmod=+x "$f" 2>/dev/null || true
done

# ---------------- 3. 记录重构提交 ----------------
if git diff --cached --quiet; then
  info "暂存区无变更，跳过提交"
else
  git commit -m "refactor: separate docker deployment from source repository"
  info "重构提交完成"
fi

info "当前提交:"
git log --oneline -3
info "工作区状态:"
git status --short | head -n 10 || true
info "完成。提示: 部署仓库 sentinel-docker/ 为独立 Git 仓库，请进入该目录单独提交与推送。"
