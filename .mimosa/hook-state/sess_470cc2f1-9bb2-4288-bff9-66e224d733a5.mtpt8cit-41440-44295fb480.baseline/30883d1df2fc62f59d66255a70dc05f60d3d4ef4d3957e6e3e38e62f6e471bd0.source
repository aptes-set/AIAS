#!/usr/bin/env bash
# =============================================================
# Sentinel-X V3.0 一键部署脚本（Linux / macOS / Git Bash）
#
# 功能：环境检查 -> 自动生成 .env(含强随机密钥) -> 自动准备 TLS 证书
#       -> docker compose up -d --build -> 等待全部服务健康 -> 输出访问信息
# 用法：./deploy.sh
# =============================================================
set -euo pipefail

cd "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

RED='\033[31m'; GREEN='\033[32m'; YELLOW='\033[33m'; NC='\033[0m'
info(){ echo -e "${GREEN}[deploy]${NC} $*"; }
warn(){ echo -e "${YELLOW}[deploy]${NC} $*"; }
die(){ echo -e "${RED}[deploy][错误]${NC} $*" >&2; exit 1; }

# ---------------- 1. 环境检查 ----------------
command -v docker >/dev/null 2>&1 || die "未检测到 Docker，请先安装：https://docs.docker.com/engine/install/"

if docker compose version >/dev/null 2>&1; then
  COMPOSE=(docker compose)
elif command -v docker-compose >/dev/null 2>&1; then
  COMPOSE=(docker-compose)
  warn "检测到旧版 docker-compose，建议升级到 Docker Compose v2"
else
  die "未检测到 Docker Compose，请安装 Compose v2：https://docs.docker.com/compose/install/"
fi

info "Docker 环境检查通过"

# ---------------- 2. 生成/修复 .env ----------------
rand_b64(){
  local n="$1"
  if command -v openssl >/dev/null 2>&1; then
    openssl rand -base64 "$n" | tr -d '\n'
  else
    head -c "$n" /dev/urandom | base64 | tr -d '\n'
  fi
}

set_env_var(){
  local key="$1" value="$2"
  if grep -qE "^${key}=" .env; then
    sed -i.bak "s|^${key}=.*|${key}=${value}|" .env && rm -f .env.bak
  else
    printf '%s=%s\n' "$key" "$value" >> .env
  fi
}

if [ ! -f .env ]; then
  cp .env.example .env
  info "已从 .env.example 复制生成 .env"
else
  info "检测到已有 .env"
fi

# 仅替换仍为 ChangeMe_ 占位符的敏感项，已有人工配置的值不会被覆盖
FILLED=0
for key in MYSQL_ROOT_PASSWORD MYSQL_PASSWORD REDIS_PASSWORD RABBITMQ_DEFAULT_PASS; do
  if grep -qE "^${key}=ChangeMe_" .env; then
    set_env_var "$key" "$(rand_b64 32)"; FILLED=1
  fi
done
if grep -qE "^JWT_SECRET=ChangeMe_" .env; then
  set_env_var JWT_SECRET "$(rand_b64 64)"; FILLED=1   # JWT 要求至少 32 字节
fi
if [ "$FILLED" -eq 1 ]; then
  info "已为 .env 填充强随机密码 / JWT Secret（请妥善保管，勿提交 Git）"
else
  info ".env 无 ChangeMe_ 占位符残留，保留现有配置"
fi

# 初始管理员密码：ADMIN_PASSWORD 随机生成并始终写入 .env（明文，供后端兜底重哈希）；
# ADMIN_PASSWORD_HASH 尽力而为生成（本机 python+bcrypt -> 官方 python 镜像），
# 由 MySQL 初始化脚本按"哈希优先、占位密码兜底"创建 admin 账号
if ! grep -qE "^ADMIN_PASSWORD=.+" .env; then
  info "正在生成随机管理员初始密码..."
  set_env_var ADMIN_PASSWORD "$(rand_b64 18)"
