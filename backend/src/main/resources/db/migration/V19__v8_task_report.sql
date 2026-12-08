-- AIAS 8.0 P2 report closure. P5 enriches the report/PoC pipeline.
CREATE TABLE IF NOT EXISTS task_report (
  id CHAR(36) NOT NULL,
  task_id CHAR(36) NOT NULL,
  kind VARCHAR(16) NOT NULL,
  content LONGTEXT NOT NULL,
  created_at DATETIME(3) NOT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uk_report_task (task_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
