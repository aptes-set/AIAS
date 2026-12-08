-- AIAS P1-2: task_finding 允许“不属于某个假设”的发现。
--
-- 背景：task_finding.hypothesis_id 原来是 CHAR(36) NOT NULL + UNIQUE(task_id, hypothesis_id)，
-- 导致 AI 的 finding_create 无法写新表（只能退回旧表 finding），因为模型产出的发现
-- 并不总是挂在某个假设上（例如工具直接确认的配置缺陷）。
--
-- 处理：把 hypothesis_id 放宽为 NULL；UNIQUE(task_id, hypothesis_id) 保留——
-- MySQL 的唯一索引允许多行 NULL，所以“有假设的 finding 仍然一任务一假设一条”，
-- 无假设的 finding 可以并存。
--
-- 幂等：MODIFY COLUMN 可重复执行。

ALTER TABLE task_finding
  MODIFY COLUMN hypothesis_id CHAR(36) NULL;
