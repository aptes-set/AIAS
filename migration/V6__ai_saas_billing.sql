-- V6：AI SaaS 商业化体系（模型管理 / Token 计费 / 积分钱包 / 订单 / 交易流水）
-- 适用：从 V1 基线 + V2~V5 升级的存量环境。
--
-- 【2026-10-30 重写】原版本用 PREPARE + 多行字符串拼 DDL，每个 CREATE 分支末尾的
-- 转义引号数量为 4（应为 3），导致 @ddl 字符串未正确闭合、脚本**从未执行成功**。
-- 因为全新部署走 init.sql 已包含这些表，这个 bug 一直没暴露；一旦有人真的做
-- V1→V6 升级就会在第一条语句失败。
-- 现改为 `CREATE TABLE IF NOT EXISTS`：幂等由 DDL 自身保证，不再依赖动态 SQL。
-- 表结构与 init.sql 完全一致（本文件由 init.sql 提取生成）。
--
-- 全新部署无需执行本脚本（init.sql 已包含本变更）。

CREATE TABLE IF NOT EXISTS `ai_models` (
  `id` bigint NOT NULL AUTO_INCREMENT,
  `provider` varchar(32) NOT NULL COMMENT 'Provider',
  `model` varchar(64) NOT NULL COMMENT 'Model',
  `display_name` varchar(64) NOT NULL DEFAULT '' COMMENT 'Display Name',
  `price` decimal(10,4) NOT NULL DEFAULT '0.0000' COMMENT 'Price',
  `status` varchar(16) NOT NULL DEFAULT 'enabled' COMMENT 'enabled/disabled',
  `description` varchar(255) NOT NULL DEFAULT '' COMMENT 'Description',
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_ai_models_model` (`model`)
) ENGINE=InnoDB AUTO_INCREMENT=6 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `token_usage` (
  `id` bigint NOT NULL AUTO_INCREMENT,
  `user_id` bigint NOT NULL,
  `provider` varchar(32) NOT NULL DEFAULT '' COMMENT 'Provider',
  `model` varchar(64) NOT NULL COMMENT 'Model',
  `endpoint` varchar(64) NOT NULL DEFAULT '' COMMENT 'Endpoint',
  `input_tokens` int NOT NULL DEFAULT '0',
  `output_tokens` int NOT NULL DEFAULT '0',
  `cost` decimal(12,4) NOT NULL DEFAULT '0.0000' COMMENT 'Cost',
  `credits` decimal(12,4) NOT NULL DEFAULT '0.0000' COMMENT 'Credits',
  `duration_ms` int NOT NULL DEFAULT '0' COMMENT 'Duration Ms',
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `idx_token_usage_user_time` (`user_id`,`create_time`),
  KEY `idx_token_usage_model` (`model`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `user_wallet` (
  `id` bigint NOT NULL AUTO_INCREMENT,
  `user_id` bigint NOT NULL,
  `balance` decimal(14,4) NOT NULL DEFAULT '0.0000' COMMENT 'Balance',
  `total_charged` decimal(14,4) NOT NULL DEFAULT '0.0000' COMMENT 'Total Charged',
  `total_consumed` decimal(14,4) NOT NULL DEFAULT '0.0000' COMMENT 'Total Consumed',
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_user_wallet_user` (`user_id`)
) ENGINE=InnoDB AUTO_INCREMENT=3 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `wallet_transaction` (
  `id` bigint NOT NULL AUTO_INCREMENT,
  `user_id` bigint NOT NULL,
  `type` varchar(16) NOT NULL COMMENT 'recharge/consume/refund/grant',
  `amount` decimal(14,4) NOT NULL COMMENT 'Amount',
  `balance_after` decimal(14,4) NOT NULL COMMENT 'Balance After',
  `ref_type` varchar(24) NOT NULL DEFAULT '' COMMENT 'Ref Type',
  `ref_id` varchar(64) NOT NULL DEFAULT '' COMMENT 'Ref ID',
  `remark` varchar(255) NOT NULL DEFAULT '',
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `idx_wallet_txn_user_time` (`user_id`,`create_time`)
) ENGINE=InnoDB AUTO_INCREMENT=20 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `orders` (
  `id` bigint NOT NULL AUTO_INCREMENT,
  `out_trade_no` varchar(64) NOT NULL COMMENT 'Out Trade No',
  `user_id` bigint NOT NULL,
  `channel` varchar(16) NOT NULL COMMENT 'wechat/alipay/mock',
  `amount` decimal(12,2) NOT NULL COMMENT 'Amount',
  `credits` decimal(14,4) NOT NULL COMMENT 'Credits',
  `status` varchar(16) NOT NULL DEFAULT 'created' COMMENT 'created/paid/failed/refunded/closed',
  `payment_time` datetime DEFAULT NULL COMMENT 'Payment Time',
  `channel_trade_no` varchar(64) NOT NULL DEFAULT '' COMMENT 'Channel Trade No',
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_orders_out_trade_no` (`out_trade_no`),
  KEY `idx_orders_user` (`user_id`,`create_time`)
) ENGINE=InnoDB AUTO_INCREMENT=4 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- =============================================================
-- 6. 种子数据：内置模型目录（价格单位：积分/千token，可经管理端调整）
-- =============================================================
INSERT INTO ai_models (provider, model, display_name, price, status, description) VALUES
    ('deepseek', 'deepseek-chat',    'DeepSeek Chat',      1.0000, 'enabled', '高性价比通用对话与代码分析'),
    ('qwen',     'qwen-plus',        '通义千问 Qwen-Plus', 2.0000, 'enabled', '阿里云通义千问，中文安全知识覆盖好'),
    ('openai',   'gpt-4o-mini',      'GPT-4o mini',        3.0000, 'enabled', 'OpenAI 轻量旗舰，综合能力强'),
    ('claude',   'claude-3-5-sonnet','Claude 3.5 Sonnet', 8.0000, 'enabled', 'Anthropic 长文本代码审计'),
    ('local',    'local-llm',        '本地模型 (Ollama)',  0.0000, 'enabled', '私有化部署，零积分消耗')
ON DUPLICATE KEY UPDATE display_name = VALUES(display_name);
