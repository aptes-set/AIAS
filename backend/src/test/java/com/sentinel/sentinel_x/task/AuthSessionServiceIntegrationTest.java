package com.sentinel.sentinel_x.task;

import com.sentinel.sentinel_x.common.ContractException;
import com.sentinel.sentinel_x.dto.TaskCreateRequest;
import com.sentinel.sentinel_x.dto.TaskView;
import com.sentinel.sentinel_x.entity.AuthSession;
import com.sentinel.sentinel_x.mapper.AuthSessionMapper;
import com.sentinel.sentinel_x.service.AuthSessionService;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.transaction.annotation.Transactional;

import java.time.LocalDateTime;
import java.util.List;
import java.util.Map;
import java.util.UUID;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * P7-1 验收：auth_session 的加密落库 / 归属隔离 / TTL。
 *
 * <p>契约 docs/contracts/v8/P7-CONTRACT.md：I2（只存密文）、I3（跨 task 404）、
 * I4（过期即不可用）。负向用例在 {@code crossTask*} / {@code expired*} /
 * {@code revokedIsNotUsable}——"该拒的必须拒"。</p>
 */
@SpringBootTest
@Transactional
class AuthSessionServiceIntegrationTest {

    private static final long USER_ID = 1L;

    @Autowired
    private TaskRuntimeService taskRuntimeService;

    @Autowired
    private AuthSessionService authSessionService;

    @Autowired
    private AuthSessionMapper authSessionMapper;

    private String newTask(String target) {
        TaskCreateRequest request = new TaskCreateRequest();
        request.setTarget(target);
        TaskView view = taskRuntimeService.create(USER_ID, request);
        return view.getTaskId();
    }

    private Map<String, Object> newSession(String taskId, String label, String cookieValue) {
        return authSessionService.create(taskId, USER_ID, Map.of(
                "label", label,
                "roleTag", "user",
                "cookies", Map.of("labsess", cookieValue, "flavor", "lab"),
                "headers", Map.of("X-Lab-Role", "user"),
                "ttlSeconds", 600));
    }

    // ------------------------------------------------------------------ I2 加密落库

    @Test
    void cookiesAndHeadersAreStoredAsCiphertextOnly() {
        String taskId = newTask("https://p7-cipher.example");
        String marker = "P7PLAIN" + UUID.randomUUID().toString().replace("-", "");
        Map<String, Object> created = newSession(taskId, "reader", marker);
        String sessionId = String.valueOf(created.get("id"));

        AuthSession row = authSessionMapper.selectById(sessionId);
        assertNotNull(row, "会话必须真的落库");
        assertNotNull(row.getCookiesEnc(), "cookies_enc 不能为空");
        assertNotNull(row.getHeadersEnc(), "headers_enc 不能为空");

        // 契约 I2：DB 列里不允许出现明文 cookie 值
        assertFalse(row.getCookiesEnc().contains(marker),
                "cookies_enc 里出现了明文 cookie 值：" + row.getCookiesEnc());
        assertFalse(row.getHeadersEnc().contains("X-Lab-Role"),
                "headers_enc 里出现了明文 header 名");
        assertFalse(row.getCookiesEnc().contains("labsess"),
                "cookies_enc 里出现了明文 cookie 名");

        // AI 侧读回时仍是明文（服务端解密，不出后端）
        Map<String, Object> forAi = authSessionService.getDecrypted(taskId, sessionId);
        @SuppressWarnings("unchecked")
        Map<String, Object> cookies = (Map<String, Object>) forAi.get("cookies");
        assertEquals(marker, cookies.get("labsess"));
        assertEquals("user", forAi.get("role_tag"));
    }

    @Test
    void publicListNeverExposesValues() {
        String taskId = newTask("https://p7-list.example");
        String marker = "P7LIST" + UUID.randomUUID().toString().replace("-", "");
        newSession(taskId, "admin", marker);

        List<Map<String, Object>> sessions = authSessionService.list(taskId, USER_ID);
        assertEquals(1, sessions.size());
        Map<String, Object> view = sessions.get(0);
        assertTrue(view.containsKey("cookies_count"));
        assertFalse(view.containsKey("cookies"), "列表不能带 cookies 明文");
        assertFalse(String.valueOf(view).contains(marker), "列表响应里出现了明文 cookie 值");
    }

    // ------------------------------------------------------------------ I3 跨 task 404