fi
if ! grep -qE "^ADMIN_PASSWORD_HASH=" .env; then
  ADMIN_PASS="$(grep -E '^ADMIN_PASSWORD=' .env | head -n1 | cut -d= -f2-)"
  ADMIN_HASH=""
  if command -v python >/dev/null 2>&1 && python -c "import bcrypt" >/dev/null 2>&1; then
    ADMIN_HASH=$(python -c "import bcrypt,sys; print(bcrypt.hashpw(sys.argv[1].encode(), bcrypt.gensalt(10)).decode())" "$ADMIN_PASS")
  elif command -v docker >/dev/null 2>&1; then
    ADMIN_HASH=$(docker run --rm python:3.11-slim sh -c \
      "pip install --quiet bcrypt && python -c \"import bcrypt,sys; print(bcrypt.hashpw(sys.argv[1].encode(), bcrypt.gensalt(10)).decode())\"" "$ADMIN_PASS" 2>/dev/null | tail -n1)
  fi
  if [ -n "$ADMIN_HASH" ]; then
    set_env_var ADMIN_PASSWORD_HASH "$ADMIN_HASH"
    info "管理员初始密码已随机生成（写入 .env 的 ADMIN_PASSWORD，仅首次登录使用）"
  else
    warn "BCrypt 哈希生成失败，将使用占位密码模式：MySQL 写入占位值，backend 启动时自动重哈希（不存在固定弱密码）"
  fi
  unset ADMIN_PASS ADMIN_HASH
fi

# ---------------- 3. 准备 TLS 证书 ----------------
mkdir -p certs
if [ ! -f certs/fullchain.pem ] || [ ! -f certs/privkey.pem ]; then
  if command -v openssl >/dev/null 2>&1; then
    info "未检测到 TLS 证书，生成自签名证书（仅测试用，生产请替换为 CA 签发证书）..."
    openssl req -x509 -nodes -newkey rsa:2048 -days 365 \
      -keyout certs/privkey.pem -out certs/fullchain.pem \
      -subj "/CN=sentinel-x.local" \
      -addext "subjectAltName=DNS:localhost,DNS:sentinel-x.local,IP:127.0.0.1" >/dev/null 2>&1 \
      && info "自签名证书已生成至 certs/" \
      || warn "自签名证书生成失败；frontend 容器启动时会自动生成"
  else
    warn "本机未安装 openssl，跳过证书生成；frontend 容器启动时会自动生成自签名证书"
  fi
else
  info "检测到已有 TLS 证书（certs/）"
fi

# ---------------- 4. 构建并启动 ----------------
info "构建并启动全部服务（首次构建需下载依赖，可能耗时 5-15 分钟）..."
"${COMPOSE[@]}" up -d --build

# ---------------- 5. 等待服务健康 ----------------
wait_service(){
  local name="$1" mode="${2:-health}" i status
  info "等待 $name 就绪 ..."
  for i in $(seq 1 120); do
    if [ "$mode" = "health" ]; then
      status=$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$name" 2>/dev/null || echo "missing")
    else
      status=$(docker inspect -f '{{.State.Status}}' "$name" 2>/dev/null || echo "missing")
    fi
    case "$status" in
      healthy) info "$name 已就绪（healthy）"; return 0 ;;
      running) info "$name 已就绪（running）"; return 0 ;;
      missing) : ;;
      *) printf '\r    %-12s 当前状态: %s' "$name" "$status" ;;
    esac
    sleep 5
  done
  die "$name 超时未就绪，请排查：${COMPOSE[*]} logs $name"
}

wait_service sentinel-mysql    health
wait_service sentinel-redis    health
wait_service sentinel-rabbitmq health
wait_service sentinel-backend  health
wait_service sentinel-engine   running
wait_service sentinel-frontend running

# ---------------- 6. 输出部署结果 ----------------
LOCAL_IP=$(hostname -I 2>/dev/null | awk '{print $1}' || true)
cat <<EOF

============================================================
  Sentinel-X V3.0 部署完成
============================================================
  访问地址      : https://localhost  （自签名证书，浏览器会提示风险，点击继续即可）
EOF
if [ -n "${LOCAL_IP:-}" ]; then
  echo "  局域网访问    : https://${LOCAL_IP}"
fi
ADMIN_INIT_PASS=$(grep -E "^ADMIN_PASSWORD=" .env | head -n1 | cut -d= -f2-)
cat <<EOF
  管理员账号    : admin
  初始密码      : ${ADMIN_INIT_PASS:-未找到（请检查 .env 的 ADMIN_PASSWORD）}
                  （仅首次登录使用，系统会强制要求修改密码，请登录后立即更改）
  后端指标接口  : http://127.0.0.1:8080/actuator/prometheus （供 Prometheus 抓取）

  提示：
  - .env 内含自动生成的数据库/Redis/MQ 密码与 JWT Secret，请勿提交 Git
  - 生产环境请将 certs/ 下的自签名证书替换为 CA 签发证书后重启 frontend：
      ${COMPOSE[*]} restart frontend
============================================================
EOF
