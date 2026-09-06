#!/bin/bash
# =============================================================
# Sentinel-X 管理员账户初始化（在 MySQL 官方容器内执行，
# 由 docker-entrypoint-initdb.d 在 01-schema.sql 之后调用）
#
# 初始密码来源（按优先级，全部随机，无固定弱密码回退）：
#   1. ADMIN_PASSWORD_HASH —— deploy 脚本在宿主机随机生成 ADMIN_PASSWORD
#      并计算 BCrypt 哈希后注入 .env（首选路径，无明文落库）；
#   2. ADMIN_PASSWORD —— deploy 脚本生成的随机明文。此时以
#      "$sentinel-plain$<密码>" 占位形式写入 password 列（该值不是合法
#      BCrypt 摘要，无法用于登录），backend 启动时检测到占位符会用
#      BCryptPasswordEncoder 重新哈希替换（见 AdminPasswordInitializer）；
#   3. 两者都缺失 —— 容器内随机生成密码并以占位形式写入，同时打印到
#      初始化日志（仅最后兜底，正常部署不会走到）。
#
# 无论哪种来源，admin 均标记 must_change_password=1（首次登录强制改密）。
# =============================================================
set -e

# 通过临时 defaults 文件传递 root 凭据：MYSQL_PWD 在 MySQL 8.4 中已被移除，
# 命令行 -p 会暴露在进程列表中，defaults-extra-file 在 8.0/8.4 均安全可用
CLIENT_CONF="$(mktemp)"
trap 'rm -f "$CLIENT_CONF"' EXIT
printf '[client]\nuser=root\npassword=%s\n' "$MYSQL_ROOT_PASSWORD" > "$CLIENT_CONF"

mc() { mysql --defaults-extra-file="$CLIENT_CONF" "$@"; }

MARKER_PREFIX='$sentinel-plain$'
HASH="${ADMIN_PASSWORD_HASH:-}"
PLAIN="${ADMIN_PASSWORD:-}"
MODE="hash"

if [ -n "$HASH" ]; then
    FINAL_PASSWORD_VALUE="$HASH"           # 正常 BCrypt 摘要
elif [ -n "$PLAIN" ]; then
    FINAL_PASSWORD_VALUE="${MARKER_PREFIX}${PLAIN}"
    MODE="plain-marker"
    echo "[admin-init] ADMIN_PASSWORD_HASH 未提供，将以占位密码写入，backend 启动时自动重哈希。"
else
    # 最后兜底：容器内生成随机密码（mysql 镜像自带 openssl）
    if command -v openssl >/dev/null 2>&1; then
        PLAIN="$(openssl rand -base64 18 | tr -d '\n')"
    else
        PLAIN="$(head -c 18 /dev/urandom | base64 | tr -d '\n')"
    fi
    FINAL_PASSWORD_VALUE="${MARKER_PREFIX}${PLAIN}"
    MODE="plain-marker-selfgenerated"
    echo "[admin-init] WARNING: ADMIN_PASSWORD 与 ADMIN_PASSWORD_HASH 均未提供。"
    echo "[admin-init] 已自动生成随机管理员初始密码（请立即查看本行并妥善保管，仅首次登录使用）："
    echo "[admin-init] ADMIN_PASSWORD=${PLAIN}"
fi

# BCrypt 哈希/占位值包含 $ 字符，先拼成变量再传给 mysql，避免 heredoc 展开
SQL=$(printf "INSERT INTO user_account (username, password, role, status, deleted, must_change_password) VALUES ('admin', '%s', 'ADMIN', 1, 0, 1) ON DUPLICATE KEY UPDATE username = VALUES(username);" "$FINAL_PASSWORD_VALUE")

mc "$MYSQL_DATABASE" -e "$SQL"

mc "$MYSQL_DATABASE" -e "INSERT INTO user_role (user_id, role_id) SELECT u.id, 1 FROM user_account u WHERE u.username = 'admin' ON DUPLICATE KEY UPDATE role_id = VALUES(role_id);"

if [ "$MODE" = "hash" ]; then
    echo "[admin-init] admin 账号已创建（随机 BCrypt 摘要注入，首次登录强制改密）。"
else
    echo "[admin-init] admin 账号已创建（占位密码模式，等待 backend 启动时重哈希；首次登录强制改密）。"
fi
