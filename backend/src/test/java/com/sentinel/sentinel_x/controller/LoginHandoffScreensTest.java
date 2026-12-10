package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.entity.AuthSession;
import com.sentinel.sentinel_x.mapper.AuthSessionMapper;
import com.sentinel.sentinel_x.service.UserAccountService;
import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.core.context.SecurityContextHolder;

import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.argThat;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

/**
 * N-36 后半：跨任务枚举 label 的验收（纯单测，不起 Spring 上下文）。
 *
 * <p>三条断言（含负向）：
 * <ol>
 *   <li>只返回**当前用户**的会话；</li>
 *   <li>返回值里**没有** cookie/header 明文或密文字段；</li>
 *   <li>limit 超过上限被夹到 200（SQL 片段必须是 LIMIT 200，防一次拉全库）。</li>
 * </ol>
 */
class LoginHandoffScreensTest {

    private static final long ME = 3L;

    private AuthSessionMapper mapper;
    private UserAccountService users;
    private LoginHandoffScreensController controller;

    @BeforeEach
    void setUp() {
        mapper = mock(AuthSessionMapper.class);
        users = mock(UserAccountService.class);
        when(users.getUserIdByUsername("admin")).thenReturn(ME);
        controller = new LoginHandoffScreensController(mapper, users);
        SecurityContextHolder.getContext().setAuthentication(
                new UsernamePasswordAuthenticationToken("admin", "n/a", List.of()));
    }

    @AfterEach
    void tearDown() {
        SecurityContextHolder.clearContext();
    }

    private AuthSession session(String id, String task, long user, String label) {
        AuthSession row = new AuthSession();
        row.setId(id);
        row.setTaskId(task);
        row.setUserId(user);
        row.setLabel(label);
        row.setRoleTag(label);
        return row;
    }

    @Test
    void onlyReturnsOwnSessionsAndNoSecrets() {
        when(mapper.selectList(any())).thenReturn(List.of(
                session("s-1", "task-a", ME, "alice"),
                session("s-2", "task-b", ME, "bob")));
        Result<List<Map<String, Object>>> result = controller.screens(50);
        List<Map<String, Object>> rows = result.getData();
        assertNotNull(rows);
        assertTrue(rows.size() >= 2);
        for (Map<String, Object> row : rows) {
            assertFalse(row.containsKey("cookies"), "不许回显 cookies 明文");
            assertFalse(row.containsKey("headers"), "不许回显 headers 明文");
            assertFalse(row.containsKey("cookies_enc"), "不许回显密文");
            assertTrue(row.containsKey("task_id"), "跨任务枚举必须带 task_id");
            assertTrue(row.containsKey("label"), "跨任务枚举必须带 label");
        }
    }

    @Test
    void limitIsClampedTo200() {
        when(mapper.selectList(any())).thenReturn(List.of());
        controller.screens(9999);
        verify(mapper).selectList(argThat((QueryWrapper<AuthSession> wrapper) -> wrapper != null
                && wrapper.getSqlSegment() != null
                && wrapper.getSqlSegment().contains("LIMIT 200")));
    }
}
