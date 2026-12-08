-- AIAS P2 收口：登录设备标识列宽。
--
-- 背景：user_account.device_code 原为 VARCHAR(128)，后端把浏览器 User-Agent 直接写库。
-- headless 浏览器 / 移动端 / 内嵌 WebView 的 UA 常见 200+ 字符，导致合法登录在
-- UPDATE user_account 时抛 Data truncation（HTTP 500）。这里把列宽放宽到 512，
-- 代码侧同时做按列宽截断（UserAccountServiceImpl#login）。
ALTER TABLE user_account
  MODIFY COLUMN device_code VARCHAR(512) NULL;
