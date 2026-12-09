-- AIAS P7：auth_session（登录态加密存储，仅当前 task 可用）。
--
-- 设计要点：
--   * **只新建表**：旧 ai_session 表保留（历史端点仍在用），本阶段不动任何既有表。
--   * cookies/headers 只以密文落库（backend ApiKeyEncryptor = AES-256-GCM，
--     密钥 AI_CONFIG_ENCRYPT_KEY；密钥缺失时后端直接启动失败，不存在明文降级分支）。
--   * 归属 = (task_id, user_id)：唯一键 (task_id, label) 让同一任务内角色标签不重复。
--   * TTL：expires_at 到期后内部端点也按 404 处理；清理走 service.purgeExpired。
--   * 幂等：新表一律 CREATE TABLE IF NOT EXISTS；索引先查 information_schema 再建，
--     因此整份脚本可以对同一个 schema 重复执行而不报错（P7-01 用"跑两遍"验证）。

CREATE TABLE IF NOT EXISTS auth_session (
  id CHAR(36) NOT NULL,
  task_id CHAR(36) NOT NULL,
  user_id BIGINT NOT NULL,
  label VARCHAR(128) NOT NULL,
  role_tag VARCHAR(32) NOT NULL DEFAULT 'anonymous',
  cookies_enc MEDIUMTEXT NULL,
  headers_enc MEDIUMTEXT NULL,
  created_at DATETIME(3) NOT NULL,
  expires_at DATETIME(3) NULL,
  revoked_at DATETIME(3) NULL,
  source_evidence_id CHAR(36) NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uk_auth_session_task_label (task_id, label)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 幂等索引：内部端点/列表都按 task_id + expires_at 过滤（未过期才可用）。
SET @has_task_expires := (
  SELECT COUNT(*) FROM information_schema.STATISTICS
  WHERE TABLE_SCHEMA = DATABASE()
    AND TABLE_NAME = 'auth_session'
    AND INDEX_NAME = 'idx_auth_session_task_expires'
);
SET @ddl_task_expires := IF(@has_task_expires = 0,
  'CREATE INDEX idx_auth_session_task_expires ON auth_session (task_id, expires_at)',
  'SELECT 1');
PREPARE stmt_auth_session_idx FROM @ddl_task_expires;
EXECUTE stmt_auth_session_idx;
DEALLOCATE PREPARE stmt_auth_session_idx;
