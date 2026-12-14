-- AIAS B1：db 其余表三块（company / 复测 / 证据快照）落到 MySQL 侧。
--
-- 对齐口径：
--   * `companies` / `company_scope` / `finding_retests` / `traffic_evidence_snapshots` /
--     `finding_traffic_bindings` —— 列名逐字对 ARTEX `db/schema.sql`（27-38 / 115-148 /
--     1112-1129 / 1146-1162 / 1163-1173）；
--   * `asset.company_id` / `asset.company_source` —— 对 ARTEX `assets(45-50, 104-110)`
--     的归属两列；`company_source` 只允许 `explicit`（人工指定）/ `scope`（规则推导）。
--
-- 幂等策略（与 V27 / V29 同一套）：
--   * 新表一律 `CREATE TABLE IF NOT EXISTS`；
--   * 给既有表加列/加索引 MySQL 没有 `IF NOT EXISTS`，所以先查 `information_schema`，
--     再用 `PREPARE/EXECUTE` 只在缺失时执行 DDL —— 整份脚本可以对同一个 schema 重复跑。
--
-- 不改既有列、不删既有列：`finding` 表是 V1 基线里的旧语义表（task_id bigint / vuln_type），
-- 与 ARTEX `findings`（task_id TEXT / vulnclass）不同源，B1 只在**旁边**建 ARTEX 口径的表，
-- 不做改名/迁移——那是另一件事，混在同一个迁移里回滚会一起坏。

-- ---------------------------------------------------------------- companies

