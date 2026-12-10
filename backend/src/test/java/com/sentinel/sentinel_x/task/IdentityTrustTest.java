package com.sentinel.sentinel_x.task;

import com.sentinel.sentinel_x.common.ContractException;
import com.sentinel.sentinel_x.entity.AuthSession;
import com.sentinel.sentinel_x.mapper.AuthSessionMapper;
import com.sentinel.sentinel_x.service.AuthSessionService;
import com.sentinel.sentinel_x.util.ActorResolver;
import com.sentinel.sentinel_x.util.ApiKeyEncryptor;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.core.context.SecurityContextHolder;

import java.util.LinkedHashMap;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.mockito.Mockito.mock;

/**
 * B0-3 身份可信（N-23）：actor 由服务端决定，请求体伪造的 actor 不生效。
 *
 * <p>三条覆盖验收 A0-9：</p>
 * <ol>
 *   <li>伪造 actor 被覆盖；</li>
 *   <li>未登录拒绝（auth_session 写入要求可信 user id）；</li>
 *   <li>内部 runtime 调用（无登录用户）保留自身语义值，不被改成空。</li>
 * </ol>
 */
class IdentityTrustTest {

    @AfterEach
    void clear() {
        SecurityContextHolder.clearContext();
    }

    private void login(String username) {
        SecurityContextHolder.getContext().setAuthentication(
                new UsernamePasswordAuthenticationToken(username, "N/A", java.util.List.of()));
    }

    @Test
    void forgedActorIsOverriddenByAuthenticatedUser() {
        login("alice");
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("actor", "admin");
        payload.put("label", "alice-session");

        Object resolved = ActorResolver.overrideActor(payload);

        Map<?, ?> map = (Map<?, ?>) resolved;
        assertEquals("alice", map.get("actor"), "请求体伪造 actor=admin 必须被覆盖为登录用户");
        assertEquals("alice-session", map.get("label"));
        assertEquals("admin", payload.get("actor"), "不得就地修改调用方对象");
    }

    @Test
    void unauthenticatedWriteToAuthSessionIsRejected() {
        SecurityContextHolder.clearContext();
        AuthSessionService service = new AuthSessionService(
                mock(AuthSessionMapper.class), mock(ApiKeyEncryptor.class));

        ContractException ex = assertThrows(ContractException.class,
                () -> service.create("t1", null, Map.of("label", "anon")));

        assertEquals(401, ex.getStatus());
        assertEquals("UNAUTHORIZED", ex.getCode());
        assertNull(ActorResolver.currentActor());
    }

    @Test
    void internalRuntimeActorIsKeptWhenNoLogin() {
        SecurityContextHolder.clearContext();
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("actor", "runtime");
        payload.put("to", "running");

        Object resolved = ActorResolver.overrideActor(payload);

        Map<?, ?> map = (Map<?, ?>) resolved;
        assertEquals("runtime", map.get("actor"), "内部 runtime 调用没有登录用户，保留自身语义值");
    }
}
