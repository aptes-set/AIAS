-- V6：AI SaaS 商业化体系（模型管理 / Token 计费 / 积分钱包 / 订单 / 交易流水）
-- 适用：从 V1 基线 + V2~V5 升级的存量环境。
-- 本脚本可重复执行（幂等）：所有 DDL 均通过 INFORMATION_SCHEMA 探测，
-- 已存在的表会自动跳过，重复运行不会报错、不会改动业务数据。
-- 全新部署无需执行（init.sql 已包含本变更）。

-- =============================================================
-- 1. ai_models：AI 模型目录（价格单位：积分 / 千 token，合计输入+输出）
-- =============================================================
SET @tbl_exists = (
    SELECT COUNT(*) FROM INFORMATION_SCHEMA.TABLES
    WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'ai_models'
);
SET @ddl = IF(@tbl_exists = 0,
    'CREATE TABLE ai_models (
        id          BIGINT AUTO_INCREMENT PRIMARY KEY,
        provider    VARCHAR(32)  NOT NULL COMMENT ''提供方: openai/deepseek/qwen/claude/local'',
        model       VARCHAR(64)  NOT NULL COMMENT ''模型标识, 如 deepseek-chat'',
        display_name VARCHAR(64) NOT NULL DEFAULT '''' COMMENT ''前端展示名'',
        price       DECIMAL(10,4) NOT NULL DEFAULT 0 COMMENT ''单价: 积分/千token(输入+输出合计)'',
        status      VARCHAR(16)  NOT NULL DEFAULT ''enabled'' COMMENT ''enabled/disabled'',
        description VARCHAR(255) NOT NULL DEFAULT '''' COMMENT ''能力说明(供前端展示)'',
        create_time DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        update_time DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
        UNIQUE KEY uk_ai_models_model (model)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT=''AI 模型目录与计费单价'''',
    'SELECT ''skip: ai_models already exists'' AS notice');
PREPARE stmt FROM @ddl; EXECUTE stmt; DEALLOCATE PREPARE stmt;

-- =============================================================
-- 2. token_usage：AI 调用 Token 用量流水（真实计量，事后按模型单价计费）
-- =============================================================
SET @tbl_exists = (
    SELECT COUNT(*) FROM INFORMATION_SCHEMA.TABLES
    WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'token_usage'
);
SET @ddl = IF(@tbl_exists = 0,
    'CREATE TABLE token_usage (
        id            BIGINT AUTO_INCREMENT PRIMARY KEY,
        user_id       BIGINT       NOT NULL,
        provider      VARCHAR(32)  NOT NULL DEFAULT '''' COMMENT ''提供方'',
        model         VARCHAR(64)  NOT NULL COMMENT ''模型标识'',
        endpoint      VARCHAR(64)  NOT NULL DEFAULT '''' COMMENT ''AI 接口路径, 如 /api/v1/chat'',
        input_tokens  INT NOT NULL DEFAULT 0,
        output_tokens INT NOT NULL DEFAULT 0,
        cost          DECIMAL(12,4) NOT NULL DEFAULT 0 COMMENT ''本次消耗积分(向后兼容字段)'',
        credits       DECIMAL(12,4) NOT NULL DEFAULT 0 COMMENT ''本次实际扣减积分'',
        duration_ms   INT NOT NULL DEFAULT 0 COMMENT ''AI 调用耗时(毫秒)'',
        create_time   DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        KEY idx_token_usage_user_time (user_id, create_time),
        KEY idx_token_usage_model (model)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT=''AI Token 用量与计费流水'''',
    'SELECT ''skip: token_usage already exists'' AS notice');
PREPARE stmt FROM @ddl; EXECUTE stmt; DEALLOCATE PREPARE stmt;

