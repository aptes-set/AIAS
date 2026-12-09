-- SHOW CREATE TABLE `finding` verbatim capture
-- database: aias   exported_at: 2026-12-09 17:39:33
DROP TABLE IF EXISTS `finding`;
CREATE TABLE `finding` (
  `id` bigint NOT NULL AUTO_INCREMENT,
  `confidence` double DEFAULT NULL,
  `severity` varchar(16) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `status` varchar(32) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `verified_by` varchar(16) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  PRIMARY KEY (`id`),
  CONSTRAINT `ck_finding_conf` CHECK (((`confidence` is null) or ((`confidence` >= 0) and (`confidence` <= 1)))),
  CONSTRAINT `ck_finding_severity` CHECK ((`severity` in (_utf8mb4'critical',_utf8mb4'high',_utf8mb4'medium',_utf8mb4'low',_utf8mb4'info'))),
  CONSTRAINT `ck_finding_status` CHECK ((`status` in (_utf8mb4'candidate',_utf8mb4'confirmed',_utf8mb4'needs_human',_utf8mb4'false_positive'))),
  CONSTRAINT `ck_finding_verified` CHECK ((`verified_by` in (_utf8mb4'auto',_utf8mb4'human')))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='D2 占位表（空）：保持 V1 baseline 幂等守卫可用；旧数据见 legacy_finding_20261209';
