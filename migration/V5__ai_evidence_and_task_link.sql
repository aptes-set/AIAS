-- =============================================================
-- V5 迁移脚本：扫描任务自动五维分析落库 + 人工与 AI 协同闭环
--
-- 覆盖：
--   vuln_evidence.evidence_type  扩列至 VARCHAR(32)，容纳 AI_PSYCHOLOGY_PROFILE（21 字符）
--   vulnerability.task_id        来源扫描任务反查列（任务→漏洞/分析历史）
--   expert_analysis.ai_reference 人工研判引用的 AI 结论快照
--   expert_analysis.ai_diff      人工结论与 AI 结论差异标记（1 = 不一致）
--
-- 幂等性：MySQL ALTER 不支持 IF NOT EXISTS，重复执行会报
--         "Duplicate column name" / 重名索引错误，属预期，可忽略。
-- 执行方式：mysql -u<user> -p sentinel_x < V5__ai_evidence_and_task_link.sql
-- =============================================================

-- 1) 证据类型扩列：AI_PSYCHOLOGY_PROFILE 共 21 字符，超出原 VARCHAR(20)
ALTER TABLE `vuln_evidence`
    MODIFY COLUMN `evidence_type` VARCHAR(32) DEFAULT 'DETAIL'
    COMMENT 'REQUEST/RESPONSE/PAYLOAD/PARAM/URL/DETAIL/AI_DEV_MINDSET/AI_PSYCHOLOGY_PROFILE/AI_DATAFLOW_FINDING/AI_BLACKBOX_TEST/AI_FUSION';

-- 2) 漏洞表回填来源任务 ID（引擎结果自动入库时写入）
ALTER TABLE `vulnerability`
    ADD COLUMN `task_id` BIGINT DEFAULT NULL COMMENT '来源扫描任务（引擎结果自动入库时回填）' AFTER `asset_id`,
    ADD KEY `idx_vuln_task` (`task_id`);

-- 3) 人工研判：引用 AI 结果快照 + 人工/AI 结论差异标记（后续优化依据）
ALTER TABLE `expert_analysis`
    ADD COLUMN `ai_reference` TEXT DEFAULT NULL COMMENT '人工研判引用的 AI 自动分析结论快照（JSON）' AFTER `ai_signal`,
    ADD COLUMN `ai_diff` TINYINT(1) NOT NULL DEFAULT 0 COMMENT '人工结论与 AI 结论不一致：1 是 / 0 否' AFTER `ai_reference`;
