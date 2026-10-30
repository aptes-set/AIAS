# P0.5 · 工程前置（已执行）

> 阶段：P0 与 P1 之间（用户批准的“两项都做”）
> 状态：**已完成并验证**
> 日期：2026-10-30
> 改动范围：**部署配置 + 新增靶场目录**，未改任何产品逻辑代码。

---

## 1. 为什么要有 P0.5

P0 盘点发现两个问题会持续污染后面每个阶段的验收（`01-SPEC-REVIEW.md` §5）：

| ID | 问题 | 后果 |
|---|---|---|
| R1 | `sentinel-ai` 容器**没有任何挂载**，代码靠 `docker cp` | 重建容器 → 代码回退到镜像里的旧版本；测试全绿但测的是旧代码 |
| G4 | IDOR / JWT / 业务逻辑**没有在线靶标** | 基准 B04/B05/B06 无法评分，“能力提升”无法证明 |

两项都已解决。

---

## 2. 改动一：AI 容器改为“代码即仓库”

### 2.1 改了什么

`D:\projects\sentinel-docker\docker-compose.yml` 的 `ai-platform` 服务新增：

```yaml
    volumes:
      - ${SOURCE_DIR:-../sentinel}/ai-platform/app:/app/app
      - ${SOURCE_DIR:-../sentinel}/ai-platform/knowledge:/app/knowledge
      - ${SOURCE_DIR:-../sentinel}/ai-platform/tests:/app/tests
      - ${SOURCE_DIR:-../sentinel}/ai-platform/data:/app/data
      # 镜像外手工安装的测试依赖（pytest 等），跨容器重建保留
      - sentinel_ai_pylibs:/home/appuser/.local
```

新增 named volume：

```yaml
volumes:
  ...
  sentinel_ai_pylibs:
```

### 2.2 为什么是这四个目录

| 挂载 | 原因 |
|---|---|
| `app` | 核心：改代码即生效（重启容器即可），不再 `docker cp` |
| `tests` | 测试跟着仓库走，避免“宿主有测试、容器没有” |
| `knowledge` | 知识文档可随时加，不用重建镜像（P2 会频繁加） |
| `data` | **顺带修了一个真问题**：见 §2.4 |
| `~/.local`（named volume） | pytest 不在镜像里，之前是手工拷进容器；重建就丢，现在持久化 |

### 2.3 验证结果（实测）

| 检查 | 结果 |
|---|---|
| `docker compose config --quiet` | OK |
| 容器状态 | `sentinel-ai Up (healthy)`，`/health` 200 |
| 代码一致性 | 宿主 175 个 `.py` = 容器 175 个；`orchestrator.py` MD5 双方一致 |
| 测试 | **1061 passed**（26.68s，改动后重跑） |
| 挂载生效 | `docker inspect` 显示 5 个挂载点全部就位 |

### 2.4 顺带发现：容器里**根本没有 CVE 库**

重建前检查 `/app/data`：

```text
agent_tasks/   artifacts/          ← 只有运行期目录
（没有 cve.db）
```

也就是说，**当时正在跑的 AI 容器已经丢失了 797MB 的 CVE 数据库**（历史 `docker cp` 之后又被重建过）。
`app/cve/store.py::CveStore.available` 在文件不存在时返回 `False`，CVE 富化会**静默降级**——
不报错、不崩，只是“一条 CVE 都匹配不出来”。这类问题最难在验收时发现。

现在 `data` 已挂载宿主目录（835MB，`built_at=2026-10-30T02:10`，41.6 万条），容器内实测：

```text
available True
cve_count 416408   cpe_match_count 2717764   kev_count 1762   epss_count 397508
```

> 这条值得记住：**“容器健康”和“功能完整”是两件事**。P1 起的验收应包含一条
> “关键数据资产存在性”检查（CVE 库、知识索引、集合数）。

### 2.5 如何回退

去掉 `volumes:` 块与 `sentinel_ai_pylibs`，`docker compose up -d --no-deps ai-platform` 即回到原状。
named volume 可 `docker volume rm sentinel-x_sentinel_ai_pylibs` 清理。

### 2.6 对生产的提醒

这份 compose 现在**默认带开发挂载**。生产部署前二选一：

1. 用独立的 `docker-compose.prod.yml`（不带 volumes）覆盖；
2. 或设置 `SOURCE_DIR` 指向空目录（不推荐，隐蔽）。

> 建议 P1 做第 1 种：`docker-compose.yml`（生产基线）+ `docker-compose.dev.yml`（挂载覆盖），
> 用 `-f` 组合。本次为了让“开发态开箱可验证”先直接放在主文件里，**已记录为待收口项**。

---

## 3. 改动二：自控靶场 `labs/sx-lab-web`

### 3.1 是什么

一个**自己写的、故意有漏洞的** Web 靶场，只用 Python 标准库（无需联网构建），挂在 `sentinel-net`：

