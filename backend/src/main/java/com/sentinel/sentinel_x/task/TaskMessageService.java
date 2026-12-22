package com.sentinel.sentinel_x.task;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.dto.TaskMessageView;
import lombok.RequiredArgsConstructor;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.data.redis.core.RedisTemplate;
import org.springframework.jdbc.support.GeneratedKeyHolder;
import org.springframework.jdbc.support.KeyHolder;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.sql.PreparedStatement;
import java.sql.Statement;
import java.sql.Timestamp;
import java.sql.Types;
import java.time.LocalDateTime;
import java.time.temporal.ChronoUnit;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * AI-first W3：任务级消息的持久化事实层。
 *
 * <p>游标口径：{@code since} 是调用方最后已见的消息 id（严格返回 id &gt; since）；
 * 有数据时 {@code nextSince=本页最后一条 id}，空页保持 since 不变，调用方把
 * nextSince 原样作为下一次 since 即可不丢不重。每次写入同时在 task_event 追加
 * type=message 的事件（payload=消息视图），供 SSE/事件流消费同一份对话数据。</p>
 */
@Service
@RequiredArgsConstructor
public class TaskMessageService {

    private static final ObjectMapper JSON = new ObjectMapper();
    private static final Set<String> SENDERS = Set.of("user", "assistant", "tool", "system");
    private static final int DEFAULT_LIMIT = 100;
    private static final int MAX_LIMIT = 500;
    private static final int MAX_KIND_LENGTH = 32;
    private static final int MAX_TOOL_FIELD_LENGTH = 128;

    private final JdbcTemplate jdbc;
    private final TaskRuntimeService taskRuntimeService;
    private final RedisTemplate<String, String> redisTemplate;

    public static final String WAKE_KEY = "aias:runtime:wake";

    public Map<String, Object> listForUser(Long userId, String taskId, long since, int limit) {
        // 归属校验复用 TaskRuntimeService.requireOwned：他人的任务按 40401 处理。
        taskRuntimeService.get(userId, taskId);
        return list(taskId, since, limit);
    }

    public Map<String, Object> listInternal(String taskId, long since, int limit) {
        requireTask(taskId);
        return list(taskId, since, limit);
    }

    @Transactional
    public TaskMessageView postUser(Long userId, String taskId, String content) {
        var task = taskRuntimeService.get(userId, taskId);
        if ("waiting_user".equals(task.getState())) {
            taskRuntimeService.transitionExternal(taskId, "running", "user",
                    "user message", Map.of());
        }
        TaskMessageView view = append(taskId, "user", content, "message", null, null, null);
        wake(taskId);
        return view;
    }

    private void wake(String taskId) {
        try {
            if (redisTemplate != null && redisTemplate.getConnectionFactory() != null) {
                redisTemplate.opsForList().leftPush(WAKE_KEY, taskId);
            }
        } catch (RuntimeException e) {
            // Polling reconciliation remains as fallback when Redis is transiently down.
        }
    }

