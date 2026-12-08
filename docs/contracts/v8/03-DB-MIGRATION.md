# 03 · 数据库与迁移契约

- 契约版本：8.0-p1-r1
- 数据库：MySQL 8.0 / InnoDB / utf8mb4
- 迁移：V18–V22，一次性，不保留旧数据

---

## 1. 原则

```text
UUID 全链路 CHAR(36)
任务状态以 backend 为唯一源
树整体 JSON + version
Attempt/Evidence/Finding/Report/PoC 规范化
旧数据不迁移、不建 legacy_*、不备份
V22 删除旧表
```

迁移不可逆。失败只能重新初始化数据库。

---

## 2. 新表

### 2.1 task

```sql
CREATE TABLE task (
  id CHAR(36) PRIMARY KEY,
  user_id BIGINT NOT NULL,
  target_url TEXT NOT NULL,
  mode VARCHAR(32) NOT NULL DEFAULT 'auto',
  state VARCHAR(32) NOT NULL,
  stop_requested TINYINT NOT NULL DEFAULT 0,
  finalize_reason VARCHAR(255) NULL,
  created_at DATETIME(3) NOT NULL,
  updated_at DATETIME(3) NOT NULL,
  started_at DATETIME(3) NULL,
  finished_at DATETIME(3) NULL,
  version INT NOT NULL DEFAULT 0,
  INDEX idx_task_user (user_id, created_at),
  INDEX idx_task_state (state)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
```

### 2.2 task_transition

```sql
CREATE TABLE task_transition (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,
  task_id CHAR(36) NOT NULL,
  from_state VARCHAR(32) NOT NULL,
  to_state VARCHAR(32) NOT NULL,
  actor VARCHAR(32) NOT NULL,
  reason VARCHAR(255) NULL,
  metadata JSON NULL,
  created_at DATETIME(3) NOT NULL,
  INDEX idx_transition_task (task_id, id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
```

### 2.3 task_event

```sql
CREATE TABLE task_event (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,
  task_id CHAR(36) NOT NULL,
  seq BIGINT NOT NULL,
  type VARCHAR(64) NOT NULL,
  payload JSON NOT NULL,
  created_at DATETIME(3) NOT NULL,
  UNIQUE KEY uk_event_task_seq (task_id, seq),
  INDEX idx_event_task_type (task_id, type)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
```

### 2.4 task_tree

```sql
CREATE TABLE task_tree (
  task_id CHAR(36) PRIMARY KEY,
  version INT NOT NULL,
  tree JSON NOT NULL,
  updated_at DATETIME(3) NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
```

### 2.5 task_attempt

```sql
CREATE TABLE task_attempt (
  id CHAR(36) PRIMARY KEY,
  task_id CHAR(36) NOT NULL,
  hypothesis_id CHAR(36) NOT NULL,
  tool VARCHAR(128) NOT NULL,
  args_hash CHAR(64) NOT NULL,
  result_hash CHAR(64) NULL,
  status VARCHAR(32) NOT NULL,
  evidence_ids JSON NULL,
  created_at DATETIME(3) NOT NULL,
  UNIQUE KEY uk_attempt (task_id, tool, args_hash),
  INDEX idx_attempt_hyp (task_id, hypothesis_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
```

### 2.6 evidence

```sql
CREATE TABLE evidence (
  id CHAR(36) PRIMARY KEY,
  task_id CHAR(36) NOT NULL,
  kind VARCHAR(32) NOT NULL,
  storage_uri TEXT NOT NULL,
  sha256 CHAR(64) NULL,
  summary TEXT NULL,
  created_at DATETIME(3) NOT NULL,
  INDEX idx_evidence_task (task_id, kind)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
```

### 2.7 finding

```sql
CREATE TABLE finding (
  id CHAR(36) PRIMARY KEY,
  task_id CHAR(36) NOT NULL,
  hypothesis_id CHAR(36) NOT NULL,
  title VARCHAR(255) NOT NULL,
  vuln_type VARCHAR(64) NOT NULL,
  severity VARCHAR(16) NOT NULL,
  confidence DECIMAL(4,2) NOT NULL,
  evidence_hash CHAR(64) NOT NULL,
  evidence_ids JSON NOT NULL,
  created_at DATETIME(3) NOT NULL,
  UNIQUE KEY uk_finding (task_id, hypothesis_id, evidence_hash),
  INDEX idx_finding_task (task_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
```

> `evidence_hash` 由 evidence_ids 排序后计算；实现时在 service 层落库，SQL 中保留列。

### 2.8 report

