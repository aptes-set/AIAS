-- AIAS P4.5：任务级运行时状态（预算/续跑/上下文投影）。
--
-- 背景：worker 原来用进程内计数器 + 硬上限 RUNTIME_WORKER_MAX_STEPS=6，
-- 到点直接 finalize("runtime step budget reached")——推理只跑 6 步就被掐断，
-- 而且计数器不落库，重启/换 worker 就重置，既太少又不可靠。
--
-- 这张表把“已用步数 / 已用秒数 / 已用 token / 上下文投影”落到库：
--   · worker 每步读写，重启后从后端继续（打了一半可以接着跑）
--   · 预算耗尽才 finalize，且 reason 明确（budget_exhausted:steps|seconds|tokens）
--   · context 存压缩后的投影摘要（目标模型/树摘要/机制命中/打开的实验），
--     提示词由它重建，而不是靠对话历史
--
-- 幂等：CREATE TABLE IF NOT EXISTS。

CREATE TABLE IF NOT EXISTS task_context (
  task_id CHAR(36) NOT NULL,
  context JSON NOT NULL,
  steps INT NOT NULL DEFAULT 0,
  seconds_spent INT NOT NULL DEFAULT 0,
  tokens_spent BIGINT NOT NULL DEFAULT 0,
  updated_at DATETIME(3) NOT NULL,
  PRIMARY KEY (task_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
