-- AI-native shared investigation blackboard: asset/hypothesis/intent/evidence/agent/finding nodes and edges.
CREATE TABLE IF NOT EXISTS task_graph_node (
  id VARCHAR(64) NOT NULL,
  task_id CHAR(36) NOT NULL,
  node_key VARCHAR(255) NOT NULL,
  node_type VARCHAR(32) NOT NULL,
  label VARCHAR(512) NOT NULL,
  status VARCHAR(32) NULL,
  data_json JSON NULL,
  created_at DATETIME(3) NOT NULL,
  updated_at DATETIME(3) NOT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uk_task_graph_node_key (task_id, node_key),
  KEY idx_task_graph_node_task (task_id, node_type, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS task_graph_edge (
  id VARCHAR(64) NOT NULL,
  task_id CHAR(36) NOT NULL,
  src_key VARCHAR(255) NOT NULL,
  dst_key VARCHAR(255) NOT NULL,
  relation VARCHAR(64) NOT NULL,
  created_at DATETIME(3) NOT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uk_task_graph_edge (task_id, src_key, dst_key, relation),
  KEY idx_task_graph_edge_task (task_id, src_key)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
