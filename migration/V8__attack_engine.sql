-- ============================================================
-- V8__attack_engine.sql
-- 重建说明：原文件丢失，本文件从线上库反向生成（mysqldump --no-data）。
-- 幂等：5 表 CREATE TABLE IF NOT EXISTS，加列/约束用 INFORMATION_SCHEMA 探测。
-- ============================================================

-- ---------- 1. 5 张新表 ----------

-- target_profile
CREATE TABLE IF NOT EXISTS `target_profile` (
  `id` bigint NOT NULL AUTO_INCREMENT,
  `task_id` bigint NOT NULL COMMENT '关联 scan_task.id',
  `user_id` bigint NOT NULL COMMENT '归属用户',
  `target_url` varchar(2048) NOT NULL COMMENT '目标根 URL',
  `target_hash` char(64) NOT NULL COMMENT 'sha256(规范化URL) 裸 hex，不含 sha256: 前缀',
  `tech_stack` json DEFAULT NULL,
  `versions` json DEFAULT NULL,
  `endpoints` json DEFAULT NULL,
  `auth_flow` json DEFAULT NULL,
  `business_flows` json DEFAULT NULL COMMENT '阶段 0 恒为空数组，阶段 3 由 state_machine_extract 回填',
  `waf_fingerprint` json DEFAULT NULL,
  `middleware` json DEFAULT NULL,
  `data_flow` json DEFAULT NULL,
  `findings_summary` json DEFAULT NULL COMMENT '派生缓存，真值在 finding 表',
  `recon_rounds` int NOT NULL DEFAULT '0',
  `version` int NOT NULL DEFAULT '0' COMMENT '乐观锁，冲突返回 409',
  `create_time` datetime DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_target_task` (`task_id`),
  KEY `idx_target_hash` (`target_hash`),
  KEY `idx_target_user` (`user_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='6.0 目标画像；JSON 大字段整行覆盖必须走 version 乐观锁';

-- attack_state
CREATE TABLE IF NOT EXISTS `attack_state` (
  `id` bigint NOT NULL AUTO_INCREMENT,
  `task_id` bigint NOT NULL COMMENT '关联 scan_task.id',
  `node_type` varchar(16) NOT NULL COMMENT 'fact | intent',
  `node_id` varchar(64) NOT NULL COMMENT 'fact-a1b2 / intent-x1y2，任务内唯一',
  `parent_ids` json DEFAULT NULL COMMENT '上游节点 id 数组；单向边',
  `content` text COMMENT 'fact 描述 / intent 假设',
  `fact_type` varchar(24) DEFAULT NULL COMMENT 'observation | confirmed_vuln | negative（node_type=fact 时必填）',
  `source` varchar(16) DEFAULT NULL COMMENT 'recon | planner | exploit | review',
  `attack_pattern_id` varchar(64) DEFAULT NULL,
  `verification_plan` json DEFAULT NULL,
  `status` varchar(16) NOT NULL DEFAULT 'pending',
  `attempts` int NOT NULL DEFAULT '0',
  `max_attempts` int NOT NULL DEFAULT '20',
  `confidence` float DEFAULT NULL,
  `evidence_ids` json DEFAULT NULL COMMENT '关联 http_exchange.id',
  `finding_ids` json DEFAULT NULL COMMENT '派生缓存，真值在 finding.intent_id',
  `token_spent` int NOT NULL DEFAULT '0' COMMENT '本 intent 累计 token（SP-03）',
  `elapsed_ms` int NOT NULL DEFAULT '0',
  `version` int NOT NULL DEFAULT '0' COMMENT 'claim 的 CAS 版本号',
  `create_time` datetime DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_state_task_node` (`task_id`,`node_id`),
  KEY `idx_state_task` (`task_id`),
  KEY `idx_state_type` (`node_type`),
  KEY `idx_state_status` (`task_id`,`status`),
  KEY `idx_state_reaper` (`status`,`update_time`),
  CONSTRAINT `ck_state_attempts` CHECK (((`attempts` >= 0) and (`max_attempts` > 0))),
  CONSTRAINT `ck_state_fact` CHECK (((`node_type` <> _latin1'fact') or (`fact_type` is not null))),
  CONSTRAINT `ck_state_node_type` CHECK ((`node_type` in (_latin1'fact',_latin1'intent'))),
  CONSTRAINT `ck_state_status` CHECK ((`status` in (_latin1'pending',_latin1'verifying',_latin1'confirmed',_latin1'rejected',_latin1'needs_human')))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='6.0 Fact-Intent DAG 节点；事实与意图同表';

-- finding
CREATE TABLE IF NOT EXISTS `finding` (
  `id` bigint NOT NULL AUTO_INCREMENT,
  `task_id` bigint NOT NULL COMMENT '关联 scan_task.id',
  `user_id` bigint NOT NULL,
  `intent_id` varchar(64) DEFAULT NULL COMMENT '产出该 finding 的 attack_state.node_id',
  `report_id` bigint DEFAULT NULL COMMENT '定稿归入的 scan_report.id',
  `vuln_type` varchar(64) NOT NULL,
  `severity` varchar(16) NOT NULL,
  `confidence` float DEFAULT NULL COMMENT 'Review 研判前允许为空',
  `location_url` varchar(2048) NOT NULL,
  `location_method` varchar(16) NOT NULL,
  `location_param` varchar(128) DEFAULT NULL,
  `injection_point` varchar(512) DEFAULT NULL,
  `title` varchar(255) NOT NULL,
  `description` text NOT NULL,
  `attack_chain` json DEFAULT NULL,
  `evidence_ids` json DEFAULT NULL COMMENT '可空：纯 Nuclei 命中可能无引擎证据',
  `poc_curl` text COMMENT '落库前必须脱敏（SP-04）',
  `fix_suggestion` text,
  `reference_urls` json DEFAULT NULL COMMENT '原名 references 是 MySQL 保留字',
  `fingerprint` char(64) NOT NULL COMMENT 'sha256(task_id|vuln_type|url|param)，去重键',
  `status` varchar(16) NOT NULL DEFAULT 'candidate',
  `verified_by` varchar(16) NOT NULL DEFAULT 'auto',
  `create_time` datetime DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_finding_fp` (`fingerprint`),
  KEY `idx_finding_task` (`task_id`),
  KEY `idx_finding_user` (`user_id`),
  KEY `idx_finding_intent` (`intent_id`),
  KEY `idx_finding_report` (`report_id`),
  KEY `idx_finding_severity` (`severity`),
  KEY `idx_finding_type` (`vuln_type`),
  CONSTRAINT `ck_finding_conf` CHECK (((`confidence` is null) or ((`confidence` >= 0) and (`confidence` <= 1)))),
  CONSTRAINT `ck_finding_severity` CHECK ((`severity` in (_latin1'critical',_latin1'high',_latin1'medium',_latin1'low',_latin1'info'))),
  CONSTRAINT `ck_finding_status` CHECK ((`status` in (_latin1'candidate',_latin1'confirmed',_latin1'needs_human',_latin1'false_positive'))),
  CONSTRAINT `ck_finding_verified` CHECK ((`verified_by` in (_latin1'auto',_latin1'human')))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='6.0 发现；candidate 由 Review 推进，默认不出现在前端列表';

-- attack_experience
CREATE TABLE IF NOT EXISTS `attack_experience` (
  `id` bigint NOT NULL AUTO_INCREMENT,
  `target_hash` char(64) NOT NULL COMMENT 'sha256(规范化URL)',
  `tech_fingerprint` char(64) DEFAULT NULL COMMENT 'sha256(排序后 tech_stack+versions)，跨目标复用的检索主键',
  `attack_pattern_id` varchar(64) NOT NULL,
  `tech_stack_snapshot` json DEFAULT NULL,
  `attempt_plan` json DEFAULT NULL,
  `result` varchar(16) NOT NULL,
  `effective_payloads` json DEFAULT NULL COMMENT '落库前脱敏，禁止存 Cookie/Token 原文',
  `failure_reason` varchar(512) DEFAULT NULL,
  `elapsed_ms` int DEFAULT NULL,
  `token_spent` int NOT NULL DEFAULT '0',
  `create_time` datetime DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `idx_exp_tech` (`tech_fingerprint`,`attack_pattern_id`,`result`),
  KEY `idx_exp_target_hash` (`target_hash`),
  KEY `idx_exp_pattern` (`attack_pattern_id`),
  KEY `idx_exp_result` (`result`),
  CONSTRAINT `ck_exp_result` CHECK ((`result` in (_latin1'success',_latin1'failed',_latin1'partial')))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='6.0 攻击经验；检索优先 tech_fingerprint，target_hash 仅加权';

-- http_exchange_archive
CREATE TABLE IF NOT EXISTS `http_exchange_archive` (
  `id` bigint NOT NULL AUTO_INCREMENT,
  `orig_id` bigint NOT NULL COMMENT '源表 http_exchange.id',
  `task_id` bigint DEFAULT NULL COMMENT '冗余自快照，便于按任务清理',
  `body_sha256` char(64) DEFAULT NULL,
  `payload` longblob NOT NULL COMMENT 'zlib(JSON 整行快照)',
  `archived_at` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `idx_arch_orig` (`orig_id`),
  KEY `idx_arch_task` (`task_id`),
  KEY `idx_arch_time` (`archived_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='6.0 证据归档：整行快照 + zlib，与源表结构解耦';

-- ---------- 2. scan_task 新列 ----------
DROP PROCEDURE IF EXISTS __v8_add_task_cols;
DELIMITER //
CREATE PROCEDURE __v8_add_task_cols()
BEGIN
  IF NOT EXISTS (SELECT 1 FROM information_schema.COLUMNS
                 WHERE TABLE_SCHEMA='sentinel_x' AND TABLE_NAME='scan_task' AND COLUMN_NAME='authorization_ref') THEN
    ALTER TABLE scan_task
      ADD COLUMN authorization_ref varchar(255) DEFAULT NULL COMMENT '授权书编号/存档路径',
      ADD COLUMN token_budget int DEFAULT NULL COMMENT 'LLM token 上限；NULL=取全局默认',
      ADD COLUMN token_used int NOT NULL DEFAULT 0 COMMENT '已消耗 token，原子累加',
      ADD COLUMN max_duration_seconds int DEFAULT NULL COMMENT '运行预算秒数；NULL=默认3600；0=不限',
      ADD COLUMN stop_reason varchar(32) DEFAULT NULL COMMENT 'user_stop|token_budget|duration_budget|intent_exhausted|kill_switch|error';
  END IF;
END//
DELIMITER ;
CALL __v8_add_task_cols();
DROP PROCEDURE __v8_add_task_cols;

-- ---------- 3. http_exchange 新列 ----------
DROP PROCEDURE IF EXISTS __v8_add_exch_cols;
DELIMITER //
CREATE PROCEDURE __v8_add_exch_cols()
BEGIN
  IF NOT EXISTS (SELECT 1 FROM information_schema.COLUMNS
                 WHERE TABLE_SCHEMA='sentinel_x' AND TABLE_NAME='http_exchange' AND COLUMN_NAME='body_truncated') THEN
    ALTER TABLE http_exchange ADD COLUMN body_truncated tinyint(1) NOT NULL DEFAULT 0;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM information_schema.COLUMNS
                 WHERE TABLE_SCHEMA='sentinel_x' AND TABLE_NAME='http_exchange' AND COLUMN_NAME='body_omitted') THEN
    ALTER TABLE http_exchange ADD COLUMN body_omitted tinyint(1) NOT NULL DEFAULT 0;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM information_schema.COLUMNS
                 WHERE TABLE_SCHEMA='sentinel_x' AND TABLE_NAME='http_exchange' AND COLUMN_NAME='source') THEN
    ALTER TABLE http_exchange ADD COLUMN source varchar(16) DEFAULT 'engine';
  END IF;
END//
DELIMITER ;
CALL __v8_add_exch_cols();
DROP PROCEDURE __v8_add_exch_cols;

-- ---------- 4. CHECK 约束 ----------

DROP PROCEDURE IF EXISTS __v8_add_ck_ck_exp_result;
DELIMITER //
CREATE PROCEDURE __v8_add_ck_ck_exp_result()
BEGIN
  IF NOT EXISTS (SELECT 1 FROM information_schema.TABLE_CONSTRAINTS
                 WHERE CONSTRAINT_SCHEMA='sentinel_x' AND TABLE_NAME='attack_experience' AND CONSTRAINT_NAME='ck_exp_result') THEN
    ALTER TABLE attack_experience ADD CONSTRAINT ck_exp_result CHECK (result IN ('success','failed','partial'));
  END IF;
END//
DELIMITER ;
CALL __v8_add_ck_ck_exp_result();
DROP PROCEDURE __v8_add_ck_ck_exp_result;

DROP PROCEDURE IF EXISTS __v8_add_ck_ck_state_attempts;
DELIMITER //
CREATE PROCEDURE __v8_add_ck_ck_state_attempts()
BEGIN
  IF NOT EXISTS (SELECT 1 FROM information_schema.TABLE_CONSTRAINTS
                 WHERE CONSTRAINT_SCHEMA='sentinel_x' AND TABLE_NAME='attack_state' AND CONSTRAINT_NAME='ck_state_attempts') THEN
    ALTER TABLE attack_state ADD CONSTRAINT ck_state_attempts CHECK (attempts >= 0 AND max_attempts > 0);
  END IF;
END//
DELIMITER ;
CALL __v8_add_ck_ck_state_attempts();
DROP PROCEDURE __v8_add_ck_ck_state_attempts;

DROP PROCEDURE IF EXISTS __v8_add_ck_ck_state_fact;
DELIMITER //
CREATE PROCEDURE __v8_add_ck_ck_state_fact()
BEGIN
  IF NOT EXISTS (SELECT 1 FROM information_schema.TABLE_CONSTRAINTS
                 WHERE CONSTRAINT_SCHEMA='sentinel_x' AND TABLE_NAME='attack_state' AND CONSTRAINT_NAME='ck_state_fact') THEN
    ALTER TABLE attack_state ADD CONSTRAINT ck_state_fact CHECK (node_type <> 'fact' OR fact_type IS NOT NULL);
  END IF;
END//
DELIMITER ;
CALL __v8_add_ck_ck_state_fact();
DROP PROCEDURE __v8_add_ck_ck_state_fact;

DROP PROCEDURE IF EXISTS __v8_add_ck_ck_state_node_type;
DELIMITER //
CREATE PROCEDURE __v8_add_ck_ck_state_node_type()
BEGIN
  IF NOT EXISTS (SELECT 1 FROM information_schema.TABLE_CONSTRAINTS
                 WHERE CONSTRAINT_SCHEMA='sentinel_x' AND TABLE_NAME='attack_state' AND CONSTRAINT_NAME='ck_state_node_type') THEN
    ALTER TABLE attack_state ADD CONSTRAINT ck_state_node_type CHECK (node_type IN ('fact','intent'));
  END IF;
END//
DELIMITER ;
CALL __v8_add_ck_ck_state_node_type();
DROP PROCEDURE __v8_add_ck_ck_state_node_type;

DROP PROCEDURE IF EXISTS __v8_add_ck_ck_state_status;
DELIMITER //
CREATE PROCEDURE __v8_add_ck_ck_state_status()
BEGIN
  IF NOT EXISTS (SELECT 1 FROM information_schema.TABLE_CONSTRAINTS
                 WHERE CONSTRAINT_SCHEMA='sentinel_x' AND TABLE_NAME='attack_state' AND CONSTRAINT_NAME='ck_state_status') THEN
    ALTER TABLE attack_state ADD CONSTRAINT ck_state_status CHECK (status IN ('pending','verifying','confirmed','rejected','needs_human'));
  END IF;
END//
DELIMITER ;
CALL __v8_add_ck_ck_state_status();
DROP PROCEDURE __v8_add_ck_ck_state_status;

DROP PROCEDURE IF EXISTS __v8_add_ck_ck_finding_conf;
DELIMITER //
CREATE PROCEDURE __v8_add_ck_ck_finding_conf()
BEGIN
  IF NOT EXISTS (SELECT 1 FROM information_schema.TABLE_CONSTRAINTS
                 WHERE CONSTRAINT_SCHEMA='sentinel_x' AND TABLE_NAME='finding' AND CONSTRAINT_NAME='ck_finding_conf') THEN
    ALTER TABLE finding ADD CONSTRAINT ck_finding_conf CHECK (confidence IS NULL OR (confidence >= 0 AND confidence <= 1));
  END IF;
END//
DELIMITER ;
CALL __v8_add_ck_ck_finding_conf();
DROP PROCEDURE __v8_add_ck_ck_finding_conf;

DROP PROCEDURE IF EXISTS __v8_add_ck_ck_finding_severity;
DELIMITER //
CREATE PROCEDURE __v8_add_ck_ck_finding_severity()
BEGIN
  IF NOT EXISTS (SELECT 1 FROM information_schema.TABLE_CONSTRAINTS
                 WHERE CONSTRAINT_SCHEMA='sentinel_x' AND TABLE_NAME='finding' AND CONSTRAINT_NAME='ck_finding_severity') THEN
    ALTER TABLE finding ADD CONSTRAINT ck_finding_severity CHECK (severity IN ('critical','high','medium','low','info'));
  END IF;
END//
DELIMITER ;
CALL __v8_add_ck_ck_finding_severity();
DROP PROCEDURE __v8_add_ck_ck_finding_severity;

DROP PROCEDURE IF EXISTS __v8_add_ck_ck_finding_status;
DELIMITER //
CREATE PROCEDURE __v8_add_ck_ck_finding_status()
BEGIN
  IF NOT EXISTS (SELECT 1 FROM information_schema.TABLE_CONSTRAINTS
                 WHERE CONSTRAINT_SCHEMA='sentinel_x' AND TABLE_NAME='finding' AND CONSTRAINT_NAME='ck_finding_status') THEN
    ALTER TABLE finding ADD CONSTRAINT ck_finding_status CHECK (status IN ('candidate','confirmed','needs_human','false_positive'));
  END IF;
END//
DELIMITER ;
CALL __v8_add_ck_ck_finding_status();
DROP PROCEDURE __v8_add_ck_ck_finding_status;

DROP PROCEDURE IF EXISTS __v8_add_ck_ck_finding_verified;
DELIMITER //
CREATE PROCEDURE __v8_add_ck_ck_finding_verified()
BEGIN
  IF NOT EXISTS (SELECT 1 FROM information_schema.TABLE_CONSTRAINTS
                 WHERE CONSTRAINT_SCHEMA='sentinel_x' AND TABLE_NAME='finding' AND CONSTRAINT_NAME='ck_finding_verified') THEN
    ALTER TABLE finding ADD CONSTRAINT ck_finding_verified CHECK (verified_by IN ('auto','human'));
  END IF;
END//
DELIMITER ;
CALL __v8_add_ck_ck_finding_verified();
DROP PROCEDURE __v8_add_ck_ck_finding_verified;

DROP PROCEDURE IF EXISTS __v8_add_ck_ck_exch_source;
DELIMITER //
CREATE PROCEDURE __v8_add_ck_ck_exch_source()
BEGIN
  IF NOT EXISTS (SELECT 1 FROM information_schema.TABLE_CONSTRAINTS
                 WHERE CONSTRAINT_SCHEMA='sentinel_x' AND TABLE_NAME='http_exchange' AND CONSTRAINT_NAME='ck_exch_source') THEN
    ALTER TABLE http_exchange ADD CONSTRAINT ck_exch_source CHECK (source IN ('engine','nuclei','sqlmap','nikto','manual','import'));
  END IF;
END//
DELIMITER ;
CALL __v8_add_ck_ck_exch_source();
DROP PROCEDURE __v8_add_ck_ck_exch_source;

DROP PROCEDURE IF EXISTS __v8_add_ck_ck_task_asset;
DELIMITER //
CREATE PROCEDURE __v8_add_ck_ck_task_asset()
BEGIN
  IF NOT EXISTS (SELECT 1 FROM information_schema.TABLE_CONSTRAINTS
                 WHERE CONSTRAINT_SCHEMA='sentinel_x' AND TABLE_NAME='scan_task' AND CONSTRAINT_NAME='ck_task_asset') THEN
    ALTER TABLE scan_task ADD CONSTRAINT ck_task_asset CHECK (asset_type IN ('sandbox','real'));
  END IF;
END//
DELIMITER ;
CALL __v8_add_ck_ck_task_asset();
DROP PROCEDURE __v8_add_ck_ck_task_asset;

DROP PROCEDURE IF EXISTS __v8_add_ck_ck_task_asset_real;
DELIMITER //
CREATE PROCEDURE __v8_add_ck_ck_task_asset_real()
BEGIN
  IF NOT EXISTS (SELECT 1 FROM information_schema.TABLE_CONSTRAINTS
                 WHERE CONSTRAINT_SCHEMA='sentinel_x' AND TABLE_NAME='scan_task' AND CONSTRAINT_NAME='ck_task_asset_real') THEN
    ALTER TABLE scan_task ADD CONSTRAINT ck_task_asset_real CHECK (asset_type <> 'real' OR (authorization_ref IS NOT NULL AND authorization_ref <> ''));
  END IF;
END//
DELIMITER ;
CALL __v8_add_ck_ck_task_asset_real();
DROP PROCEDURE __v8_add_ck_ck_task_asset_real;

-- 重建完成：2026-10-24