    @Test
    void crossTaskReadIsRejectedWith404() {
        String taskA = newTask("https://p7-task-a.example");
        String taskB = newTask("https://p7-task-b.example");
        String sessionId = String.valueOf(newSession(taskA, "victim", "S3CRET").get("id"));

        ContractException read = assertThrows(ContractException.class,
                () -> authSessionService.getDecrypted(taskB, sessionId),
                "用别的 task 读会话必须拒绝");
        assertEquals(404, read.getStatus(), "跨 task 读必须是 404（不是 200/403）");

        ContractException revoke = assertThrows(ContractException.class,
                () -> authSessionService.revoke(taskB, USER_ID, sessionId),
                "用别的 task 吊销会话必须拒绝");
        assertEquals(404, revoke.getStatus());

        assertTrue(authSessionService.list(taskB, USER_ID).isEmpty(),
                "任务 B 的会话列表不能出现任务 A 的会话");
        // 原任务仍然可用（负向操作没有副作用）
        assertEquals("victim",
                authSessionService.getDecrypted(taskA, sessionId).get("label"));
    }

    @Test
    void unknownSessionIdIsRejectedWith404() {
        String taskId = newTask("https://p7-unknown.example");
        ContractException ex = assertThrows(ContractException.class,
                () -> authSessionService.getDecrypted(taskId, "no-such-session"));
        assertEquals(404, ex.getStatus());
        assertEquals("SESSION_NOT_FOUND", ex.getCode());
    }

    // ------------------------------------------------------------------ I4 TTL

    @Test
    void expiredSessionIsNotUsableEvenInternally() {
        String taskId = newTask("https://p7-ttl.example");
        String sessionId = String.valueOf(newSession(taskId, "shortlived", "TTLCOOKIE").get("id"));

        AuthSession row = authSessionMapper.selectById(sessionId);
        row.setExpiresAt(LocalDateTime.now().minusSeconds(5));
        authSessionMapper.updateById(row);

        ContractException ex = assertThrows(ContractException.class,
                () -> authSessionService.getDecrypted(taskId, sessionId),
                "过期会话内部也不能用");
        assertEquals(404, ex.getStatus());

        // 列表仍能看到这条记录，但必须标成不可用（审计要看得见）
        List<Map<String, Object>> sessions = authSessionService.list(taskId, USER_ID);
        assertEquals(1, sessions.size());
        assertEquals(false, sessions.get(0).get("active"));
    }

    @Test
    void revokedSessionIsNotUsable() {
        String taskId = newTask("https://p7-revoke.example");
        String sessionId = String.valueOf(newSession(taskId, "revoked", "REVOKECOOKIE").get("id"));

        authSessionService.revoke(taskId, USER_ID, sessionId);

        ContractException ex = assertThrows(ContractException.class,
                () -> authSessionService.getDecrypted(taskId, sessionId));
        assertEquals(404, ex.getStatus());
    }

    @Test
    void purgeExpiredRemovesStaleRowsButKeepsFreshOnes() {
        String taskId = newTask("https://p7-purge.example");
        String stale = String.valueOf(newSession(taskId, "stale", "STALE").get("id"));
        String fresh = String.valueOf(newSession(taskId, "fresh", "FRESH").get("id"));

        AuthSession row = authSessionMapper.selectById(stale);
        row.setExpiresAt(LocalDateTime.now().minusHours(48));
        authSessionMapper.updateById(row);

        assertTrue(authSessionService.purgeExpired() >= 1, "过期+超宽限期的记录应被清理");
        assertNull(authSessionMapper.selectById(stale), "过期记录应被物理删除");
        assertNotNull(authSessionMapper.selectById(fresh), "未过期记录不能被误删");
    }

    // ------------------------------------------------------------------ 覆盖写

    @Test
    void sameLabelReplacesInsteadOfDuplicating() {
        String taskId = newTask("https://p7-upsert.example");
        newSession(taskId, "same", "FIRST");
        Map<String, Object> second = newSession(taskId, "same", "SECOND");

        assertEquals(true, second.get("replaced"));
        assertEquals(1, authSessionService.list(taskId, USER_ID).size(),
                "同一 (task,label) 只能有一条");
        @SuppressWarnings("unchecked")
        Map<String, Object> cookies = (Map<String, Object>) authSessionService
                .getDecrypted(taskId, String.valueOf(second.get("id"))).get("cookies");
        assertEquals("SECOND", cookies.get("labsess"), "覆盖后应是新 cookie");
    }
}
