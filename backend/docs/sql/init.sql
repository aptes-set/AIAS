-- ============================================================================
-- Sentinel-X V3.0 数据库初始化脚本（MySQL 8.0，utf8mb4）
-- 包含全部业务表、索引与 RBAC 种子数据。
-- 执行方式：mysql -u root -p < init.sql
-- 注意：脚本不内置任何用户账号（避免预置弱凭据），请部署后通过 /register
--       注册首个管理员账号，再执行文件末尾的"提权语句"赋予管理员角色。
-- ============================================================================

CREATE DATABASE IF NOT EXISTS `sentinel_x` DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
USE `sentinel_x`;

-- ----------------------------------------------------------------------------
-- 1. 用户表（username 唯一索引：并发注册的最终一致性保障，应用层捕获重复键异常）
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `user_account` (
    `id`              BIGINT       NOT NULL AUTO_INCREMENT COMMENT '主键',
    `username`        VARCHAR(50)  NOT NULL COMMENT '用户名',
    `password`        VARCHAR(100) NOT NULL COMMENT 'BCrypt 密码摘要',
    `role`            VARCHAR(50)  DEFAULT NULL COMMENT '遗留字段，权限以 user_role/role 为准',
    `refresh_token`   VARCHAR(255) DEFAULT NULL COMMENT '持久化 Refresh Token',
    `last_login_ip`   VARCHAR(64)  DEFAULT NULL COMMENT '最近登录IP',
    `device_code`     VARCHAR(255) DEFAULT NULL COMMENT '最近登录设备指纹',
    `last_login_time` DATETIME     DEFAULT NULL COMMENT '最近登录时间',
    `status`          TINYINT      NOT NULL DEFAULT 1 COMMENT '1-正常 0-禁用',
    `deleted`         TINYINT      NOT NULL DEFAULT 0 COMMENT '逻辑删除：0-未删 1-已删',
    `create_time`     DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_username` (`username`)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COMMENT = '用户账号';

-- ----------------------------------------------------------------------------
-- 2. RBAC：角色 / 权限 / 关联表
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `role` (
    `id`          BIGINT       NOT NULL AUTO_INCREMENT,
    `role_name`   VARCHAR(50)  NOT NULL COMMENT '角色名称',
    `role_code`   VARCHAR(50)  NOT NULL COMMENT '角色编码',
    `description` VARCHAR(255) DEFAULT NULL,
    `create_time` DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_role_code` (`role_code`)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COMMENT = '角色';

CREATE TABLE IF NOT EXISTS `permission` (
    `id`          BIGINT       NOT NULL AUTO_INCREMENT,
    `perm_name`   VARCHAR(50)  NOT NULL COMMENT '权限名称',
    `perm_code`   VARCHAR(100) NOT NULL COMMENT '权限编码（与 @RequirePermission 一致）',
    `perm_type`   VARCHAR(20)  DEFAULT 'button' COMMENT '类型：menu/button/api',
    `parent_id`   BIGINT       DEFAULT NULL COMMENT '父权限ID',
    `path`        VARCHAR(255) DEFAULT NULL COMMENT '关联 API 路径',
    `method`      VARCHAR(10)  DEFAULT NULL COMMENT 'HTTP 方法',
    `create_time` DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_perm_code` (`perm_code`)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COMMENT = '权限';

CREATE TABLE IF NOT EXISTS `user_role` (
    `id`          BIGINT   NOT NULL AUTO_INCREMENT,
    `user_id`     BIGINT   NOT NULL,
    `role_id`     BIGINT   NOT NULL,
    `create_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_user_role` (`user_id`, `role_id`),
    KEY `idx_role_id` (`role_id`)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COMMENT = '用户-角色关联';

CREATE TABLE IF NOT EXISTS `role_permission` (
    `id`            BIGINT   NOT NULL AUTO_INCREMENT,
    `role_id`       BIGINT   NOT NULL,
    `permission_id` BIGINT   NOT NULL,
    `create_time`   DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_role_perm` (`role_id`, `permission_id`),
    KEY `idx_permission_id` (`permission_id`)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COMMENT = '角色-权限关联';

-- ----------------------------------------------------------------------------
-- 3. 资产与分组（asset_group 为分组管理的核心表，缺失会导致分组接口报错）
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `asset_group` (
    `id`          BIGINT       NOT NULL AUTO_INCREMENT,
    `group_name`  VARCHAR(100) NOT NULL COMMENT '分组名称',
    `description` VARCHAR(255) DEFAULT NULL COMMENT '分组描述',
    `user_id`     BIGINT       NOT NULL COMMENT '归属用户',
    `create_time` DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (`id`),
    KEY `idx_group_user` (`user_id`)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COMMENT = '资产分组';

CREATE TABLE IF NOT EXISTS `asset` (
    `id`          BIGINT       NOT NULL AUTO_INCREMENT,
    `asset_name`  VARCHAR(200) DEFAULT NULL COMMENT '资产名称',
    `target`      VARCHAR(255) NOT NULL COMMENT '目标地址（IP/域名/URL）',
    `asset_type`  VARCHAR(20)  DEFAULT NULL COMMENT 'IP/DOMAIN/URL',
    `group_id`    BIGINT       DEFAULT NULL COMMENT '所属分组，NULL=未分组',
    `owner`       VARCHAR(50)  DEFAULT NULL COMMENT '负责人',
    `user_id`     BIGINT       NOT NULL COMMENT '归属用户（数据权限隔离）',
    `status`      TINYINT      NOT NULL DEFAULT 1 COMMENT '1-启用 0-禁用',
    `deleted`     TINYINT      NOT NULL DEFAULT 0 COMMENT '逻辑删除',
    `create_time` DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    `update_time` DATETIME     DEFAULT NULL ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (`id`),
    KEY `idx_asset_user` (`user_id`),
    KEY `idx_asset_user_target` (`user_id`, `target`),
    KEY `idx_asset_group` (`group_id`)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COMMENT = '资产';

-- ----------------------------------------------------------------------------
-- 4. 扫描任务 / 漏洞 / 证据 / 报告
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `scan_task` (
    `id`          BIGINT       NOT NULL AUTO_INCREMENT,
    `task_name`   VARCHAR(200) DEFAULT NULL,
    `target`      VARCHAR(255) NOT NULL,
    `scan_type`   VARCHAR(50)  NOT NULL COMMENT 'auto_scan_asset/port_scan/.../authorized_pentest',
    `status`      VARCHAR(20)  NOT NULL DEFAULT 'WAITING' COMMENT 'WAITING/RUNNING/FINISHED/FAILED/STOPPED',
    `progress`    INT          NOT NULL DEFAULT 0,
    `user_id`     BIGINT       NOT NULL,
    `error_msg`   VARCHAR(500) DEFAULT NULL,
    `options`     TEXT         DEFAULT NULL COMMENT '扫描选项 JSON',
    `result_json` LONGTEXT     DEFAULT NULL COMMENT '扫描结果 JSON',
    `auto_report` TINYINT      NOT NULL DEFAULT 0 COMMENT '完成后自动生成报告',
    `create_time` DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    `update_time` DATETIME     DEFAULT NULL ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (`id`),
    KEY `idx_task_user_status` (`user_id`, `status`),
    KEY `idx_task_create_time` (`create_time`)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COMMENT = '扫描任务';

CREATE TABLE IF NOT EXISTS `vulnerability` (
    `id`             BIGINT       NOT NULL AUTO_INCREMENT,
    `vuln_name`      VARCHAR(200) NOT NULL,
    `level`          VARCHAR(20)  DEFAULT '中危' COMMENT '严重/高危/中危/低危/信息',
    `status`         VARCHAR(20)  DEFAULT '待处理' COMMENT '待处理/已修复/忽略/误报',
    `asset_id`       BIGINT       DEFAULT NULL COMMENT '关联资产（自动关联由 _asset_target 链路完成）',
    `task_id`        BIGINT       DEFAULT NULL COMMENT '来源扫描任务（引擎结果自动入库时回填）',
    `description`    TEXT         DEFAULT NULL,
    `evidence`       TEXT         DEFAULT NULL COMMENT '证据摘要',
    `fix_suggestion` TEXT         DEFAULT NULL,
    `user_id`        BIGINT       NOT NULL,
    `create_time`    DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    `update_time`    DATETIME     DEFAULT NULL ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (`id`),
    KEY `idx_vuln_user` (`user_id`),
    KEY `idx_vuln_asset` (`asset_id`),
    KEY `idx_vuln_task` (`task_id`),
    KEY `idx_vuln_user_name_desc` (`user_id`, `vuln_name`(50))
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COMMENT = '漏洞';

CREATE TABLE IF NOT EXISTS `vuln_evidence` (
    `id`           BIGINT  NOT NULL AUTO_INCREMENT,
    `vuln_id`      BIGINT  NOT NULL COMMENT '关联漏洞',
    `evidence_type` VARCHAR(32) DEFAULT 'DETAIL' COMMENT 'REQUEST/RESPONSE/PAYLOAD/PARAM/URL/DETAIL/AI_DEV_MINDSET/AI_PSYCHOLOGY_PROFILE/AI_DATAFLOW_FINDING/AI_BLACKBOX_TEST/AI_FUSION',
    `content`      LONGTEXT DEFAULT NULL,
    `create_time`  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (`id`),
    KEY `idx_evidence_vuln` (`vuln_id`)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COMMENT = '漏洞证据链';

CREATE TABLE IF NOT EXISTS `scan_report` (
    `id`             BIGINT   NOT NULL AUTO_INCREMENT,
    `report_name`    VARCHAR(200) DEFAULT NULL,
    `task_id`        BIGINT   NOT NULL COMMENT '来源任务（任务删除时级联清理）',
    `report_content` LONGTEXT DEFAULT NULL COMMENT '报告 HTML',
    `user_id`        BIGINT   NOT NULL,
    `create_time`    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (`id`),
    KEY `idx_report_task` (`task_id`),
    KEY `idx_report_user` (`user_id`)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COMMENT = '扫描报告';

-- ----------------------------------------------------------------------------
-- 5. 报告模板 / 操作日志
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `report_template` (
    `id`            BIGINT       NOT NULL AUTO_INCREMENT,
    `template_name` VARCHAR(100) NOT NULL,
    `css_style`     TEXT         NOT NULL COMMENT '自定义 CSS（生成时经 sanitizeCss 净化后嵌入）',
    `is_default`    TINYINT      NOT NULL DEFAULT 0,
    `create_time`   DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    `update_time`   DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (`id`)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COMMENT = '扫描报告模板';

CREATE TABLE IF NOT EXISTS `operation_log` (
    `id`          BIGINT       NOT NULL AUTO_INCREMENT,
    `user_id`     BIGINT       DEFAULT NULL,
    `username`    VARCHAR(50)  DEFAULT NULL,
    `ip`          VARCHAR(64)  DEFAULT NULL,
    `method`      VARCHAR(10)  DEFAULT NULL,
    `path`        VARCHAR(255) DEFAULT NULL,
    `params`      TEXT         DEFAULT NULL COMMENT '已脱敏',
    `result`      TEXT         DEFAULT NULL COMMENT '已脱敏',
    `operation`   VARCHAR(100) DEFAULT NULL COMMENT '操作类型（如：用户登录）',
    `create_time` DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (`id`),
    -- 登录趋势查询：按 operation + create_time 聚合
    KEY `idx_log_operation_time` (`operation`, `create_time`),
    KEY `idx_log_user` (`user_id`)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COMMENT = '操作日志';

-- ----------------------------------------------------------------------------
-- 6. 5.0 可编程请求引擎：证据表 + AI 会话表
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `http_exchange` (
  `id` BIGINT AUTO_INCREMENT PRIMARY KEY,
  `task_id` BIGINT NOT NULL,
  `user_id` BIGINT NOT NULL,
  `session_id` VARCHAR(64) DEFAULT NULL,
  `label` VARCHAR(128) DEFAULT NULL,
  `method` VARCHAR(16) NOT NULL,
  `url` VARCHAR(2048) NOT NULL,
  `request_headers` TEXT,
  `request_cookies` TEXT,
  `request_body` LONGTEXT,
  `response_status` INT DEFAULT NULL,
  `response_headers` TEXT,
  `response_body` LONGTEXT,
  `body_hash` VARCHAR(80) DEFAULT NULL,
  `elapsed_ms` INT DEFAULT NULL,
  `error` VARCHAR(512) DEFAULT NULL,
  `tags` VARCHAR(255) DEFAULT NULL,
  `tls_info` TEXT,
  `artifact_path` VARCHAR(512) DEFAULT NULL,
  `console_log` LONGTEXT,
  `create_time` DATETIME DEFAULT CURRENT_TIMESTAMP,
  KEY `idx_exchange_task` (`task_id`),
  KEY `idx_exchange_user` (`user_id`),
  KEY `idx_exchange_session` (`session_id`),
  KEY `idx_exchange_time` (`create_time`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='HTTP 交换证据';

CREATE TABLE IF NOT EXISTS `ai_session` (
  `id` BIGINT AUTO_INCREMENT PRIMARY KEY,
  `user_id` BIGINT NOT NULL,
  `session_id` VARCHAR(64) NOT NULL,
  `label` VARCHAR(64) DEFAULT NULL,
  `role_tag` VARCHAR(32) DEFAULT NULL,
  `encrypted_data` TEXT,
  `status` VARCHAR(16) DEFAULT 'active',
  `create_time` DATETIME DEFAULT CURRENT_TIMESTAMP,
  `update_time` DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  `expires_at` DATETIME DEFAULT NULL,
  UNIQUE KEY `uk_user_session` (`user_id`, `session_id`),
  KEY `idx_session_status` (`user_id`, `status`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='AI 多身份会话';

-- ============================================================================
-- 种子数据
-- ============================================================================

-- 内置默认报告模板
INSERT INTO `report_template` (`template_name`, `css_style`, `is_default`)
VALUES ('默认商务模板',
'@page{size:A4;margin:1.8cm;}body{font-family:''Microsoft YaHei'',''SimSun'',sans-serif;color:#2c3e50;font-size:13px;margin:0;}h2{font-size:22px;border-bottom:2px solid #2f6fb7;padding-bottom:8px;margin:0 0 12px;}h3{font-size:16px;border-left:4px solid #2f6fb7;padding-left:8px;margin:16px 0 8px;}h4{font-size:14px;margin:14px 0 6px;}h5{font-size:13px;margin:12px 0 4px;}table{border-collapse:collapse;width:100%;margin:10px 0;font-size:12px;}th,td{border:1px solid #d7dde4;padding:6px 10px;text-align:left;word-break:break-all;}th{background:#eef3f9;color:#2f6fb7;}.info{margin:4px 0;line-height:1.8;}.info strong{color:#34495e;}.section{margin:18px 0;}pre{background:#f5f7fa;border:1px solid #e3e8ee;padding:10px;white-space:pre-wrap;word-break:break-all;font-size:12px;}hr{border:none;border-top:1px dashed #d7dde4;}.tag{display:inline-block;background:#eef3f9;border:1px solid #d7dde4;border-radius:3px;padding:1px 6px;margin:0 3px;font-size:12px;}.lv-high{color:#e74c3c;font-weight:bold;}.lv-medium{color:#e67e22;font-weight:bold;}.lv-low{color:#27ae60;}.report-footer{margin-top:24px;color:#95a5a6;font-size:11px;text-align:center;}',
1);

-- 管理员角色
INSERT INTO `role` (`role_name`, `role_code`, `description`)
VALUES ('系统管理员', 'SUPER_ADMIN', '拥有全部功能权限');

-- 全部权限码（与后端 @RequirePermission 注解一一对应）
INSERT INTO `permission` (`perm_name`, `perm_code`, `perm_type`) VALUES
('资产查看',   'asset:list',           'button'),
('资产新增',   'asset:add',            'button'),
('资产编辑',   'asset:edit',           'button'),
('资产删除',   'asset:delete',         'button'),
('漏洞查看',   'vuln:list',            'button'),
('漏洞新增',   'vuln:add',             'button'),
('漏洞编辑',   'vuln:edit',            'button'),
('漏洞删除',   'vuln:delete',          'button'),
('漏洞状态',   'vuln:status',          'button'),
('报告查看',   'report:list',          'button'),
('报告删除',   'report:delete',        'button'),
('报告模板管理', 'report:template',     'button'),
('用户查看',   'user:list',            'button'),
('用户详情',   'user:info',            'button'),
('用户删除',   'user:delete',          'button'),
('用户状态',   'user:status',          'button'),
('用户重置密码', 'user:resetPassword',  'button'),
('角色查看',   'role:list',            'button'),
('角色新增',   'role:add',             'button'),
('角色编辑',   'role:update',          'button'),
('角色删除',   'role:delete',          'button'),
('角色分配权限', 'role:assignPermission','button'),
('角色分配用户', 'role:assignUser',     'button'),
('权限查看',   'permission:list',      'button'),
('权限新增',   'permission:add',       'button'),
('权限编辑',   'permission:update',    'button'),
('权限删除',   'permission:delete',    'button'),
('日志查看',   'log:list',             'button'),
('日志详情',   'log:detail',           'button'),
('缓存刷新',   'cache:refresh',        'button');

-- 管理员角色绑定全部权限
INSERT INTO `role_permission` (`role_id`, `permission_id`)
SELECT r.id, p.id FROM `role` r, `permission` p
WHERE r.role_code = 'SUPER_ADMIN';

-- ============================================================================
-- 首个管理员提权（注册完成后执行，将 :username 替换为实际注册的用户名）：
--
--   INSERT INTO user_role (user_id, role_id)
--   SELECT u.id, r.id FROM user_account u, role r
--   WHERE u.username = ':username' AND r.role_code = 'SUPER_ADMIN';
--
-- 脚本不预置任何账号密码（防预置弱凭据）；首位用户注册后执行上述语句提权，
-- 并重新登录以刷新权限缓存。
-- ============================================================================
