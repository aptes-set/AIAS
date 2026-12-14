-- AIAS B1：任务状态机（投影 + 事实表 + finding 状态历史）与 db 余表（扫描结果 / 资产快照）。
--
-- 对齐口径：
--   * `task_state` / `task_transition` / `finding_status_history` 三张表在 ARTEX
--     `db/schema.sql` 里**没有**对应物（ARTEX 把状态直接写在 `tasks.status` 上，没有审计表），
--     语义对齐 sqlite 侧 `app/db/schema_b1.sql:187-269` 与 `app/db/state_machine.py`：
--     `task_state` 是投影（state + version 乐观锁），`task_transition` / `finding_status_history`
--     是 append-only 事实表。task_state.state 的取值域逐字照 backend
--     `common/TaskStatus.java` 的 code()：WAITING / RUNNING / FINISHED / FAILED / STOPPED。
--   * 终态口径对齐 ARTEX `db/tasks.go:480-505`：`SetStatus` 允许非终态回退（重跑）、
--     `SetTerminalStatusGuarded` 让第一个终态赢；在状态机里表达为：
--       WAITING → {RUNNING, STOPPED}
--       RUNNING → {FINISHED, FAILED, STOPPED}
--       FINISHED / FAILED / STOPPED → {WAITING}（重跑）
--   * `scan_result` / `asset_snapshot`：ARTEX `db/schema.sql` 与 `db/*.go` 中**没有**
--     同名表（ARTEX 的扫描结果写在 exploration/findings，资产直接写 `assets`，没有快照表），
--     所以列名按 B1 任务约定落：scan_result(id, task_id, target, tool, status, summary,
--     created_at)、asset_snapshot(id, task_id, asset_id, data, created_at)。task_id 用
--     CHAR(36)，对齐 AIAS 的 UUID 任务号（ARTEX tasks.id 是 bigint，不是同一套 id）。
--
-- 幂等策略（与 V27 / V29 / V38 同一套）：
--   * 新表一律 `CREATE TABLE IF NOT EXISTS`；
--   * 触发器 `DROP TRIGGER IF EXISTS` + `CREATE TRIGGER`，整份脚本可重复执行；
--   * 所有 schema 探测一律用 `DATABASE()`，不写死库名。
--
-- 为什么 append-only 用触发器而不是 CHECK（与 sqlite 侧同一段理由）：
--   ① CHECK 只在 INSERT/UPDATE 的行上求值，DELETE 根本不经过 CHECK，表达不了「拒绝删除」；
--   ② CHECK 看不到 OLD 行，表达不了「任何 UPDATE 都拒」——写成「列值必须等于自己」会被
--      同值 UPDATE / `UPDATE ... SET id = id` 绕过。
--   触发器是 MySQL 里唯一能同时挡住 UPDATE 与 DELETE 的机制；SIGNAL SQLSTATE '45000'
--   让异常作为 SQLException 回到调用方（不是静默忽略），调用方没法把它当成功。

-- ---------------------------------------------------------------- task_state（投影）

