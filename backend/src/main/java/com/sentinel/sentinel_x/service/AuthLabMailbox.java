package com.sentinel.sentinel_x.service;

import org.springframework.stereotype.Component;

import java.security.SecureRandom;
import java.util.Locale;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;

/**
 * Auth Lab 邮箱验证码信箱：纯内存实现，不写数据库、不外发邮件。
 *
 * 规则（P2-07 靶场）：
 * - 验证码固定 6 位数字，有效期 5 分钟；
 * - 同一邮箱 30 秒冷却，冷却期内重复申请直接判为限流（后端返回 429）；
 * - 校验成功即消费（一次性），失败保留到过期前可重试。
 *
 * 说明：这是验收靶场的假信箱，生产登录链路不经过这里。
 */
@Component
public class AuthLabMailbox {

    /** 验证码有效期（秒）。 */
    public static final int CODE_TTL_SECONDS = 300;
    /** 同一邮箱发码冷却（秒）。 */
    public static final int COOLDOWN_SECONDS = 30;

    private static final SecureRandom RANDOM = new SecureRandom();

    private final Map<String, Entry> entries = new ConcurrentHashMap<>();

    /**
     * 为邮箱生成验证码。冷却期内重复申请返回 rateLimited=true，不覆盖旧码。
     */
    public synchronized SendResult send(String email) {
        String key = normalize(email);
        long now = System.currentTimeMillis();
        Entry current = entries.get(key);
        if (current != null && !current.expired(now)) {
            long elapsedSeconds = (now - current.sentAt) / 1000L;
            if (elapsedSeconds < COOLDOWN_SECONDS) {
                return new SendResult(false, true,
                        (int) (COOLDOWN_SECONDS - elapsedSeconds), null, null);
            }
        }
        String code = String.format(Locale.ROOT, "%06d", RANDOM.nextInt(1_000_000));
        entries.put(key, new Entry(code, now, now + CODE_TTL_SECONDS * 1000L));
        return new SendResult(true, false, COOLDOWN_SECONDS, code, null);
    }

    /**
     * 校验验证码。成功即消费；失败不消费（过期前可重试）。
     */
    public synchronized boolean verify(String email, String code) {
        String key = normalize(email);
        if (code == null || code.isBlank()) {
            return false;
        }
        Entry current = entries.get(key);
        long now = System.currentTimeMillis();
        if (current == null || current.expired(now)) {
            entries.remove(key);
            return false;
        }
        if (!current.code.equals(code.trim())) {
            return false;
        }
        entries.remove(key);
        return true;
    }

    /** 当前是否有未过期的验证码（供测试/调试判断，不返回码值）。 */
    public boolean hasPending(String email) {
        Entry current = entries.get(normalize(email));
        return current != null && !current.expired(System.currentTimeMillis());
    }

    /** 清空信箱（测试隔离用）。 */
    public synchronized void clear() {
        entries.clear();
    }

    private String normalize(String email) {
        return email == null ? "" : email.trim().toLowerCase(Locale.ROOT);
    }

    private record Entry(String code, long sentAt, long expireAt) {
        boolean expired(long now) {
            return now >= expireAt;
        }
    }

    /**
     * 发码结果。
     *
     * @param ok             是否真的生成了新码
     * @param rateLimited    是否命中冷却限流
     * @param cooldownSeconds 客户端应等待的秒数
     * @param code           新生成的码（仅调试开关打开时对外暴露）
     * @param message        附加说明
     */
    public record SendResult(boolean ok, boolean rateLimited, int cooldownSeconds,
                             String code, String message) {
    }
}
