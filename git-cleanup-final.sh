#!/usr/bin/env bash
# ==============================================================
# Sentinel 4.0 最终仓库结构收尾提交脚本
#
# 用途：sentinel-docker 独立仓库迁移、工具缓存与开发环境垃圾
#       清理、docs 结构骨架建立之后，将本次工程化整理一次性提交。
#
# 本脚本幂等：无变更时自动跳过提交。
# 提交信息：refactor: finalize Sentinel 4.0 repository structure
#
# 本次整理内容（2026-09-09）：
#   - sentinel-docker/ 迁出 projects，成为独立 Git 仓库（自身 .git 保留）
#   - .mimosa/（根目录、projects、sentinel-docker 三处）工具缓存删除
#   - maven-repo/（541MB Maven 缓存）迁出项目 -> D:\maven-cache
#   - scripts/__pycache__/、sentinel-x-engine/venv/（65MB Windows 虚拟环境）删除
#   - .gitignore 补充 **/venv/ 与 **/.venv/ 排除规则
#   - docs/ 建立 architecture/ api/ developer/ 结构骨架（.gitkeep 占位）
#   - 新增 scripts/check_structure.py 结构自检脚本
# ==============================================================
set -euo pipefail

cd "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

info(){ echo "[git-cleanup-final] $*"; }

if [ ! -d .git ]; then
    echo "[git-cleanup-final] ERROR: $(pwd) 不是 Git 仓库" >&2
    exit 1
fi

# 确保脚本本身与检查脚本具备可执行权限（Windows 下以索引 mode 记录）
chmod +x git-cleanup-final.sh scripts/check_structure.py 2>/dev/null || true

if [ -z "$(git status --porcelain)" ]; then
    info "工作区无变更，跳过提交"
else
    info "暂存全部变更"
    git add -A
    info "提交本次仓库结构整理"
    git commit -m "refactor: finalize Sentinel 4.0 repository structure"
fi

info "提交后状态："
git status
info "最近提交："
git log --oneline -3
