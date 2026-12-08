package com.sentinel.sentinel_x.service;

import org.springframework.stereotype.Component;

import java.util.Map;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;

/**
 * 内存会话登记表（进程内 TTL，不落库）。
 *
 * 承担两件事（P2-07）：
 * 1. Auth Lab 两步骤会话与登录票据：第一步（邮箱/密码）通过后发 pending session，
 *    第二步（邮箱码/图形码/安全问题/邀请码）通过后换一次性 token；
 * 2. 浏览器交接会话绑定：session_id ↔ taskId ↔ mode，TTL 30 分钟，
 *    保证「浏览器 session 仅当前任务使用」，跨任务 status/close 直接拒绝。
 *
 * 单实例部署模型下足够；多实例部署需要换成 Redis，接口保持不变。
 */
@Component
public class AuthLabSessionStore {

    /** Auth Lab pending session 有效期（秒）。 */
    public static final int LAB_PENDING_TTL_SECONDS = 600;
    /** Auth Lab 登录票据有效期（秒）。 */
    public static final int LAB_TOKEN_TTL_SECONDS = 1800;
    /** 浏览器交接会话绑定有效期（秒）。 */
    public static final int BROWSER_TTL_SECONDS = 1800;

    private final Map<String, LabSession> labSessions = new ConcurrentHashMap<>();
    private final Map<String, LabToken> labTokens = new ConcurrentHashMap<>();
    private final Map<String, BrowserSession> browserSessions = new ConcurrentHashMap<>();
    private final Map<String, LoginUrl> loginUrls = new ConcurrentHashMap<>();

    // ------------------------------------------------------------------
    // 任务最近的登录页（challenge 记录，submit/needs_browser 事件兜底使用）
    // ------------------------------------------------------------------

    /** 记录任务当前 Adapter 的登录页 URL。 */
    public void rememberLoginUrl(String taskId, String adapterId, String loginUrl) {
        if (taskId == null) {
            return;
        }
        long now = System.currentTimeMillis();
        loginUrls.put(taskId, new LoginUrl(adapterId, loginUrl, now + LAB_TOKEN_TTL_SECONDS * 1000L));
    }

    /** 取任务最近一次 challenge 的登录页 URL；没有记录返回 null。 */
    public String lastLoginUrl(String taskId) {
        if (taskId == null) {
            return null;
        }
        LoginUrl entry = loginUrls.get(taskId);
        if (entry == null) {
            return null;
        }
        if (entry.expired(System.currentTimeMillis())) {
            loginUrls.remove(taskId);
            return null;
        }
        return entry.loginUrl;
    }

    // ------------------------------------------------------------------
    // Auth Lab 两步骤会话
    // ------------------------------------------------------------------

    /** 第一步通过后创建 pending session，返回 session id。 */
    public String createPending(String email) {
        purgeExpired();
        String id = UUID.randomUUID().toString();
        long now = System.currentTimeMillis();
        labSessions.put(id, new LabSession(email, now, now + LAB_PENDING_TTL_SECONDS * 1000L));
        return id;
    }

    /** 解析 pending session 对应的邮箱；不存在/过期返回 null。 */
    public String pendingEmail(String sessionId) {
        if (sessionId == null || sessionId.isBlank()) {
            return null;
        }
        LabSession session = labSessions.get(sessionId);
        if (session == null) {
            return null;
        }
        if (session.expired(System.currentTimeMillis())) {
            labSessions.remove(sessionId);
            return null;
        }
        return session.email;
    }

    /** 第二步通过：消费 pending session 并签发登录票据。 */
    public String completePending(String sessionId, String email) {
        if (sessionId != null && !sessionId.isBlank()) {
            labSessions.remove(sessionId);
        }
        purgeExpired();
        String token = UUID.randomUUID().toString();
        long now = System.currentTimeMillis();
        labTokens.put(token, new LabToken(email, now + LAB_TOKEN_TTL_SECONDS * 1000L));
        return token;
    }

