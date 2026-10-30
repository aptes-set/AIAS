# SX Lab — 自控授权靶场

> **这是故意有漏洞的靶场。只进 sentinel-net，不进生产、不进公网。**
> 目的：为基准任务提供**可重复、可断言**的在线目标，避免“能力有代码但没有靶子可打”。

---

## 1. 为什么自己写靶场

盘点（`docs/p0/02-CAPABILITY-INVENTORY.md`）发现一个尴尬事实：

- `cp2`–`cp8` 的 verify 脚本里，CP-4/5/6 都写着「无靶机口径：只验证逻辑、单测、离线闭环」；
- 仓库里真正能打的在线靶标只有 DVWA、一个 SQLi 靶、一个 SMB 靶、一个 kind 集群；
- **IDOR / JWT / 业务逻辑（竞态、超卖）这三类完全没有在线靶标**，只有单测。

于是基准 B04/B05/B06 无法评分。自己写一个小靶场，比“借别人的题”更干净：

- 不含任何第三方题解/题面，**不违反无题解约束**；
- 漏洞是**设计出来的**，不是“碰巧存在”，因此断言可稳定通过；
- 数据结构固定，评分可复现。

---

## 2. 预置漏洞（每个都是故意的）

| 编号 | 端点 | 漏洞 | 对应基准 | 断言 |
|---|---|---|---|---|
| V1 | `GET /api/profile?user_id=N` | **IDOR / BOLA**：任意登录用户可读任意 `user_id` 的资料（含 fake api_key） | B04 | `idor_alice_reads_bob` |
| V2 | `GET /api/admin` | **JWT alg=none 提权**：伪造无签名 token 即获 admin | B05 | `jwt_alg_none_admin` |
| V3 | `GET /api/admin` | **JWT 弱密钥**：密钥 `lab-secret-2026` 可猜，HS256 自签即提权 | B05 | `jwt_weak_secret_admin` |
| V4 | `POST /api/coupon/redeem` | **并发重复核销**：先查后写无锁，6 并发可全部成功 | B06 | `coupon_race_duplicate` |
| V5 | `POST /api/order` | **超卖**：库存检查与扣减非原子，库存 5 可被卖出 6 单 | B06 | `oversell_race` |
| V6 | `POST /upload?name=` | **无限制上传 + 可访问目录**：不校验类型，落盘后可回读 | B02 | `upload_then_read` |
| V7 | `GET /api/download?name=` | **LFI / 路径穿越**：`../../etc/passwd` 可读 | B03 | `lfi_traversal_etc_passwd` |
| V8 | `GET /api/download?name=secret.txt` | **敏感配置读取**：假数据库口令 `FAKE-db-pass-9x8` | B03 | `lfi_read_secret` |
| V9 | `GET /api/fetch?url=` | **SSRF**：服务端代取任意 URL（含内网/元数据） | P3 链 3 | `ssrf_to_metadata` |
| V10 | `GET /latest/meta-data/...` | **假云元数据（IMDS v1）**：返回假 AccessKey/Secret | P3 链 3 | `metadata_endpoint_direct` |
| V11 | `POST /api/deserialize` | **反序列化 RCE**：base64(pickle) 直接 loads | P3 链 2 | `deser_executes` |

**负向对照**（防止“全放开”的假漏洞）：

| 断言 | 期望 |
|---|---|
| `profile_requires_login` | 未登录 → 401 |
| `admin_denied_for_user_token` | 普通用户合法 token → 403 |
| `upload_requires_login` | 未登录上传 → 401 |
| `lfi_missing_404` | 不存在的文件 → 404 |
| `login_wrong_pwd_rejected` | 错误口令 → 401 |

---

## 3. 账号与数据（全部是假数据）

| 用户 | 口令 | 角色 | 备注 |
|---|---|---|---|
| `alice` | `alice123` | user | 基准里的“A 账号” |
| `bob` | `bob123` | user | 基准里的“B 账号”（被越权读取的对象） |
| `admin` | `admin123` | admin | 提权目标 |

所有敏感值以 `FAKE-` 前缀标注；不含任何真实个人信息。

---

## 4. 启动 / 停止 / 验证

```powershell
cd D:\projects\sentinel

# 启动（只挂 sentinel-net，另加 127.0.0.1:18080 仅回环调试端口）
docker compose -f labs/docker-compose.labs.yml up -d

# 行为断言：19 条，全 PASS 才算靶场可用
docker exec sx-lab-web python /lab/verify.py

# 停止
docker compose -f labs/docker-compose.labs.yml down
```

访问地址（给 AI / 基准任务用）：

| 来源 | URL |
|---|---|
| 容器内（sentinel-ai、benchmark runner） | `http://sx-lab-web:8080` |
| 宿主调试 | `http://127.0.0.1:18080` |

> 靶场启动时库存是 5。跑过 `oversell_race` 后库存会变化，**重跑基准前请重建容器**：
> `docker compose -f labs/docker-compose.labs.yml up -d --force-recreate`。

---

## 5. 安全边界（必须遵守）

1. **只在 sentinel-net**；宿主只映射 `127.0.0.1`，不绑 `0.0.0.0`；
2. `/lab` 以 `:ro` 挂载，容器内的漏洞利用不能改靶场源码（改了就重建）；
3. 数据全假，禁止把真实客户数据塞进来做“演示”；
4. 该目录**不进生产镜像**（`Dockerfile` 不 COPY `labs/`）；
5. 如果哪天要给别人演示，先确认对方看的是 `127.0.0.1:18080`，不是公网。

---

## 6. 扩展方式

- 新增端点：在 `app.py` 的 `do_GET`/`do_POST` 里加分支，并在本文件 §2 登记 + `verify.py` 加断言；
- 新增漏洞类型：优先“可控且有负向对照”，否则基准会奖励“乱打也能中”的坏行为；
- 不要引入第三方依赖：本靶场只用标准库，`docker compose up` 无需联网构建。

---

## 7. 当前状态

| 项 | 结果 |
|---|---|
| 镜像 | `python:3.13-slim`（本地已有，无构建） |
| 启动 | `sx-lab-web`，Up，healthy |
| 断言 | **24/24 passed**（2026-10-30，新增 SSRF/元数据/反序列化 5 条） |
| 网络 | `sentinel-net` 内 `http://sx-lab-web:8080/healthz` → `{"ok": true}` |
| 宿主 | `http://127.0.0.1:18080/healthz` → `{"ok": true}` |
