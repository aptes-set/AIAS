package com.sentinel.sentinel_x.config;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.sentinel.sentinel_x.entity.UserAccount;
import com.sentinel.sentinel_x.mapper.UserAccountMapper;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.mock.web.MockHttpServletResponse;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.core.context.SecurityContextHolder;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

/**
 * 强制改密拦截器单元测试：硬拦截业务接口、放行白名单与已改密用户。
 */
class MustChangePasswordInterceptorTest {

    private UserAccountMapper userAccountMapper;
    private MustChangePasswordInterceptor interceptor;

    @BeforeEach
    void setUp() {
        userAccountMapper = mock(UserAccountMapper.class);
        interceptor = new MustChangePasswordInterceptor(userAccountMapper,
                new com.fasterxml.jackson.databind.ObjectMapper());
        SecurityContextHolder.getContext().setAuthentication(
                new UsernamePasswordAuthenticationToken("admin", "N/A", java.util.List.of()));
    }

    @AfterEach
    void tearDown() {
        SecurityContextHolder.clearContext();
    }

    private void mockUser(int mustChangePassword) {
        UserAccount user = new UserAccount();
        user.setId(1L);
        user.setUsername("admin");
        user.setMustChangePassword(mustChangePassword);
        when(userAccountMapper.selectOne(any(QueryWrapper.class))).thenReturn(user);
    }

    @Test
    void shouldBlockBusinessApiWhenMustChangePassword() throws Exception {
        mockUser(1);
        MockHttpServletRequest request = new MockHttpServletRequest("GET", "/api/assets");
        request.setRequestURI("/api/assets");
        MockHttpServletResponse response = new MockHttpServletResponse();

        boolean allowed = interceptor.preHandle(request, response, new Object());

        assertFalse(allowed);
        assertEquals(403, response.getStatus());
        assertTrue(response.getContentAsString().contains("40301"));
        assertTrue(response.getContentAsString().contains("请先修改密码"));
    }

    @Test
    void shouldAllowPasswordChangeApi() throws Exception {
        mockUser(1);
        MockHttpServletRequest request = new MockHttpServletRequest("PUT", "/api/user/password");
        request.setRequestURI("/api/user/password");
        MockHttpServletResponse response = new MockHttpServletResponse();

        assertTrue(interceptor.preHandle(request, response, new Object()));
        assertEquals(200, response.getStatus());
    }

    @Test
    void shouldAllowWhitelistedProfileAndAuthPaths() throws Exception {
        mockUser(1);
        for (String uri : new String[]{"/api/user/profile", "/api/user/permissions",
                "/api/auth/logout", "/api/auth/refresh"}) {
            MockHttpServletRequest request = new MockHttpServletRequest("GET", uri);
            request.setRequestURI(uri);
            assertTrue(interceptor.preHandle(request, new MockHttpServletResponse(), new Object()),
                    uri + " 应在白名单中");
        }
    }

    @Test
    void shouldAllowNormalUserEverywhere() throws Exception {
        mockUser(0);
        MockHttpServletRequest request = new MockHttpServletRequest("GET", "/api/assets");
        request.setRequestURI("/api/assets");

        assertTrue(interceptor.preHandle(request, new MockHttpServletResponse(), new Object()));
    }

    @Test
    void shouldAllowOptionsRequests() throws Exception {
        mockUser(1);
        MockHttpServletRequest request = new MockHttpServletRequest("OPTIONS", "/api/assets");
        request.setRequestURI("/api/assets");

        assertTrue(interceptor.preHandle(request, new MockHttpServletResponse(), new Object()));
    }

    @Test
    void shouldAllowWhenUserNotFound() throws Exception {
        when(userAccountMapper.selectOne(any(QueryWrapper.class))).thenReturn(null);
        MockHttpServletRequest request = new MockHttpServletRequest("GET", "/api/assets");
        request.setRequestURI("/api/assets");

        assertTrue(interceptor.preHandle(request, new MockHttpServletResponse(), new Object()));
    }
}