    /** 票据是否有效（供安全测试/浏览器验收判断）。 */
    public boolean validToken(String token) {
        if (token == null || token.isBlank()) {
            return false;
        }
        LabToken issued = labTokens.get(token);
        if (issued == null) {
            return false;
        }
        if (issued.expired(System.currentTimeMillis())) {
            labTokens.remove(token);
            return false;
        }
        return true;
    }

    // ------------------------------------------------------------------
    // 浏览器交接会话
    // ------------------------------------------------------------------

    /** 绑定浏览器会话到任务。 */
    public void bindBrowserSession(String taskId, String sessionId, String adapter, String mode) {
        if (sessionId == null || sessionId.isBlank()) {
            return;
        }
        purgeExpired();
        long now = System.currentTimeMillis();
        browserSessions.put(sessionId, new BrowserSession(taskId, adapter, mode, false,
                now + BROWSER_TTL_SECONDS * 1000L));
    }

    /** 会话是否属于该任务（不存在/过期返回 false）。 */
    public boolean browserSessionBelongsTo(String sessionId, String taskId) {
        BrowserSession session = browserSession(sessionId);
        return session != null && session.taskId.equals(taskId);
    }

    /** 读取绑定信息，不存在/过期返回 null。 */
    public BrowserSession browserSession(String sessionId) {
        if (sessionId == null || sessionId.isBlank()) {
            return null;
        }
        BrowserSession session = browserSessions.get(sessionId);
        if (session == null) {
            return null;
        }
        if (session.expired(System.currentTimeMillis())) {
            browserSessions.remove(sessionId);
            return null;
        }
        return session;
    }

    /**
     * 标记本会话已写入 browser_session 证据。
     *
     * @return true 表示本次是首次写入（调用方据此决定是否写证据，避免每次 status 都写）
     */
    public boolean markBrowserEvidenceRecorded(String sessionId) {
        BrowserSession session = browserSession(sessionId);
        if (session == null) {
            return false;
        }
        synchronized (session) {
            if (session.evidenceRecorded) {
                return false;
            }
            session.evidenceRecorded = true;
            return true;
        }
    }

    /** 释放绑定（close 成功后调用）。 */
    public void releaseBrowserSession(String sessionId) {
        if (sessionId != null) {
            browserSessions.remove(sessionId);
        }
    }

    /** 清空全部登记（测试隔离用）。 */
    public void clear() {
        labSessions.clear();
        labTokens.clear();
        browserSessions.clear();
        loginUrls.clear();
    }

    private void purgeExpired() {
        long now = System.currentTimeMillis();
        labSessions.entrySet().removeIf(entry -> entry.getValue().expired(now));
        labTokens.entrySet().removeIf(entry -> entry.getValue().expired(now));
        browserSessions.entrySet().removeIf(entry -> entry.getValue().expired(now));
        loginUrls.entrySet().removeIf(entry -> entry.getValue().expired(now));
    }

    private record LabSession(String email, long createdAt, long expireAt) {
        boolean expired(long now) {
            return now >= expireAt;
        }
    }

    private record LabToken(String email, long expireAt) {
        boolean expired(long now) {
            return now >= expireAt;
        }
    }

    private record LoginUrl(String adapterId, String loginUrl, long expireAt) {
        boolean expired(long now) {
            return now >= expireAt;
        }
    }

    /** 浏览器会话绑定（adapter/mode 只用于写证据，不含任何凭据）。 */
    public static final class BrowserSession {
        private final String taskId;
        private final String adapter;
        private final String mode;
        private volatile boolean evidenceRecorded;
        private final long expireAt;

        BrowserSession(String taskId, String adapter, String mode,
                       boolean evidenceRecorded, long expireAt) {
            this.taskId = taskId;
            this.adapter = adapter;
            this.mode = mode;
            this.evidenceRecorded = evidenceRecorded;
            this.expireAt = expireAt;
        }

        public String taskId() {
            return taskId;
        }

        public String adapter() {
            return adapter;
        }

        public String mode() {
            return mode;
        }

        boolean expired(long now) {
            return now >= expireAt;
        }
    }
}
