# 02 · API 契约

- 契约版本：8.0-p1-r1
- 状态：冻结候选

---

## 1. 通用

```text
Base: /api/v1
认证：JWT（外部）
内部：X-Internal-Token（backend ↔ ai ↔ oob）
任务标识：UUID CHAR(36)
时间：ISO-8601 / Asia/Shanghai
```

错误格式：

```json
{
  "code": 40001,
  "message": "readable message",
  "trace_id": "...",
  "details": {}
}
```

分页：

```text
?page=1&size=20
```

---

## 2. 公共任务 API

### 2.1 创建任务

```http
POST /api/v1/tasks
Authorization: Bearer <jwt>
Content-Type: application/json
```

```json
{
  "target": "http://sx-lab-web:8080",
  "mode": "auto",
  "hint": "验证 IDOR 与 JWT",
  "scope": {
    "allow_hosts": ["sx-lab-web"],
    "deny_hosts": [],
    "read_only": false
  }
}
```

响应：

```json
{
  "code": 200,
  "message": "ok",
  "data": {
    "task_id": "uuid",
    "state": "planning",
    "created_at": "2026-12-07T21:00:00+08:00"
  }
}
```

规则：

```text
target 必填
scope 缺省由服务端策略决定
客户端不能指定 user_id
```

### 2.2 列表/详情

```text
GET /api/v1/tasks
GET /api/v1/tasks/{task_uuid}
```

详情返回：

```text
state
scope
tree_version
report_id
report_kind
finding_count
created_at/updated_at/finished_at
```

### 2.3 事件

```text
GET /api/v1/tasks/{task_uuid}/events?since=0
GET /api/v1/tasks/{task_uuid}/events/stream?since=0
```

事件：

```json
{
  "seq": 12,
  "type": "tool_call",
  "task_id": "uuid",
  "payload": {},
  "created_at": "..."
}
```

事件类型：

```text
state_changed
decision_frame
tool_call
tool_result
evidence
finding
tree_updated
report
poc
waiting
resumed
error
done
```

SSE 结束：

```text
data: {"type":"done","state":"stopped"}
```

### 2.4 树

```http
GET /api/v1/tasks/{task_uuid}/tree
```

返回：

```json
{
  "task_id": "uuid",
  "version": 7,
  "target": {},
  "hypotheses": [],
  "edges": [],
  "stats": {
    "open": 0,
    "verifying": 0,
    "verified": 0,
    "dead": 0
  }
}
```

### 2.5 报告/PoC

```text
GET /api/v1/tasks/{task_uuid}/report
GET /api/v1/tasks/{task_uuid}/poc
```

报告：

```json
{
  "report_id": "uuid",
  "kind": "final|incomplete",
  "markdown": "...",
  "five_lens": {},
  "created_at": "..."
}
```

PoC 列表按 finding 返回。

### 2.6 停止/恢复/干预

```http
POST /api/v1/tasks/{task_uuid}/stop
```

```json
{"reason": "user requested"}
```

```http
POST /api/v1/tasks/{task_uuid}/resume
```

```json
{
  "type": "captcha",
  "payload": {"code": "..."}
}
```

```http
POST /api/v1/tasks/{task_uuid}/interventions
```

```json
{"message": "优先验证 IDOR"}
```

### 2.7 时间线

```text
GET /api/v1/tasks/{task_uuid}/timeline
```

只返回状态/工具/证据的摘要，不返回原始大对象。

---

## 3. 内部 API

```text
POST /internal/v1/runs
GET  /internal/v1/runs/{run_id}
POST /internal/v1/runs/{run_id}/events
POST /internal/v1/runs/{run_id}/transition
GET  /internal/v1/tasks/{task_uuid}/tree
PUT  /internal/v1/tasks/{task_uuid}/tree
POST /internal/v1/tasks/{task_uuid}/evidence
POST /internal/v1/tasks/{task_uuid}/findings
POST /internal/v1/tasks/{task_uuid}/report
POST /internal/v1/oob/tokens
GET  /internal/v1/oob/callbacks/{token}
```

内部认证：

```text
X-Internal-Token: <token>
缺失/错误：401
```

禁止：

```text
内部 API 暴露公网
AI 直接改 task.state
AI 直接写 report final
```

AI 只能请求 transition；backend 校验。

---

## 4. 幂等

```text
POST /tasks: Idempotency-Key 可选；同 key 返回同 task
stop: 幂等
resume: 同 type+payload 幂等
finding: (task,hypothesis,evidence_hash) 唯一
report: task_id 唯一
```

---

## 5. 删除的旧 API

```text
/api/ai/pentest/**
/api/ai/orchestrator/**
/api/v1/agent/run
/api/v1/agent/users/{user_id}/**
旧 Approval/Checkpoint/AttackState Long 接口
```

8.0 不提供兼容层。

---

## 6. 验收

```text
OpenAPI 可生成
UUID 全链路
stop 后 report 可查
SSE 断线 since 补齐
旧 API 404
```
