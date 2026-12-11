# QUICKSTART · 从零到能跑

> 面向第一次拿到这个项目的人。目标：**30 分钟内看到登录页，一次跑通核心流程**。
> 认证失败、端口冲突、中文乱码这些常见坑都在最后一节。

---

## 0. 先明确三件事

| | |
|---|---|
| **授权** | 只对你拥有或已获书面授权的目标使用。仓库自带模拟靶场，不用真实目标也能跑通 |
| **形态** | 单机内网、单租户、不对公网开放。一台机器跑全部服务，同内网其它机器用浏览器访问 |
| **资源** | 磁盘 ≥ 20 GB（镜像约 9.6 GB + 数据卷），**内存建议 ≥ 8 GB**（10 个容器实测运行占用约 1.66 GB）；首次构建 10–20 分钟，已构建后启动约 60–120 秒 |

> 各容器内存/镜像的实测明细见 [docs/EVIDENCE-SUMMARY.md](docs/EVIDENCE-SUMMARY.md) §6。

---

## 1. 准备环境

**Docker Desktop**（Windows/macOS）或 Docker Engine + Compose v2（Linux）：

```powershell
docker --version           # 需要 24+
docker compose version     # 需要 v2
```

**Git**（部署脚本会自动去拉源码；你也可以手动 clone）。

Windows 还需要 PowerShell 5.1+（系统自带）。

---

## 2. 取两个仓库

源码仓和部署仓**必须放在同级目录**——部署脚本默认去 `..\AIAS` 找源码。

```powershell
mkdir D:\work; cd D:\work
git clone https://github.com/aptes-set/AIAS.git
git clone https://github.com/aptes-set/AIAS-docker.git
```

目录长这样：

```
D:\work\AIAS\           ← 源码
D:\work\AIAS-docker\    ← 部署
```

源码放在别处也行，起栈时显式指定：`.\deploy.ps1 -SourceDir D:\other\AIAS`。

---

## 3. 一条命令起栈

**Windows：**

```powershell
cd D:\work\AIAS-docker
.\deploy.ps1
```

> 如果报「无法加载文件…未对文件进行数字签名」（默认执行策略是 Restricted），用这条等价命令：
>
> ```powershell
> powershell -NoProfile -ExecutionPolicy Bypass -File .\deploy.ps1
> ```
>
> 或者只对当前窗口放开：`Set-ExecutionPolicy -Scope Process Bypass`

**Linux / macOS：**

```bash
cd ~/work/AIAS-docker
chmod +x deploy.sh
./deploy.sh
```

脚本自动完成九步：

```
1/9 环境检测（Docker、Compose、磁盘）
2/9 Docker 检测
3/9 生成随机凭据（数据库 / Redis / MQ / JWT / 管理员密码）
4/9 取源码（已存在则 git pull）
5/9 构建镜像（后端 / AI 中台 / 引擎 / 前端）
6/9 初始化数据库（含升级前自动 mysqldump 备份）
6.5/9 库结构由 backend 的 Flyway 接管（V1–V36）
7/9 启动全部服务
8/9 健康检查（等 MySQL / backend / frontend 就绪）
9/9 打印访问地址与管理员密码
```

**看到 `9/9` 且没有 `[deploy][错误]` 就算成功。**

---

## 4. 登录

```text
本机           http://127.0.0.1/
同内网其它机器  http://<这台机器的内网IP>/
HTTPS          https://<内网IP>/（自签名证书，浏览器提示风险点"继续"）
```

| | |
|---|---|
| 用户名 | `admin` |
| 密码 | 脚本第 9 步打印；同时写入 `AIAS-docker/.env` 的 `ADMIN_PASSWORD` |

首次登录会强制改密。

**忘记密码：**

```powershell
cd AIAS-docker
.\reset-admin-password.ps1        # Linux: ./reset-admin-password.sh
```

`.env` 里还有数据库、Redis、MQ 口令和 JWT Secret，**不要提交、不要外发**。

---

## 5. 账号与权限（谁登录、密码从哪来）

系统**只有一个初始账号**：`admin`。部署完成时密码会出现在三个地方，任选一个：

| 位置 | 说明 |
|---|---|
| 终端最后一段输出 | `初始密码 : xxxxx` |
| **桌面文件** | `AIAS-管理员凭据.txt`（Windows）/ `~/Desktop/AIAS-管理员凭据.txt`（Linux） |
| `.env` | `ADMIN_PASSWORD=xxx` |

任何时候想再看一遍：

```powershell
cd AIAS-docker
.\show-admin-password.ps1        # Linux: ./show-admin-password.sh
```

**首次登录会强制改密。**

同事也要用？不是再发密码，而是：

```
admin 登录 → 左侧「设置 → 访问」→ 新建用户 → 分配角色（权限按角色走）
```

**忘记密码 / 升级后登不进去：**

```powershell
cd AIAS-docker
.\reset-admin-password.ps1              # 随机 18 位，重建 backend 生效
.\reset-admin-password.ps1 -Password '你的新密码'
```

> 为什么升级后原来的密码不起作用：后端**只在 admin 不存在时创建**，已存在的账号密码不会被 `.env` 覆盖。
> 所以部署脚本在升级场景会明确提示"沿用数据库里的密码"，而不是把 `.env` 里的旧值当成真密码打印出来。

## 6. 配置模型（BYOK）

