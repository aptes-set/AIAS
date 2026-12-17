-- AI-first W3: durable task-level conversation messages (root mirror of classpath V41).
CREATE TABLE IF NOT EXISTS `task_message` (
  `id`           BIGINT        NOT NULL AUTO_INCREMENT,
  `task_id`      CHAR(36)      NOT NULL,
  `sender`       VARCHAR(16)   NOT NULL,
  `content`      LONGTEXT      NOT NULL,
  `kind`         VARCHAR(32)   NOT NULL DEFAULT 'message',
  `tool_name`    VARCHAR(128)  NULL,
  `tool_call_id` VARCHAR(128)  NULL,
  `payload`      JSON          NULL,
  `created_at`   DATETIME(3)   NOT NULL,
  PRIMARY KEY (`id`),
  KEY `idx_task_message_task_id` (`task_id`, `id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='任务级对话消息（user / assistant / tool / system）';