CREATE TABLE IF NOT EXISTS `task_state` (
  `task_id`    char(36)     NOT NULL COMMENT '任务号（AIAS UUID）',
  `state`      varchar(16)  NOT NULL COMMENT 'WAITING / RUNNING / FINISHED / FAILED / STOPPED',
  `version`    bigint       NOT NULL DEFAULT 0 COMMENT '乐观锁版本：每次成功迁移 +1',
  `updated_at` datetime(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3) COMMENT '最近一次迁移时间',
  PRIMARY KEY (`task_id`),
  CONSTRAINT `ck_task_state_state`
    CHECK (`state` IN ('WAITING', 'RUNNING', 'FINISHED', 'FAILED', 'STOPPED'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='任务状态投影（状态 + 乐观锁版本）';

-- ---------------------------------------------------------------- task_transition（事实，append-only）
--
-- 注意：`task_transition` 在 V18（`V18__v8_task_runtime.sql:22-33`）已经存在，是
-- TaskRuntimeServiceImpl 的运行时迁移表（多一列 metadata、from/to_state 是 VARCHAR(32)，
-- 要容纳旧运行时的 waiting_credential / blocked_biometric 等 17/18 字符状态）。
-- 所以 V39 **不能**再建一张同名列，而是在原表上做幂等对齐：
--   * actor 32 → 64；reason 回填 NULL 为 '' 并收紧为 NOT NULL DEFAULT ''；
--   * 保留 metadata 列与 from_state/to_state 的 VARCHAR(32)（压到 16 会截断旧运行时状态）；
--   * 索引 (task_id, id) 复用 V18 已有的 `idx_transition_task`；
--   * 新表兜底只在极端情况下（V18 未跑）创建，列与 V18 同形。
-- 对齐用 information_schema 探测 + PREPARE/EXECUTE，重复执行安全：
-- 收紧 reason 前只在仍有 NULL 时回填，首次跑完后条件为假，不会再 UPDATE（触发器已存在也不冲突）。

CREATE TABLE IF NOT EXISTS `task_transition` (
  `id`         bigint       NOT NULL AUTO_INCREMENT,
  `task_id`    char(36)     NOT NULL,
  `from_state` varchar(32)  NOT NULL,
  `to_state`   varchar(32)  NOT NULL,
  `actor`      varchar(32)  NOT NULL,
  `reason`     varchar(255) NULL,
  `metadata`   json         DEFAULT NULL,
  `created_at` datetime(3)  NOT NULL,
  PRIMARY KEY (`id`),
  KEY `idx_transition_task` (`task_id`, `id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='任务迁移事实（append-only，按 task_id,id 重放）';

SET @needs_actor_64 := (
  SELECT COUNT(*) FROM information_schema.COLUMNS
  WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'task_transition'
    AND COLUMN_NAME = 'actor' AND CHARACTER_MAXIMUM_LENGTH < 64
);
SET @ddl_task_transition_actor := IF(@needs_actor_64 > 0,
  'ALTER TABLE `task_transition` MODIFY COLUMN `actor` varchar(64) NOT NULL',
  'DO 0');
PREPARE stmt_task_transition_actor FROM @ddl_task_transition_actor;
EXECUTE stmt_task_transition_actor;
DEALLOCATE PREPARE stmt_task_transition_actor;

SET @null_reason_rows := (SELECT COUNT(*) FROM `task_transition` WHERE `reason` IS NULL);
SET @ddl_task_transition_reason_backfill := IF(@null_reason_rows > 0,
  'UPDATE `task_transition` SET `reason` = '''' WHERE `reason` IS NULL',
  'DO 0');
PREPARE stmt_task_transition_reason_backfill FROM @ddl_task_transition_reason_backfill;
EXECUTE stmt_task_transition_reason_backfill;
DEALLOCATE PREPARE stmt_task_transition_reason_backfill;

SET @needs_reason_not_null := (
  SELECT COUNT(*) FROM information_schema.COLUMNS
  WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'task_transition'
    AND COLUMN_NAME = 'reason'
    AND (IS_NULLABLE = 'YES' OR COLUMN_DEFAULT IS NULL)
);
SET @ddl_task_transition_reason := IF(@needs_reason_not_null > 0,
  'ALTER TABLE `task_transition` MODIFY COLUMN `reason` varchar(255) NOT NULL DEFAULT ''''',
  'DO 0');
PREPARE stmt_task_transition_reason FROM @ddl_task_transition_reason;
EXECUTE stmt_task_transition_reason;
DEALLOCATE PREPARE stmt_task_transition_reason;

-- append-only：UPDATE 无条件拒绝（旧运行时也从不改迁移行）。
DROP TRIGGER IF EXISTS `trg_task_transition_no_update`;
CREATE TRIGGER `trg_task_transition_no_update`
BEFORE UPDATE ON `task_transition`
FOR EACH ROW
SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'task_transition is append-only: UPDATE rejected';

-- DELETE：纳入 B1 状态机投影（task_state 有行）的任务拒绝删除；旧 TaskRuntime 的任务
-- 没有 task_state 行，仍允许 AiastestCleanup 按 task_id 清理（否则既有任务域集成测试全红）。
DROP TRIGGER IF EXISTS `trg_task_transition_no_delete`;
DELIMITER //
CREATE TRIGGER `trg_task_transition_no_delete`
BEFORE DELETE ON `task_transition`
FOR EACH ROW
BEGIN
  IF EXISTS (SELECT 1 FROM `task_state` WHERE `task_id` = OLD.`task_id`) THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'task_transition is append-only: DELETE rejected';
  END IF;
END//
DELIMITER ;

-- ---------------------------------------------------------------- finding_status_history（事实，append-only）

CREATE TABLE IF NOT EXISTS `finding_status_history` (
  `id`          bigint       NOT NULL AUTO_INCREMENT,
  `finding_id`  bigint       NOT NULL,
  `from_status` varchar(16)  NOT NULL,
  `to_status`   varchar(16)  NOT NULL,
  `actor`       varchar(64)  NOT NULL,
  `created_at`  datetime(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (`id`),
  KEY `idx_finding_status_history_finding` (`finding_id`, `id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='finding 状态变更事实（append-only，白名单见 Java 侧 FINDING_STATUSES）';

DROP TRIGGER IF EXISTS `trg_finding_status_history_no_update`;
CREATE TRIGGER `trg_finding_status_history_no_update`
BEFORE UPDATE ON `finding_status_history`
FOR EACH ROW
SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'finding_status_history is append-only: UPDATE rejected';

DROP TRIGGER IF EXISTS `trg_finding_status_history_no_delete`;
CREATE TRIGGER `trg_finding_status_history_no_delete`
BEFORE DELETE ON `finding_status_history`
FOR EACH ROW
SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'finding_status_history is append-only: DELETE rejected';

-- ---------------------------------------------------------------- scan_result（ARTEX 无对应表，按 B1 约定）

CREATE TABLE IF NOT EXISTS `scan_result` (
  `id`         bigint       NOT NULL AUTO_INCREMENT,
  `task_id`    char(36)     NOT NULL COMMENT '任务号（AIAS UUID）',
  `target`     varchar(512) NOT NULL DEFAULT '',
  `tool`       varchar(64)  NOT NULL DEFAULT '',
  `status`     varchar(16)  NOT NULL DEFAULT '',
  `summary`    text,
  `created_at` datetime(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (`id`),
  KEY `idx_scan_result_task` (`task_id`, `id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='扫描结果落点（ARTEX 无同名表，列按 B1 约定）';

-- ---------------------------------------------------------------- asset_snapshot（ARTEX 无对应表，按 B1 约定）

CREATE TABLE IF NOT EXISTS `asset_snapshot` (
  `id`         bigint       NOT NULL AUTO_INCREMENT,
  `task_id`    char(36)     NOT NULL COMMENT '任务号（AIAS UUID）',
  `asset_id`   varchar(64)  NOT NULL,
  `data`       json         NOT NULL,
  `created_at` datetime(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (`id`),
  KEY `idx_asset_snapshot_task` (`task_id`, `asset_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='资产快照（ARTEX 无同名表，列按 B1 约定）';
