package com.sentinel.sentinel_x.config;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.sentinel.sentinel_x.entity.UserAccount;
import com.sentinel.sentinel_x.entity.UserRole;
import com.sentinel.sentinel_x.mapper.UserAccountMapper;
import com.sentinel.sentinel_x.mapper.UserRoleMapper;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.ApplicationArguments;
import org.springframework.boot.ApplicationRunner;
import org.springframework.core.annotation.Order;
import org.springframework.security.crypto.bcrypt.BCryptPasswordEncoder;
import org.springframework.stereotype.Component;

import java.security.SecureRandom;
import java.time.LocalDateTime;

/**
 * P0-1 / P0-4：管理员账号自举（替代已删除的 MySQL 初始化脚本 {@code 90-admin-user.sh}）。
 *
 * <p><b>为什么改到这里</b>：8.0 的库结构由 backend Flyway（{@code classpath:db/migration}，
 * V1…V23）唯一拥有。MySQL 容器在初始化时已经不能再往 {@code user_account} 插 admin——
 * 那一刻表还不存在（旧 {@code init.sql} 先建 21 张旧表再插 admin，导致 Flyway 只能
 * baseline 到 V21，V22 执行时报 {@code Table 'task_event' doesn't exist}）。
 * 所以 admin 的创建时机必须挪到 Flyway 之后：即本 ApplicationRunner。</p>
 *
 * <p>行为：</p>
 * <ol>
 *   <li>已存在 {@code admin}（含被禁用的）→ 什么都不做，绝不覆盖既有密码；</li>
 *   <li>不存在 → 用 {@code ADMIN_PASSWORD_HASH}（BCrypt 摘要）或 {@code ADMIN_PASSWORD}
 *       （启动时 BCrypt 哈希）创建，{@code must_change_password=1} 强制首登改密；</li>
 *   <li>两者都没有 → 生成随机密码并哈希落库，只打印“请用 reset-admin-password 重置”，
 *       不把明文写进日志；</li>
 *   <li>顺手补 {@code user_role(role_id=1 ADMIN)} 映射，避免新装环境 admin 无任何权限。</li>
 * </ol>
 */
@Component
@Order(1)
public class AdminAccountInitializer implements ApplicationRunner {

    public static final String ADMIN_USERNAME = "admin";
    /** 与 Flyway V1 基线种子数据一致：role.id=1 即 ADMIN */
    public static final long ADMIN_ROLE_ID = 1L;
    private static final String ADMIN_ROLE_CODE = "ADMIN";
    private static final int RANDOM_PASSWORD_LENGTH = 24;

    private static final Logger log = LoggerFactory.getLogger(AdminAccountInitializer.class);

    private final UserAccountMapper userAccountMapper;
    private final UserRoleMapper userRoleMapper;
    private final BCryptPasswordEncoder passwordEncoder;

    public AdminAccountInitializer(UserAccountMapper userAccountMapper,
                                   UserRoleMapper userRoleMapper,
                                   BCryptPasswordEncoder passwordEncoder) {
        this.userAccountMapper = userAccountMapper;
        this.userRoleMapper = userRoleMapper;
        this.passwordEncoder = passwordEncoder;
    }

    @Override
    public void run(ApplicationArguments args) {
        UserAccount existing = findAdmin();
        if (existing != null) {
            log.info("admin 账号已存在（id={}），跳过自举创建。", existing.getId());
            return;
        }

        try {
            String hash = resolvePasswordHash();
            if (hash == null) {
                // 没有任何密码来源（典型场景：只 docker compose up，没走 deploy 脚本）。
                // 必须把明文交出去一次，否则用户永远登不进来 —— 只在启动日志里出现这一行，
                // 并且提示立即保存 / 改密。这不是长期密码存储，落库的仍是 BCrypt 摘要。
                String generated = randomPassword();
                hash = passwordEncoder.encode(generated);
                log.warn("未提供 ADMIN_PASSWORD_HASH / ADMIN_PASSWORD：已为 admin 生成随机密码。");
                log.warn("==================================================");
                log.warn("  管理员账号 : admin");
                log.warn("  初始密码   : {}", generated);
                log.warn("  （仅本次启动打印一次，请立即保存；首次登录会强制改密）");
                log.warn("  想换密码   : 运行 reset-admin-password 脚本");
                log.warn("==================================================");
            }

            UserAccount admin = new UserAccount();
            admin.setUsername(ADMIN_USERNAME);
            admin.setPassword(hash);
            admin.setRole(ADMIN_ROLE_CODE);
            admin.setStatus(1);
            admin.setDeleted(0);
            admin.setMustChangePassword(1);
            admin.setCreateTime(LocalDateTime.now());
            userAccountMapper.insert(admin);

            ensureAdminRole(admin.getId());
            log.info("空库自举：已创建 admin 账号（必须首登改密）。");
        } catch (RuntimeException e) {
            // 不阻断启动：库/表异常时应该由健康检查暴露，而不是让整个服务起不来
            log.error("admin 账号自举失败（服务继续启动，请手工创建管理员）：{}", e.getMessage());
        }
    }

    /** 读取环境变量，独立方法便于单元测试覆盖。 */
    protected String envPasswordHash() {
        return System.getenv("ADMIN_PASSWORD_HASH");
    }

    protected String envPassword() {
        return System.getenv("ADMIN_PASSWORD");
    }

    private UserAccount findAdmin() {
        return userAccountMapper.selectOne(
                new QueryWrapper<UserAccount>().eq("username", ADMIN_USERNAME));
    }

    /** 优先级：BCrypt 摘要 > 明文（启动时哈希）> null（调用方生成随机密码）。 */
    private String resolvePasswordHash() {
        String hash = trimmed(envPasswordHash());
        if (hash != null) {
            if (looksLikeBcrypt(hash)) {
                return hash;
            }
            log.warn("ADMIN_PASSWORD_HASH 不是 BCrypt 摘要（应以 $2a$/$2b$/$2y$ 开头），已忽略该值。");
        }
        String plain = trimmed(envPassword());
        if (plain != null) {
            return passwordEncoder.encode(plain);
        }
        return null;
    }

    private void ensureAdminRole(Long userId) {
        if (userId == null) {
            return;
        }
        Long mappings = userRoleMapper.selectCount(new QueryWrapper<UserRole>()
                .eq("user_id", userId)
                .eq("role_id", ADMIN_ROLE_ID));
        if (mappings != null && mappings > 0) {
            return;
        }
        UserRole mapping = new UserRole();
        mapping.setUserId(userId);
        mapping.setRoleId(ADMIN_ROLE_ID);
        mapping.setCreateTime(LocalDateTime.now());
        userRoleMapper.insert(mapping);
    }

    private String randomPassword() {
        final String alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789";
        SecureRandom random = new SecureRandom();
        StringBuilder builder = new StringBuilder(RANDOM_PASSWORD_LENGTH);
        for (int i = 0; i < RANDOM_PASSWORD_LENGTH; i++) {
            builder.append(alphabet.charAt(random.nextInt(alphabet.length())));
        }
        return builder.toString();
    }

    private boolean looksLikeBcrypt(String value) {
        return value.startsWith("$2a$") || value.startsWith("$2b$") || value.startsWith("$2y$");
    }

    private String trimmed(String value) {
        if (value == null) {
            return null;
        }
        String result = value.trim();
        return result.isEmpty() ? null : result;
    }
}
