package com.sentinel.sentinel_x.service;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ContractException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.entity.AuthSession;
import com.sentinel.sentinel_x.mapper.AuthSessionMapper;
import com.sentinel.sentinel_x.util.ApiKeyEncryptor;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Duration;
import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;

/**
 * P7-1：auth_session 的加密存储 / 归属 / TTL。
 *
 * <p>契约（docs/contracts/v8/P7-CONTRACT.md §2）：</p>
 * <ul>
 *   <li>I2：cookies/headers 只以密文落库，复用 {@link ApiKeyEncryptor}（AES-256-GCM）。
 *       密钥缺失时后端启动即失败（构造器抛异常），因此**不存在**明文降级分支。</li>
 *   <li>I3：会话属于 (task_id, user_id)；跨 task 的读取/使用一律 404。</li>
 *   <li>I4：expires_at 到期后连内部端点也按 404 处理；{@link #purgeExpired()} 负责清理。</li>
 * </ul>
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class AuthSessionService {

    private static final ObjectMapper JSON = new ObjectMapper();
    /** 允许调用方指定主键时的形状校验（CHAR(36)）。 */
    private static final java.util.regex.Pattern UUID_PATTERN = java.util.regex.Pattern.compile(
            "^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$");

    static final int DEFAULT_TTL_SECONDS = 3600;
    static final int MIN_TTL_SECONDS = 30;
    static final int MAX_TTL_SECONDS = 86_400;
    /** 已吊销/已过期的记录保留多久再物理删除（便于事后审计与排障）。 */
    private static final Duration PURGE_GRACE = Duration.ofHours(6);

    private final AuthSessionMapper mapper;
    private final ApiKeyEncryptor encryptor;

    // ------------------------------------------------------------------ 写

    /**
     * 建/换一个会话：同一 (task, label) 已存在且有效时**覆盖**（AI 重登后复用同一 label
     * 是常态，返回 409 只会逼模型改名，导致会话越堆越多）。
     */
    @Transactional
    public Map<String, Object> create(String taskId, Long userId, Map<String, Object> body) {
        // B0-3：身份由服务端决定。没有可信用户 id（未登录/身份缺失）一律拒绝写入，
        // 不能靠请求体里的 actor/user_id 自证身份。
        if (userId == null || userId <= 0) {
            throw new ContractException(401, "UNAUTHORIZED",
                    "未登录或身份缺失，拒绝写入 auth_session", Map.of("task_id", taskId));
        }
        Map<String, Object> payload = body == null ? Map.of() : body;
        String label = str(payload.get("label"));
        if (label.isBlank()) {
            throw new ContractException(400, ContractException.PARAM_ERROR, "label 必填",
                    Map.of("task_id", taskId));
        }
        Map<String, Object> cookies = mapOf(payload.get("cookies"));
        Map<String, Object> headers = mapOf(payload.get("headers"));
        String roleTag = str(payload.get("roleTag"));
        if (roleTag.isBlank()) {
            roleTag = "anonymous";
        }
        int ttl = ttlSeconds(payload.get("ttlSeconds"));
        LocalDateTime now = LocalDateTime.now();

        AuthSession existing = findByLabel(taskId, userId, label);
        AuthSession session = existing == null ? new AuthSession() : existing;
        if (existing == null) {
            // 允许调用方指定 id（AI 用 uuid5(task,sessionId) 派生，保证跨进程可复算）；
            // 不合法就直接生成，避免把任意字符串塞进 CHAR(36) 主键。
            String requestedId = str(payload.get("id")).toLowerCase();
            session.setId(UUID_PATTERN.matcher(requestedId).matches()
                    ? requestedId : UUID.randomUUID().toString());
            session.setTaskId(taskId);
            session.setUserId(userId);
            session.setLabel(label);
            session.setCreatedAt(now);
        }
        session.setRoleTag(roleTag);
        session.setCookiesEnc(encrypt(cookies));
        session.setHeadersEnc(encrypt(headers));
        session.setExpiresAt(now.plusSeconds(ttl));
        session.setRevokedAt(null);
        String evidenceId = str(payload.get("sourceEvidenceId"));
        session.setSourceEvidenceId(evidenceId.isBlank() ? null : evidenceId);
        try {
            if (existing == null) {
                mapper.insert(session);
            } else {
                mapper.updateById(session);
            }
        } catch (DuplicateKeyException e) {
            // 并发同名插入：退化为覆盖，保证 (task,label) 唯一且调用方拿到可用的会话
            AuthSession raced = findByLabel(taskId, userId, label);
            if (raced == null) {
                throw new BusinessException(ErrorCode.SYSTEM_ERROR, "会话写入冲突，请重试");
            }
            session = raced;
        }
        Map<String, Object> view = view(session, false);
        view.put("replaced", existing != null);
        log.info("auth_session 写入 task={} user={} label={} role={} ttl={}s",
                taskId, userId, label, roleTag, ttl);
        return view;
    }

    // ------------------------------------------------------------------ 读（公开：不带明文）

    public List<Map<String, Object>> list(String taskId, Long userId) {
        QueryWrapper<AuthSession> query = new QueryWrapper<>();
        query.eq("task_id", taskId).eq("user_id", userId).orderByDesc("created_at");
        List<Map<String, Object>> result = new ArrayList<>();
        for (AuthSession session : mapper.selectList(query)) {
            result.add(view(session, false));
        }
        return result;
    }

    // ------------------------------------------------------------------ 读（内部：带明文，AI 用）

    /**
     * 内部端点：AI runtime 用会话去发请求。
     *
     * <p>不属于该 task / 已吊销 / 已过期 → 404 {@code SESSION_NOT_FOUND}，
     * 三条分支共用一个错误码，避免把"存在但过期"泄漏给越权调用方。</p>
     */
    public Map<String, Object> getDecrypted(String taskId, String sessionId) {
        AuthSession session = sessionId == null || sessionId.isBlank()
                ? null : mapper.selectById(sessionId);
        if (session == null || !taskId.equals(session.getTaskId())) {
            throw sessionNotFound(taskId, sessionId);
        }
        if (!isUsable(session)) {
            throw sessionNotFound(taskId, sessionId);
        }
        Map<String, Object> view = view(session, true);
        view.put("cookies", decryptMap(session.getCookiesEnc()));
        view.put("headers", decryptMap(session.getHeadersEnc()));
        return view;
    }

    // ------------------------------------------------------------------ 吊销 / 清理

    @Transactional
    public Map<String, Object> revoke(String taskId, Long userId, String sessionId) {
        AuthSession session = sessionId == null ? null : mapper.selectById(sessionId);
        if (session == null || !taskId.equals(session.getTaskId())
                || userId == null || !userId.equals(session.getUserId())) {
            throw sessionNotFound(taskId, sessionId);
        }
        if (session.getRevokedAt() == null) {
            session.setRevokedAt(LocalDateTime.now());
            mapper.updateById(session);
        }
        Map<String, Object> view = view(session, false);
        view.put("revoked", true);
        return view;
    }

    /**
     * B4 / N-33：按 label 批量吊销（{@code login-handoff close?revoke=true} 用）。
     *
     * <p>同一 (task, user, label) 在表里理论上只有一行，但历史数据/并发插入可能留多行，
     * 这里全部置 {@code revoked_at}，返回被吊销的视图列表（含 id），供上层落事件。
     * 已吊销的行不重复写库（保持原 revoked_at，便于审计第一次吊销时间）。</p>
     */
    @Transactional
    public List<Map<String, Object>> revokeByLabel(String taskId, Long userId, String label) {
        if (label == null || label.isBlank()) {
            throw new ContractException(400, ContractException.PARAM_ERROR, "label 必填",
                    Map.of("task_id", taskId));
        }
        QueryWrapper<AuthSession> query = new QueryWrapper<>();
        query.eq("task_id", taskId).eq("user_id", userId).eq("label", label);
        List<Map<String, Object>> revoked = new ArrayList<>();
        LocalDateTime now = LocalDateTime.now();
        for (AuthSession session : mapper.selectList(query)) {
            if (session.getRevokedAt() == null) {
                session.setRevokedAt(now);
                mapper.updateById(session);
            }
            Map<String, Object> view = view(session, false);
            view.put("revoked", true);
            revoked.add(view);
        }
        return revoked;
    }

    /**
     * 清理：物理删除"早就过期或已吊销且过了宽限期"的记录，返回删除行数。
     *
     * <p>过期即不可用不依赖这个方法（{@link #isUsable} 当场判），它只负责不让表无限长。</p>
     */
    @Transactional
    public int purgeExpired() {
        LocalDateTime cutoff = LocalDateTime.now().minus(PURGE_GRACE);
        QueryWrapper<AuthSession> query = new QueryWrapper<>();
        query.and(w -> w.lt("expires_at", cutoff).or().lt("revoked_at", cutoff));
        int removed = mapper.delete(query);
        if (removed > 0) {
            log.info("auth_session 清理 {} 条（过期/吊销超过 {}）", removed, PURGE_GRACE);
        }
        return removed;
    }

    // ------------------------------------------------------------------ 内部工具

    public static boolean isUsable(AuthSession session) {
        if (session == null || session.getRevokedAt() != null) {
            return false;
        }
        return session.getExpiresAt() == null || session.getExpiresAt().isAfter(LocalDateTime.now());
    }

    private AuthSession findByLabel(String taskId, Long userId, String label) {
        QueryWrapper<AuthSession> query = new QueryWrapper<>();
        query.eq("task_id", taskId).eq("user_id", userId).eq("label", label).last("LIMIT 1");
        return mapper.selectOne(query);
    }

    private ContractException sessionNotFound(String taskId, String sessionId) {
        Map<String, Object> details = new LinkedHashMap<>();
        details.put("task_id", taskId == null ? "" : taskId);
        details.put("session_id", sessionId == null ? "" : sessionId);
        return new ContractException(404, "SESSION_NOT_FOUND", "会话不存在、不属于该任务或已过期", details);
    }

    private Map<String, Object> view(AuthSession session, boolean withSecrets) {
        Map<String, Object> view = new LinkedHashMap<>();
        view.put("id", session.getId());
        view.put("task_id", session.getTaskId());
        view.put("user_id", session.getUserId());
        view.put("label", session.getLabel());
        view.put("role_tag", session.getRoleTag());
        view.put("created_at", session.getCreatedAt());
        view.put("expires_at", session.getExpiresAt());
        view.put("revoked_at", session.getRevokedAt());
        view.put("source_evidence_id", session.getSourceEvidenceId());
        view.put("active", isUsable(session));
        view.put("usable", isUsable(session));
        if (!withSecrets) {
            Map<String, Object> cookies = decryptMap(session.getCookiesEnc());
            Map<String, Object> headers = decryptMap(session.getHeadersEnc());
            view.put("cookies_count", cookies.size());
            view.put("headers_count", headers.size());
            view.put("cookie_names", new ArrayList<>(cookies.keySet()));
        }
        return view;
    }

    private String encrypt(Map<String, Object> value) {
        String plain;
        try {
            plain = JSON.writeValueAsString(value == null ? Map.of() : value);
        } catch (Exception e) {
            throw new BusinessException(ErrorCode.SYSTEM_ERROR, "会话序列化失败");
        }
        String cipher = encryptor.encrypt(plain);
        if (cipher == null || cipher.isBlank()) {
            // 加密器不可用必须**拒绝写入**，绝不能退回明文（契约 I2）
            throw new BusinessException(ErrorCode.SYSTEM_ERROR, "会话加密不可用，已拒绝明文落库");
        }
        return cipher;
    }

    @SuppressWarnings("unchecked")
    private Map<String, Object> decryptMap(String cipher) {
        if (cipher == null || cipher.isBlank()) {
            return new LinkedHashMap<>();
        }
        try {
            Object value = JSON.readValue(encryptor.decrypt(cipher), Object.class);
            if (value instanceof Map<?, ?> map) {
                return (Map<String, Object>) map;
            }
            return new LinkedHashMap<>();
        } catch (Exception e) {
            throw new BusinessException(ErrorCode.SYSTEM_ERROR, "会话解密失败（密文损坏或密钥不匹配）");
        }
    }

    private int ttlSeconds(Object raw) {
        int ttl;
        if (raw instanceof Number number) {
            ttl = number.intValue();
        } else {
            try {
                ttl = Integer.parseInt(str(raw));
            } catch (NumberFormatException e) {
                ttl = DEFAULT_TTL_SECONDS;
            }
        }
        if (ttl <= 0) {
            ttl = DEFAULT_TTL_SECONDS;
        }
        return Math.max(MIN_TTL_SECONDS, Math.min(MAX_TTL_SECONDS, ttl));
    }

    private static String str(Object value) {
        return value == null ? "" : String.valueOf(value).trim();
    }

    @SuppressWarnings("unchecked")
    private static Map<String, Object> mapOf(Object value) {
        if (value instanceof Map<?, ?> map) {
            Map<String, Object> out = new LinkedHashMap<>();
            for (Map.Entry<?, ?> entry : map.entrySet()) {
                out.put(String.valueOf(entry.getKey()), entry.getValue());
            }
            return out;
        }
        return new LinkedHashMap<>();
    }
}
