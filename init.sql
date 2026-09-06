-- =============================================================
-- Sentinel-X V3.0 数据库初始化脚本
-- 由 MySQL 官方镜像在首次启动时自动执行（docker-entrypoint-initdb.d）
-- 字符集：utf8mb4 / InnoDB
-- 说明：表结构与后端 MyBatis-Plus 实体类一一对应
--   （com.sentinel.sentinel_x.entity.*，驼峰自动映射为下划线列）
-- 默认管理员：admin / Admin@SentinelX2026 （首次登录后请立即修改密码！）
-- =============================================================

-- ---------------- 用户表 ----------------
CREATE TABLE IF NOT EXISTS user_account (
    id              BIGINT       NOT NULL AUTO_INCREMENT COMMENT '主键',
    username        VARCHAR(64)  NOT NULL                COMMENT '用户名',
    password        VARCHAR(100) NOT NULL                COMMENT 'BCrypt 密码摘要',
    role            VARCHAR(32)  DEFAULT NULL            COMMENT '角色（旧字段，保留不用，实际以 user_role 为准）',
    refresh_token   VARCHAR(512) DEFAULT NULL            COMMENT '刷新令牌',
    last_login_ip   VARCHAR(64)  DEFAULT NULL            COMMENT '最后登录 IP',
    device_code     VARCHAR(128) DEFAULT NULL            COMMENT '绑定设备码',
    last_login_time DATETIME     DEFAULT NULL            COMMENT '最后登录时间',
    status          TINYINT      NOT NULL DEFAULT 1      COMMENT '状态：1 正常 / 0 禁用',
    deleted         TINYINT      NOT NULL DEFAULT 0      COMMENT '逻辑删除：0 未删除 / 1 已删除',
    must_change_password TINYINT NOT NULL DEFAULT 0      COMMENT '1 首次登录/被重置密码后需强制修改密码；0 正常',
    create_time     DATETIME     DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    PRIMARY KEY (id),
    UNIQUE KEY uk_user_account_username (username)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci COMMENT = '用户账户表';

-- ---------------- 角色表 ----------------
CREATE TABLE IF NOT EXISTS role (
    id          BIGINT      NOT NULL AUTO_INCREMENT COMMENT '主键',
    role_name   VARCHAR(64) NOT NULL                COMMENT '角色名称',
    role_code   VARCHAR(64) NOT NULL                COMMENT '角色编码',
    description VARCHAR(255) DEFAULT NULL           COMMENT '描述',
    create_time DATETIME    DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    PRIMARY KEY (id),
    UNIQUE KEY uk_role_code (role_code)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci COMMENT = '角色表';

-- ---------------- 权限表 ----------------
CREATE TABLE IF NOT EXISTS permission (
    id         BIGINT       NOT NULL AUTO_INCREMENT COMMENT '主键',
    perm_name  VARCHAR(64)  NOT NULL                COMMENT '权限名称',
    perm_code  VARCHAR(128) NOT NULL                COMMENT '权限编码',
    perm_type  VARCHAR(32)  DEFAULT NULL            COMMENT '权限类型：menu/button/api',
    parent_id  BIGINT       DEFAULT NULL            COMMENT '父权限 ID',
    path       VARCHAR(255) DEFAULT NULL            COMMENT '接口路径',
    method     VARCHAR(16)  DEFAULT NULL            COMMENT 'HTTP 方法',
    create_time DATETIME    DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    PRIMARY KEY (id),
    UNIQUE KEY uk_permission_code (perm_code)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci COMMENT = '权限表';

-- ---------------- 用户-角色关联表 ----------------
CREATE TABLE IF NOT EXISTS user_role (
    id          BIGINT   NOT NULL AUTO_INCREMENT COMMENT '主键',
    user_id     BIGINT   NOT NULL COMMENT '用户 ID',
    role_id     BIGINT   NOT NULL COMMENT '角色 ID',
    create_time DATETIME DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    PRIMARY KEY (id),
    UNIQUE KEY uk_user_role (user_id, role_id),
    KEY idx_user_role_role (role_id)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci COMMENT = '用户-角色关联表';

-- ---------------- 角色-权限关联表 ----------------
CREATE TABLE IF NOT EXISTS role_permission (
    id            BIGINT   NOT NULL AUTO_INCREMENT COMMENT '主键',
    role_id       BIGINT   NOT NULL COMMENT '角色 ID',
    permission_id BIGINT   NOT NULL COMMENT '权限 ID',
    create_time   DATETIME DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    PRIMARY KEY (id),
    UNIQUE KEY uk_role_permission (role_id, permission_id),
    KEY idx_role_permission_perm (permission_id)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci COMMENT = '角色-权限关联表';

-- ---------------- 资产分组表 ----------------
CREATE TABLE IF NOT EXISTS asset_group (
    id          BIGINT       NOT NULL AUTO_INCREMENT COMMENT '主键',
    group_name  VARCHAR(128) NOT NULL                COMMENT '分组名称',
    description VARCHAR(255) DEFAULT NULL            COMMENT '描述',
    user_id     BIGINT       DEFAULT NULL            COMMENT '所属用户',
    create_time DATETIME     DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    PRIMARY KEY (id),
    KEY idx_asset_group_user (user_id)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci COMMENT = '资产分组表';

-- ---------------- 资产表 ----------------
CREATE TABLE IF NOT EXISTS asset (
    id         BIGINT      NOT NULL AUTO_INCREMENT COMMENT '主键',
    asset_name VARCHAR(128) DEFAULT NULL           COMMENT '资产名称',
    target     VARCHAR(255) NOT NULL               COMMENT '目标（域名/IP/URL）',
    asset_type VARCHAR(32)  DEFAULT NULL           COMMENT '资产类型：domain/ip/url/web',
    group_id   BIGINT       DEFAULT NULL           COMMENT '所属分组 ID',
    owner      VARCHAR(64)  DEFAULT NULL           COMMENT '负责人',
    user_id    BIGINT       DEFAULT NULL           COMMENT '所属用户',
    status     TINYINT      DEFAULT NULL           COMMENT '状态',
    deleted    TINYINT      NOT NULL DEFAULT 0     COMMENT '逻辑删除：0 未删除 / 1 已删除',
    create_time DATETIME    DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    update_time DATETIME    DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    PRIMARY KEY (id),
    KEY idx_asset_user (user_id),
    KEY idx_asset_group (group_id),
    KEY idx_asset_target (target)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci COMMENT = '资产表';

-- ---------------- 扫描任务表 ----------------
CREATE TABLE IF NOT EXISTS scan_task (
    id          BIGINT      NOT NULL AUTO_INCREMENT COMMENT '主键',
    task_name   VARCHAR(128) DEFAULT NULL          COMMENT '任务名称',
    target      VARCHAR(255) DEFAULT NULL          COMMENT '扫描目标',
    scan_type   VARCHAR(32)  DEFAULT NULL          COMMENT '扫描类型',
    status      VARCHAR(32)  DEFAULT NULL          COMMENT '任务状态（TaskStatus code）',
    progress    INT          DEFAULT NULL          COMMENT '进度 0-100',
    user_id     BIGINT       DEFAULT NULL          COMMENT '所属用户',
    error_msg   TEXT         DEFAULT NULL          COMMENT '错误信息',
    options     TEXT         DEFAULT NULL          COMMENT '扫描选项（JSON 字符串）',
    result_json LONGTEXT     DEFAULT NULL          COMMENT '扫描结果（JSON 字符串）',
    auto_report TINYINT(1)   DEFAULT NULL          COMMENT '是否自动生成报告：0/1',
    create_time DATETIME     DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    update_time DATETIME     DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    PRIMARY KEY (id),
    KEY idx_scan_task_user (user_id),
    KEY idx_scan_task_status (status)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci COMMENT = '扫描任务表';

-- ---------------- 漏洞表 ----------------
CREATE TABLE IF NOT EXISTS vulnerability (
    id             BIGINT       NOT NULL AUTO_INCREMENT COMMENT '主键',
    vuln_name      VARCHAR(255) DEFAULT NULL            COMMENT '漏洞名称',
    level          VARCHAR(16)  DEFAULT NULL            COMMENT '危险等级：critical/high/medium/low/info',
    status         VARCHAR(32)  DEFAULT NULL            COMMENT '处理状态',
    asset_id       BIGINT       DEFAULT NULL            COMMENT '关联资产 ID',
    description    TEXT         DEFAULT NULL            COMMENT '漏洞描述',
    evidence       TEXT         DEFAULT NULL            COMMENT '漏洞证据',
    fix_suggestion TEXT         DEFAULT NULL            COMMENT '修复建议',
    user_id        BIGINT       DEFAULT NULL            COMMENT '所属用户',
    create_time    DATETIME     DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    update_time    DATETIME     DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    PRIMARY KEY (id),
    KEY idx_vuln_asset (asset_id),
    KEY idx_vuln_user (user_id),
    KEY idx_vuln_level (level)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci COMMENT = '漏洞表';

-- ---------------- 漏洞证据表 ----------------
CREATE TABLE IF NOT EXISTS vuln_evidence (
    id           BIGINT   NOT NULL AUTO_INCREMENT COMMENT '主键',
    vuln_id      BIGINT   NOT NULL COMMENT '关联漏洞 ID',
    evidence_type VARCHAR(32) DEFAULT NULL COMMENT '证据类型：request/response/log/JS_ANALYSIS 等',
    content      LONGTEXT DEFAULT NULL COMMENT '证据内容',
    create_time  DATETIME DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    PRIMARY KEY (id),
    KEY idx_vuln_evidence_vuln (vuln_id),
    KEY idx_vuln_evidence_time (create_time)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci COMMENT = '漏洞证据表';

-- ---------------- 扫描报告表 ----------------
CREATE TABLE IF NOT EXISTS scan_report (
    id             BIGINT       NOT NULL AUTO_INCREMENT COMMENT '主键',
    report_name    VARCHAR(128) DEFAULT NULL            COMMENT '报告名称',
    task_id        BIGINT       DEFAULT NULL            COMMENT '关联任务 ID',
    report_content LONGTEXT     DEFAULT NULL            COMMENT '报告内容（HTML）',
    user_id        BIGINT       DEFAULT NULL            COMMENT '所属用户',
    create_time    DATETIME     DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    PRIMARY KEY (id),
    KEY idx_report_task (task_id),
    KEY idx_report_user (user_id)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci COMMENT = '扫描报告表';

-- ---------------- 报告模板表 ----------------
CREATE TABLE IF NOT EXISTS report_template (
    id            BIGINT       NOT NULL AUTO_INCREMENT COMMENT '主键',
    template_name VARCHAR(128) NOT NULL                COMMENT '模板名称',
    css_style     LONGTEXT     DEFAULT NULL            COMMENT '模板 CSS 样式',
    is_default    TINYINT      NOT NULL DEFAULT 0      COMMENT '是否默认模板：0/1',
    create_time   DATETIME     DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    update_time   DATETIME     DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    PRIMARY KEY (id)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci COMMENT = '报告模板表';

-- ---------------- AI 规则模板表 ----------------
-- 模块九：AI 生成/人工录入的检测规则草案，status=enabled 时对扫描引擎可见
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

-- ---------------- 操作日志表 ----------------
CREATE TABLE IF NOT EXISTS operation_log (
    id          BIGINT       NOT NULL AUTO_INCREMENT COMMENT '主键',
    user_id     BIGINT       DEFAULT NULL            COMMENT '操作用户 ID',
    username    VARCHAR(64)  DEFAULT NULL            COMMENT '操作用户名',
    ip          VARCHAR(64)  DEFAULT NULL            COMMENT '来源 IP',
    method      VARCHAR(16)  DEFAULT NULL            COMMENT 'HTTP 方法',
    path        VARCHAR(255) DEFAULT NULL            COMMENT '请求路径',
    params      TEXT         DEFAULT NULL            COMMENT '请求参数',
    result      TEXT         DEFAULT NULL            COMMENT '返回结果摘要',
    operation   VARCHAR(64)  DEFAULT NULL            COMMENT '操作类型',
    create_time DATETIME     DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    PRIMARY KEY (id),
    KEY idx_oplog_user (user_id),
    KEY idx_oplog_time (create_time)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci COMMENT = '操作日志表';

-- ---------------- 人工研判记录表（模块二：人工研判信号化） ----------------
-- attack_chain / key_params / key_evidence / ai_signal 均为 JSON 文本列；
-- ai_signal 由后端异步调用 AI 中台 /api/v1/convert-expert-signal 生成后回写。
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

-- ---------------- 知识贡献案例表（模块五：自进化知识库） ----------------
-- 提交时后端强制脱敏（Anonymizer + 残留复查），管理员审核通过后
-- 异步上传 AI 中台 /api/v1/ingest-contribution 入库 Qdrant。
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

-- =============================================================
-- 默认数据：角色、权限、默认报告模板
-- 管理员账户由 mysql-init/90-admin-user.sh 创建（初始密码由部署脚本
-- 通过 ADMIN_PASSWORD_HASH 环境变量随机注入，避免硬编码固定密码；
-- 管理员首次登录会被强制要求修改密码，见 must_change_password 字段）
-- =============================================================

INSERT INTO role (id, role_name, role_code, description) VALUES
    (1, '系统管理员', 'ADMIN', '拥有系统全部权限'),
    (2, '普通用户',   'USER',  '仅拥有业务操作权限')
ON DUPLICATE KEY UPDATE role_name = VALUES(role_name);

INSERT INTO permission (id, perm_name, perm_code, perm_type) VALUES
    (1,  '资产查看',   'asset:read',        'api'),
    (2,  '资产管理',   'asset:write',       'api'),
    (3,  '任务查看',   'task:read',         'api'),
    (4,  '任务管理',   'task:write',        'api'),
    (5,  '漏洞查看',   'vuln:read',         'api'),
    (6,  '漏洞管理',   'vuln:write',        'api'),
    (7,  '报告查看',   'report:read',       'api'),
    (8,  '报告管理',   'report:write',      'api'),
    (9,  '用户管理',   'system:user:manage','api'),
    (10, '日志查看',   'log:read',          'api')
ON DUPLICATE KEY UPDATE perm_name = VALUES(perm_name);

-- 管理员授予全部权限
INSERT INTO role_permission (role_id, permission_id)
SELECT 1, id FROM permission
ON DUPLICATE KEY UPDATE permission_id = VALUES(permission_id);

-- 普通用户授予业务权限（不含用户管理）
INSERT INTO role_permission (role_id, permission_id)
SELECT 2, id FROM permission WHERE perm_code <> 'system:user:manage'
ON DUPLICATE KEY UPDATE permission_id = VALUES(permission_id);

-- 默认报告模板
INSERT INTO report_template (id, template_name, css_style, is_default)
VALUES (1, '默认模板',
        'body{font-family:Microsoft YaHei,Arial,sans-serif;margin:40px;} h1{color:#1a3c6e;} table{border-collapse:collapse;width:100%;} th,td{border:1px solid #ccc;padding:8px;} th{background:#f2f5f9;} .critical{color:#c0392b;font-weight:bold;} .high{color:#e67e22;font-weight:bold;} .medium{color:#f1c40f;} .low{color:#27ae60;}',
        1)
ON DUPLICATE KEY UPDATE template_name = VALUES(template_name);
