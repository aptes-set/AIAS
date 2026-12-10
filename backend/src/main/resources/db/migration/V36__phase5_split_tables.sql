-- Phase 5.5（2026-12-11 B5）: ai_session 拆分表 + crawl_* 搬运表。
--
-- ai_session 原来是"一列 encrypted_data 装整个 JSON"（username/password/loginUrl/
-- loginPayload/cookies/headers/autoLogin）。新表按字段拆成各自密文列，仍然用同一个
-- AES-256-GCM 主密钥（ai.config.encrypt-key）逐字段加密 —— 这样"改一条 cookie 不必重写整包"，
-- 也让审计能只带出需要的字段。
--
-- 注意：v2 **不再保留 encrypted_data 列**。迁移脚本必须真的 decrypt→split→re-encrypt，
-- 留一列旧密文会让人以为可以偷懒不拆。
CREATE TABLE IF NOT EXISTS ai_session_v2 (
  `id` bigint NOT NULL AUTO_INCREMENT COMMENT '主键',
  `user_id` bigint NOT NULL COMMENT '用户ID',
  `session_id` varchar(128) COLLATE utf8mb4_unicode_ci NOT NULL COMMENT '会话ID',
  `label` varchar(128) COLLATE utf8mb4_unicode_ci DEFAULT NULL COMMENT '标签',
  `role_tag` varchar(64) COLLATE utf8mb4_unicode_ci DEFAULT NULL COMMENT '角色标签',
  `username_enc` text COLLATE utf8mb4_unicode_ci COMMENT '用户名密文',
  `password_enc` text COLLATE utf8mb4_unicode_ci COMMENT '口令密文',
  `login_url_enc` text COLLATE utf8mb4_unicode_ci COMMENT '登录地址密文',
  `login_payload_enc` text COLLATE utf8mb4_unicode_ci COMMENT '登录载荷密文',
  `cookies_enc` text COLLATE utf8mb4_unicode_ci COMMENT 'cookies 密文',
  `headers_enc` text COLLATE utf8mb4_unicode_ci COMMENT 'headers 密文',
  `auto_login` tinyint NOT NULL DEFAULT 0 COMMENT '自动登录',
  `status` varchar(32) COLLATE utf8mb4_unicode_ci DEFAULT 'active' COMMENT '状态',
  `create_time` datetime DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  `update_time` datetime DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
  `expires_at` datetime DEFAULT NULL COMMENT '过期时间',
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_ai_session_v2_user_sid` (`user_id`,`session_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- crawl_* 是纯搬运（schema 不变），所以直接克隆。
CREATE TABLE IF NOT EXISTS crawl_finding_v2 LIKE crawl_finding;
CREATE TABLE IF NOT EXISTS crawl_page_v2 LIKE crawl_page;
CREATE TABLE IF NOT EXISTS crawl_task_v2 LIKE crawl_task;
