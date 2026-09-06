-- V2：首次登录强制改密 + 证据表索引优化
-- 适用：从 V1 基线（初始版 init.sql）升级的存量环境。
-- 本脚本可重复执行（幂等）：所有 DDL 均通过 INFORMATION_SCHEMA 探测，
-- 已存在的列/索引会自动跳过，重复运行不会报错、不会改动业务数据。
-- 全新部署无需执行（init.sql 已包含本变更）。

-- 1. user_account 增加强制改密标志（1 = 下次登录必须修改密码）
SET @col_exists = (
    SELECT COUNT(*) FROM INFORMATION_SCHEMA.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'user_account'
      AND COLUMN_NAME = 'must_change_password'
);
SET @ddl = IF(@col_exists = 0,
    'ALTER TABLE user_account ADD COLUMN must_change_password TINYINT NOT NULL DEFAULT 0 COMMENT ''1 首次登录/被重置密码后需强制修改密码；0 正常'' AFTER deleted',
    'SELECT ''skip: user_account.must_change_password already exists'' AS notice');
PREPARE stmt FROM @ddl; EXECUTE stmt; DEALLOCATE PREPARE stmt;

-- 2. 已有环境的 admin 账号标记为强制改密（可重复执行，天然幂等）
UPDATE user_account SET must_change_password = 1 WHERE username = 'admin';

-- 3. vuln_evidence 索引优化：证据溯源图谱与业务逻辑分析均按 vuln_id + create_time 查询
--    （幂等：仅当索引不存在时创建）
SET @idx_exists = (
    SELECT COUNT(DISTINCT INDEX_NAME) FROM INFORMATION_SCHEMA.STATISTICS
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'vuln_evidence'
      AND INDEX_NAME = 'idx_vuln_evidence_vuln'
);
SET @ddl = IF(@idx_exists = 0,
    'ALTER TABLE vuln_evidence ADD INDEX idx_vuln_evidence_vuln (vuln_id)',
    'SELECT ''skip: idx_vuln_evidence_vuln already exists'' AS notice');
PREPARE stmt FROM @ddl; EXECUTE stmt; DEALLOCATE PREPARE stmt;

SET @idx_exists = (
    SELECT COUNT(DISTINCT INDEX_NAME) FROM INFORMATION_SCHEMA.STATISTICS
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'vuln_evidence'
      AND INDEX_NAME = 'idx_vuln_evidence_time'
);
SET @ddl = IF(@idx_exists = 0,
    'ALTER TABLE vuln_evidence ADD INDEX idx_vuln_evidence_time (create_time)',
    'SELECT ''skip: idx_vuln_evidence_time already exists'' AS notice');
PREPARE stmt FROM @ddl; EXECUTE stmt; DEALLOCATE PREPARE stmt;
