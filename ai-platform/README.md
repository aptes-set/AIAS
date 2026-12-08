# AIAS AI 中台（ai-platform）

FastAPI + Python 3.11 的 AI 服务，承担 LLM-Core 工具调用、Agent 任务、树突、证据、Finding 与报告收尾。

> 当前项目状态以仓库根目录 [docs/00-CURRENT-STATE.md](../docs/00-CURRENT-STATE.md) 为准；本文件只说明 AI 服务自身。

---

## 1. 入口

```text
POST /api/v1/agent/run                         SSE 直连（兼容）
POST /api/v1/agent/users/{user_id}/start       创建后台任务
GET  /api/v1/agent/users/{user_id}/tasks       任务列表
GET  /api/v1/agent/users/{user_id}/tasks/{id}  任务详情
GET  /api/v1/agent/users/{user_id}/tasks/{id}/events
GET  /api/v1/agent/users/{user_id}/tasks/{id}/stream
DELETE /api/v1/agent/users/{user_id}/tasks/{id}
POST /api/v1/agent/{agent_id}/intervene
```

后端通过 `X-User-Provider / X-User-Api-Key / X-User-Model / X-User-Base-Url` 注入 BYOK 配置，并通过 `X-Internal-Token` 做服务间认证。

---

## 2. 运行链路

```text
backend /api/ai/pentest/start
  → AgentProxyService
  → ai-platform /api/v1/agent/users/{userId}/start
  → TaskRegistry
  → app/agent/planner.py run_agent
  → LLM 原生 tool_calls
  → executor / tools
  → Observation / evidence / tree
  → finalizing
  → report_kind = final | incomplete
```

当前任务状态：

```text
created → planning → running → paused → finalizing → done / stopped / failed
```

暂停原因：`captcha | high_risk | extra_account`。
代码中没有独立的 `waiting_user / waiting_captcha / waiting_credential` 状态；这是当前升级项。

---

## 3. 已落地

- LLM-Core 原生 Function Calling，首轮 35 个核心工具，共 97 个工具 schema。
- TargetModel / Hypothesis / Attempt、fingerprint、重复动作拒绝、DEAD、pivot。
- HTTP exchange / HAR / JS / screenshot / artifact 证据链。
- verified hypothesis 自动落 Finding。
- `finalize_from_task`：stop/error/异常路径生成 `incomplete` 报告。
- 本地 CVE/CPE/KEV/EPSS 与国内社区检索。
- 任务 JSON 落盘、内存 TTL、事件上限、断线补齐。

---

## 4. 配置

主要环境变量：

```text
OPENAI_API_KEY / OPENAI_BASE_URL / LLM_MODEL
QDRANT_URL / QDRANT_COLLECTION
REDIS_URL
INTERNAL_API_TOKEN
AI_CONFIG_ENCRYPT_KEY
AGENT_DATA_DIR
```

要求：

```text
所有凭据只从环境变量读取
不把真实 Key 写入源码/测试/镜像
```

---

## 5. 测试

```powershell
cd D:\projects\AIAS\ai-platform
python -m pytest -q
```

当前全量用例收集数：**1458**。
本次复跑结果与失败项见 [docs/00-CURRENT-STATE.md](../docs/00-CURRENT-STATE.md)；在全绿前不要按“测试全部通过”宣传。

---

## 6. 目录

```text
app/
├─ agent/          LLM-Core、TaskRegistry、tree、report、tools、executor
├─ agents/         旧 Orchestrator/DAG（兼容通道）
├─ routers/        FastAPI 路由
├─ kernel/         策略/调用内核
├─ sandbox/        任务级沙箱
├─ knowledge/      知识库
├─ cve/            CVE/CPE/KEV/EPSS
├─ providers/      LLM Provider / BYOK
├─ security/       脱敏、内部认证
└─ services/       分析/检索/证据服务
```

---

## 7. 当前边界

- 这是原型/内部演示，不是生产服务。
- LLM-Core 与旧 Orchestrator 仍并存。
- 全量回归未全绿，Docker/E2E 本次未复跑。
- 详细问题见 [docs/00-CURRENT-STATE.md](../docs/00-CURRENT-STATE.md) 与 [docs/00-UPGRADE-PLAN.md](../docs/00-UPGRADE-PLAN.md)。
