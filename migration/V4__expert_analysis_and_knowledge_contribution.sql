-- =============================================================
-- V4 迁移脚本：五维一体研判体系两张业务表
--
-- 覆盖：
--   expert_analysis         人工研判记录（模块二：人工研判信号化）
--   knowledge_contribution  知识贡献案例（模块五：自进化知识库）
--
-- 幂等设计：CREATE TABLE IF NOT EXISTS，可重复执行。
-- 执行方式：mysql -u<user> -p sentinel_x < V4__expert_analysis_and_knowledge_contribution.sql
--           （新环境无需执行：init.sql 已包含同名表）
-- =============================================================

-- -------------------------------------------------------------
-- 人工研判记录表：安全研究员的人工研判过程结构化存储。
-- attack_chain / key_params / key_evidence / ai_signal 均为 JSON 文本列；
-- ai_signal 由后端异步调用 AI 中台 /api/v1/convert-expert-signal 生成后回写。
-- -------------------------------------------------------------
CREATE TABLE IF NOT EXISTS expert_analysis (
    id             BIGINT       NOT NULL AUTO_INCREMENT COMMENT '主键',
    user_id        BIGINT       NOT NULL                COMMENT '归属用户 ID',
    vuln_id        BIGINT       DEFAULT NULL            COMMENT '关联漏洞 ID（可选，用于漏洞详情页展示）',
    vuln_type      VARCHAR(100) NOT NULL                COMMENT '漏洞类型（idor/privilege_escalation/logic_bypass...）',
    target_url     VARCHAR(512) DEFAULT NULL            COMMENT '脱敏后的目标路径',
    attack_chain   TEXT         NOT NULL                COMMENT '攻击链路（JSON 数组：step/action/result）',
    key_params     TEXT         DEFAULT NULL            COMMENT '关键参数标注（JSON 数组：name/type/risk）',
    key_evidence   TEXT         DEFAULT NULL            COMMENT '关键证据（JSON 数组：type/description）',
    conclusion     VARCHAR(50)  NOT NULL                COMMENT '结论：confirmed/suspected/false_positive',
    expert_notes   TEXT         DEFAULT NULL            COMMENT '人工补充说明',
    ai_signal      TEXT         DEFAULT NULL            COMMENT 'AI 训练信号（convert-expert-signal 回写）',
    create_time    DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    update_time    DATETIME     DEFAULT NULL            COMMENT '更新时间',
    PRIMARY KEY (id),
    KEY idx_user_id (user_id),
    KEY idx_vuln_id (vuln_id),
    KEY idx_vuln_type (vuln_type),
    KEY idx_conclusion (conclusion)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci COMMENT = '人工研判记录表';

-- -------------------------------------------------------------
-- 知识贡献案例表：用户提交的有用/成功案例。
-- 提交时后端强制脱敏（Anonymizer + 残留复查），管理员审核通过后
-- 异步上传 AI 中台 /api/v1/ingest-contribution 入库 Qdrant。
-- -------------------------------------------------------------
CREATE TABLE IF NOT EXISTS knowledge_contribution (
    id                  BIGINT       NOT NULL AUTO_INCREMENT COMMENT '主键',
    user_id             BIGINT       NOT NULL                COMMENT '归属用户 ID',
    vuln_type           VARCHAR(100) NOT NULL                COMMENT '漏洞类型',
    target_type         VARCHAR(64)  DEFAULT NULL            COMMENT '目标系统类型（如 电商系统）',
    attack_chain        TEXT         DEFAULT NULL            COMMENT '攻击链路（JSON，已脱敏）',
    key_params          TEXT         DEFAULT NULL            COMMENT '关键参数（JSON，已脱敏）',
    success_evidence    TEXT         DEFAULT NULL            COMMENT '成功证据（已脱敏）',
    ai_analysis_result  TEXT         DEFAULT NULL            COMMENT 'AI 分析结论摘要',
    expert_confirmation TINYINT      NOT NULL DEFAULT 0      COMMENT '专家是否确认：1 是 / 0 否',
    status              VARCHAR(16)  NOT NULL DEFAULT 'pending' COMMENT '审核状态：pending/approved/rejected',
    reject_reason       VARCHAR(512) DEFAULT NULL            COMMENT '拒绝原因',
    qdrant_ingested     TINYINT      NOT NULL DEFAULT 0      COMMENT '是否已入库知识库：1 是 / 0 否',
    ingest_result       VARCHAR(512) DEFAULT NULL            COMMENT 'AI 中台入库回执（chunk 数/集合名）',
    create_time         DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    update_time         DATETIME     DEFAULT NULL            COMMENT '更新时间',
    PRIMARY KEY (id),
    KEY idx_kc_user_id (user_id),
    KEY idx_kc_vuln_type (vuln_type),
    KEY idx_kc_status (status)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci COMMENT = '知识贡献案例表';
