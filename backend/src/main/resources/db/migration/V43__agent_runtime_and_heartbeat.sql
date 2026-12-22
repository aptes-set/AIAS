-- FULL-REPAIR: authoritative runtime heartbeat, agents and observation attribution.
ALTER TABLE task
  ADD COLUMN heartbeat_at DATETIME(3) NULL,
  ADD COLUMN worker_id VARCHAR(128) NULL;

ALTER TABLE task_message
  ADD COLUMN agent_id VARCHAR(36) NULL;

ALTER TABLE task_evidence
  ADD COLUMN agent_id VARCHAR(36) NULL,
  ADD COLUMN tool_call_id VARCHAR(128) NULL,
  ADD COLUMN content_sha256 CHAR(64) NULL;

ALTER TABLE task_attempt
  ADD COLUMN agent_id VARCHAR(36) NULL,
  ADD COLUMN target VARCHAR(512) NULL,
  ADD COLUMN error_text TEXT NULL;

CREATE TABLE IF NOT EXISTS task_agent (
  id VARCHAR(36) NOT NULL,
  task_id CHAR(36) NOT NULL,
  parent_agent_id VARCHAR(36) NULL,
  name VARCHAR(128) NULL,
  role VARCHAR(64) NOT NULL DEFAULT 'worker',
  brief TEXT NULL,
  status VARCHAR(24) NOT NULL DEFAULT 'queued',
  result_json JSON NULL,
  usage_json JSON NULL,
  created_at DATETIME(3) NOT NULL,
  updated_at DATETIME(3) NOT NULL,
  finished_at DATETIME(3) NULL,
  PRIMARY KEY (id),
  KEY idx_task_agent_task (task_id, created_at),
  KEY idx_task_agent_parent (task_id, parent_agent_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
