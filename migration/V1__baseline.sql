-- V1 基线版本说明
-- =============================================================
-- 本项目的基线表结构由项目根目录的 init.sql 承载（MySQL 容器首次
-- 初始化时自动执行），本文件不包含可执行语句，请勿在此重复建表。
-- 全新部署：无需手工执行任何脚本（init.sql 已包含最新结构）。
-- 存量升级：从 V2 开始按序号依次执行 migration/ 下的增量脚本。
-- 详见 migration/README.md。
-- =============================================================
SELECT 'V1 baseline is maintained in init.sql at project root; nothing to execute here.' AS notice;
