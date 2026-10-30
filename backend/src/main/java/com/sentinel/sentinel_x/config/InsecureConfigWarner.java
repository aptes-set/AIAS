package com.sentinel.sentinel_x.config;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.ApplicationArguments;
import org.springframework.boot.ApplicationRunner;
import org.springframework.core.annotation.Order;
import org.springframework.stereotype.Component;

import java.util.List;

/**
 * 启动时安全配置自检：在应用对外提供服务前识别"仓库可见的默认密钥/弱凭据"。
 *
 * 检查项：
 *  1. JWT_SECRET 是否仍为 application.yml 中的已知默认值（公网可伪造任意用户 token，最高危）；
 *  2. 数据库口令是否为 root/空；
 *  3. CORS 是否处于全放开（"*"）模式。
 *
 * 命中时输出醒目的 ERROR 日志与修复指引；设置 security.enforce-strict-config=true
 * （生产推荐）则直接抛异常拒绝启动，杜绝带默认密钥上线。
 */
@Component
@Order(1)
public class InsecureConfigWarner implements ApplicationRunner {

    private static final Logger log = LoggerFactory.getLogger(InsecureConfigWarner.class);

    /** application.yml 中保留的 JWT 默认值前缀（命中即视为未替换） */
    private static final String DEFAULT_JWT_SECRET_MARKER = "YourRandomlyGeneratedSecureKey";

    private static final List<String> WEAK_DB_PASSWORDS = List.of("root", "", "123456", "password", "admin");

    @Value("${jwt.secret:}")
    private String jwtSecret;

    @Value("${spring.datasource.password:}")
    private String dbPassword;

    @Value("${cors.allowed-origins:}")
    private String corsOrigins;

    /** 是否在生产严格模式：命中默认密钥直接拒绝启动 */
    @Value("${security.enforce-strict-config:false}")
    private boolean enforceStrictConfig;

    @Override
    public void run(ApplicationArguments args) {
        List<String> violations = new java.util.ArrayList<>();

        if (jwtSecret == null || jwtSecret.isBlank()
                || jwtSecret.contains(DEFAULT_JWT_SECRET_MARKER)) {
            violations.add("JWT_SECRET 仍为代码内置默认值（公网可伪造任意用户 token）。"
                    + "修复：启动环境变量注入 openssl rand -base64 64 生成的随机值，"
                    + "或 .env 中设置 JWT_SECRET（compose 部署已自动注入）。");
        } else if (jwtSecret.getBytes(java.nio.charset.StandardCharsets.UTF_8).length < 32) {
            // jjwt 0.12 对 HS256 要求 >= 256-bit key；短密钥会在签发/解析时抛
            // WeakKeyException 导致全站登录 500，必须在启动期显式拒绝/告警。
            violations.add("JWT_SECRET 长度不足 32 字节，HS256 会抛 WeakKeyException 导致认证 500。"
                    + "修复：使用 openssl rand -base64 64 生成至少 32 字节的密钥。");
        }
        if (WEAK_DB_PASSWORDS.contains(dbPassword == null ? "" : dbPassword.trim())) {
            violations.add("数据库口令为弱口令/空。修复：设置环境变量 MYSQL_PASSWORD（或 .env），"
                    + "并在 MySQL 侧同步修改账号密码。");
        }
        if (corsOrigins != null && corsOrigins.trim().equals("*")) {
            violations.add("CORS 处于全放开（*）模式，任意站点可携带凭据跨域调用。"
                    + "修复：cors.allowed-origins / CORS_ALLOWED_ORIGINS 收敛为具体域名。");
        }

        if (violations.isEmpty()) {
            log.info("安全配置自检通过：JWT 密钥已自定义、数据库口令非弱口令、CORS 未全放开。");
            return;
        }

        log.error("============================================================");
        log.error(" 检测到 {} 项不安全配置，公开部署前必须修复：", violations.size());
        for (int i = 0; i < violations.size(); i++) {
            log.error("  {}. {}", i + 1, violations.get(i));
        }
        log.error(" 设置 security.enforce-strict-config=true 可让应用在此直接拒绝启动。");
        log.error("============================================================");

        if (enforceStrictConfig) {
            throw new IllegalStateException("存在不安全配置（默认密钥/弱口令），已拒绝启动。"
                    + "详情见上方 ERROR 日志。");
        }
    }
}