-- =============================================================
-- 3. user_wallet：用户积分钱包（一人一账本；balance 允许业务侧精确到 4 位小数）
-- =============================================================
SET @tbl_exists = (
    SELECT COUNT(*) FROM INFORMATION_SCHEMA.TABLES
    WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'user_wallet'
);
SET @ddl = IF(@tbl_exists = 0,
    'CREATE TABLE user_wallet (
        id          BIGINT AUTO_INCREMENT PRIMARY KEY,
        user_id     BIGINT NOT NULL,
        balance     DECIMAL(14,4) NOT NULL DEFAULT 0 COMMENT ''积分余额'',
        total_charged DECIMAL(14,4) NOT NULL DEFAULT 0 COMMENT ''累计充值/赠送'',
        total_consumed DECIMAL(14,4) NOT NULL DEFAULT 0 COMMENT ''累计消费'',
        update_time DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
        create_time DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        UNIQUE KEY uk_user_wallet_user (user_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT=''用户积分钱包'''',
    'SELECT ''skip: user_wallet already exists'' AS notice');
PREPARE stmt FROM @ddl; EXECUTE stmt; DEALLOCATE PREPARE stmt;

-- =============================================================
-- 4. wallet_transaction：钱包流水（充值 / 消费 / 退款 / 赠送），余额可审计
-- =============================================================
SET @tbl_exists = (
    SELECT COUNT(*) FROM INFORMATION_SCHEMA.TABLES
    WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'wallet_transaction'
);
SET @ddl = IF(@tbl_exists = 0,
    'CREATE TABLE wallet_transaction (
        id            BIGINT AUTO_INCREMENT PRIMARY KEY,
        user_id       BIGINT NOT NULL,
        type          VARCHAR(16) NOT NULL COMMENT ''recharge/consume/refund/grant'',
        amount        DECIMAL(14,4) NOT NULL COMMENT ''变动积分(正负号表示方向)'',
        balance_after DECIMAL(14,4) NOT NULL COMMENT ''变动后余额'',
        ref_type      VARCHAR(24) NOT NULL DEFAULT '''' COMMENT ''关联对象: order/ai_call/system'',
        ref_id        VARCHAR(64) NOT NULL DEFAULT '''' COMMENT ''关联单号/流水ID'',
        remark        VARCHAR(255) NOT NULL DEFAULT '''',
        create_time   DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        KEY idx_wallet_txn_user_time (user_id, create_time)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT=''钱包交易流水'''',
    'SELECT ''skip: wallet_transaction already exists'' AS notice');
PREPARE stmt FROM @ddl; EXECUTE stmt; DEALLOCATE PREPARE stmt;

-- =============================================================
-- 5. orders：充值订单（微信/支付宝回调前 status=created；商户参数就绪前仅代码链路）
-- =============================================================
SET @tbl_exists = (
    SELECT COUNT(*) FROM INFORMATION_SCHEMA.TABLES
    WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'orders'
);
SET @ddl = IF(@tbl_exists = 0,
    'CREATE TABLE orders (
        id           BIGINT AUTO_INCREMENT PRIMARY KEY,
        out_trade_no VARCHAR(64)  NOT NULL COMMENT ''商户订单号(平台生成)'',
        user_id      BIGINT       NOT NULL,
        channel      VARCHAR(16)  NOT NULL COMMENT ''wechat/alipay/mock'',
        amount       DECIMAL(12,2) NOT NULL COMMENT ''充值金额(元)'',
        credits      DECIMAL(14,4) NOT NULL COMMENT ''到账积分(amount × 汇率)'',
        status       VARCHAR(16)  NOT NULL DEFAULT ''created'' COMMENT ''created/paid/failed/refunded/closed'',
        payment_time DATETIME     NULL COMMENT ''支付完成时间(回调写入)'',
        channel_trade_no VARCHAR(64) NOT NULL DEFAULT '''' COMMENT ''渠道流水号(回调写入)'',
        create_time  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        update_time  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
        UNIQUE KEY uk_orders_out_trade_no (out_trade_no),
        KEY idx_orders_user (user_id, create_time)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT=''充值订单'''',
    'SELECT ''skip: orders already exists'' AS notice');
PREPARE stmt FROM @ddl; EXECUTE stmt; DEALLOCATE PREPARE stmt;

-- =============================================================
-- 6. 种子数据：内置模型目录（价格单位：积分/千token，可经管理端调整）
-- =============================================================
INSERT INTO ai_models (provider, model, display_name, price, status, description) VALUES
    ('deepseek', 'deepseek-chat',   'DeepSeek Chat',      1.0000, 'enabled', '高性价比通用对话与代码分析'),
    ('qwen',     'qwen-plus',       '通义千问 Qwen-Plus', 2.0000, 'enabled', '阿里云通义千问，中文安全知识覆盖好'),
    ('openai',   'gpt-4o-mini',     'GPT-4o mini',        3.0000, 'enabled', 'OpenAI 轻量旗舰，综合能力强'),
    ('claude',   'claude-3-5-sonnet','Claude 3.5 Sonnet', 8.0000, 'enabled', 'Anthropic 长文本代码审计'),
    ('local',    'local-llm',       '本地模型 (Ollama)',  0.0000, 'enabled', '私有化部署，零积分消耗')
ON DUPLICATE KEY UPDATE display_name = VALUES(display_name);
