-- AIAS P10/P11 修复：user_account.device_code 列宽漂移修复（V23 未生效的自愈）
--
-- 背景（2026-12-09 P9 走查发现）：V23 已经把列宽放到 512，flyway_schema_history 也记了
-- success=1，但主库实际列宽仍是 VARCHAR(128)。原因是主库在某个时点用**早于 V23 的备份**
-- 做过整库恢复（history 一并回灌），Flyway 认为 V23 已应用 → 跳过 → 列宽永久停在 128。
-- 结果：真实浏览器 UA（135+ 字符）登录时 UPDATE user_account 抛 Data truncation → HTTP 500。
--
-- 做法：不改历史迁移（checksum 不能动），追加一条**幂等修复迁移**。
--   MODIFY COLUMN 对已经是 VARCHAR(512) 的表执行无副作用（类型不变）。
-- 回滚（如需）：
--   ALTER TABLE user_account MODIFY COLUMN device_code VARCHAR(128) NULL;
--   （回滚前先确认没有超长 UA 数据，否则会 Data truncation）
ALTER TABLE user_account
  MODIFY COLUMN device_code VARCHAR(512) NULL;
