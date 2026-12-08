package com.sentinel.sentinel_x.config;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.sentinel.sentinel_x.entity.UserAccount;
import com.sentinel.sentinel_x.entity.UserRole;
import com.sentinel.sentinel_x.mapper.UserAccountMapper;
import com.sentinel.sentinel_x.mapper.UserRoleMapper;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.security.crypto.bcrypt.BCryptPasswordEncoder;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.doAnswer;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

/**
 * P0-1 单元测试：空库（Flyway 刚建完表、还没有任何 user_account 行）时，
 * backend 必须自己把 admin 建出来，否则全新部署装完就没有可登录账号。
 */
class AdminAccountInitializerTest {

    private static final long ADMIN_ID = 7L;

    private UserAccountMapper userAccountMapper;
    private UserRoleMapper userRoleMapper;
    private BCryptPasswordEncoder passwordEncoder;
    private AdminAccountInitializer initializer;
    private String envHash;
    private String envPlain;

    @BeforeEach
    void setUp() {
        userAccountMapper = mock(UserAccountMapper.class);
        userRoleMapper = mock(UserRoleMapper.class);
        passwordEncoder = new BCryptPasswordEncoder();
        envHash = null;
        envPlain = null;

        doAnswer(invocation -> {
            UserAccount account = invocation.getArgument(0);
            account.setId(ADMIN_ID);
            return 1;
        }).when(userAccountMapper).insert(any(UserAccount.class));
        when(userRoleMapper.selectCount(any(QueryWrapper.class))).thenReturn(0L);

        initializer = new AdminAccountInitializer(userAccountMapper, userRoleMapper, passwordEncoder) {
            @Override
            protected String envPasswordHash() {
                return envHash;
            }

            @Override
            protected String envPassword() {
                return envPlain;
            }
        };
    }

    @Test
    void createsAdminFromPlainEnvPassword() {
        when(userAccountMapper.selectOne(any(QueryWrapper.class))).thenReturn(null);
        envPlain = "InitPass2026!";

        initializer.run(null);

        UserAccount captured = captureInsert();
        assertEquals("admin", captured.getUsername());
        assertEquals(1, captured.getStatus());
        assertEquals(0, captured.getDeleted());
        assertEquals(1, captured.getMustChangePassword());
        assertEquals("ADMIN", captured.getRole());
        assertTrue(passwordEncoder.matches("InitPass2026!", captured.getPassword()),
                "落库必须是 BCrypt 摘要，不能是明文");

        ArgumentCaptor<UserRole> roleCaptor = ArgumentCaptor.forClass(UserRole.class);
        verify(userRoleMapper).insert(roleCaptor.capture());
        assertEquals(ADMIN_ID, roleCaptor.getValue().getUserId());
        assertEquals(1L, roleCaptor.getValue().getRoleId());
    }

    @Test
    void prefersProvidedBcryptHash() {
        when(userAccountMapper.selectOne(any(QueryWrapper.class))).thenReturn(null);
        String hash = passwordEncoder.encode("HashFromEnv!");
        envHash = hash;
        envPlain = "PlainShouldNotWin";

        initializer.run(null);

        UserAccount captured = captureInsert();
        assertEquals(hash, captured.getPassword(), "ADMIN_PASSWORD_HASH 优先于 ADMIN_PASSWORD");
        assertTrue(passwordEncoder.matches("HashFromEnv!", captured.getPassword()));
    }

    @Test
    void ignoresInvalidHashAndFallsBackToPlainPassword() {
        when(userAccountMapper.selectOne(any(QueryWrapper.class))).thenReturn(null);
        envHash = "not-a-bcrypt-hash";
        envPlain = "FallbackPass2026!";

        initializer.run(null);

        UserAccount captured = captureInsert();
        assertTrue(captured.getPassword().startsWith("$2"), "非法摘要必须被忽略并重新哈希明文");
        assertTrue(passwordEncoder.matches("FallbackPass2026!", captured.getPassword()));
    }

    @Test
    void generatesRandomHashedPasswordWhenNoEnvProvided() {
        when(userAccountMapper.selectOne(any(QueryWrapper.class))).thenReturn(null);

        initializer.run(null);

        UserAccount captured = captureInsert();
        assertNotNull(captured.getPassword());
        assertTrue(captured.getPassword().startsWith("$2"), "无环境变量时也不能落明文/空密码");
        assertEquals(1, captured.getMustChangePassword());
    }

    @Test
    void neverTouchesExistingAdmin() {
        UserAccount admin = new UserAccount();
        admin.setId(1L);
        admin.setUsername("admin");
        admin.setPassword("$2a$10$existinghash");
        when(userAccountMapper.selectOne(any(QueryWrapper.class))).thenReturn(admin);

        initializer.run(null);

        verify(userAccountMapper, never()).insert(any(UserAccount.class));
        verify(userRoleMapper, never()).insert(any(UserRole.class));
    }

    @Test
    void doesNotDuplicateExistingAdminRoleMapping() {
        when(userAccountMapper.selectOne(any(QueryWrapper.class))).thenReturn(null);
        when(userRoleMapper.selectCount(any(QueryWrapper.class))).thenReturn(1L);
        envPlain = "InitPass2026!";

        initializer.run(null);

        verify(userAccountMapper).insert(any(UserAccount.class));
        verify(userRoleMapper, never()).insert(any(UserRole.class));
    }

    private UserAccount captureInsert() {
        ArgumentCaptor<UserAccount> captor = ArgumentCaptor.forClass(UserAccount.class);
        verify(userAccountMapper).insert(captor.capture());
        return captor.getValue();
    }
}