CREATE TABLE IF NOT EXISTS `companies` (
  `id`         bigint       NOT NULL AUTO_INCREMENT,
  `name`       varchar(128) NOT NULL COMMENT '公司名（原样）',
  `nkey`       varchar(128) NOT NULL COMMENT '名字归一化键（小写+折叠空白），唯一',
  `logo`       varchar(512) NOT NULL DEFAULT '' COMMENT 'logo（URL 或 data-uri）',
  `created_at` datetime(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  `updated_at` datetime(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_companies_nkey` (`nkey`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='公司（归属根）';

-- ---------------------------------------------------------------- company_scope

-- 五种 kind：domain / ip / cidr / icp / keyword。
-- `domain` 与 `net` 分开存是为了让「域名后缀匹配」和「网段包含判断」各自能走索引；
-- `value` 存 icp / keyword 的比较值，`raw` 保留用户原样输入（审计要能回答"他写的是什么"）。
CREATE TABLE IF NOT EXISTS `company_scope` (
  `id`         bigint       NOT NULL AUTO_INCREMENT,
  `company_id` bigint       NOT NULL,
  `kind`       varchar(16)  NOT NULL COMMENT 'domain / ip / cidr / icp / keyword',
  `domain`     varchar(253) DEFAULT NULL COMMENT 'kind=domain 时的主机名（小写、无通配前缀）',
  `net`        varchar(64)  DEFAULT NULL COMMENT 'kind=ip/cidr 时的规范化网络（ip 存 /32 或 /128）',
  `value`      varchar(255) DEFAULT NULL COMMENT 'kind=icp/keyword 时的比较值',
  `raw`        varchar(512) NOT NULL DEFAULT '' COMMENT '用户原样输入',
  `reason`     varchar(255) NOT NULL DEFAULT '' COMMENT '为什么加这条规则',
  `created_at` datetime(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (`id`),
  KEY `idx_company_scope_company` (`company_id`),
  CONSTRAINT `fk_company_scope_company` FOREIGN KEY (`company_id`)
    REFERENCES `companies` (`id`) ON DELETE CASCADE,
  -- ARTEX ck_company_scope_payload：每种 kind 必须提供它自己那一列
  CONSTRAINT `ck_company_scope_payload` CHECK (
    (`kind` = 'domain' AND `domain` IS NOT NULL AND CHAR_LENGTH(`domain`) > 0)
    OR (`kind` IN ('ip', 'cidr') AND `net` IS NOT NULL AND CHAR_LENGTH(`net`) > 0)
    OR (`kind` IN ('icp', 'keyword') AND `value` IS NOT NULL AND CHAR_LENGTH(`value`) > 0)
  ),
  CONSTRAINT `ck_company_scope_kind` CHECK (`kind` IN ('domain', 'ip', 'cidr', 'icp', 'keyword'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='公司归属规则';

-- 三个部分唯一键（MySQL 唯一索引本来就允许多个 NULL，等价 PG 的部分索引）：
-- 同一公司下同一个 domain / 同一个网段 / 同一个 (kind,value) 只允许一条。
SET @has_uq_sv2_domain := (
  SELECT COUNT(*) FROM information_schema.STATISTICS
  WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'company_scope'
    AND INDEX_NAME = 'uq_sv2_domain'
);
SET @ddl_uq_sv2_domain := IF(@has_uq_sv2_domain = 0,
  'CREATE UNIQUE INDEX uq_sv2_domain ON company_scope (company_id, domain)',
  'SELECT 1');
PREPARE stmt_uq_sv2_domain FROM @ddl_uq_sv2_domain;
EXECUTE stmt_uq_sv2_domain;
DEALLOCATE PREPARE stmt_uq_sv2_domain;

SET @has_uq_sv2_net := (
  SELECT COUNT(*) FROM information_schema.STATISTICS
  WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'company_scope'
    AND INDEX_NAME = 'uq_sv2_net'
);
SET @ddl_uq_sv2_net := IF(@has_uq_sv2_net = 0,
  'CREATE UNIQUE INDEX uq_sv2_net ON company_scope (company_id, net)',
  'SELECT 1');
PREPARE stmt_uq_sv2_net FROM @ddl_uq_sv2_net;
EXECUTE stmt_uq_sv2_net;
DEALLOCATE PREPARE stmt_uq_sv2_net;

SET @has_uq_sv2_value := (
  SELECT COUNT(*) FROM information_schema.STATISTICS
  WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'company_scope'
    AND INDEX_NAME = 'uq_sv2_value'
);
SET @ddl_uq_sv2_value := IF(@has_uq_sv2_value = 0,
  'CREATE UNIQUE INDEX uq_sv2_value ON company_scope (company_id, kind, value)',
  'SELECT 1');
PREPARE stmt_uq_sv2_value FROM @ddl_uq_sv2_value;
EXECUTE stmt_uq_sv2_value;
DEALLOCATE PREPARE stmt_uq_sv2_value;

-- ---------------------------------------------------------------- asset 归属两列

SET @has_asset_company_id := (
  SELECT COUNT(*) FROM information_schema.COLUMNS
  WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'asset' AND COLUMN_NAME = 'company_id'
);
SET @ddl_asset_company_id := IF(@has_asset_company_id = 0,
  'ALTER TABLE `asset` ADD COLUMN `company_id` bigint DEFAULT NULL COMMENT ''归属公司（companies.id）''',
  'SELECT 1');
PREPARE stmt_asset_company_id FROM @ddl_asset_company_id;
EXECUTE stmt_asset_company_id;
DEALLOCATE PREPARE stmt_asset_company_id;

SET @has_asset_company_source := (
  SELECT COUNT(*) FROM information_schema.COLUMNS
  WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'asset' AND COLUMN_NAME = 'company_source'
);
SET @ddl_asset_company_source := IF(@has_asset_company_source = 0,
  'ALTER TABLE `asset` ADD COLUMN `company_source` varchar(16) DEFAULT NULL COMMENT ''explicit=人工指定 / scope=规则推导''',
  'SELECT 1');
PREPARE stmt_asset_company_source FROM @ddl_asset_company_source;
EXECUTE stmt_asset_company_source;
DEALLOCATE PREPARE stmt_asset_company_source;

SET @has_idx_asset_company := (
  SELECT COUNT(*) FROM information_schema.STATISTICS
  WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'asset' AND INDEX_NAME = 'idx_asset_company'
);
SET @ddl_idx_asset_company := IF(@has_idx_asset_company = 0,
  'CREATE INDEX idx_asset_company ON asset (company_id)',
  'SELECT 1');
PREPARE stmt_idx_asset_company FROM @ddl_idx_asset_company;
EXECUTE stmt_idx_asset_company;
DEALLOCATE PREPARE stmt_idx_asset_company;

-- ---------------------------------------------------------------- finding_retests
-- ARTEX db/schema.sql:1112-1129。`conversation_id` 唯一：一次复测一个会话。
-- `idx_finding_retests_active` 是**部分唯一索引**（PG 语法），MySQL 没有：
-- 用生成列 `active_slot`（pending/running 时等于 finding_id，其余为 NULL）上的唯一键等价表达，
-- 于是「同一 finding 同时只能有一条活跃复测」这条约束在 MySQL 侧同样成立。
CREATE TABLE IF NOT EXISTS `finding_retests` (
  `id`              bigint      NOT NULL AUTO_INCREMENT,
  `finding_id`      bigint      NOT NULL,
  `conversation_id` varchar(64) NOT NULL,
  `status`          varchar(16) NOT NULL DEFAULT 'pending'
    COMMENT 'pending / running / completed / failed / stopped',
  `verdict`         varchar(16) NOT NULL DEFAULT ''
    COMMENT 'reproduced / fixed / inconclusive（空=未判定）',
  `notes`           text,
  `snapshot`        json        DEFAULT NULL,
  `summary`         text,
  `evidence`        text,
  `error`           varchar(512) NOT NULL DEFAULT '',
  `created_at`      datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  `started_at`      datetime(3) DEFAULT NULL,
  `finished_at`     datetime(3) DEFAULT NULL,
  `active_slot`     bigint GENERATED ALWAYS AS (
    CASE WHEN `status` IN ('pending', 'running') THEN `finding_id` ELSE NULL END
  ) STORED COMMENT '部分唯一索引的 MySQL 等价物',
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_finding_retests_conversation` (`conversation_id`),
  UNIQUE KEY `uq_finding_retests_active` (`active_slot`),
  KEY `idx_finding_retests_finding` (`finding_id`),
  CONSTRAINT `ck_finding_retests_status` CHECK (`status` IN ('pending', 'running', 'completed', 'failed', 'stopped')),
  CONSTRAINT `ck_finding_retests_verdict` CHECK (`verdict` IN ('', 'reproduced', 'fixed', 'inconclusive'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='finding 复测';

-- ---------------------------------------------------------------- 证据快照 + 绑定
CREATE TABLE IF NOT EXISTS `traffic_evidence_snapshots` (
  `id`                varchar(64)  NOT NULL,
  `source_traffic_id` varchar(64)  NOT NULL DEFAULT '',
  `captured_at`       datetime(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  `url`               varchar(2048) NOT NULL DEFAULT '',
  `method`            varchar(16)  NOT NULL DEFAULT '',
  `status`            int          NOT NULL DEFAULT 0,
  `content_type`      varchar(255) NOT NULL DEFAULT '',
  `req_head`          mediumtext,
  `resp_head`         mediumtext,
  `req_hash`          char(64)     NOT NULL DEFAULT '',
  `resp_hash`         char(64)     NOT NULL DEFAULT '',
  `req_len`           int          NOT NULL DEFAULT 0,
  `resp_len`          int          NOT NULL DEFAULT 0,
  `unreferenced_at`   datetime(3)  DEFAULT NULL COMMENT '无引用后由清理任务标记',
  PRIMARY KEY (`id`),
  KEY `idx_traffic_snapshots_unref` (`unreferenced_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='证据快照（按内容哈希去重）';

CREATE TABLE IF NOT EXISTS `finding_traffic_bindings` (
  `id`          bigint      NOT NULL AUTO_INCREMENT,
  `finding_id`  bigint      NOT NULL,
  `snapshot_id` varchar(64) NOT NULL,
  `role`        varchar(32) NOT NULL DEFAULT 'supporting',
  `note`        varchar(512) NOT NULL DEFAULT '',
  `position`    int         NOT NULL DEFAULT 0,
  `created_at`  datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_finding_traffic_pair` (`finding_id`, `snapshot_id`),
  KEY `idx_finding_traffic_pos` (`finding_id`, `position`),
  CONSTRAINT `fk_ftb_snapshot` FOREIGN KEY (`snapshot_id`)
    REFERENCES `traffic_evidence_snapshots` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='finding ↔ 证据快照绑定';
