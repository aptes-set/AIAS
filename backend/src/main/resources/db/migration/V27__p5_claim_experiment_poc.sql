-- AIAS P5：报告九段 / PoC / claim / experiment 的数据模型（契约 §1）。
--
-- 设计要点：
--   * 事件溯源是真相源，这三张表是物化视图；写入时同时写 task_event
--     （type = claim_updated / experiment_recorded / poc_created / report_finalized）。
--   * task_report 继续沿用 uk_report_task(task_id)：一个任务一份报告，
--     这是 finalize 幂等（重复 finalize 返回同一 report_id）的基础。
--   * 幂等写法：
--       - 新表一律 CREATE TABLE IF NOT EXISTS（重复执行不报错）；
--       - ALTER TABLE ADD COLUMN 在 MySQL 8 没有 IF NOT EXISTS 语法，Flyway 只在
--         第一次成功执行时记账，因此正常升级路径（已跑过 V1..V26 的库）只会执行一次。
--         多列合并成一条 ALTER，保证要么整体成功、要么整体失败后重跑仍一致。
--   * 不新增第二套任务/证据表（00-RULES R2/R3）：全部挂在既有 task_* 前缀下。

-- ---------------------------------------------------------------- task_report 扩展
ALTER TABLE task_report
  ADD COLUMN five_lens JSON NULL,
  ADD COLUMN sections JSON NULL,
  ADD COLUMN report_version INT NOT NULL DEFAULT 100,
  ADD COLUMN final_reason VARCHAR(255) NULL,
  ADD COLUMN updated_at DATETIME(3) NULL;

-- ---------------------------------------------------------------- task_finding 的 PoC 关联
-- P5-05：status='confirmed' 时必须挂在一条 verified=1 的 task_poc 上（应用层硬校验）。
-- 存量 finding 不回溯：列可空，只拦新写入。
ALTER TABLE task_finding ADD COLUMN poc_id CHAR(36) NULL;

-- ---------------------------------------------------------------- 假设 / 断言（claim）
CREATE TABLE IF NOT EXISTS task_claim (
  id CHAR(36) NOT NULL,
  task_id CHAR(36) NOT NULL,
  claim_key VARCHAR(128) NOT NULL,
  statement TEXT NULL,
  status VARCHAR(16) NOT NULL DEFAULT 'open',
  hypothesis_id CHAR(36) NULL,
  created_at DATETIME(3) NOT NULL,
  updated_at DATETIME(3) NOT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uk_claim_key (task_id, claim_key),
  KEY idx_claim_task (task_id, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------------------------------------------------------------- 实验记录
CREATE TABLE IF NOT EXISTS task_experiment (
  id CHAR(36) NOT NULL,
  task_id CHAR(36) NOT NULL,
  claim_id CHAR(36) NULL,
  method VARCHAR(64) NULL,
  request MEDIUMTEXT NULL,
  response MEDIUMTEXT NULL,
  outcome VARCHAR(16) NULL,
  summary TEXT NULL,
  evidence_ids JSON NULL,
  created_at DATETIME(3) NOT NULL,
  PRIMARY KEY (id),
  KEY idx_exp_task (task_id, created_at),
  KEY idx_exp_claim (task_id, claim_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------------------------------------------------------------- PoC（可复现请求 + 结果）
CREATE TABLE IF NOT EXISTS task_poc (
  id CHAR(36) NOT NULL,
  task_id CHAR(36) NOT NULL,
  finding_id CHAR(36) NULL,
  name VARCHAR(255) NOT NULL,
  request_raw MEDIUMTEXT NOT NULL,
  response_raw MEDIUMTEXT NULL,
  reproduce_steps TEXT NULL,
  expected_result TEXT NULL,
  evidence_ids JSON NULL,
  confidence VARCHAR(16) NOT NULL DEFAULT 'medium',
  verified TINYINT NOT NULL DEFAULT 0,
  created_at DATETIME(3) NOT NULL,
  PRIMARY KEY (id),
  KEY idx_poc_task (task_id, created_at),
  KEY idx_poc_finding (task_id, finding_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
