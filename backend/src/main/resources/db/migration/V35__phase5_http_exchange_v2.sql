-- Phase 5.4（2026-12-11 B5）: http_exchange 迁移的目标表 + 历史数据搬运。
--
-- 做法：v2 表结构与 v1 完全一致（CREATE TABLE ... LIKE，索引/主键/AUTO_INCREMENT 一并复制），
-- 先把存量搬一次；之后的一致性靠写路径双写（HTTP_EXCHANGE_DUAL_WRITE=1）。
--
-- 为什么不是"新 schema"：http_exchange 是证据链主表，字段没变，本轮只换承载体，
-- 所以 v2 = v1 的克隆。真正需要拆分的是 ai_session（见 V36）。
CREATE TABLE IF NOT EXISTS http_exchange_v2 LIKE http_exchange;

-- 存量搬运。用 LEFT JOIN 守卫，手工重跑同一条 SQL 也不会插重复行。
INSERT INTO http_exchange_v2
SELECT src.* FROM http_exchange src
LEFT JOIN http_exchange_v2 dst ON dst.id = src.id
WHERE dst.id IS NULL;
