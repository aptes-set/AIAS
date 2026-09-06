package com.sentinel.sentinel_x.config;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.sentinel.sentinel_x.entity.UserAccount;
import com.sentinel.sentinel_x.mapper.UserAccountMapper;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.security.crypto.bcrypt.BCryptPasswordEncoder;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

/**
 * 管理员占位密码重哈希单元测试：占位密码 + 环境变量匹配 -> 重哈希落库；
 * 环境变量缺失 -> 保持占位（admin 无法登录，弱密码不暴露）。
 */
class AdminPasswordInitializerTest {

    private UserAccountMapper userAccountMapper;
    private BCryptPasswordEncoder passwordEncoder;
    private AdminPasswordInitializer initializer;
    private String envValue;

    @BeforeEach
    void setUp() {
        userAccountMapper = mock(UserAccountMapper.class);
        passwordEncoder = new BCryptPasswordEncoder();
        envValue = null;
        initializer = new AdminPasswordInitializer(userAccountMapper, passwordEncoder) {
            @Override
            protected String envAdminPassword() {
                return envValue;
            }
        };
    }

    @Test
    void shouldRehashPlaceholderWhenEnvMatches() {
        UserAccount admin = new UserAccount();
        admin.setId(1L);
        admin.setUsername("admin");
        admin.setPassword(AdminPasswordInitializer.buildPlainMarker("S3cretInitPass"));
        when(userAccountMapper.selectOne(any(QueryWrapper.class))).thenReturn(admin);
        envValue = "S3cretInitPass";

        initializer.run(null);

        verify(userAccountMapper).updateById(any(UserAccount.class));
        assertFalse(admin.getPassword().startsWith(AdminPasswordInitializer.PLAIN_MARKER_PREFIX));
        assertTrue(passwordEncoder.matches("S3cretInitPass", admin.getPassword()));
    }

    @Test
    void shouldKeepPlaceholderWhenEnvMissing() {
        UserAccount admin = new UserAccount();
        admin.setId(1L);
        admin.setUsername("admin");
        admin.setPassword(AdminPasswordInitializer.buildPlainMarker("S3cretInitPass"));
        when(userAccountMapper.selectOne(any(QueryWrapper.class))).thenReturn(admin);
        envValue = null;

        initializer.run(null);

        verify(userAccountMapper, never()).updateById(any(UserAccount.class));
        assertTrue(admin.getPassword().startsWith(AdminPasswordInitializer.PLAIN_MARKER_PREFIX));
    }

    @Test
    void shouldKeepPlaceholderWhenEnvMismatch() {
        UserAccount admin = new UserAccount();
        admin.setId(1L);
        admin.setUsername("admin");
        admin.setPassword(AdminPasswordInitializer.buildPlainMarker("S3cretInitPass"));
        when(userAccountMapper.selectOne(any(QueryWrapper.class))).thenReturn(admin);
        envValue = "AnotherPassword";

        initializer.run(null);

        verify(userAccountMapper, never()).updateById(any(UserAccount.class));
    }

    @Test
    void shouldDoNothingWhenPasswordIsNotPlaceholder() {
        UserAccount admin = new UserAccount();
        admin.setId(1L);
        admin.setUsername("admin");
        admin.setPassword(passwordEncoder.encode("NormalHashedPassword"));
        when(userAccountMapper.selectOne(any(QueryWrapper.class))).thenReturn(admin);

        initializer.run(null);

        verify(userAccountMapper, never()).updateById(any(UserAccount.class));
    }
}
