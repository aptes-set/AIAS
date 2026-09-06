-- =============================================================
-- 模块 10：报告生成增强 —— 数据库变更脚本
-- 1) 新增报告模板表 report_template（支持自定义 CSS 样式、默认模板）
-- 2) 预置一份内置默认模板
-- 3) 新增"报告模板管理"权限码 report:template
-- =============================================================

-- 1. 报告模板表
CREATE TABLE IF NOT EXISTS `report_template` (
    `id`            BIGINT       NOT NULL AUTO_INCREMENT COMMENT '主键',
    `template_name` VARCHAR(100) NOT NULL COMMENT '模板名称',
    `css_style`     TEXT         NOT NULL COMMENT '自定义 CSS 样式（作用于 HTML 报告与 PDF 导出）',
    `is_default`    TINYINT      NOT NULL DEFAULT 0 COMMENT '是否默认模板：0-否，1-是（同一时间仅一个）',
    `create_time`   DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    `update_time`   DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '更新时间',
    PRIMARY KEY (`id`)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COMMENT = '扫描报告模板';

-- 2. 预置默认模板（可按需修改 css_style 后在页面中重新编辑）
INSERT INTO `report_template` (`template_name`, `css_style`, `is_default`)
VALUES ('默认商务模板',
'@page{size:A4;margin:1.8cm;}body{font-family:''Microsoft YaHei'',''SimSun'',sans-serif;color:#2c3e50;font-size:13px;margin:0;}h2{font-size:22px;border-bottom:2px solid #2f6fb7;padding-bottom:8px;margin:0 0 12px;}h3{font-size:16px;border-left:4px solid #2f6fb7;padding-left:8px;margin:16px 0 8px;}h4{font-size:14px;margin:14px 0 6px;}h5{font-size:13px;margin:12px 0 4px;}table{border-collapse:collapse;width:100%;margin:10px 0;font-size:12px;}th,td{border:1px solid #d7dde4;padding:6px 10px;text-align:left;word-break:break-all;}th{background:#eef3f9;color:#2f6fb7;}.info{margin:4px 0;line-height:1.8;}.info strong{color:#34495e;}.section{margin:18px 0;}pre{background:#f5f7fa;border:1px solid #e3e8ee;padding:10px;white-space:pre-wrap;word-break:break-all;font-size:12px;}hr{border:none;border-top:1px dashed #d7dde4;}.tag{display:inline-block;background:#eef3f9;border:1px solid #d7dde4;border-radius:3px;padding:1px 6px;margin:0 3px;font-size:12px;}.lv-high{color:#e74c3c;font-weight:bold;}.lv-medium{color:#e67e22;font-weight:bold;}.lv-low{color:#27ae60;}.report-footer{margin-top:24px;color:#95a5a6;font-size:11px;text-align:center;}',
1);

-- 3. 新增权限码：报告模板管理（perm_type 取值请与库中现有权限数据保持一致，
--    如现有数据用 'button'/'api' 请自行调整；parent_id 可挂到报告相关菜单下，不挂则置 NULL）
INSERT INTO `permission` (`perm_name`, `perm_code`, `perm_type`, `parent_id`, `path`, `method`, `create_time`)
VALUES ('报告模板管理', 'report:template', 'button', NULL, '/api/report-templates/**', NULL, NOW());

-- 说明：权限插入后，需在"角色管理"页为相应角色勾选"报告模板管理"权限，
-- 相关用户重新登录（或清理权限缓存）后生效。
