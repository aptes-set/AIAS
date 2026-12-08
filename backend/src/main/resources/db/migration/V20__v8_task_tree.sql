-- AIAS 8.0 P4: decision tree and normalized attempts.
CREATE TABLE IF NOT EXISTS task_tree (
  task_id CHAR(36) NOT NULL,
  tree JSON NOT NULL,
  version INT NOT NULL DEFAULT 1,
  updated_at DATETIME(3) NOT NULL,
  PRIMARY KEY (task_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS task_attempt (
  id CHAR(36) NOT NULL,
  task_id CHAR(36) NOT NULL,
  hypothesis_id CHAR(36) NOT NULL,
  tool VARCHAR(128) NOT NULL,
  fingerprint CHAR(64) NOT NULL,
  status VARCHAR(16) NOT NULL,
  evidence_ids JSON NULL,
  created_at DATETIME(3) NOT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uk_attempt_fingerprint (task_id, fingerprint),
  KEY idx_attempt_hypothesis (task_id, hypothesis_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
