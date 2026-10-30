-- ============================================================
-- V12__p1_audit_and_credentials.sql
-- P1 Step 4/6：
--   1) operation_log 补 task_id / decision / rule（审计可追溯到任务与判定）
--   2) 凭据保险箱的权限码 + 授权
--
-- 幂等：加列/加索引先探测 INFORMATION_SCHEMA；权限用唯一键 + INSERT IGNORE。
-- ============================================================

-- ------------------------------------------------------------ 1. 审计字段
DROP PROCEDURE IF EXISTS __v12_add_oplog_columns;
DELIMITER //
CREATE PROCEDURE __v12_add_oplog_columns()
BEGIN
  IF NOT EXISTS (SELECT 1 FROM information_schema.COLUMNS
                 WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='operation_log'
                   AND COLUMN_NAME='task_id') THEN
    ALTER TABLE `operation_log`
      ADD COLUMN `task_id` bigint DEFAULT NULL COMMENT '关联任务（P1 审计）' AFTER `username`;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM information_schema.COLUMNS
                 WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='operation_log'
                   AND COLUMN_NAME='decision') THEN
    ALTER TABLE `operation_log`
      ADD COLUMN `decision` varchar(32) DEFAULT NULL COMMENT 'allow|deny|defer|resume' AFTER `result`;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM information_schema.COLUMNS
                 WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='operation_log'
                   AND COLUMN_NAME='rule') THEN
    ALTER TABLE `operation_log`
      ADD COLUMN `rule` varchar(64) DEFAULT NULL COMMENT '命中的策略/护栏规则 id' AFTER `decision`;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM information_schema.STATISTICS
                 WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='operation_log'
                   AND INDEX_NAME='idx_oplog_task') THEN
    ALTER TABLE `operation_log` ADD KEY `idx_oplog_task` (`task_id`);
  END IF;
END//
DELIMITER ;
CALL __v12_add_oplog_columns();
DROP PROCEDURE IF EXISTS __v12_add_oplog_columns;

-- ------------------------------------------------------------ 2. 凭据权限码
INSERT IGNORE INTO `permission` (`perm_name`,`perm_code`,`perm_type`,`path`,`method`) VALUES
    ('凭据查看','credential:list','api','/api/credentials','GET'),
    ('凭据新建','credential:add','api','/api/credentials','POST'),
    ('凭据删除','credential:delete','api','/api/credentials/{id}','DELETE');

DROP PROCEDURE IF EXISTS __v12_grant_credential;
DELIMITER //
CREATE PROCEDURE __v12_grant_credential()
BEGIN
  INSERT IGNORE INTO `role_permission` (`role_id`,`permission_id`)
  SELECT r.id, p.id
  FROM `role` r CROSS JOIN `permission` p
  WHERE r.role_code = 'ADMIN'
    AND p.perm_code IN ('credential:list','credential:add','credential:delete');

  INSERT IGNORE INTO `role_permission` (`role_id`,`permission_id`)
  SELECT r.id, p.id
  FROM `role` r CROSS JOIN `permission` p
  WHERE r.role_code = 'USER'
    AND p.perm_code = 'credential:list';
END//
DELIMITER ;
CALL __v12_grant_credential();
DROP PROCEDURE IF EXISTS __v12_grant_credential;

-- ------------------------------------------------------------ 3. 登记
INSERT INTO `schema_migrations` (`version`,`note`)
VALUES ('V12','P1：operation_log 审计字段 + 凭据权限码')
ON DUPLICATE KEY UPDATE `note`=VALUES(`note`);
