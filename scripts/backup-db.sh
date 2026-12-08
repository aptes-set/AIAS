#!/usr/bin/env bash
# =============================================================
# Sentinel-X 数据库备份脚本（Linux/macOS/Git Bash）
#
# 自动探测部署形态：
#   1. docker compose 的 sentinel-mysql 容器 -> docker exec mysqldump；
#   2. 宿主机原生 MySQL（可用本机 mysql/mysqldump 客户端时）-> 直连导出。
#
# 用法：
#   ./scripts/backup-db.sh                    # 默认保留 14 天
#   ./scripts/backup-db.sh 30                 # 保留 30 天
#
# 定时（crontab，每天 03:00）：
#   0 3 * * * cd /path/to/projects && ./scripts/backup-db.sh >> backups/backup.log 2>&1
#
# 备份文件：backups/sentinel_x_YYYYmmdd_HHMMSS.sql.gz
# 恢复：gunzip -c <文件>.sql.gz | mysql -uroot -p sentinel_x
# =============================================================
set -euo pipefail

cd "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RETENTION_DAYS="${1:-14}"
if [ -z "${MYSQL_DATABASE:-}" ] && [ -f .env ]; then
  MYSQL_DATABASE=$(grep -E '^MYSQL_DATABASE=' .env | head -n1 | cut -d= -f2-)
fi
DB_NAME="${MYSQL_DATABASE:-aias}"
BACKUP_DIR="backups"
STAMP="$(date +%Y%m%d_%H%M%S)"
OUT="$BACKUP_DIR/${DB_NAME}_${STAMP}.sql.gz"

mkdir -p "$BACKUP_DIR"

# 变量将进入容器内的 sh -c 命令字符串，先做严格白名单校验，杜绝命令注入
case "$DB_NAME" in
  ''|*[!A-Za-z0-9_]*) echo "[backup] 非法数据库名：$DB_NAME（仅允许字母/数字/下划线）" >&2; exit 1 ;;
esac
case "${MYSQL_PORT:-3306}" in
  ''|*[!0-9]*) echo "[backup] 非法端口：${MYSQL_PORT}" >&2; exit 1 ;;
esac
case "$RETENTION_DAYS" in
  ''|*[!0-9]*) echo "[backup] 非法保留天数：$RETENTION_DAYS" >&2; exit 1 ;;
esac

# 读取口令（优先 .env；未提供则假设容器使用 MYSQL_ROOT_PASSWORD 环境变量）
if [ -z "${MYSQL_ROOT_PASSWORD:-}" ] && [ -f .env ]; then
  MYSQL_ROOT_PASSWORD=$(grep -E '^MYSQL_ROOT_PASSWORD=' .env | head -n1 | cut -d= -f2-)
fi

run_backup() {
  echo "[$(date '+%F %T')] 开始备份 ${DB_NAME} -> ${OUT}"
  DB_CONTAINER="${MYSQL_CONTAINER:-}"
  if [ -z "$DB_CONTAINER" ] && docker ps --format '{{.Names}}' 2>/dev/null | grep -qx 'aias-mysql'; then
    DB_CONTAINER="aias-mysql"
  fi
  if [ -z "$DB_CONTAINER" ] && command -v docker >/dev/null 2>&1; then
    DB_CONTAINER=$(docker ps --format '{{.Names}}' 2>/dev/null | grep -i 'mysql' | head -n1 || true)
  fi
  if [ -n "$DB_CONTAINER" ]; then
    echo "[backup] 使用容器 ${DB_CONTAINER}（库 ${DB_NAME}）"
    docker exec "$DB_CONTAINER" sh -c "exec mysqldump -uroot -p\"\$MYSQL_ROOT_PASSWORD\" --single-transaction --routines --triggers --default-character-set=utf8mb4 ${DB_NAME}" | gzip > "$OUT"
  elif command -v mysqldump >/dev/null 2>&1; then
    MYSQL_PWD="${MYSQL_ROOT_PASSWORD:-}" mysqldump -h "${MYSQL_HOST:-127.0.0.1}" \
      -P "${MYSQL_PORT:-3306}" -u "${MYSQL_USERNAME:-root}" \
      --single-transaction --routines --triggers "$DB_NAME" | gzip > "$OUT"
  elif command -v docker >/dev/null 2>&1 && docker image inspect mysql:8 >/dev/null 2>&1; then
    # 回退：借用本地 mysql:8 镜像的 mysqldump 客户端，经 host.docker.internal 连宿主机 MySQL。
    # 口令经 -e 环境变量传入，命令走参数列表，不拼接 shell 字符串
    docker run --rm \
      -e MYSQL_PWD="${MYSQL_ROOT_PASSWORD:-}" \
      --add-host "host.docker.internal:host-gateway" \
      mysql:8 \
      mysqldump -h host.docker.internal -P "${MYSQL_PORT:-3306}" -u root \
        --single-transaction --routines --triggers "$DB_NAME" | gzip > "$OUT"
  else
    echo "[backup] 未找到 MySQL 容器（可用 MYSQL_CONTAINER 指定）、宿主机 mysqldump 或本地 mysql:8 镜像，无法备份" >&2
    exit 1
  fi
}

run_backup

SIZE=$(wc -c < "$OUT" | tr -d ' ')
if [ "$SIZE" -lt 200 ]; then
  echo "[backup] 备份文件异常偏小（${SIZE} 字节），请检查数据库口令与连接" >&2
  exit 1
fi
echo "[$(date '+%F %T')] 备份完成：${OUT}（${SIZE} 字节）"

# 清理过期备份
find "$BACKUP_DIR" -name "${DB_NAME}_*.sql.gz" -mtime "+${RETENTION_DAYS}" -delete 2>/dev/null || true
echo "[$(date '+%F %T')] 已清理 ${RETENTION_DAYS} 天前的过期备份"
