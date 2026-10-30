-- ============================================================
-- V10__schema_drift_fix.sql
-- 修复"新装"与"运行库"的结构漂移（2026-10-30 空库演练发现）
--
-- 背景：后端实体里映射了 3 个列，但 init.sql 从来没建过；同时有一个列的默认值
-- 在两处不一致。后果是**全新部署**上，任何查询 vulnerability / expert_analysis
-- 的接口都会因为 "Unknown column" 报错，而老环境一切正常——最难发现的一类问题。
--
-- 幂等：每项都先探测 INFORMATION_SCHEMA，已存在则跳过。
-- 只增不改：加列/加索引/对齐默认值，不删任何东西。
-- ============================================================

-- ------------------------------------------------------------ 1. vulnerability.task_id（+ 索引）
DROP PROCEDURE IF EXISTS __v10_add_vuln_task_id;
DELIMITER //
CREATE PROCEDURE __v10_add_vuln_task_id()
BEGIN
  IF NOT EXISTS (SELECT 1 FROM information_schema.COLUMNS
                 WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='vulnerability'
                   AND COLUMN_NAME='task_id') THEN
    ALTER TABLE `vulnerability`
      ADD COLUMN `task_id` bigint DEFAULT NULL COMMENT '来源扫描任务 ID' AFTER `asset_id`;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM information_schema.STATISTICS
                 WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='vulnerability'
                   AND INDEX_NAME='idx_vuln_task') THEN
    ALTER TABLE `vulnerability` ADD KEY `idx_vuln_task` (`task_id`);
  END IF;
END//
DELIMITER ;
CALL __v10_add_vuln_task_id();
DROP PROCEDURE IF EXISTS __v10_add_vuln_task_id;

-- ------------------------------------------------------------ 2. expert_analysis.ai_reference（文本）
DROP PROCEDURE IF EXISTS __v10_add_expert_ai_reference;
DELIMITER //
CREATE PROCEDURE __v10_add_expert_ai_reference()
BEGIN
  IF NOT EXISTS (SELECT 1 FROM information_schema.COLUMNS
                 WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='expert_analysis'
                   AND COLUMN_NAME='ai_reference') THEN
    ALTER TABLE `expert_analysis`
      ADD COLUMN `ai_reference` text COLLATE utf8mb4_unicode_ci COMMENT 'AI 参考结论（JSON）' AFTER `ai_signal`;
  END IF;
END//
DELIMITER ;
CALL __v10_add_expert_ai_reference();
DROP PROCEDURE IF EXISTS __v10_add_expert_ai_reference;

-- ------------------------------------------------------------ 3. expert_analysis.ai_diff（人工与 AI 不一致标记）
DROP PROCEDURE IF EXISTS __v10_add_expert_ai_diff;
DELIMITER //
CREATE PROCEDURE __v10_add_expert_ai_diff()
BEGIN
  IF NOT EXISTS (SELECT 1 FROM information_schema.COLUMNS
                 WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='expert_analysis'
                   AND COLUMN_NAME='ai_diff') THEN
    ALTER TABLE `expert_analysis`
      ADD COLUMN `ai_diff` tinyint(1) NOT NULL DEFAULT '0' COMMENT '人工结论与 AI 结论是否不一致' AFTER `ai_reference`;
  END IF;
END//
DELIMITER ;
CALL __v10_add_expert_ai_diff();
DROP PROCEDURE IF EXISTS __v10_add_expert_ai_diff;

-- ------------------------------------------------------------ 4. vuln_evidence.evidence_type 默认值对齐
-- 运行库为 'DETAIL'，旧 init.sql 为 NULL。以运行库为准（它才是被测过的行为）。
DROP PROCEDURE IF EXISTS __v10_align_evidence_default;
DELIMITER //
CREATE PROCEDURE __v10_align_evidence_default()
BEGIN
  IF EXISTS (SELECT 1 FROM information_schema.COLUMNS
             WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='vuln_evidence'
               AND COLUMN_NAME='evidence_type'
               AND (COLUMN_DEFAULT IS NULL OR COLUMN_DEFAULT <> 'DETAIL')) THEN
    ALTER TABLE `vuln_evidence`
      MODIFY COLUMN `evidence_type` varchar(32) COLLATE utf8mb4_unicode_ci
      DEFAULT 'DETAIL' COMMENT '证据类型：DETAIL/JS_ANALYSIS/AI_ANALYSIS';
  END IF;
END//
DELIMITER ;
CALL __v10_align_evidence_default();
DROP PROCEDURE IF EXISTS __v10_align_evidence_default;

-- ------------------------------------------------------------ 5. 登记版本
INSERT INTO `schema_migrations` (`version`,`note`)
VALUES ('V10','修复新装/运行库结构漂移：vulnerability.task_id、expert_analysis.ai_*、evidence_type 默认值')
ON DUPLICATE KEY UPDATE `note`=VALUES(`note`);