```sql
CREATE TABLE report (
  id CHAR(36) PRIMARY KEY,
  task_id CHAR(36) NOT NULL UNIQUE,
  kind VARCHAR(16) NOT NULL,
  markdown LONGTEXT NOT NULL,
  five_lens JSON NULL,
  created_at DATETIME(3) NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
```

### 2.9 poc

```sql
CREATE TABLE poc (
  id CHAR(36) PRIMARY KEY,
  finding_id CHAR(36) NOT NULL,
  target TEXT NOT NULL,
  precondition TEXT NULL,
  request LONGTEXT NULL,
  response LONGTEXT NULL,
  reproduce_steps JSON NOT NULL,
  expected_result TEXT NULL,
  evidence_ids JSON NOT NULL,
  confidence DECIMAL(4,2) NOT NULL,
  created_at DATETIME(3) NOT NULL,
  INDEX idx_poc_finding (finding_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
```

### 2.10 auth_session

```sql
CREATE TABLE auth_session (
  id CHAR(36) PRIMARY KEY,
  task_id CHAR(36) NOT NULL,
  label VARCHAR(128) NOT NULL,
  role VARCHAR(64) NULL,
  cookies_enc MEDIUMTEXT NULL,
  headers_enc MEDIUMTEXT NULL,
  token_enc MEDIUMTEXT NULL,
  created_at DATETIME(3) NOT NULL,
  INDEX idx_auth_task (task_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
```

### 2.11 task_scope

```sql
CREATE TABLE task_scope (
  task_id CHAR(36) PRIMARY KEY,
  scope JSON NOT NULL,
  read_only TINYINT NOT NULL DEFAULT 0,
  created_at DATETIME(3) NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
```

### 2.12 oob_callback

```sql
CREATE TABLE oob_callback (
  id CHAR(36) PRIMARY KEY,
  token VARCHAR(128) NOT NULL,
  task_id CHAR(36) NULL,
  protocol VARCHAR(16) NOT NULL,
  source_ip VARCHAR(64) NULL,
  payload TEXT NULL,
  received_at DATETIME(3) NOT NULL,
  INDEX idx_oob_token (token, received_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
```

### 2.13 tool_capability_score

```sql
CREATE TABLE tool_capability_score (
  tool_name VARCHAR(128) NOT NULL,
  capability VARCHAR(64) NOT NULL,
  prior_score DECIMAL(5,4) NOT NULL,
  risk VARCHAR(16) NOT NULL,
  cost DECIMAL(10,4) NULL,
  evidence_types JSON NULL,
  updated_at DATETIME(3) NOT NULL,
  PRIMARY KEY (tool_name, capability)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
```

### 2.14 tool_route_log

```sql
CREATE TABLE tool_route_log (
  id CHAR(36) PRIMARY KEY,
  task_id CHAR(36) NOT NULL,
  frame_id CHAR(36) NOT NULL,
  required_capability VARCHAR(64) NOT NULL,
  candidates JSON NOT NULL,
  selected VARCHAR(128) NULL,
  reason TEXT NULL,
  created_at DATETIME(3) NOT NULL,
  INDEX idx_route_task (task_id, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
```

---

## 3. 迁移顺序

```text
V18__v8_task_runtime.sql
  task / task_transition / task_event

V19__v8_tree_attempt.sql
  task_tree / task_attempt

V20__v8_evidence_finding_report_poc.sql
  evidence / finding / report / poc

V21__v8_auth_scope_oob_router.sql
  auth_session / task_scope / oob_callback
  tool_capability_score / tool_route_log

V22__v8_drop_legacy.sql
  DROP 旧控制面表/旧字段
```

迁移规则：

```text
每个脚本可重复执行检查
DDL 在事务外按顺序执行
失败立即停止
V22 只在新表验证通过后执行
```

---

## 4. 旧数据处理

```text
不导出旧任务 JSON
不迁移旧 Long ID
不保留 approval/checkpoint/attack_state 旧表
不建 task_alias
V22 直接清理
```

---

## 5. 索引/约束验收

```text
task.id 唯一
task_event(task_id,seq) 唯一
task_attempt(task_id,tool,args_hash) 唯一
finding(task_id,hypothesis_id,evidence_hash) 唯一
report.task_id 唯一
所有 task_id 为 CHAR(36)
无 Long task_id 外键
```

---

## 6. 回滚

```text
数据库：无备份，不可回滚
代码：git checkout 7.0-final
服务：恢复到 7.0 镜像
```

这是已确认的风险：数据迁移失败只能重新初始化。
