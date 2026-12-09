-- =====================================================================
-- C3 · 修正 V33 的副作用：把 `finding` 空占位表放回来
--
-- 背景（真实踩到）：V33 把 legacy_finding_20261209 和 finding 一起 DROP 了，
-- 结果 `AuthSessionMigrationIdempotencyTest`（重复应用迁移）在重跑 V1__baseline.sql 时
-- 报 `Duplicate check constraint name 'ck_finding_conf'`（Error Code 3822）：
--   · V1 是**不可变历史**，里面有 `CREATE TABLE IF NOT EXISTS finding` 和 4 个
--     information_schema 幂等守卫；守卫按"表在不在"判断，表被删掉后守卫语义变了，
--     重放时 ALTER ADD CONSTRAINT 撞上残留的同名约束。
--   · 这正是 V28:70-78 注释里写死的「不能彻底删掉 finding 这个名字」。
-- 所以本迁移把占位表按**原 DDL**（archive 里的 SHOW CREATE TABLE 原文）建回来：
-- 空表、带 4 个 CHECK（名字与 V1 一致），V1 的幂等守卫继续成立。
--
-- 真正的旧表 legacy_finding_20261209（47 行，已归档）仍然保持删除状态 —— 退役目标不变。
-- 归档与回灌：docs/evidence/db-archive/20261209_173859/
-- 回滚：DROP TABLE IF EXISTS finding; 然后 DELETE FROM flyway_schema_history WHERE version='34';
-- =====================================================================
CREATE TABLE IF NOT EXISTS `finding` (
  `id` bigint NOT NULL AUTO_INCREMENT,
  `confidence` double DEFAULT NULL,
  `severity` varchar(16) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `status` varchar(32) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `verified_by` varchar(16) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  PRIMARY KEY (`id`),
  CONSTRAINT `ck_finding_conf` CHECK (((`confidence` is null) or ((`confidence` >= 0) and (`confidence` <= 1)))),
  CONSTRAINT `ck_finding_severity` CHECK ((`severity` in (_utf8mb4'critical',_utf8mb4'high',_utf8mb4'medium',_utf8mb4'low',_utf8mb4'info'))),
  CONSTRAINT `ck_finding_status` CHECK ((`status` in (_utf8mb4'candidate',_utf8mb4'confirmed',_utf8mb4'needs_human',_utf8mb4'false_positive'))),
  CONSTRAINT `ck_finding_verified` CHECK ((`verified_by` in (_utf8mb4'auto',_utf8mb4'human')))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='D2 占位表（空）：保持 V1 baseline 幂等守卫可用；旧数据见 legacy_finding_20261209 归档';
