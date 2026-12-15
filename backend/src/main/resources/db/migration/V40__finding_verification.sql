-- 独立验证事实表 + task_finding 的验证级别投影。
--
-- 口径：
--   * task_finding_verification 保存 Python Verifier 产生的完整记录（verdict /
--     evidence_ref / calls / budget / read_only / record_json），是 backend 侧可查询的
--     验证事实；本地 SQLite 只作离线缓存，不再是唯一事实源。
--   * task_finding 增加三列投影，直接由 finding / findings API 返回；历史行没有
--     验证记录时由 TaskVerificationService 映射为 critic_only（有 evidence）或
--     candidate（无 evidence），绝不伪装成 independent_verified。
--   * 只有 verdict=confirmed、read_only=1 且调用记录结构合法的记录才允许
--     verification_level=independent_verified；其余一律 candidate。
--
-- 幂等：表 CREATE IF NOT EXISTS；列用 information_schema 探测后条件 ALTER，重复执行安全。

CREATE TABLE IF NOT EXISTS `task_finding_verification` (
  `id`             bigint        NOT NULL AUTO_INCREMENT,
  `task_id`        char(36)      NOT NULL,
  `finding_key`    varchar(128)  NOT NULL,
  `finding_id`     varchar(128)  NOT NULL DEFAULT '',
  `group_id`       varchar(128)  NOT NULL DEFAULT '',
  `title`          varchar(512)  NOT NULL DEFAULT '',
  `status`         varchar(32)   NOT NULL DEFAULT 'candidate',
  `verdict`        varchar(32)   NOT NULL DEFAULT 'blocked',
  `verification_level` varchar(32) NOT NULL DEFAULT 'candidate',
  `confidence`     double        DEFAULT NULL,
  `evidence_ref`   varchar(128)  NOT NULL DEFAULT '',
  `read_only`      tinyint(1)    NOT NULL DEFAULT 0,
  `budget`         int           NOT NULL DEFAULT 0,
  `budget_used`    int           NOT NULL DEFAULT 0,
  `record_json`    longtext      NOT NULL,
  `created_at`     datetime(3)   NOT NULL,
  `updated_at`     datetime(3)   NOT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_finding_verification_task_key` (`task_id`, `finding_key`),
  KEY `idx_finding_verification_ref` (`task_id`, `evidence_ref`),
  KEY `idx_finding_verification_level` (`task_id`, `verification_level`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='独立验证记录（task finding verification）';

SET @has_verification_level := (
  SELECT COUNT(*) FROM information_schema.COLUMNS
  WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'task_finding'
    AND COLUMN_NAME = 'verification_level'
);
SET @ddl_add_verification_level := IF(@has_verification_level > 0,
  'DO 0',
  'ALTER TABLE `task_finding` ADD COLUMN `verification_level` varchar(32) NOT NULL DEFAULT ''''');
PREPARE stmt_add_verification_level FROM @ddl_add_verification_level;
EXECUTE stmt_add_verification_level;
DEALLOCATE PREPARE stmt_add_verification_level;

SET @has_verification_verdict := (
  SELECT COUNT(*) FROM information_schema.COLUMNS
  WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'task_finding'
    AND COLUMN_NAME = 'verification_verdict'
);
SET @ddl_add_verification_verdict := IF(@has_verification_verdict > 0,
  'DO 0',
  'ALTER TABLE `task_finding` ADD COLUMN `verification_verdict` varchar(32) NOT NULL DEFAULT ''''');
PREPARE stmt_add_verification_verdict FROM @ddl_add_verification_verdict;
EXECUTE stmt_add_verification_verdict;
DEALLOCATE PREPARE stmt_add_verification_verdict;

SET @has_verification_evidence_ref := (
  SELECT COUNT(*) FROM information_schema.COLUMNS
  WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'task_finding'
    AND COLUMN_NAME = 'verification_evidence_ref'
);
SET @ddl_add_verification_evidence_ref := IF(@has_verification_evidence_ref > 0,
  'DO 0',
  'ALTER TABLE `task_finding` ADD COLUMN `verification_evidence_ref` varchar(128) NOT NULL DEFAULT ''''');
PREPARE stmt_add_verification_evidence_ref FROM @ddl_add_verification_evidence_ref;
EXECUTE stmt_add_verification_evidence_ref;
DEALLOCATE PREPARE stmt_add_verification_evidence_ref;
