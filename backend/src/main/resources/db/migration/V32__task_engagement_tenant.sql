-- AIAS 多租户隔离（TENANT 阶段）：task 归属某个交战（engagement）。
--
-- 为什么加在 task 而不是另建映射表：
--   * scan_task / credential 已经用 engagement_id 表达"这条数据属于哪个授权边界"，
--     task 是 8.0 的唯一任务主表，口径必须一致；
--   * 检索侧租户名由 engagement_id 派生（tenant = engagement:<id>），
--     所以只需要一列，不需要在 task 上再存一份 tenant 字符串（避免两个事实来源）。
--
-- 语义：
--   * NULL  = 无交战的历史任务 / 公共任务 → 租户 public（只能读公共知识）；
--   * 非空  = 该任务挂在对应交战下 → 租户 engagement:<id>。
--
-- 幂等：先查 information_schema 再决定是否 ALTER（重复执行不报错）。

SET @col_exists := (
  SELECT COUNT(*) FROM information_schema.COLUMNS
  WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'task' AND COLUMN_NAME = 'engagement_id'
);

SET @ddl := IF(@col_exists = 0,
  'ALTER TABLE task ADD COLUMN engagement_id BIGINT NULL AFTER user_id',
  'DO 0');
PREPARE stmt FROM @ddl;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

SET @idx_exists := (
  SELECT COUNT(*) FROM information_schema.STATISTICS
  WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'task' AND INDEX_NAME = 'idx_task_engagement'
);

SET @ddl_idx := IF(@idx_exists = 0,
  'ALTER TABLE task ADD KEY idx_task_engagement (engagement_id)',
  'DO 0');
PREPARE stmt2 FROM @ddl_idx;
EXECUTE stmt2;
DEALLOCATE PREPARE stmt2;
