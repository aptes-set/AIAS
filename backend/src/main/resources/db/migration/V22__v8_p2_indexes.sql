-- =============================================================================
-- AIAS 8.0 P2-01: 索引收口（版本化 DDL，禁止再手工 ALTER）
--
-- 等价索引核对（2026-12-08 实测 127.0.0.1:3307 的 aias / aias_test）：
--   task_event(task_id, seq) -> 已被 UNIQUE KEY uk_event_task_seq(task_id, seq) 覆盖
--   task_attempt(task_id)    -> 已被 idx_attempt_hypothesis(task_id, hypothesis_id) /
--                               idx_attempt_fingerprint(task_id, fingerprint) 的最左前缀覆盖
-- 所以这两个索引"存在就跳过、缺失才补"，既不会产生重复索引，也不会在已经手工加过
-- 索引的环境里把 Flyway 顶失败。真正缺失、且被查询实际使用的是 task(state, updated_at)：
-- 内部 worker 的 "WHERE state = ? ORDER BY updated_at LIMIT n" 目前只能用到 idx_task_state(state)
-- 再额外 filesort，复合索引可以让过滤+排序一次走完。
-- =============================================================================

-- 1) task_event(task_id, seq)：事件游标 / SSE since 的主路径。
SET @has_task_event_seq := (
  SELECT COUNT(*) FROM (
    SELECT INDEX_NAME, GROUP_CONCAT(COLUMN_NAME ORDER BY SEQ_IN_INDEX) AS cols
    FROM information_schema.STATISTICS
    WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'task_event'
    GROUP BY INDEX_NAME
  ) idx
  WHERE idx.cols LIKE 'task_id,seq%'
);
SET @ddl := IF(@has_task_event_seq > 0, 'SELECT 1',
  'ALTER TABLE task_event ADD INDEX idx_event_task_seq (task_id, seq)');
PREPARE stmt FROM @ddl;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

-- 2) task_attempt(task_id)：按任务清点/清理 attempt 行的主路径。
SET @has_task_attempt_task := (
  SELECT COUNT(*) FROM information_schema.STATISTICS
  WHERE TABLE_SCHEMA = DATABASE()
    AND TABLE_NAME = 'task_attempt'
    AND SEQ_IN_INDEX = 1
    AND COLUMN_NAME = 'task_id'
);
SET @ddl := IF(@has_task_attempt_task > 0, 'SELECT 1',
  'ALTER TABLE task_attempt ADD INDEX idx_attempt_task (task_id)');
PREPARE stmt FROM @ddl;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

-- 3) task(state, updated_at)：内部 worker 领取任务的过滤 + 排序复合索引。
SET @has_task_state_updated := (
  SELECT COUNT(*) FROM (
    SELECT INDEX_NAME, GROUP_CONCAT(COLUMN_NAME ORDER BY SEQ_IN_INDEX) AS cols
    FROM information_schema.STATISTICS
    WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'task'
    GROUP BY INDEX_NAME
  ) idx
  WHERE idx.cols LIKE 'state,updated_at%'
);
SET @ddl := IF(@has_task_state_updated > 0, 'SELECT 1',
  'ALTER TABLE task ADD INDEX idx_task_state_updated (state, updated_at)');
PREPARE stmt FROM @ddl;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;