    @Transactional
    public TaskMessageView postInternal(String taskId, Map<String, Object> body) {
        requireTask(taskId);
        Map<String, Object> safeBody = body == null ? Map.of() : body;
        String sender = resolveSender(safeBody);
        String content = text(safeBody.get("content"));
        if (content == null) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "content 必填");
        }
        String kind = firstText(safeBody.get("kind"), "message");
        if (kind.length() > MAX_KIND_LENGTH) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "kind 过长（上限 32 字符）");
        }
        String toolName = firstText(safeBody.get("tool_name"), safeBody.get("toolName"));
        String toolCallId = firstText(safeBody.get("tool_call_id"), safeBody.get("toolCallId"));
        if ((toolName != null && toolName.length() > MAX_TOOL_FIELD_LENGTH)
                || (toolCallId != null && toolCallId.length() > MAX_TOOL_FIELD_LENGTH)) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "tool_name/tool_call_id 过长（上限 128 字符）");
        }
        String agentId = firstText(safeBody.get("agent_id"), safeBody.get("agentId"));
        return append(taskId, sender, content, kind, toolName, toolCallId, safeBody.get("payload"), agentId);
    }

    private Map<String, Object> list(String taskId, long since, int limit) {
        long from = Math.max(0L, since);
        int safeLimit = limit <= 0 ? DEFAULT_LIMIT : Math.min(limit, MAX_LIMIT);
        List<TaskMessageView> items = jdbc.query(
                "SELECT id, task_id, sender, content, kind, tool_name, tool_call_id, agent_id, payload, created_at "
                        + "FROM task_message WHERE task_id = ? AND id > ? ORDER BY id ASC LIMIT ?",
                (rs, rowNum) -> mapRow(rs), taskId, from, safeLimit);
        long nextSince = items.isEmpty() ? from : items.get(items.size() - 1).getId();
        Long total = jdbc.queryForObject(
                "SELECT COUNT(*) FROM task_message WHERE task_id = ?", Long.class, taskId);
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("items", items);
        out.put("nextSince", nextSince);
        out.put("total", total == null ? 0L : total);
        return out;
    }

    private TaskMessageView append(String taskId, String sender, String content, String kind,
                                   String toolName, String toolCallId, Object rawPayload) {
        return append(taskId, sender, content, kind, toolName, toolCallId, rawPayload, null);
    }

    private TaskMessageView append(String taskId, String sender, String content, String kind,
                                   String toolName, String toolCallId, Object rawPayload,
                                   String agentId) {
        if (content == null || content.trim().isEmpty()) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "content 必填");
        }
        Object normalizedPayload = normalizePayload(rawPayload);
        String payloadJson = normalizedPayload == null ? null : write(normalizedPayload);
        LocalDateTime createdAt = LocalDateTime.now().truncatedTo(ChronoUnit.MILLIS);

        KeyHolder keyHolder = new GeneratedKeyHolder();
        jdbc.update(connection -> {
            PreparedStatement ps = connection.prepareStatement(
                    "INSERT INTO task_message "
                            + "(task_id, sender, content, kind, tool_name, tool_call_id, agent_id, payload, created_at) "
                            + "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    Statement.RETURN_GENERATED_KEYS);
            ps.setString(1, taskId);
            ps.setString(2, sender);
            ps.setString(3, content);
            ps.setString(4, kind);
            if (toolName == null) ps.setNull(5, Types.VARCHAR); else ps.setString(5, toolName);
            if (toolCallId == null) ps.setNull(6, Types.VARCHAR); else ps.setString(6, toolCallId);
            if (agentId == null) ps.setNull(7, Types.VARCHAR); else ps.setString(7, agentId);
            if (payloadJson == null) ps.setNull(8, Types.VARCHAR); else ps.setString(8, payloadJson);
            ps.setTimestamp(9, Timestamp.valueOf(createdAt));
            return ps;
        }, keyHolder);
        Number generatedKey = keyHolder.getKey();
        if (generatedKey == null) {
            throw new BusinessException(ErrorCode.SYSTEM_ERROR, "消息 ID 生成失败");
        }

        TaskMessageView view = new TaskMessageView();
        view.setId(generatedKey.longValue());
        view.setTaskId(taskId);
        view.setSender(sender);
        view.setContent(content);
        view.setKind(kind);
        view.setToolName(toolName);
        view.setToolCallId(toolCallId);
        view.setAgentId(agentId);
        view.setPayload(normalizedPayload);
        view.setCreatedAt(createdAt);
        // 追加同一份消息视图为 message 事件；payload 由 TaskRuntimeService 序列化为 JSON 字符串。
        taskRuntimeService.appendExternalEvent(taskId, "message", eventPayload(view));
        return view;
    }

    private void requireTask(String taskId) {
        if (taskId == null || taskId.isBlank()) {
            throw new BusinessException(ErrorCode.TASK_NOT_FOUND, "任务不存在");
        }
        taskRuntimeService.getExternal(taskId);
    }

    private TaskMessageView mapRow(java.sql.ResultSet rs) throws java.sql.SQLException {
        TaskMessageView view = new TaskMessageView();
        view.setId(rs.getLong("id"));
        view.setTaskId(rs.getString("task_id"));
        view.setSender(rs.getString("sender"));
        view.setContent(rs.getString("content"));
        view.setKind(rs.getString("kind"));
        view.setToolName(rs.getString("tool_name"));
        view.setToolCallId(rs.getString("tool_call_id"));
        view.setAgentId(rs.getString("agent_id"));
        view.setPayload(parsePayload(rs.getString("payload")));
        Timestamp createdAt = rs.getTimestamp("created_at");
        view.setCreatedAt(createdAt == null ? null : createdAt.toLocalDateTime());
        return view;
    }

    private static Object normalizePayload(Object raw) {
        if (raw == null) {
            return null;
        }
        if (raw instanceof String text) {
            String trimmed = text.trim();
            if (trimmed.isEmpty()) {
                return null;
            }
            try {
                return JSON.readValue(trimmed, Object.class);
            } catch (Exception notJson) {
                return text;
            }
        }
        try {
            return JSON.convertValue(raw, Object.class);
        } catch (IllegalArgumentException e) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "payload 不是合法 JSON 值");
        }
    }

    private static Object parsePayload(String raw) {
        if (raw == null || raw.isBlank()) {
            return null;
        }
        try {
            return JSON.readValue(raw, Object.class);
        } catch (Exception e) {
            return raw;
        }
    }

    private static Map<String, Object> eventPayload(TaskMessageView view) {
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("id", view.getId());
        payload.put("taskId", view.getTaskId());
        payload.put("sender", view.getSender());
        payload.put("content", view.getContent());
        payload.put("kind", view.getKind());
        payload.put("toolName", view.getToolName());
        payload.put("toolCallId", view.getToolCallId());
        payload.put("agentId", view.getAgentId());
        payload.put("payload", view.getPayload());
        payload.put("createdAt", view.getCreatedAt() == null ? null : view.getCreatedAt().toString());
        return payload;
    }

    private static String resolveSender(Map<String, Object> body) {
        String raw = firstText(body.get("sender"), body.get("role"));
        if (raw == null) {
            return "assistant";
        }
        String normalized = raw.toLowerCase(Locale.ROOT);
        if (!SENDERS.contains(normalized)) {
            throw new BusinessException(ErrorCode.PARAM_ERROR,
                    "sender/role 只允许 user、assistant、tool、system");
        }
        return normalized;
    }

    private static String firstText(Object... values) {
        for (Object value : values) {
            if (value != null) {
                String s = String.valueOf(value).trim();
                if (!s.isEmpty()) {
                    return s;
                }
            }
        }
        return null;
    }

    private static String text(Object value) {
        return value == null ? null : String.valueOf(value);
    }

    private static String write(Object value) {
        try {
            return JSON.writeValueAsString(value);
        } catch (JsonProcessingException e) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "payload 序列化失败");
        }
    }
}