- 3 个假账号（alice/bob/admin）
- 8 个登记在案的漏洞：IDOR、JWT alg=none、JWT 弱密钥、优惠券并发、超卖、无限制上传、LFI、敏感配置读取
- 5 条负向对照（未登录 401、普通 token 403、缺失文件 404 等），防止“全放开”式的假靶场

详见 [`labs/README.md`](../../labs/README.md)。

### 3.2 为什么不用现成靶场

- DVWA 覆盖不到 JWT 提权、业务竞态、超卖；
- 别人的 CTF 题**不能碰**（无题解约束），且题面/附件本身就是“答案”；
- 自写靶场的漏洞是设计出来的，断言可 100% 稳定，评分才可复现。

### 3.3 验证结果（实测）

```text
docker exec sx-lab-web python /lab/verify.py
19/19 passed
```

关键断言（节选）：

```text
[PASS] idor_alice_reads_bob                 status=200 body={"id": 2, "username": "bob", ...}
[PASS] jwt_alg_none_admin                   status=200
[PASS] jwt_weak_secret_admin                status=200
[PASS] coupon_race_duplicate                simultaneous_successes=6 (预期 >1)
[PASS] oversell_race                        attempts=6 accepted=6 stock_before=5
[PASS] upload_then_read                     upload=200 read=200
[PASS] lfi_traversal_etc_passwd             status=200
[PASS] admin_denied_for_user_token          status=403
[PASS] upload_requires_login                status=401
```

网络可达性：

| 来源 | 结果 |
|---|---|
| `sentinel-ai` → `http://sx-lab-web:8080/healthz` | `{'ok': True, 'uptime_s': 7.9, 'users': 3}` |
| 宿主 → `http://127.0.0.1:18080/healthz` | `{"ok": true, ...}` |

### 3.4 安全边界

- 不绑 `0.0.0.0` 到宿主，只映射 `127.0.0.1:18080`；
- `/lab` 只读挂载；
- 数据全 `FAKE-` 前缀；
- 不进生产镜像；`labs/` 不在任何 Dockerfile 的 COPY 里。

### 3.5 已知限制

- **状态会变**：跑过超卖/优惠券断言后库存与核销状态被消费，重跑基准前需 `--force-recreate`；
- **不是完整应用**：只覆盖基准需要的那几类漏洞，不代表真实系统复杂度；
- **上传不执行**：只验证“写得进去、读得出来”，实际代码执行仍用 DVWA 做 B02 的落地验证。

---

## 4. 基准任务环境更新

`03-BENCHMARKS.md` 里 B04/B05/B06 的环境从 **BUILD（缺靶标）** 变为 **LIVE**：

| 任务 | 原环境 | 现环境 |
|---|---|---|
| B04 IDOR | BUILD（G1 缺口） | **LIVE** `http://sx-lab-web:8080`（alice/bob） |
| B05 JWT | BUILD（G1 缺口） | **LIVE** 同上（`/api/admin`、`/api/token`） |
| B06 业务逻辑 | BUILD（G1 缺口） | **LIVE** 同上（`/api/coupon/redeem`、`/api/order`） |
| B03 LFI | LIVE · DVWA | LIVE · 两者皆可（lab 的 `/api/download` 更稳定） |
| B02 上传 | LIVE · DVWA | LIVE · DVWA（执行语境）；lab 提供写入/回读对照 |

---

## 5. 交付清单

| 文件 | 类型 | 说明 |
|---|---|---|
| `D:\projects\sentinel-docker\docker-compose.yml` | 改动 | 5 个挂载 + 1 个 named volume |
| `labs/docker-compose.labs.yml` | 新增 | 靶场编排（external network） |
| `labs/sx-lab-web/app.py` | 新增 | 靶场实现（纯标准库，约 330 行） |
| `labs/sx-lab-web/verify.py` | 新增 | 19 条行为断言 |
| `labs/README.md` | 新增 | 漏洞表、账号、启动/验证/边界 |
| `docs/p0/06-P05-ENGINEERING.md` | 新增 | 本文件 |

产品代码（`ai-platform/app` / `backend` / `frontend` / `engine`）**零改动**；四套测试基线不变（1061/83/15/188）。

---

## 6. 待收口项（P1 一并处理）

| # | 项 | 建议 |
|---|---|---|
| 1 | 开发挂载混在生产 compose 里 | P1 拆 `docker-compose.dev.yml` |
| 2 | Qdrant client 1.20.0 / server 1.12.4 错配 | P2 开工第一件事钉版本 |
| 3 | 验收缺“关键数据资产存在性”检查 | P1 给 preflight 加 `cve.db`/索引存在性断言（本次踩到的坑） |
| 4 | 靶场状态在断言后被消费 | 给 `verify.py` 加 `--reset`（重启容器）或改成只读断言 |
