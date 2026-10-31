-- V16：审批作用域（once=只批这次 / task=本任务同类都批）
-- 幂等说明：迁移只执行一次；新装用户由 init.sql 直接建好列。

ALTER TABLE `approval_request`
  ADD COLUMN `scope` varchar(16) NOT NULL DEFAULT 'once'
    COMMENT 'once|task' AFTER `status`,
  ADD COLUMN `consumed_at` datetime DEFAULT NULL
    COMMENT 'once 审批被消费的时间' AFTER `scope`;

ALTER TABLE `approval_request`
  ADD CONSTRAINT `ck_appr_scope` CHECK (`scope` IN ('once','task'));

INSERT INTO `schema_migrations` (`version`,`note`)
VALUES ('V16','P1：审批作用域 once/task + 消费时间')
ON DUPLICATE KEY UPDATE `note`=VALUES(`note`);
