-- AIAS P1-11：新装库缺列补齐（scan_task / http_exchange）。
--
-- 背景：这 8 列长期只存在于历史手工迁移 migration/V8、V7 里（而且写的是
-- `TABLE_SCHEMA='sentinel_x'`），backend Flyway 的 V1 基线里没有。于是：
--   老库（init.sql + 手跑迁移）有这些列；
--   新装（compose 空 volume → 只有 Flyway V1..V24）没有；
-- 结果 ScanTask / HttpExchange 两个实体的查询在新装环境报
--   Unknown column 'authorization_ref' in 'field list'
-- 这是“新装 ≠ 运行库”的又一次漂移（P0-1 同族），必须在 schema 源头补上。
--
-- 幂等：每一项都先查 information_schema，再用 PREPARE 决定执行还是跳过。

-- ---------------------------------------------------------------- scan_task 预算/授权
SET @has := (SELECT COUNT(*) FROM information_schema.COLUMNS
             WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'scan_task'
               AND COLUMN_NAME = 'authorization_ref');
SET @ddl := IF(@has > 0, 'SELECT 1',
  'ALTER TABLE scan_task ADD COLUMN authorization_ref varchar(255) DEFAULT NULL COMMENT ''授权书编号/存档路径''');
PREPARE stmt FROM @ddl; EXECUTE stmt; DEALLOCATE PREPARE stmt;

SET @has := (SELECT COUNT(*) FROM information_schema.COLUMNS
             WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'scan_task'
               AND COLUMN_NAME = 'token_budget');
SET @ddl := IF(@has > 0, 'SELECT 1',
  'ALTER TABLE scan_task ADD COLUMN token_budget int DEFAULT NULL COMMENT ''LLM token 上限；NULL=取全局默认''');
PREPARE stmt FROM @ddl; EXECUTE stmt; DEALLOCATE PREPARE stmt;

SET @has := (SELECT COUNT(*) FROM information_schema.COLUMNS
             WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'scan_task'
               AND COLUMN_NAME = 'token_used');
SET @ddl := IF(@has > 0, 'SELECT 1',
  'ALTER TABLE scan_task ADD COLUMN token_used int NOT NULL DEFAULT 0 COMMENT ''已消耗 token，原子累加''');
PREPARE stmt FROM @ddl; EXECUTE stmt; DEALLOCATE PREPARE stmt;

SET @has := (SELECT COUNT(*) FROM information_schema.COLUMNS
             WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'scan_task'
               AND COLUMN_NAME = 'max_duration_seconds');
SET @ddl := IF(@has > 0, 'SELECT 1',
  'ALTER TABLE scan_task ADD COLUMN max_duration_seconds int DEFAULT NULL COMMENT ''运行预算秒数；NULL=默认3600；0=不限''');
PREPARE stmt FROM @ddl; EXECUTE stmt; DEALLOCATE PREPARE stmt;

SET @has := (SELECT COUNT(*) FROM information_schema.COLUMNS
             WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'scan_task'
               AND COLUMN_NAME = 'stop_reason');
SET @ddl := IF(@has > 0, 'SELECT 1',
  'ALTER TABLE scan_task ADD COLUMN stop_reason varchar(32) DEFAULT NULL COMMENT ''user_stop|token_budget|duration_budget|intent_exhausted|kill_switch|error''');
PREPARE stmt FROM @ddl; EXECUTE stmt; DEALLOCATE PREPARE stmt;

-- ---------------------------------------------------------------- http_exchange 来源/省略标记
SET @has := (SELECT COUNT(*) FROM information_schema.COLUMNS
             WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'http_exchange'
               AND COLUMN_NAME = 'source');
SET @ddl := IF(@has > 0, 'SELECT 1',
  'ALTER TABLE http_exchange ADD COLUMN source varchar(16) DEFAULT NULL COMMENT ''http|browser|engine''');
PREPARE stmt FROM @ddl; EXECUTE stmt; DEALLOCATE PREPARE stmt;

SET @has := (SELECT COUNT(*) FROM information_schema.COLUMNS
             WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'http_exchange'
               AND COLUMN_NAME = 'body_truncated');
SET @ddl := IF(@has > 0, 'SELECT 1',
  'ALTER TABLE http_exchange ADD COLUMN body_truncated tinyint(1) NOT NULL DEFAULT 0');
PREPARE stmt FROM @ddl; EXECUTE stmt; DEALLOCATE PREPARE stmt;

SET @has := (SELECT COUNT(*) FROM information_schema.COLUMNS
             WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'http_exchange'
               AND COLUMN_NAME = 'body_omitted');
SET @ddl := IF(@has > 0, 'SELECT 1',
  'ALTER TABLE http_exchange ADD COLUMN body_omitted tinyint(1) NOT NULL DEFAULT 0');
PREPARE stmt FROM @ddl; EXECUTE stmt; DEALLOCATE PREPARE stmt;
