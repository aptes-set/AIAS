-- AIAS v8 清理（契约 docs/contracts/v8/SCAN-AI-RESTORE-CONTRACT.md §3 D2）
-- 把已废弃的旧 finding 表改名为 legacy_finding_20261209，旧数据原样保留备查。
--
-- 背景：
--   * 旧链路（FindingController / InternalFindingController / FindingService /
--     FindingServiceImpl / FindingMapper / entity/Finding）已随 D1 删除，代码引用清零；
--   * 新 runtime 用 task_finding（TaskFindingRecord），爬虫用 crawl_finding，
--     两者都不受影响——本迁移只动 `finding` 这一张表；
--   * 改名而不是删表：存量数据留作取证/对比，需要时可原样改回。
--
-- 幂等（重复执行不报错）：
--   * finding 不存在 → 什么也不做（DO 0）；
--   * legacy_finding_20261209 已存在 → 同样跳过，避免 RENAME 目标同名报错；
--   * DROP CHECK / CREATE TABLE 都带存在性判断或 IF NOT EXISTS。
--
-- 回滚（手工执行，Flyway 无 undo）：
--   RENAME TABLE legacy_finding_20261209 TO finding;
--   然后把 flyway_schema_history 里 version='28' 的那一行删掉，重启即可回到 V27。
--   （回滚后若需要恢复 4 个 CHECK 约束，重新在 finding 上执行 V1 baseline 里
--     `__v8_add_ck_ck_finding_*` 那四段 ADD CONSTRAINT 即可。）
--
-- 注意：本迁移由 lead 统一执行；writer-backend 只提供文件。

-- ---------------------------------------------------------------- 1. 表改名
SET @exists := (SELECT COUNT(*) FROM information_schema.tables
                WHERE table_schema = DATABASE() AND table_name = 'finding');
SET @legacy_exists := (SELECT COUNT(*) FROM information_schema.tables
                       WHERE table_schema = DATABASE() AND table_name = 'legacy_finding_20261209');
SET @sql := IF(@exists = 1 AND @legacy_exists = 0,
               'RENAME TABLE finding TO legacy_finding_20261209',
               'DO 0');
PREPARE stmt FROM @sql;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

-- ---------------------------------------------------------------- 2. 释放 4 个 CHECK 约束名
-- MySQL 8 的 CHECK 约束名是「每 schema 唯一」而不是「每表唯一」：改名不会带走约束名，
-- 这 4 个 ck_finding_* 仍然占着名字。第 3 步的兼容占位表要复用同名约束，
-- 所以先把 legacy 表上的这 4 个约束摘掉（数据是静态归档，CHECK 只影响写入）。
DROP PROCEDURE IF EXISTS __v28_drop_legacy_finding_checks;
DELIMITER //
CREATE PROCEDURE __v28_drop_legacy_finding_checks()
BEGIN
  IF EXISTS (SELECT 1 FROM information_schema.TABLE_CONSTRAINTS
             WHERE CONSTRAINT_SCHEMA = DATABASE() AND TABLE_NAME = 'legacy_finding_20261209'
               AND CONSTRAINT_NAME = 'ck_finding_conf') THEN
    ALTER TABLE legacy_finding_20261209 DROP CHECK ck_finding_conf;
  END IF;
  IF EXISTS (SELECT 1 FROM information_schema.TABLE_CONSTRAINTS
             WHERE CONSTRAINT_SCHEMA = DATABASE() AND TABLE_NAME = 'legacy_finding_20261209'
               AND CONSTRAINT_NAME = 'ck_finding_severity') THEN
    ALTER TABLE legacy_finding_20261209 DROP CHECK ck_finding_severity;
  END IF;
  IF EXISTS (SELECT 1 FROM information_schema.TABLE_CONSTRAINTS
             WHERE CONSTRAINT_SCHEMA = DATABASE() AND TABLE_NAME = 'legacy_finding_20261209'
               AND CONSTRAINT_NAME = 'ck_finding_status') THEN
    ALTER TABLE legacy_finding_20261209 DROP CHECK ck_finding_status;
  END IF;
  IF EXISTS (SELECT 1 FROM information_schema.TABLE_CONSTRAINTS
             WHERE CONSTRAINT_SCHEMA = DATABASE() AND TABLE_NAME = 'legacy_finding_20261209'
               AND CONSTRAINT_NAME = 'ck_finding_verified') THEN
    ALTER TABLE legacy_finding_20261209 DROP CHECK ck_finding_verified;
  END IF;
END//
DELIMITER ;
CALL __v28_drop_legacy_finding_checks();
DROP PROCEDURE __v28_drop_legacy_finding_checks;

-- ---------------------------------------------------------------- 3. 兼容占位表（空表，无数据）
-- 为什么不能彻底删掉 finding 这个名字：
--   V1__baseline.sql 的幂等守卫是**不可变历史脚本**（改动会让 flyway validate 报
--   checksum mismatch，主库直接起不来），而它的 14 段守卫里硬编码了
--   `CONSTRAINT_SCHEMA='aias' AND TABLE_NAME='finding'` 去判断约束是否已存在；
--   一旦 aias.finding 消失，空库/新 schema 迁移时守卫会误判「不存在」并重复 ADD
--   CONSTRAINT，直接 `Duplicate check constraint name 'ck_finding_conf'`
--   （FlywayFreshDatabaseTest 就是这条路径）。
--   所以这里保留一张**没有任何数据、没有任何代码读写**的同名表，只为让 V1 的守卫继续成立。
--   旧数据在 legacy_finding_20261209；本项目已无 Finding 实体/Mapper/Controller。
CREATE TABLE IF NOT EXISTS `finding` (
  `id` BIGINT NOT NULL AUTO_INCREMENT,
  `confidence` DOUBLE DEFAULT NULL,
  `severity` VARCHAR(16) DEFAULT NULL,
  `status` VARCHAR(32) DEFAULT NULL,
  `verified_by` VARCHAR(16) DEFAULT NULL,
  PRIMARY KEY (`id`),
  CONSTRAINT `ck_finding_conf` CHECK ((`confidence` IS NULL) OR ((`confidence` >= 0) AND (`confidence` <= 1))),
  CONSTRAINT `ck_finding_severity` CHECK (`severity` IN ('critical','high','medium','low','info')),
  CONSTRAINT `ck_finding_status` CHECK (`status` IN ('candidate','confirmed','needs_human','false_positive')),
  CONSTRAINT `ck_finding_verified` CHECK (`verified_by` IN ('auto','human'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='D2 占位表（空）：保持 V1 baseline 幂等守卫可用；旧数据见 legacy_finding_20261209';