不配也能跑：系统进入确定性离线模式，能走完流程但分析质量明显下降。要真跑，配一个模型 Key：

```ini
# AIAS-docker/.env
OPENAI_API_KEY=sk-xxxx
OPENAI_BASE_URL=https://api.deepseek.com/v1     # 或任何 OpenAI 兼容端点
LLM_MODEL=deepseek-chat
```

改完重建 AI 中台（**只改 `.env` 不重建不会生效**）：

```powershell
cd AIAS-docker
docker compose up -d --force-recreate ai-platform
```

也可以在页面"设置 → AI 配置"里按用户配置，Key 加密存库，不进日志。

---

## 7. 第一次跑通（建议按这个顺序）

```
1. 登录 → 概览页有数据
2. 任务 → 新建 → 目标填 http://labs 里的靶场地址（或你自己的授权目标）
3. 观察任务详情：时间线有事件、证据页有 HTTP exchange
4. 等任务 finalizing → 报告页出现报告 → 预览 / 下载 / 导出 PDF
5. 报告页切到「AI 任务报告」tab，确认另一套报告也能打开
```

靶场在本机启动，地址形如 `http://127.0.0.1:18100`（L1）等，具体看 `labs/` 说明。

---

## 8. 开放给内网访问（默认只本机）

默认只绑 `127.0.0.1` 的是数据库和后端管理端口；前端 `80/443` 本来就对内网开放。
如果要让**别的机器**访问，需要**同时**改这三处，少改一处就会失败：

| # | 位置 | 改什么 |
|---|---|---|
| 1 | `AIAS-docker/.env` | `CORS_ALLOWED_ORIGINS` 加上你的内网地址，如 `http://192.168.1.10` |
| 2 | 同上 | 确认 `docker-compose.yml` 里 frontend 端口是 `80:80`（默认已对 0.0.0.0） |
| 3 | 防火墙 | 放行 80/443；**不要**把 MySQL(3307)/backend(18082) 暴露到内网以外 |

改完：

```powershell
docker compose up -d --force-recreate backend frontend
```

后端启动时会自检：如果发现对外监听但 CORS 还是 localhost，日志里会有警告。

---

## 9. 排错

### 中文乱码 / 数据库存进去是问号

现象：页面能开，但中文显示成 `???` 或乱码。

原因几乎都是**灌数据时用的客户端编码不是 UTF-8**（Windows PowerShell 默认可能是 GBK/UTF-16），而不是 MySQL 配置问题——Compose 里已经设了 `utf8mb4` / `utf8mb4_unicode_ci`。

排查：

```powershell
docker exec -it aias-mysql mysql -uroot -p -e "SHOW VARIABLES LIKE 'character_set_%';"
# character_set_server / database / connection 都应为 utf8mb4
```

修复：重灌数据时显式指定编码 `mysql --default-character-set=utf8mb4`；脚本写文件统一用 UTF-8 无 BOM。

### 端口被占用

`80` / `443` / `3307` / `18082` 冲突。改 `AIAS-docker/.env` 或 `docker-compose.yml` 的端口映射后重建对应服务。

### 起栈后 backend 一直 unhealthy

```powershell
docker logs aias-backend --tail 100
docker logs aias-mysql --tail 50
```

常见原因：MySQL 还没初始化完（等 30–60 秒）、`.env` 里的库口令和已有数据卷不匹配（老卷 + 新口令）、磁盘满。

### 页面能开但某些模块 500

多半是库结构没建全。确认 Flyway 跑完：

```powershell
docker logs aias-backend 2>&1 | Select-String "Flyway|Migrating"
docker exec -it aias-mysql mysql -uroot -p -e "USE aias; SHOW TABLES;" | Measure-Object
```

### 改了代码但没生效

| 改了什么 | 重建什么 |
|---|---|
| `backend/` | `docker compose up -d --build backend` |
| `ai-platform/` | `docker compose up -d --build ai-platform` |
| `frontend/` | `cd frontend; npm run build; cd ../AIAS-docker; docker compose up -d --build frontend` |
| `AIAS-docker/.env` | `docker compose up -d --force-recreate <服务名>` |

### 首次构建特别慢

需要拉基础镜像（MySQL/Redis/RabbitMQ/Qdrant）并装依赖。配了代理的话给 Docker 也配上，否则会卡在拉取。

---

## 10. 停栈与重来

```powershell
cd AIAS-docker
docker compose down           # 停服务，保留数据
.\quickstart.ps1 -Down        # 等价入口
.\quickstart.ps1 -Reset       # 停并删数据卷（会丢库，慎用）
```

升级前先备份：

```powershell
.\backup-db.ps1               # 备份到 backups\db\
```

---

## 11. 验证装对了没有

```powershell
# 容器是否都 healthy
docker compose ps

# 矩阵闸门（源码仓）
cd ..\AIAS
python scripts/check-matrix-rules.py     # 期望 PASS=7 FAIL=0
```

矩阵 7/7 说明库结构、契约、负向用例都没问题；这一步过了，再去看业务页面。

---

## 还需要什么

- 完整能力与边界：[README.md](README.md)、[docs/00-LIMITS-AND-EXCLUSIONS.md](docs/00-LIMITS-AND-EXCLUSIONS.md)
- 部署仓库（Compose / 回滚 / 健康检查）：[AIAS-docker](https://github.com/aptes-set/AIAS-docker)
- 漏洞上报：[SECURITY.md](SECURITY.md)
