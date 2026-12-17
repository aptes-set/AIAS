-- AI-first W4: keep the AI verdict separate from the optional verifier verdict.
-- ai_verdict records what the AI asked to persist; verification_verdict / verdict
-- remains the verifier's own record. Neither column changes finding status.
-- Idempotent: information_schema probe + conditional ALTER.

SET @has_fv_ai_verdict := (
  SELECT COUNT(*) FROM information_schema.COLUMNS
  WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'task_finding_verification'
    AND COLUMN_NAME = 'ai_verdict'
);
SET @ddl_add_fv_ai_verdict := IF(@has_fv_ai_verdict > 0,
  'DO 0',
  'ALTER TABLE `task_finding_verification` ADD COLUMN `ai_verdict` varchar(32) NOT NULL DEFAULT ''''');
PREPARE stmt_add_fv_ai_verdict FROM @ddl_add_fv_ai_verdict;
EXECUTE stmt_add_fv_ai_verdict;
DEALLOCATE PREPARE stmt_add_fv_ai_verdict;

SET @has_finding_ai_verdict := (
  SELECT COUNT(*) FROM information_schema.COLUMNS
  WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'task_finding'
    AND COLUMN_NAME = 'ai_verdict'
);
SET @ddl_add_finding_ai_verdict := IF(@has_finding_ai_verdict > 0,
  'DO 0',
  'ALTER TABLE `task_finding` ADD COLUMN `ai_verdict` varchar(32) NOT NULL DEFAULT ''''');
PREPARE stmt_add_finding_ai_verdict FROM @ddl_add_finding_ai_verdict;
EXECUTE stmt_add_finding_ai_verdict;
DEALLOCATE PREPARE stmt_add_finding_ai_verdict;
