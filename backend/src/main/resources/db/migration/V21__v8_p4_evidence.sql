-- AIAS 8.0 P4 completion: attempt hashes, evidence/finding gate, confirmed chain.
ALTER TABLE task_attempt
  ADD COLUMN args_hash CHAR(64) NULL,
  ADD COLUMN result_hash CHAR(64) NULL,
  ADD COLUMN duplicate_of CHAR(36) NULL;

-- A duplicate attempt must be recorded, not silently dropped.
ALTER TABLE task_attempt
  DROP INDEX uk_attempt_fingerprint,
  ADD KEY idx_attempt_fingerprint (task_id, fingerprint);

CREATE TABLE IF NOT EXISTS task_evidence (
  id CHAR(36) NOT NULL,
  task_id CHAR(36) NOT NULL,
  evidence_type VARCHAR(64) NOT NULL,
  source VARCHAR(255) NULL,
  summary TEXT NULL,
  payload JSON NULL,
  created_at DATETIME(3) NOT NULL,
  PRIMARY KEY (id),
  KEY idx_task_evidence_task (task_id, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS task_finding (
  id CHAR(36) NOT NULL,
  task_id CHAR(36) NOT NULL,
  hypothesis_id CHAR(36) NOT NULL,
  title VARCHAR(255) NOT NULL,
  severity VARCHAR(16) NOT NULL,
  status VARCHAR(16) NOT NULL,
  evidence_ids JSON NOT NULL,
  created_at DATETIME(3) NOT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uk_task_finding_hypothesis (task_id, hypothesis_id),
  KEY idx_task_finding_task (task_id, status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
