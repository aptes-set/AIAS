-- ============================================================
-- V11__p1_permissions.sql
-- P1 新增接口的权限码 + 授权（不改任何业务表）
--
-- 背景：@RequirePermission 是精确匹配（无 admin 旁路），
-- 不种权限码的话新接口对所有人都是 403。这里补齐 engagement / approval 两组。
--
-- 幂等：permission.perm_code 唯一键 + INSERT IGNORE；
--       role_permission 用 (role_id, permission_id) 组合判重。
-- ============================================================

-- ------------------------------------------------------------ 1. 权限码
INSERT IGNORE INTO `permission` (`perm_name`,`perm_code`,`perm_type`,`path`,`method`) VALUES
    ('交战查看','engagement:list','api','/api/engagements','GET'),
    ('交战创建','engagement:add','api','/api/engagements','POST'),
    ('交战编辑','engagement:edit','api','/api/engagements','PUT'),
    ('交战关闭','engagement:close','api','/api/engagements/{id}/close','POST'),
    ('审批查看','approval:list','api','/api/approvals','GET'),
    ('审批决策','approval:decide','api','/api/approvals/{id}/decide','POST');

-- ------------------------------------------------------------ 2. 授权
-- ADMIN 拿全部 6 个；USER 只拿两个只读（数据本身按 user_id 隔离）
DROP PROCEDURE IF EXISTS __v11_grant_perms;
DELIMITER //
CREATE PROCEDURE __v11_grant_perms()
BEGIN
  -- ADMIN（role_code='ADMIN'）
  INSERT IGNORE INTO `role_permission` (`role_id`,`permission_id`)
  SELECT r.id, p.id
  FROM `role` r CROSS JOIN `permission` p
  WHERE r.role_code = 'ADMIN'
    AND p.perm_code IN ('engagement:list','engagement:add','engagement:edit',
                        'engagement:close','approval:list','approval:decide');

  -- USER（role_code='USER'）：只读
  INSERT IGNORE INTO `role_permission` (`role_id`,`permission_id`)
  SELECT r.id, p.id
  FROM `role` r CROSS JOIN `permission` p
  WHERE r.role_code = 'USER'
    AND p.perm_code IN ('engagement:list','approval:list');
END//
DELIMITER ;
CALL __v11_grant_perms();
DROP PROCEDURE IF EXISTS __v11_grant_perms;

-- ------------------------------------------------------------ 3. 登记版本
INSERT INTO `schema_migrations` (`version`,`note`)
VALUES ('V11','P1 权限码：engagement:* / approval:*，并按角色授权')
ON DUPLICATE KEY UPDATE `note`=VALUES(`note`);
