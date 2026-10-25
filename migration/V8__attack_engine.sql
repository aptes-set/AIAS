-- ============================================================
-- V8__attack_engine.sql
-- 重建说明：原文件丢失，本文件从线上库反向生成（mysqldump --no-data）。
-- 幂等：5 表 CREATE TABLE IF NOT EXISTS，加列/约束用 INFORMATION_SCHEMA 探测。
-- ============================================================

-- ---------- 1. 5 张新表 ----------

-- target_profile
CREATE TABLE IF NOT EXISTS `target_profile` (
  `id` bigint NOT NULL AUTO_INCREMENT,
  `task_id` bigint NOT NULL COMMENT 'å…³è” scan_task.id',
  `user_id` bigint NOT NULL COMMENT 'å½’å±žç”¨æˆ·',
  `target_url` varchar(2048) NOT NULL COMMENT 'ç›®æ ‡æ ¹ URL',
  `target_hash` char(64) NOT NULL COMMENT 'sha256(è§„èŒƒåŒ–URL) è£¸ hexï¼Œä¸å« sha256: å‰ç¼€',
  `tech_stack` json DEFAULT NULL,
  `versions` json DEFAULT NULL,
  `endpoints` json DEFAULT NULL,
  `auth_flow` json DEFAULT NULL,
  `business_flows` json DEFAULT NULL COMMENT 'é˜¶æ®µ 0 æ’ä¸ºç©ºæ•°ç»„ï¼Œé˜¶æ®µ 3 ç”± state_machine_extract å›žå¡«',
  `waf_fingerprint` json DEFAULT NULL,
  `middleware` json DEFAULT NULL,
  `data_flow` json DEFAULT NULL,
  `findings_summary` json DEFAULT NULL COMMENT 'æ´¾ç”Ÿç¼“å­˜ï¼ŒçœŸå€¼åœ¨ finding è¡¨',
  `recon_rounds` int NOT NULL DEFAULT '0',
  `version` int NOT NULL DEFAULT '0' COMMENT 'ä¹è§‚é”ï¼Œå†²çªè¿”å›ž 409',
  `create_time` datetime DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_target_task` (`task_id`),
  KEY `idx_target_hash` (`target_hash`),
  KEY `idx_target_user` (`user_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='6.0 ç›®æ ‡ç”»åƒï¼›JSON å¤§å­—æ®µæ•´è¡Œè¦†ç›–å¿…é¡»èµ° version ä¹è§‚é”';

-- attack_state
CREATE TABLE IF NOT EXISTS `attack_state` (
  `id` bigint NOT NULL AUTO_INCREMENT,
  `task_id` bigint NOT NULL COMMENT 'å…³è” scan_task.id',
  `node_type` varchar(16) NOT NULL COMMENT 'fact | intent',
  `node_id` varchar(64) NOT NULL COMMENT 'fact-a1b2 / intent-x1y2ï¼Œä»»åŠ¡å†…å”¯ä¸€',
  `parent_ids` json DEFAULT NULL COMMENT 'ä¸Šæ¸¸èŠ‚ç‚¹ id æ•°ç»„ï¼›å•å‘è¾¹',
  `content` text COMMENT 'fact æè¿° / intent å‡è®¾',
  `fact_type` varchar(24) DEFAULT NULL COMMENT 'observation | confirmed_vuln | negativeï¼ˆnode_type=fact æ—¶å¿…å¡«ï¼‰',
  `source` varchar(16) DEFAULT NULL COMMENT 'recon | planner | exploit | review',
  `attack_pattern_id` varchar(64) DEFAULT NULL,
  `verification_plan` json DEFAULT NULL,
  `status` varchar(16) NOT NULL DEFAULT 'pending',
  `attempts` int NOT NULL DEFAULT '0',
  `max_attempts` int NOT NULL DEFAULT '20',
  `confidence` float DEFAULT NULL,
  `evidence_ids` json DEFAULT NULL COMMENT 'å…³è” http_exchange.id',
  `finding_ids` json DEFAULT NULL COMMENT 'æ´¾ç”Ÿç¼“å­˜ï¼ŒçœŸå€¼åœ¨ finding.intent_id',
  `token_spent` int NOT NULL DEFAULT '0' COMMENT 'æœ¬ intent ç´¯è®¡ tokenï¼ˆSP-03ï¼‰',
  `elapsed_ms` int NOT NULL DEFAULT '0',
  `version` int NOT NULL DEFAULT '0' COMMENT 'claim çš„ CAS ç‰ˆæœ¬å·',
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
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='6.0 Fact-Intent DAG èŠ‚ç‚¹ï¼›äº‹å®žä¸Žæ„å›¾åŒè¡¨';

-- finding
CREATE TABLE IF NOT EXISTS `finding` (
  `id` bigint NOT NULL AUTO_INCREMENT,
  `task_id` bigint NOT NULL COMMENT 'å…³è” scan_task.id',
  `user_id` bigint NOT NULL,
  `intent_id` varchar(64) DEFAULT NULL COMMENT 'äº§å‡ºè¯¥ finding çš„ attack_state.node_id',
  `report_id` bigint DEFAULT NULL COMMENT 'å®šç¨¿å½’å…¥çš„ scan_report.id',
  `vuln_type` varchar(64) NOT NULL,
  `severity` varchar(16) NOT NULL,
  `confidence` float DEFAULT NULL COMMENT 'Review ç ”åˆ¤å‰å…è®¸ä¸ºç©º',
  `location_url` varchar(2048) NOT NULL,
  `location_method` varchar(16) NOT NULL,
  `location_param` varchar(128) DEFAULT NULL,
  `injection_point` varchar(512) DEFAULT NULL,
  `title` varchar(255) NOT NULL,
  `description` text NOT NULL,
  `attack_chain` json DEFAULT NULL,
  `evidence_ids` json DEFAULT NULL COMMENT 'å¯ç©ºï¼šçº¯ Nuclei å‘½ä¸­å¯èƒ½æ— å¼•æ“Žè¯æ®',
  `poc_curl` text COMMENT 'è½åº“å‰å¿…é¡»è„±æ•ï¼ˆSP-04ï¼‰',
  `fix_suggestion` text,
  `reference_urls` json DEFAULT NULL COMMENT 'åŽŸå references æ˜¯ MySQL ä¿ç•™å­—',
  `fingerprint` char(64) NOT NULL COMMENT 'sha256(task_id|vuln_type|url|param)ï¼ŒåŽ»é‡é”®',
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
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='6.0 å‘çŽ°ï¼›candidate ç”± Review æŽ¨è¿›ï¼Œé»˜è®¤ä¸å‡ºçŽ°åœ¨å‰ç«¯åˆ—è¡¨';

-- attack_experience
CREATE TABLE IF NOT EXISTS `attack_experience` (
  `id` bigint NOT NULL AUTO_INCREMENT,
  `target_hash` char(64) NOT NULL COMMENT 'sha256(è§„èŒƒåŒ–URL)',
  `tech_fingerprint` char(64) DEFAULT NULL COMMENT 'sha256(æŽ’åºåŽ tech_stack+versions)ï¼Œè·¨ç›®æ ‡å¤ç”¨çš„æ£€ç´¢ä¸»é”®',
  `attack_pattern_id` varchar(64) NOT NULL,
  `tech_stack_snapshot` json DEFAULT NULL,
  `attempt_plan` json DEFAULT NULL,
  `result` varchar(16) NOT NULL,
  `effective_payloads` json DEFAULT NULL COMMENT 'è½åº“å‰è„±æ•ï¼Œç¦æ­¢å­˜ Cookie/Token åŽŸæ–‡',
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
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='6.0 æ”»å‡»ç»éªŒï¼›æ£€ç´¢ä¼˜å…ˆ tech_fingerprintï¼Œtarget_hash ä»…åŠ æƒ';

-- http_exchange_archive
CREATE TABLE IF NOT EXISTS `http_exchange_archive` (
  `id` bigint NOT NULL AUTO_INCREMENT,
  `orig_id` bigint NOT NULL COMMENT 'æºè¡¨ http_exchange.id',
  `task_id` bigint DEFAULT NULL COMMENT 'å†—ä½™è‡ªå¿«ç…§ï¼Œä¾¿äºŽæŒ‰ä»»åŠ¡æ¸…ç†',
  `body_sha256` char(64) DEFAULT NULL,
  `payload` longblob NOT NULL COMMENT 'zlib(JSON æ•´è¡Œå¿«ç…§)',
  `archived_at` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `idx_arch_orig` (`orig_id`),
  KEY `idx_arch_task` (`task_id`),
  KEY `idx_arch_time` (`archived_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='6.0 è¯æ®å½’æ¡£ï¼šæ•´è¡Œå¿«ç…§ + zlibï¼Œä¸Žæºè¡¨ç»“æž„è§£è€¦';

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
