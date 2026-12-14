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

-- ------------------------------------------------- 任务状态机（状态机 CAS 余项）
--
-- 对齐口径：
--   · `task_state.state` 取值域 = backend `common/TaskStatus.java`
--     （WAITING / RUNNING / FINISHED / FAILED / STOPPED，逐字照它的 `code()`）；
--   · 终态判定 = ARTEX `db/tasks.go:72-76 IsTerminal` 与
--     `db/tasks.go:489-505 SetTerminalStatusGuarded`（第一个终态赢，终态之间互不覆盖，
--     重跑走 `SetStatus` 回到非终态）；
--   · `task_transition` / `task_state` / `finding_status_history` 三张表 ARTEX
--     `db/schema.sql` 里**没有**对应物（那边状态直接写在 `tasks.status` 列上，没有
--     审计表）。这里按 AIAS 的要求补成「事实表 + 投影表」：`task_transition` 是唯一
--     事实（append-only），`task_state` 是可供索引查询的投影，两者由
--     `app/db/state_machine.py` 在同一事务里成对写入，`replay` 负责对账。
--
-- 与 PostgreSQL 侧的差异（同本文件既有约定）：REAL = 秒级浮点时间戳，
-- `INTEGER PRIMARY KEY AUTOINCREMENT` = BIGSERIAL，无 JSONB。

-- 任务状态的**投影**：一行 = 一个任务此刻的状态 + 乐观锁版本。
-- `version` 是 CAS 凭证（`app/db/cas.py::bump_version`），从 0 起、每次成功迁移 +1；
-- 谁手里是旧版本，谁的迁移就该被丢掉——这就是 ARTEX `SetTerminalStatusGuarded`
-- 的 `WHERE status NOT IN (...)` 在「读-改-写」语义下的强化版。
-- `state` 上的 CHECK 只认 5 个规范值：`app/db/state_machine.py::normalize_task_state`
-- 负责把 ARTEX 的历史词汇（created/done/timeout/paused…）折成规范值再落库，
-- 于是库里不会同时出现 `done` 与 `FINISHED` 两套写法。
CREATE TABLE IF NOT EXISTS task_state (
    task_id    TEXT PRIMARY KEY,
    state      TEXT NOT NULL DEFAULT 'WAITING'
        CHECK (state IN ('WAITING', 'RUNNING', 'FINISHED', 'FAILED', 'STOPPED')),
    version    INTEGER NOT NULL DEFAULT 0,
    updated_at REAL    NOT NULL
);

-- 任务迁移的**事实**：只追加，不修改、不删除（见下面的触发器）。
-- 没有 `REFERENCES task_state(task_id)`：审计日志不该随投影行一起消失——投影可以重建
-- （`replay` 就是干这个的），事实丢了就永远查不出「当时是谁把它从 FINISHED 拉回
-- RUNNING 的」。`finding_status_history` 反过来**有**外键：finding 本身被删掉时留一条
-- 指向不存在行号的历史毫无价值，级联更诚实。
CREATE TABLE IF NOT EXISTS task_transition (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id    TEXT NOT NULL,
    from_state TEXT NOT NULL,
    to_state   TEXT NOT NULL,
    actor      TEXT NOT NULL DEFAULT '',
    reason     TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_task_transition_task ON task_transition(task_id, id);

-- append-only 的执行方式：**触发器**，不是 CHECK。理由有两条，都不可绕过：
--   ① CHECK 只在 INSERT/UPDATE 的行上求值，`DELETE` 根本不经过 CHECK——「拒绝删除」
--      用 CHECK 表达不出来；
--   ② CHECK 看不见 OLD 行，无法表达「任何 UPDATE 都拒」；写成「列值必须等于自己」
--      也会被同值 UPDATE 与 `UPDATE ... SET id = id` 绕过。
-- 触发器是 sqlite 里唯一能同时挡住 UPDATE 与 DELETE 的机制。`RAISE(ABORT)` 让异常
-- 以 `sqlite3.IntegrityError` 形式回到 Python（不是静默忽略），调用方没法把它当成功。
CREATE TRIGGER IF NOT EXISTS trg_task_transition_no_update
BEFORE UPDATE ON task_transition
BEGIN
    SELECT RAISE(ABORT, 'task_transition is append-only: UPDATE rejected');
END;

CREATE TRIGGER IF NOT EXISTS trg_task_transition_no_delete
BEFORE DELETE ON task_transition
BEGIN
    SELECT RAISE(ABORT, 'task_transition is append-only: DELETE rejected');
END;

-- finding 状态变更历史：对齐 ARTEX `db/findings.go:697-706 SetFindingStatus`
-- （那边是 `UPDATE findings SET status=$1 WHERE id=$2`，只改列不留痕；这里补一条
-- 历史行，`from_status/to_status` 取变更前后的白名单值，`actor` 记操作者）。
-- 取值域不重复声明 CHECK：`findings.status` 已经有九档 CHECK，历史表的列逐字取
-- 同一份白名单（`app/findings/store.py::valid_finding_status()`），再写一遍只会
-- 多一处改漏的地方；`transition_finding` 在写之前就按白名单拦一道。
CREATE TABLE IF NOT EXISTS finding_status_history (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    -- 对齐 MySQL V39：finding_id 无外键（历史是 append-only 事实，finding 删除后仍保留；
    -- 若带 ON DELETE CASCADE，append-only DELETE 触发器会挡住 finding 删除）。
    finding_id  INTEGER NOT NULL,
    from_status TEXT    NOT NULL,
    to_status   TEXT    NOT NULL,
    actor       TEXT    NOT NULL DEFAULT '',
    created_at  REAL    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_finding_status_history_finding
    ON finding_status_history(finding_id, id);

-- B1-03：finding_status_history 对齐 MySQL V39 的 append-only 触发器（任何 UPDATE/DELETE 拒）。
CREATE TRIGGER IF NOT EXISTS trg_finding_status_history_no_update
BEFORE UPDATE ON finding_status_history
BEGIN
    SELECT RAISE(ABORT, 'finding_status_history is append-only: UPDATE rejected');
END;

CREATE TRIGGER IF NOT EXISTS trg_finding_status_history_no_delete
BEFORE DELETE ON finding_status_history
BEGIN
    SELECT RAISE(ABORT, 'finding_status_history is append-only: DELETE rejected');
END;

-- ------------------------------------------------ scan_result / asset_snapshot（B1-02）
-- 对齐 backend V39__b1_state_machine_and_db_tables.sql；ARTEX 无同名表，列按 B1 约定。
CREATE TABLE IF NOT EXISTS scan_result (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id    TEXT    NOT NULL,
    target     TEXT    NOT NULL DEFAULT '',
    tool       TEXT    NOT NULL DEFAULT '',
    status     TEXT    NOT NULL DEFAULT '',
    summary    TEXT,
    created_at REAL    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_scan_result_task ON scan_result(task_id, id);

CREATE TABLE IF NOT EXISTS asset_snapshot (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id    TEXT    NOT NULL,
    asset_id   TEXT    NOT NULL,
    data       TEXT    NOT NULL,
    created_at REAL    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_asset_snapshot_task ON asset_snapshot(task_id, asset_id);
