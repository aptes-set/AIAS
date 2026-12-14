-- B1 三张业务的 DDL（sqlite 侧唯一来源，`app/db/conn.py:ensure_schema` 读它）。
--
-- 对齐口径：
--   · `companies` / `company_scope` / `assets(company_id, company_source)` /
--     `findings` / `finding_retests` / `traffic_evidence_snapshots` /
--     `finding_traffic_bindings` —— 列名逐字对 ARTEX `db/schema.sql`；
--   · `auth_session` —— 对 AIAS 自己的 `V29__auth_session.sql`（ARTEX 无此表，
--     属加强项），列名与 Java 实体一致，`*_enc` 只存 AES-GCM 密文；
--   · PostgreSQL 专有类型（JSONB / GIN / 部分唯一索引）在 sqlite 侧用
--     TEXT + 普通索引 + `WHERE` 部分索引等价表达，注释里标出差异。
--
-- 所有表 `IF NOT EXISTS`：`ensure_schema` 每次启动都可以重放。

PRAGMA foreign_keys = ON;

-- ---------------------------------------------------------------- 元信息

CREATE TABLE IF NOT EXISTS schema_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- ---------------------------------------------------------------- company

-- ARTEX db/schema.sql:27-38。`nkey` 是名字归一化后的唯一键（小写 + 去空白），
-- 于是「Acme」与「 acme 」是同一家公司——与 Go 侧 `companyNKey` 同语义。
CREATE TABLE IF NOT EXISTS companies (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT    NOT NULL,
    nkey       TEXT    NOT NULL UNIQUE,
    logo       TEXT    NOT NULL DEFAULT '',
    created_at REAL    NOT NULL,
    updated_at REAL    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_companies_nkey ON companies(nkey);

-- ARTEX db/schema.sql:115-148。kind 五种：domain / ip / cidr / icp / keyword。
-- `value` 永远是归一化后的比较值，`raw` 保留用户原样输入（审计）。
CREATE TABLE IF NOT EXISTS company_scope (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    company_id INTEGER NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    kind       TEXT    NOT NULL CHECK (kind IN ('domain', 'ip', 'cidr', 'icp', 'keyword')),
    domain     TEXT,
    net        TEXT,
    value      TEXT,
    raw        TEXT    NOT NULL DEFAULT '',
    reason     TEXT    NOT NULL DEFAULT '',
    created_at REAL    NOT NULL,
    -- ARTEX ck_company_scope_payload：每种 kind 必须提供它自己的那一个载荷列
    CHECK (
        (kind = 'domain'  AND domain IS NOT NULL AND length(domain) > 0) OR
        (kind IN ('ip', 'cidr') AND net IS NOT NULL AND length(net) > 0) OR
        (kind IN ('icp', 'keyword') AND value IS NOT NULL AND length(value) > 0)
    )
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_sv2_domain
    ON company_scope(company_id, domain) WHERE domain IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_sv2_net
    ON company_scope(company_id, net) WHERE net IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_sv2_value
    ON company_scope(company_id, kind, value) WHERE value IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_company_scope_company ON company_scope(company_id);

-- ARTEX assets(45-50, 104-110) 的 B1 切片：只保留「归属」两列 + 定位所需的键。
-- ARETX 的其余资产列由资产图（app/runtime/asset_graph.py）负责，这里不复制。
CREATE TABLE IF NOT EXISTS assets (
    id             TEXT PRIMARY KEY,
    kind           TEXT NOT NULL DEFAULT 'host',
    name           TEXT NOT NULL DEFAULT '',
    company_id     INTEGER REFERENCES companies(id) ON DELETE SET NULL,
    -- ARTEX CHECK company_source IN ('explicit','scope')：explicit = 人工指定，
    -- scope = 由 company_scope 规则推导出来（`recompute_attribution` 写的就是它）。
    company_source TEXT CHECK (company_source IS NULL OR company_source IN ('explicit', 'scope')),
    created_at     REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_assets_company ON assets(company_id);

-- ---------------------------------------------------------------- findings

-- ARTEX db/schema.sql:1081-1109。`asset_ids` 在 PG 是 JSONB + GIN；sqlite 存
-- JSON 文本，用 `json_each` 查（不需要额外索引，量级在单任务内）。
CREATE TABLE IF NOT EXISTS findings (
    id                       INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id                  TEXT    NOT NULL,
    node_id                  INTEGER,
    vulnclass                TEXT    NOT NULL DEFAULT '',
    name                     TEXT    NOT NULL DEFAULT '',
    severity                 TEXT    NOT NULL DEFAULT 'info',
    summary                  TEXT    NOT NULL DEFAULT '',
    evidence                 TEXT    NOT NULL DEFAULT '',
    worker                   TEXT    NOT NULL DEFAULT '',
    asset_ids                TEXT    NOT NULL DEFAULT '[]',
    status                   TEXT    NOT NULL DEFAULT 'open'
        CHECK (status IN ('open', 'triaged', 'confirmed', 'fixed', 'accepted',
                          'false_positive', 'duplicate', 'wontfix', 'archived')),
    report                   TEXT    NOT NULL DEFAULT '',
    created_at               REAL    NOT NULL,
    evidence_version         INTEGER NOT NULL DEFAULT 0,
    report_evidence_version  INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_findings_task   ON findings(task_id);
CREATE INDEX IF NOT EXISTS idx_findings_time   ON findings(created_at);
CREATE INDEX IF NOT EXISTS idx_findings_status ON findings(status);
CREATE UNIQUE INDEX IF NOT EXISTS uq_findings_node
    ON findings(task_id, node_id) WHERE node_id IS NOT NULL;

-- ARTEX db/schema.sql:1112-1129。conversation_id 唯一：一次复测只有一个会话。
-- `idx_finding_retests_active` 是部分唯一索引：同一个 finding 同时只允许一条
-- pending/running，防止并发复测双开（sqlite 支持同样的 WHERE 语法）。
CREATE TABLE IF NOT EXISTS finding_retests (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    finding_id      INTEGER NOT NULL REFERENCES findings(id) ON DELETE CASCADE,
    conversation_id TEXT    NOT NULL UNIQUE,
    status          TEXT    NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'running', 'completed', 'failed', 'stopped')),
    verdict         TEXT    NOT NULL DEFAULT ''
        CHECK (verdict IN ('', 'reproduced', 'fixed', 'inconclusive')),
    notes           TEXT    NOT NULL DEFAULT '',
    snapshot        TEXT    NOT NULL DEFAULT '{}',
    summary         TEXT    NOT NULL DEFAULT '',
    evidence        TEXT    NOT NULL DEFAULT '',
    error           TEXT    NOT NULL DEFAULT '',
    created_at      REAL    NOT NULL,
    started_at      REAL,
    finished_at     REAL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_finding_retests_active
    ON finding_retests(finding_id) WHERE status IN ('pending', 'running');
CREATE INDEX IF NOT EXISTS idx_finding_retests_finding ON finding_retests(finding_id);

-- ARTEX db/schema.sql:1146-1162。证据快照按内容哈希去重由调用方保证。
CREATE TABLE IF NOT EXISTS traffic_evidence_snapshots (
    id                TEXT PRIMARY KEY,
    source_traffic_id TEXT    NOT NULL DEFAULT '',
    captured_at       REAL    NOT NULL,
    url               TEXT    NOT NULL DEFAULT '',
    method            TEXT    NOT NULL DEFAULT '',
    status            INTEGER NOT NULL DEFAULT 0,
    content_type      TEXT    NOT NULL DEFAULT '',
    req_head          TEXT    NOT NULL DEFAULT '',
    resp_head         TEXT    NOT NULL DEFAULT '',
    req_hash          TEXT    NOT NULL DEFAULT '',
    resp_hash         TEXT    NOT NULL DEFAULT '',
    req_len           INTEGER NOT NULL DEFAULT 0,
    resp_len          INTEGER NOT NULL DEFAULT 0,
    unreferenced_at   REAL
);

-- ARTEX db/schema.sql:1163-1173。UNIQUE(finding_id, snapshot_id)：同一张快照在
-- 同一个 finding 下只有一条绑定；`position` 决定报告里的排列顺序。
CREATE TABLE IF NOT EXISTS finding_traffic_bindings (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    finding_id  INTEGER NOT NULL REFERENCES findings(id) ON DELETE CASCADE,
    snapshot_id TEXT    NOT NULL REFERENCES traffic_evidence_snapshots(id) ON DELETE CASCADE,
    role        TEXT    NOT NULL DEFAULT 'supporting',
    note        TEXT    NOT NULL DEFAULT '',
    position    INTEGER NOT NULL DEFAULT 0,
    created_at  REAL    NOT NULL,
    UNIQUE (finding_id, snapshot_id)
);
CREATE INDEX IF NOT EXISTS idx_finding_traffic_bindings_finding
    ON finding_traffic_bindings(finding_id, position);

-- ---------------------------------------------------------------- auth_session

-- 对齐 `backend/src/main/resources/db/migration/V29__auth_session.sql`。
-- 只存密文：`cookies_enc` / `headers_enc` 是 AES-256-GCM 的 base64(iv||ct||tag)，
-- 明文一律不落库（`app/auth/session_vault.py` 负责加解密，缺 key 即 fail-closed）。
CREATE TABLE IF NOT EXISTS auth_session (
    id                 TEXT PRIMARY KEY,
    task_id            TEXT    NOT NULL,
    user_id            INTEGER NOT NULL DEFAULT 0,
    label              TEXT    NOT NULL DEFAULT '',
    role_tag           TEXT    NOT NULL DEFAULT '',
    cookies_enc        TEXT    NOT NULL DEFAULT '',
    headers_enc        TEXT    NOT NULL DEFAULT '',
    created_at         REAL    NOT NULL,
    expires_at         REAL,
    revoked_at         REAL,
    source_evidence_id TEXT    NOT NULL DEFAULT ''
);
CREATE UNIQUE INDEX IF NOT EXISTS uk_auth_session_task_label
    ON auth_session(task_id, label);
CREATE INDEX IF NOT EXISTS idx_auth_session_task_expires
    ON auth_session(task_id, expires_at);
