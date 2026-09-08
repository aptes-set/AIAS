# Sentinel 4.0 服务器部署模拟报告（server-deploy-test）

- 生成时间：2026-09-09
- 模拟目标：全新 Ubuntu 22.04 服务器从零部署 Sentinel 4.0

## 0. 模拟方式声明（重要）

本次在 Windows 11 开发机（Docker Desktop / Compose v5.4）上完成**静态演练 + 本机可验证项实测**；
未在真实 Ubuntu 22.04 裸机上执行完整部署。下文第 1～5 节为"全新服务器标准流程与预期输出"，
第 6 节列出**已在本机实测通过**的验证项与**遗留待真机验证**项。

## 1. 系统检测

```bash
lsb_release -ds        # 预期: Ubuntu 22.04.x LTS
df -h /                # 预期: 剩余 ≥ 20GB
free -h                # 预期: 内存 ≥ 4GB（建议 8GB）
```

`deploy.sh` 第 1 步自动识别 `/etc/os-release`，支持 ubuntu / debian / centos / rocky /
almalinux / rhel / fedora / ol / amzn 及其家族（ID_LIKE）回退。

## 2. 安装 Docker 与 Docker Compose

```bash
curl -fsSL https://get.docker.com -o /tmp/get-docker.sh && sh /tmp/get-docker.sh
sudo systemctl enable --now docker
sudo usermod -aG docker "$USER"   # 重新登录生效
docker compose version            # 预期: v2.20+
```

`deploy.sh` 第 2 步在 Docker 缺失时可自动执行上述安装（交互确认 / 非交互自动），
并自动探测 `docker compose` v2，兼容回退旧版 `docker-compose`（给出升级警告）。

## 3. 下载源码与部署仓库

```bash
sudo mkdir -p /opt/sentinel && cd /opt/sentinel
git clone <部署仓库地址> sentinel-docker
git clone <源码仓库地址> projects        # 与 sentinel-docker 同级
```

## 4. 配置 .env 并执行部署

```bash
cd sentinel-docker
./deploy.sh
```

### 部署流程图（deploy.sh 九步）

```mermaid
flowchart TD
    A[1/9 系统检测<br/>发行版/依赖命令/磁盘≥20G/内存] --> B[2/9 Docker 检测<br/>缺失自动安装 + Compose v2 探测]
    B --> C[3/9 环境变量初始化<br/>.env 生成 + ChangeMe_ 占位符自动填充强随机值<br/>管理员密码随机生成 + BCrypt 哈希]
    C --> D[4/9 源码获取<br/>探测 ../projects，无效时自动克隆，已有仓库 pull --ff-only]
    D --> E[5/9 镜像构建<br/>旧镜像打 rollback-时间戳 标签备份<br/>compose build 层缓存复用]
    E --> F[6/9 数据库初始化<br/>已有运行库先 mysqldump 备份<br/>MySQL 优先启动并等待 healthy]
    F --> G[7/9 服务启动<br/>缺失 TLS 证书时生成自签名证书<br/>compose up -d 全栈]
    G --> H[8/9 健康检查<br/>逐容器等待 healthy/running<br/>+ health-check.sh 全栈检查]
    H --> I[9/9 输出访问地址<br/>admin 初始密码（强制改密）<br/>监控/回滚/日志命令提示]
```

### 预期输出（关键行）

```
[deploy] 操作系统: Ubuntu 22.04.x LTS
[deploy] 受支持的发行版: ubuntu
========== 9/9 部署结果 ==========
  访问地址      : https://localhost
  管理员账号    : admin
  初始密码      : <随机生成，仅首次登录，强制改密>
```

## 5. 服务状态检查

```bash
./health-check.sh
docker compose ps     # 8 个容器 Up（healthy）
```

预期容器：sentinel-mysql / sentinel-redis / sentinel-rabbitmq / sentinel-backend /
sentinel-engine / sentinel-ai / sentinel-qdrant / sentinel-frontend（均 healthy 或 running）。

## 6. 验证矩阵

### 6.1 已实测通过（本机，Windows + Docker Desktop）

| 验证项 | 方法 | 结果 |
| --- | --- | --- |
| deploy.sh / deploy.ps1 语法 | `bash -n` / PowerShell 解析路径逻辑走查 | PASS |
| compose 编排语法 | `docker compose config`（主编排 + 监控编排） | PASS |
| 构建上下文解析 | compose config 输出 context 全部指向 `D:\sentinel\projects\*` | PASS（本轮修复：默认值 `../sentinel-projects` → `../projects`） |
| BCrypt 哈希写入 .env 的安全性 | 构造含 `$2b$10$...` 的 .env，分别验证 compose 插值与 shell source | PASS（修复后：单引号包裹，两端均保留字面值；修复前哈希被插值破坏——见风险 R3） |
| 源码目录自动探测 | deploy.sh/ps1 探测序列含 `../projects` 优先 | PASS |
| .gitignore 覆盖 | check-ignore 全模式验证 | PASS |

### 6.2 待真机（Ubuntu 22.04）验证清单

- [ ] `./deploy.sh` 端到端全新部署（首次构建 5–15 分钟）
- [ ] MySQL init.sql + 90-admin-user.sh 首启自动执行、admin BCrypt 落库
- [ ] 8 容器全部 healthy、`health-check.sh` 汇总 PASS
- [ ] 浏览器 HTTPS 访问 + admin 首登强制改密
- [ ] 扫描任务冒烟（创建任务 → 引擎领取 → 结果回显）
- [ ] `./rollback.sh --yes` 回滚演练
- [ ] 服务器 80/443/3306/6379 端口空闲（本开发机 3306 被本地 MySQL 占用，见风险 R4）
