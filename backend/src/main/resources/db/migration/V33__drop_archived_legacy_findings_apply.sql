-- =====================================================================
-- C3 · 旧表融合第 1 批（实际删除）：legacy_finding_20261209 / finding
--
-- 为什么是 V33 而不是改 V31：V31 已经以「空迁移（只有注释）」被主库应用
-- （flyway_schema_history: version=31, checksum=-2115192559, success=1 于 2026-12-09 17:46）。
-- Flyway 对已应用迁移做 checksum 校验，改一个字节就会 `Migration checksum mismatch`
-- 让后端起不来；历史迁移不可变是硬规则。所以删除动作必须往后再开一版。
--
-- 归档与引用复核见 V31 的文件头（docs/evidence/db-archive/20261209_173859/）。
-- 门禁同步：scripts/e2e/check_legacy_finding.ps1 已改成断言「两张表都不存在」
--            + 「归档文件存在」+「V33 已应用」。
--
-- 全新库的顺序：V1（建 finding）→ V28（改名 + 重建空占位）→ V31（空）→ V33（删两张表），
-- 终态与主库一致，不会因为本迁移在空库上启动失败。
--
-- ---------------------------------------------------------------------
-- 回滚（Flyway 无 undo）
-- ---------------------------------------------------------------------
--   docker exec -i aias-mysql sh -c 'exec mysql -uroot -p"$MYSQL_ROOT_PASSWORD" aias' \
--     < docs/evidence/db-archive/20261209_173859/legacy_finding_20261209.schema.sql
--   docker exec -i aias-mysql sh -c 'exec mysql -uroot -p"$MYSQL_ROOT_PASSWORD" aias' \
--     < docs/evidence/db-archive/20261209_173859/legacy_finding_20261209.data.sql
--   docker exec -i aias-mysql sh -c 'exec mysql -uroot -p"$MYSQL_ROOT_PASSWORD" aias' \
--     < docs/evidence/db-archive/20261209_173859/finding.schema.sql
--   然后 DELETE FROM flyway_schema_history WHERE version='33';
--
-- 整库兜底：backups/aias_20261209_173914.sql.gz
-- =====================================================================
SET FOREIGN_KEY_CHECKS = 0;
DROP TABLE IF EXISTS `legacy_finding_20261209`;
DROP TABLE IF EXISTS `finding`;
SET FOREIGN_KEY_CHECKS = 1;
