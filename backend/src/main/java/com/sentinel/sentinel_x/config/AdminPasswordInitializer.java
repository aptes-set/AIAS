package com.sentinel.sentinel_x.config;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.sentinel.sentinel_x.entity.UserAccount;
import com.sentinel.sentinel_x.mapper.UserAccountMapper;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.ApplicationArguments;
import org.springframework.boot.ApplicationRunner;
import org.springframework.core.annotation.Order;
import org.springframework.security.crypto.bcrypt.BCryptPasswordEncoder;
import org.springframework.stereotype.Component;

/**
 * 管理员占位密码重哈希：
 * 当部署链路无法在宿主机生成 BCrypt 哈希时，MySQL 初始化脚本会以
 * "$sentinel-plain$<明文>" 占位形式写入 admin 密码（该值不是合法 BCrypt
 * 摘要，无法登录）。本初始化器在 backend 启动时检测占位符：
 *   - 环境变量 ADMIN_PASSWORD 与占位明文一致 -> 用 BCrypt 重新哈希并落库；
 *   - 不一致或缺失 -> 保持占位（admin 无法登录，杜绝弱密码暴露），并输出
 *     明确的修复指引。
 * 处理完成后 must_change_password 仍为 1（首次登录强制改密）。
 */
@Component
@Order(2)
public class AdminPasswordInitializer implements ApplicationRunner {

    public static final String PLAIN_MARKER_PREFIX = "$sentinel-plain$";

    private static final Logger log = LoggerFactory.getLogger(AdminPasswordInitializer.class);

    private final UserAccountMapper userAccountMapper;
    private final BCryptPasswordEncoder passwordEncoder;

    public AdminPasswordInitializer(UserAccountMapper userAccountMapper, BCryptPasswordEncoder passwordEncoder) {
        this.userAccountMapper = userAccountMapper;
        this.passwordEncoder = passwordEncoder;
    }

    @Override
    public void run(ApplicationArguments args) {
        UserAccount admin = userAccountMapper.selectOne(
                new QueryWrapper<UserAccount>().eq("username", "admin"));
        if (admin == null || admin.getPassword() == null
                || !admin.getPassword().startsWith(PLAIN_MARKER_PREFIX)) {
            return;
        }

        String plain = admin.getPassword().substring(PLAIN_MARKER_PREFIX.length());
        String envPassword = envAdminPassword();

        if (envPassword != null && !envPassword.isBlank() && envPassword.equals(plain)) {
            admin.setPassword(passwordEncoder.encode(envPassword));
            userAccountMapper.updateById(admin);
            log.info("管理员占位密码已完成 BCrypt 重哈希（首次登录将强制修改密码）。");
        } else {
            log.error("检测到管理员密码为占位形式，但环境变量 ADMIN_PASSWORD 缺失或不匹配，"
                    + "admin 暂时无法登录（这是防止弱密码暴露的保护行为）。"
                    + "修复方式：在 .env / compose 中设置与初始化时一致的 ADMIN_PASSWORD 后重启 backend，"
                    + "或由其他管理员调用重置密码接口。");
        }
    }

    /** 读取 ADMIN_PASSWORD 环境变量（独立方法便于单元测试覆盖） */
    protected String envAdminPassword() {
        return System.getenv("ADMIN_PASSWORD");
    }

    /** 供单元测试校验占位值识别逻辑 */
    public boolean isPlainMarker(String password) {
        return password != null && password.startsWith(PLAIN_MARKER_PREFIX);
    }

    /** 供单元测试构造占位值 */
    public static String buildPlainMarker(String plain) {
        return PLAIN_MARKER_PREFIX + plain;
    }
}
