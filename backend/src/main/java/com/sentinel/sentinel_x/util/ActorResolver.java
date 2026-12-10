package com.sentinel.sentinel_x.util;

import org.springframework.security.authentication.AnonymousAuthenticationToken;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.context.SecurityContextHolder;

import java.util.LinkedHashMap;
import java.util.Map;

/**
 * B0-3 身份可信：操作人（actor）由**服务端认证上下文**决定，不采信请求体。
 *
 * <p>背景：单机内网部署下唯一真实存在的身份风险，是已登录的普通用户在自己的请求体里
 * 写 {@code actor: "admin"}，让审计记录记成 admin 干的。历史实现里
 * {@code task_event.payload.actor} / {@code task_transition.actor} 直接透传调用方传值，
 * 于是这条伪造路径成立。</p>
 *
 * <p>规则：</p>
 * <ul>
 *   <li>{@link #currentActor()}——当前 JWT 认证用户名；匿名/未认证返回 {@code null}；</li>
 *   <li>{@link #currentActorOr(String)}——有登录用户用真名，内部服务调用（无登录用户）
 *       保留调用方给出的 runtime/system 之类语义值；</li>
 *   <li>{@link #overrideActor(Object)}——payload 是 Map 且含 {@code actor} 键时，
 *       用真名覆盖；不含该键则原样返回（不改变既有事件结构）。</li>
 * </ul>
 *
 * <p>刻意不做：不引入 tenant_id、不做行级隔离（本项目单租户，见任务书 §2 ⑨）。</p>
 */
public final class ActorResolver {

    /** 匿名用户名常量，Spring Security 在未认证时用它占位。 */
    private static final String ANONYMOUS = "anonymousUser";

    private ActorResolver() {
    }

    /** 当前登录用户名；未登录/匿名返回 null。 */
    public static String currentActor() {
        Authentication authentication = SecurityContextHolder.getContext().getAuthentication();
        if (authentication == null || !authentication.isAuthenticated()
                || authentication instanceof AnonymousAuthenticationToken) {
            return null;
        }
        String name = authentication.getName();
        if (name == null || name.isBlank() || ANONYMOUS.equals(name)) {
            return null;
        }
        return name;
    }

    /** 有登录用户 → 真名；否则用 fallback（内部 runtime 路径保留 system/runtime 语义）。 */
    public static String currentActorOr(String fallback) {
        String actor = currentActor();
        return actor != null ? actor : fallback;
    }

    /**
     * 覆盖 payload 里的 actor 字段。
     *
     * @return 新的 Map（不改调用方对象）；无登录用户、payload 非 Map 或不含 actor 键时原样返回。
     */
    public static Object overrideActor(Object payload) {
        String actor = currentActor();
        if (actor == null || !(payload instanceof Map<?, ?> raw) || !raw.containsKey("actor")) {
            return payload;
        }
        Map<String, Object> copy = new LinkedHashMap<>();
        raw.forEach((key, value) -> copy.put(String.valueOf(key), value));
        copy.put("actor", actor);
        return copy;
    }
}
