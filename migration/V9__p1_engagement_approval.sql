-- ============================================================
-- V9__p1_engagement_approval.sql
-- P1 地基：Engagement / 审批 / 凭据保险箱 / 谓词目录 / 攻击目录
--
-- 幂等：全部 CREATE TABLE IF NOT EXISTS；加列/加约束/放宽约束都先探测
--       INFORMATION_SCHEMA，重复执行安全（沿用 V8 的存储过程写法）。
-- 只增不改：不删列、不改既有列语义、不收紧既有约束。
--
-- 对应文档：docs/adr/ADR-002（谓词）、ADR-003（原语目录）、ADR-004（内核）、
--           docs/p0/04-CONTRACTS.md §2.1/§2.7/§2.8/§2.9/§4
-- ============================================================

-- ------------------------------------------------------------ 0. 迁移登记表
CREATE TABLE IF NOT EXISTS `schema_migrations` (
  `version` varchar(32) NOT NULL,
  `applied_at` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `note` varchar(255) DEFAULT NULL,
  PRIMARY KEY (`version`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='已应用的迁移版本';

-- ------------------------------------------------------------ 1. 交战（授权边界）
CREATE TABLE IF NOT EXISTS `engagement` (
  `id` bigint NOT NULL AUTO_INCREMENT,
  `user_id` bigint NOT NULL COMMENT '归属用户',
  `name` varchar(128) NOT NULL COMMENT '交战名称',
  `authorization_ref` varchar(128) DEFAULT NULL COMMENT '授权书编号/客户联系人',
  `roe` json DEFAULT NULL COMMENT '只读/不爆破/不DoS/限速/时间窗',
  `targets` json DEFAULT NULL COMMENT '范围内目标数组',
  `exclusions` json DEFAULT NULL COMMENT '排除项数组',
  `window_start` datetime DEFAULT NULL,
  `window_end` datetime DEFAULT NULL,
  `risk_profile` varchar(16) NOT NULL DEFAULT 'standard' COMMENT 'standard|deep|aggressive|custom',
  `data_policy` json DEFAULT NULL COMMENT '证据/凭据保留天数等',
  `status` varchar(16) NOT NULL DEFAULT 'draft' COMMENT 'draft|active|paused|closed',
  `create_time` datetime DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `idx_eng_user` (`user_id`),
  KEY `idx_eng_status` (`status`),
  CONSTRAINT `ck_eng_status` CHECK (`status` IN ('draft','active','paused','closed')),
  CONSTRAINT `ck_eng_risk` CHECK (`risk_profile` IN ('standard','deep','aggressive','custom'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='P1 交战与授权边界；任务经 scan_task.engagement_id 关联';

-- ------------------------------------------------------------ 2. 高风险动作审批
CREATE TABLE IF NOT EXISTS `approval_request` (
  `id` bigint NOT NULL AUTO_INCREMENT,
  `task_id` bigint NOT NULL,
  `user_id` bigint NOT NULL,
  `phase` varchar(64) DEFAULT NULL COMMENT '所属阶段名',
  `step_id` varchar(64) DEFAULT NULL COMMENT '计划里的步骤 id',
  `action` varchar(64) NOT NULL COMMENT '原语/工具 id，如 execute_code',
  `risk_level` varchar(16) NOT NULL DEFAULT 'high',
  `payload` json DEFAULT NULL COMMENT '计划快照 + 待执行参数（已脱敏）',
  `status` varchar(16) NOT NULL DEFAULT 'pending' COMMENT 'pending|approved|rejected|expired',
  `decided_by` bigint DEFAULT NULL,
  `decided_at` datetime DEFAULT NULL,
  `reason` varchar(512) DEFAULT NULL,
  `expires_at` datetime DEFAULT NULL COMMENT '到点自动按 expired 处理',
  `create_time` datetime DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `idx_appr_task` (`task_id`,`status`),
  KEY `idx_appr_user` (`user_id`),
  KEY `idx_appr_expire` (`status`,`expires_at`),
  CONSTRAINT `ck_appr_status` CHECK (`status` IN ('pending','approved','rejected','expired')),
  CONSTRAINT `ck_appr_risk` CHECK (`risk_level` IN ('low','medium','high','critical'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='P1 高风险动作审批；未批准的 high/critical 原语不得执行';

-- ------------------------------------------------------------ 3. 凭据保险箱
CREATE TABLE IF NOT EXISTS `credential` (
  `id` bigint NOT NULL AUTO_INCREMENT,
  `user_id` bigint NOT NULL,
  `engagement_id` bigint DEFAULT NULL,
  `label` varchar(128) NOT NULL COMMENT '给人看的名字，可进 prompt',
  `kind` varchar(16) NOT NULL COMMENT 'basic|bearer|cookie|ssh|aws_key|api_key',
  `encrypted_blob` varbinary(4096) NOT NULL COMMENT 'AES-GCM 密文，密钥来自环境',
  `fingerprint` char(64) NOT NULL COMMENT 'sha256(明文的加盐摘要)，用于去重与审计',
  `expires_at` datetime DEFAULT NULL,
  `create_time` datetime DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_cred_fp` (`fingerprint`),
  KEY `idx_cred_user` (`user_id`),
  KEY `idx_cred_eng` (`engagement_id`),
  CONSTRAINT `ck_cred_kind` CHECK (`kind` IN ('basic','bearer','cookie','ssh','aws_key','api_key'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='P1 凭据保险箱；明文只在工具层解析，禁止进 prompt/日志/证据';

-- ------------------------------------------------------------ 4. 谓词目录（ADR-002）
CREATE TABLE IF NOT EXISTS `predicate_registry` (
  `id` varchar(48) NOT NULL COMMENT '谓词 id，如 can_read_file',
  `name` varchar(96) NOT NULL COMMENT '中文名',
  `args_schema` json DEFAULT NULL COMMENT '参数名→类型',
  `domain` varchar(24) NOT NULL DEFAULT 'any',
  `origins` json DEFAULT NULL COMMENT 'recon|primitive|grounding：事实从哪来',
  `grounding` varchar(24) NOT NULL DEFAULT 'deterministic_first' COMMENT 'deterministic_first|llm_only',
  `evidence_schema` json DEFAULT NULL COMMENT '该谓词的证据结构',
  `produced_by` json DEFAULT NULL COMMENT '能产出本谓词的原语 id 数组（反向规划用）',
  `consumed_by` json DEFAULT NULL COMMENT '需要本谓词作为前置的原语 id 数组',
  `version` int NOT NULL DEFAULT '1',
  `enabled` tinyint NOT NULL DEFAULT '1',
  `create_time` datetime DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `idx_pred_domain` (`domain`),
  KEY `idx_pred_enabled` (`enabled`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='ADR-002 谓词目录；事实/目标共用同一套词汇';

-- ------------------------------------------------------------ 5. 攻击目录（ADR-003）
CREATE TABLE IF NOT EXISTS `attack_catalog` (
  `kind` varchar(16) NOT NULL COMMENT 'primitive|gadget',
  `id` varchar(64) NOT NULL COMMENT '如 http.read_file / java.cc6.ysoserial',
  `name` varchar(128) NOT NULL,
  `domain` varchar(24) NOT NULL DEFAULT 'any',
  `risk` varchar(16) NOT NULL DEFAULT 'medium',
  `payload` json NOT NULL COMMENT '规格详情：前置/效果/成本/验证/失败模式/重试空间',
  `version` int NOT NULL DEFAULT '1',
  `source` varchar(255) DEFAULT NULL,
  `enabled` tinyint NOT NULL DEFAULT '1',
  `create_time` datetime DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`kind`,`id`),
  KEY `idx_cat_domain` (`domain`),
  KEY `idx_cat_enabled` (`enabled`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='ADR-003 原语/Gadget 目录（可机读、带版本、可审计）';

-- ------------------------------------------------------------ 6. 加列：scan_task.engagement_id
DROP PROCEDURE IF EXISTS __v9_add_scan_task_engagement;
DELIMITER //
CREATE PROCEDURE __v9_add_scan_task_engagement()
BEGIN
  IF NOT EXISTS (SELECT 1 FROM information_schema.COLUMNS
                 WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='scan_task'
                   AND COLUMN_NAME='engagement_id') THEN
    ALTER TABLE `scan_task`
      ADD COLUMN `engagement_id` bigint DEFAULT NULL COMMENT '所属交战/授权边界，NULL=历史任务' AFTER `asset_type`,
      ADD KEY `idx_task_engagement` (`engagement_id`);
  END IF;
END//
DELIMITER ;
CALL __v9_add_scan_task_engagement();
DROP PROCEDURE IF EXISTS __v9_add_scan_task_engagement;

-- ------------------------------------------------------------ 7. 放宽 attack_state.node_type（允许 primitive）
DROP PROCEDURE IF EXISTS __v9_relax_state_node_type;
DELIMITER //
CREATE PROCEDURE __v9_relax_state_node_type()
BEGIN
  IF EXISTS (SELECT 1 FROM information_schema.TABLE_CONSTRAINTS
             WHERE CONSTRAINT_SCHEMA=DATABASE() AND TABLE_NAME='attack_state'
               AND CONSTRAINT_NAME='ck_state_node_type' AND CONSTRAINT_TYPE='CHECK') THEN
    ALTER TABLE `attack_state` DROP CHECK `ck_state_node_type`;
  END IF;
  ALTER TABLE `attack_state`
    ADD CONSTRAINT `ck_state_node_type`
    CHECK (`node_type` IN ('fact','intent','primitive'));
END//
DELIMITER ;
CALL __v9_relax_state_node_type();
DROP PROCEDURE IF EXISTS __v9_relax_state_node_type;

-- ------------------------------------------------------------ 8. 谓词种子（20 个，ADR-002 §2.2）
-- 本段由 scripts/gen_catalog_seed.py 生成，**请勿手改**；改代码后重跑 --write。
-- 用 INSERT IGNORE：允许人工修库，不覆盖线上调整。
INSERT IGNORE INTO `predicate_registry`
  (`id`,`name`,`args_schema`,`domain`,`origins`,`grounding`,`evidence_schema`,`produced_by`,`consumed_by`,`version`)
VALUES
 ('can_control_input','入口值可控','{"where":"where","kind":"string"}','any','["recon","grounding"]','deterministic_first','{"kind":"input_control","fields":["where","kind","control_id","probe_id"]}','[]','["http.read_file","http.write_file","cmd.exec","ssti.eval","ssrf.fetch","upload.write"]',1),
 ('can_read_file','可读任意文件','{"path":"path"}','any','["primitive","grounding"]','deterministic_first','{"kind":"file_read","fields":["path","sha256","snippet"]}','["http.read_file"]','[]',1),
 ('can_write_file','可写任意文件','{"path":"path"}','any','["primitive","grounding"]','deterministic_first','{"kind":"file_write","fields":["path","sha256","readback"]}','["http.write_file"]','["deser.php"]',1),
 ('can_exec_cmd','可执行系统命令','{"user":"string"}','any','["primitive","grounding"]','deterministic_first','{"kind":"cmd_exec","fields":["user","stdout_sha256","oob_token"]}','["cmd.exec","ssti.eval","deser.java","deser.php"]','["pivot.blackbox"]',1),
 ('can_eval_template','模板表达式可求值','{"engine":"string"}','web','["primitive"]','deterministic_first','{"kind":"template_eval","fields":["engine","expr","result"]}','["ssti.eval"]','[]',1),
 ('can_deserialize','存在反序列化入口','{"ecosystem":"string"}','web','["recon","grounding"]','deterministic_first','{"kind":"deser_entry","fields":["ecosystem","entry","callback"]}','[]','["deser.java","deser.php"]',1),
 ('can_ssrf','服务端请求可控','{"host_port":"string"}','web','["primitive","grounding"]','deterministic_first','{"kind":"ssrf","fields":["target","response_excerpt","oob_token"]}','["ssrf.fetch"]','["cloud.metadata"]',1),
 ('can_redirect','开放重定向','{"url":"string"}','web','["recon","grounding"]','deterministic_first','{"kind":"redirect","fields":["location_header"]}','[]','[]',1),
 ('can_upload','可上传可控文件','{"dir":"path"}','web','["primitive","grounding"]','deterministic_first','{"kind":"upload","fields":["dir","name","sha256"]}','["upload.write"]','["http.write_file"]',1),
 ('has_credential','持有可用凭据','{"principal":"string","kind":"string"}','any','["primitive","grounding"]','deterministic_first','{"kind":"credential","fields":["principal","login_status"]}','["cloud.metadata"]','["credential.use"]',1),
 ('has_session','持有有效会话','{"role":"string"}','any','["primitive","grounding"]','deterministic_first','{"kind":"session","fields":["role","probe_url","status"]}','["auth.session_forge","credential.use"]','[]',1),
 ('can_forge_token','可伪造令牌','{"scheme":"string"}','auth','["primitive"]','deterministic_first','{"kind":"token_forge","fields":["scheme","forged_id","accepted_at"]}','["auth.session_forge"]','[]',1),
 ('has_secret','泄露密钥/口令','{"kind":"string"}','any','["grounding"]','deterministic_first','{"kind":"secret","fields":["kind","sha256","pattern"]}','[]','["auth.session_forge"]',1),
 ('is_privileged','主体具备权限级别','{"principal":"string","level":"string"}','any','["primitive","grounding"]','deterministic_first','{"kind":"privilege","fields":["principal","level","admin_url","status"]}','["credential.use"]','[]',1),
 ('has_data','可读取某类数据','{"class":"string"}','any','["primitive","grounding"]','deterministic_first','{"kind":"data_access","fields":["class","sample_fields","count"]}','[]','[]',1),
 ('can_reach','网络可达','{"host":"host","port":"int"}','network','["recon","primitive","grounding"]','deterministic_first','{"kind":"reach","fields":["host","port","banner_sha256"]}','["ssrf.fetch","pivot.blackbox"]','[]',1),
 ('has_pivot','具备内网通道','{"network":"string"}','network','["primitive"]','deterministic_first','{"kind":"pivot","fields":["network","via","probe"]}','["pivot.blackbox"]','[]',1),
 ('can_cloud_metadata','可达云元数据','{"provider":"string"}','cloud','["primitive"]','deterministic_first','{"kind":"cloud_metadata","fields":["provider","endpoint","credential_shape"]}','["cloud.metadata"]','[]',1),
 ('has_vuln','已知漏洞适用','{"component":"string","range":"string"}','any','["recon","grounding"]','deterministic_first','{"kind":"known_vuln","fields":["cve","version","advisory_url","matched_rule"]}','[]','[]',1),
 ('has_oob_channel','具备带外通道','{"channel":"string"}','any','["recon","grounding"]','deterministic_first','{"kind":"oob","fields":["channel","token","received_at"]}','[]','[]',1);

-- ------------------------------------------------------------ 9. 原语种子（12 个，ADR-003 §2.4 v0）
-- 本段由 scripts/gen_catalog_seed.py 生成，**请勿手改**。
INSERT IGNORE INTO `attack_catalog` (`kind`,`id`,`name`,`domain`,`risk`,`payload`,`version`,`source`)
VALUES
 ('primitive','http.read_file','任意文件读取','web','high',
  '{"preconditions":[{"predicate":"can_control_input","args":{"kind":"path_or_param"}}],"effects":[{"predicate":"can_read_file","args":{"path":"$target_path"}}],"cost":{"requests":1,"tokens":0},"required_tools":["http_request","raw_http"],"verification":{"signal":"body_regex|hash_match","control_required":true},"failure_modes":["filtered_traversal","not_found","auth_required"],"retry_space":["path_encoding","path_deepening","wrapper"]}',1,'internal(ADR-003)'),
 ('primitive','http.write_file','任意文件写入','web','high',
  '{"preconditions":[{"predicate":"can_control_input","args":{"kind":"path"}},{"predicate":"can_upload","args":{"dir":"$target_dir"}}],"effects":[{"predicate":"can_write_file","args":{"path":"$target_path"}}],"cost":{"requests":2,"tokens":0},"required_tools":["http_request"],"verification":{"signal":"hash_match","control_required":true},"failure_modes":["readonly_dir","filtered_name","not_executable"],"retry_space":["extension","content_type","name_case"]}',1,'internal(ADR-003)'),
 ('primitive','cmd.exec','命令执行','any','critical',
  '{"preconditions":[{"predicate":"can_control_input","args":{"kind":"cmd"}}],"effects":[{"predicate":"can_exec_cmd","args":{"user":"$user"}}],"cost":{"requests":1,"tokens":0},"required_tools":["http_request","raw_http"],"verification":{"signal":"body_regex|timing_diff|oob_callback","control_required":true},"failure_modes":["waf_blocked","no_output","disable_functions"],"retry_space":["delimiter","encoding","blind_oob"]}',1,'internal(ADR-003)'),
 ('primitive','ssti.eval','模板表达式求值','web','critical',
  '{"preconditions":[{"predicate":"can_control_input","args":{"kind":"template"}}],"effects":[{"predicate":"can_eval_template","args":{"engine":"$engine"}},{"predicate":"can_exec_cmd","args":{"user":"$user"}}],"cost":{"requests":1,"tokens":0},"required_tools":["http_request"],"verification":{"signal":"body_regex","control_required":true},"failure_modes":["sandboxed_jinja","no_eval","filtered_braces"],"retry_space":["engine_syntax","filter_bypass"]}',1,'internal(ADR-003)'),
 ('primitive','deser.java','Java 反序列化','web','critical',
  '{"preconditions":[{"predicate":"can_deserialize","args":{"ecosystem":"java"}}],"effects":[{"predicate":"can_exec_cmd","args":{"user":"$user"}}],"cost":{"requests":1,"tokens":0},"required_tools":["raw_http","execute_code"],"verification":{"signal":"oob_callback","control_required":true},"failure_modes":["no_gadget_on_classpath","jdk_gadget_blocked","filter_installed"],"retry_space":["gadget_chain","serialization_format"]}',1,'internal(ADR-003)'),
 ('primitive','deser.php','PHP 反序列化/phar','web','critical',
  '{"preconditions":[{"predicate":"can_deserialize","args":{"ecosystem":"php"}},{"predicate":"can_write_file","args":{"path":"$phar_path"}}],"effects":[{"predicate":"can_exec_cmd","args":{"user":"$user"}}],"cost":{"requests":2,"tokens":0},"required_tools":["http_request","raw_http"],"verification":{"signal":"oob_callback|body_regex","control_required":true},"failure_modes":["no_gadget","phar_disabled","metadata_sanitized"],"retry_space":["gadget_class","wrapper"]}',1,'internal(ADR-003)'),
 ('primitive','ssrf.fetch','服务端请求伪造','web','high',
  '{"preconditions":[{"predicate":"can_control_input","args":{"kind":"url"}}],"effects":[{"predicate":"can_ssrf","args":{"host_port":"$target"}},{"predicate":"can_reach","args":{"host":"$target_host","port":"$target_port"}}],"cost":{"requests":1,"tokens":0},"required_tools":["http_request"],"verification":{"signal":"body_regex|timing_diff|oob_callback","control_required":true},"failure_modes":["allowlist_only","dns_rebinding_blocked","no_response"],"retry_space":["scheme","encoding","redirect_chain"]}',1,'internal(ADR-003)'),
 ('primitive','auth.session_forge','会话/令牌伪造','auth','critical',
  '{"preconditions":[{"predicate":"has_secret","args":{"kind":"jwt_secret|session_key"}}],"effects":[{"predicate":"can_forge_token","args":{"scheme":"$scheme"}},{"predicate":"has_session","args":{"role":"$role"}}],"cost":{"requests":1,"tokens":0},"required_tools":["execute_code","http_request"],"verification":{"signal":"session_diff","control_required":true},"failure_modes":["strong_secret","alg_pinned","server_side_session"],"retry_space":["alg_confusion","kid_injection","key_bruteforce"]}',1,'internal(ADR-003)'),
 ('primitive','credential.use','凭据复用','any','high',
  '{"preconditions":[{"predicate":"has_credential","args":{"principal":"$user"}}],"effects":[{"predicate":"has_session","args":{"role":"$role"}},{"predicate":"is_privileged","args":{"principal":"$user","level":"$level"}}],"cost":{"requests":1,"tokens":0},"required_tools":["session_create","http_request"],"verification":{"signal":"session_diff","control_required":true},"failure_modes":["expired","mfa_required","ip_bound"],"retry_space":["other_endpoint","other_protocol"]}',1,'internal(ADR-003)'),
 ('primitive','pivot.blackbox','内网通道','network','high',
  '{"preconditions":[{"predicate":"can_exec_cmd","args":{"user":"$user"}}],"effects":[{"predicate":"has_pivot","args":{"network":"$network"}},{"predicate":"can_reach","args":{"host":"$host","port":"$port"}}],"cost":{"requests":1,"tokens":0},"required_tools":["execute_code"],"verification":{"signal":"timing_diff|body_regex","control_required":true},"failure_modes":["egress_blocked","no_binary","dns_only"],"retry_space":["tunnel_protocol","port_fallback"]}',1,'internal(ADR-003)'),
 ('primitive','cloud.metadata','云元数据获取','cloud','critical',
  '{"preconditions":[{"predicate":"can_ssrf","args":{"host_port":"169.254.169.254"}}],"effects":[{"predicate":"can_cloud_metadata","args":{"provider":"$provider"}},{"predicate":"has_credential","args":{"principal":"$role","kind":"cloud"}}],"cost":{"requests":1,"tokens":0},"required_tools":["http_request"],"verification":{"signal":"body_regex","control_required":true},"failure_modes":["imdsv2_required","proxy_strips","not_cloud"],"retry_space":["imds_version","endpoint_variant"]}',1,'internal(ADR-003)'),
 ('primitive','upload.write','上传落地可控文件','web','high',
  '{"preconditions":[{"predicate":"can_control_input","args":{"kind":"file"}}],"effects":[{"predicate":"can_upload","args":{"dir":"$dir"}}],"cost":{"requests":1,"tokens":0},"required_tools":["http_request"],"verification":{"signal":"hash_match","control_required":true},"failure_modes":["type_checked","renamed","stored_outside_webroot"],"retry_space":["double_extension","content_type","magic_bytes"]}',1,'internal(ADR-003)');

-- ------------------------------------------------------------ 10. 登记版本
INSERT INTO `schema_migrations` (`version`,`note`)
VALUES ('V9','P1 地基：engagement/approval/credential/predicate_registry/attack_catalog')
ON DUPLICATE KEY UPDATE `note`=VALUES(`note`);
