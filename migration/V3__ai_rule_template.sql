-- =============================================================
-- V3 迁移脚本：AI 规则模板表（ai_rule_template）
--
-- 背景：模块九（检测规则辅助编写）生成的规则草案此前仅在前端会话内流转，
-- 本表使其可持久化、查询、启用，并作为扫描引擎同步的落地载体。
-- 幂等设计：CREATE TABLE IF NOT EXISTS，可重复执行。
-- 执行方式：mysql -u<user> -p sentinel_x < V3__ai_rule_template.sql
--           （新环境无需执行：init.sql 已包含同名表）
-- =============================================================

CREATE TABLE IF NOT EXISTS ai_rule_template (
    id             BIGINT       NOT NULL AUTO_INCREMENT COMMENT '主键',
    rule_name      VARCHAR(128) NOT NULL                COMMENT '规则名称（英文短横线命名）',
    rule_type      VARCHAR(16)  NOT NULL DEFAULT 'regex' COMMENT '规则类型：regex|ast|semantic',
    rule_content   LONGTEXT     NOT NULL                COMMENT '规则内容（JSON：pattern/flags/target 等）',
    explanation    VARCHAR(2000) DEFAULT NULL           COMMENT '规则说明',
    target_type    VARCHAR(64)  DEFAULT NULL            COMMENT '作用目标：body/header/url/js/config',
    source         VARCHAR(16)  NOT NULL DEFAULT 'ai'   COMMENT '来源：ai=AI 生成，manual=人工录入',
    status         VARCHAR(16)  NOT NULL DEFAULT 'draft' COMMENT '状态：draft=草稿，enabled=已启用（引擎可见），disabled=停用',
    sync_time      DATETIME     DEFAULT NULL            COMMENT '最近一次同步/启用时间（引擎同步通道预留）',
    created_by     BIGINT       NOT NULL                COMMENT '创建人用户 ID',
    create_time    DATETIME     DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    update_time    DATETIME     DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    PRIMARY KEY (id),
    UNIQUE KEY uk_ai_rule_name (rule_name),
    KEY idx_ai_rule_status (status),
    KEY idx_ai_rule_creator (created_by)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci COMMENT = 'AI 规则模板表';
