# 证据与口径说明

> 这份文档回答面试/审阅时最常被追问的几个数字**是怎么算的**。
> 每个数字都给了命令或文件路径，可以自己复算。

---

## 1. 代码规模：7.3 万行核心逻辑怎么来的

口径：**非空行**，排除 `node_modules` / `target` / `dist` / `.git` / 依赖与构建产物。

| 目录 | 行数 | 说明 |
|---|---:|---|
| `ai-platform/app/{agent,runtime,services,routers,security,sandbox,kb}` | 35,003 | Agent 核心：编排、状态机、工具、知识检索、沙箱 |
| `backend/src/main` | 25,679 | 业务、RBAC、审计、Flyway 迁移 |
| `frontend/src` | 12,019 | Vue 3 控制台 |
| **核心合计** | **72,701** | 即简历上的「7.3 万行」 |

其余部分（不计入核心）：

| 目录 | 行数 | 说明 |
|---|---:|---|
| `ai-platform/tests` | 26,768 | 测试 |
| `backend/src/test` | 7,576 | 测试 |
| `frontend/tests` | 2,718 | 测试 |
| `engine/` | 23,399 | 独立扫描引擎 |
| `scripts/ + labs/` | 33,364 | 门禁脚本、靶场 |
| `ai-platform/app/{bench,planner,research,collector}` | 21,429 | 基准、研究、采集等外围模块 |

**仓库总计约 19.3 万行**（含以上全部）。简历只写 7.3 万，因为其余部分与"Agent 工程能力"关联弱。

复算命令（PowerShell）：

```powershell
# 核心目录
$dirs = 'agent','runtime','services','routers','security','sandbox','kb'
$n = 0; foreach ($d in $dirs) {
  Get-ChildItem "ai-platform\app\$d" -Recurse -Filter *.py |
    ForEach-Object { $n += ([IO.File]::ReadAllLines($_.FullName) | Where-Object { $_.Trim() }).Count }
}
$n   # → 35003
```

---

## 2. AI 辅助的边界

**AI 生成、本人复核**：样板 CRUD、DTO/POJO、前端组件样式、测试用例初稿、部分文档草稿。

**本人设计并逐行审核**：任务状态机与迁移表、事件模型（`task_event` / `task_transition`）、
工具编排与 `tool_search` 按需加载、假设控制面（TargetModel / Hypothesis / Attempt）、
评测判据（5 次采样 + A/B/C 分支）、部署脚本与回滚链路。

**复核方式**：单测、矩阵门禁、抽检。

> 不声称"7.3 万行全部逐行手写"。AI 参与是事实，边界写清楚比藏着更可靠。

---

## 3. 测试构成（1,777 项之外的质量信息）

| 层 | 文件/类 | 断言数 |
|---|---:|---:|
| AI 中台（pytest） | 1,758 个测试函数 | **5,650** 条 assert |
| 后端（JUnit） | 53 个测试类 | **697** 条 assert / 断言调用 |
| 前端（vitest） | 22 个测试文件 | **435** 条 expect |
| **合计** | — | **约 6,782 条断言** |

已知失败：容器内 `tests/test_mcp_layers.py` 3 条失败（登记为 N-46，修复前后一致，非本批引入）；宿主侧 0 failed。

> 没有计算行覆盖率（未接 jacoco / coverage.py）。**断言数与"每千行断言密度"是替代指标**：
> 核心 7.3 万行对应 6,782 条断言，约 93 条/千行。

---

## 4. 门禁拦住的真实案例（3 个）

门禁不是摆设，下面三次都是它实际阻断的：

| # | 场景 | 现象 | 处置 |
|---|---|---|---|
| 1 | B0 首次部署 | `docker image inspect` 在 `$ErrorActionPreference=Stop` 下被 docker 的 stderr 当成致命异常，第 5 步直接退出 | 改为先列镜像 tag 再判断，全程不产生 stderr |
| 2 | B0 空库部署 | 探测 admin 时查 `user_account` 报 `ERROR 1146`，同样被当成致命异常 | 改为先查 `information_schema` 判断表是否存在，并局部降级 EAP |
| 3 | B9 命名迁移 | `.env` 里仍是 `sentinel_x` / `sentinel`，直接改会连到空库 | 部署前探测：有数据卷则拒绝启动并给出迁移命令；无数据卷才自动改写 |

矩阵规则（9 条）与 14 阶段验收是**脚本**，不是 CI 流水线：

```bash
python scripts/check-matrix-rules.py     # 9 条规则，期望 PASS=7 FAIL=0（7 组检查）
python scripts/e2e/l5_gate.py --stages P4.5,P5,...,TENANT   # 14 阶段
```

---

## 5. 5 次采样与 0.1 的归因

| 轮次 | 有效步占比 |
|---|---:|
| 1 | 1.00 |
| 2 | 1.00 |
| 3 | 0.90 |
| 4 | 0.90 |
| 5 | **0.10** |

median 0.90，σ 0.38，跨度 0.90。

**0.1 那次的根因**：10 步里有 **7 步连续选择同一个工具 `js_api_extract`**，而这个工具不产出
`http_exchange` 证据 —— 任务正常走到 finalizing、报告格式正确，但有效工作接近零。归类为
「模型工具族漂移」。

**判定口径**：事先固定 A/B/C 三支，本次跨度 0.90 > 0.15 → 落 C 支（"3 次里 ≥2 次达到中位数"），
并注明**样本有限（5 次），只说明波动，不下"非代码缺陷"的终审结论**。

原始数据：`docs/evidence/l6-stability-*.json`、`docs/evidence/signoff/L6-7-criterion-20261211.json`。

---

## 6. 资源要求（实测，不是估算）

| 项 | 实测值 |
|---|---|
| 10 个容器运行内存合计 | **约 1.66 GB**（backend 654MB / ai 222MB / mysql 199MB / rabbitmq 178MB / qdrant 145MB / engine 121MB / sandbox 57MB / engine-tools 46MB / frontend 30MB / redis 11MB） |
| 镜像合计 | **约 9.6 GB**（ai-platform 3.39 / sandbox-runner 4.12 / engine 1.22 / backend 0.81 / frontend 0.09） |
| 建议配置 | 内存 ≥ 8 GB，磁盘 ≥ 20 GB |
| 启动时间 | 已构建镜像后约 60–120 秒到 healthy；首次构建 10–20 分钟 |

复算：`docker stats --no-stream`、`docker images | findstr aias/`。

---

## 7. 明确不承诺的事

- **不做 WORM**：事件表"只追加"是应用层约束（代码里没有 UPDATE/DELETE 路径），不提供防篡改硬件保证；也没有哈希链。
- **不做生产级**：单机、单租户、无高可用、无多租户隔离。
- **模拟靶场**：phar / 命令注入用确定性模拟器，判据一致但不构成真实 RCE 证据。
- **模型能力依赖外部 Key**：无 Key 时进入确定性离线模式，效果显著下降。

这些边界在 `docs/00-LIMITS-AND-EXCLUSIONS.md` 有 45 条同类登记，逐条写了原因与关闭条件。
