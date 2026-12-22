-- Remove legacy/placeholder tables with no production reader or writer after full audit.
DROP TABLE IF EXISTS orders;
DROP TABLE IF EXISTS token_usage;
DROP TABLE IF EXISTS user_wallet;
DROP TABLE IF EXISTS wallet_transaction;
DROP TABLE IF EXISTS predicate_registry;
DROP TABLE IF EXISTS attack_catalog;
DROP TABLE IF EXISTS schema_migrations;
DROP TABLE IF EXISTS finding;
DROP TABLE IF EXISTS ai_session_v2;
DROP TABLE IF EXISTS crawl_task_v2;
DROP TABLE IF EXISTS crawl_page_v2;
DROP TABLE IF EXISTS crawl_finding_v2;
DROP TABLE IF EXISTS finding_traffic_bindings;
DROP TABLE IF EXISTS traffic_evidence_snapshots;
DROP TABLE IF EXISTS finding_retests;
-- V39's delete guard references the legacy task_state projection; removing that
-- table requires removing the stale trigger first or DELETE/cleanup fails.
DROP TRIGGER IF EXISTS trg_task_transition_no_delete;
DROP TABLE IF EXISTS task_state;
DROP TABLE IF EXISTS finding_status_history;
DROP TABLE IF EXISTS scan_result;
DROP TABLE IF EXISTS asset_snapshot;
