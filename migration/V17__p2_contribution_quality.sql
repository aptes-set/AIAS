-- V17：知识贡献自动质量评分（审核队列排序/筛选）
ALTER TABLE `knowledge_contribution`
  ADD COLUMN `quality_score` decimal(4,3) DEFAULT NULL
    COMMENT '自动质量评分 [0,1]' AFTER `status`;

INSERT INTO `schema_migrations` (`version`,`note`)
VALUES ('V17','P2：知识贡献质量评分')
ON DUPLICATE KEY UPDATE `note`=VALUES(`note`);
