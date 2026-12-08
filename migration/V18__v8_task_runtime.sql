-- AIAS 8.0 P2: TaskRuntime schema.
-- Destructive 8.0 line: no legacy_* tables and no backfill.

CREATE TABLE IF NOT EXISTS task (
  id CHAR(36) NOT NULL,
  user_id BIGINT NOT NULL,
  target_url TEXT NOT NULL,
  mode VARCHAR(32) NOT NULL DEFAULT 'auto',
  state VARCHAR(32) NOT NULL,
  stop_requested TINYINT NOT NULL DEFAULT 0,
  finalize_reason VARCHAR(255) NULL,
  created_at DATETIME(3) NOT NULL,
  updated_at DATETIME(3) NOT NULL,
  started_at DATETIME(3) NULL,
  finished_at DATETIME(3) NULL,
  version INT NOT NULL DEFAULT 0,
  PRIMARY KEY (id),
  KEY idx_task_user (user_id, created_at),
  KEY idx_task_state (state)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS task_transition (
  id BIGINT NOT NULL AUTO_INCREMENT,
  task_id CHAR(36) NOT NULL,
  from_state VARCHAR(32) NOT NULL,
  to_state VARCHAR(32) NOT NULL,
  actor VARCHAR(32) NOT NULL,
  reason VARCHAR(255) NULL,
  metadata JSON NULL,
  created_at DATETIME(3) NOT NULL,
  PRIMARY KEY (id),
  KEY idx_transition_task (task_id, id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS task_event (
  id BIGINT NOT NULL AUTO_INCREMENT,
  task_id CHAR(36) NOT NULL,
  seq BIGINT NOT NULL,
  type VARCHAR(64) NOT NULL,
  payload JSON NOT NULL,
  created_at DATETIME(3) NOT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uk_event_task_seq (task_id, seq),
  KEY idx_event_task_type (task_id, type)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS task_scope (
  task_id CHAR(36) NOT NULL,
  scope JSON NOT NULL,
  read_only TINYINT NOT NULL DEFAULT 0,
  created_at DATETIME(3) NOT NULL,
  PRIMARY KEY (task_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
