package com.sentinel.sentinel_x.task;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import lombok.RequiredArgsConstructor;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.sql.Timestamp;
import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;

/**
 * Canonical runtime ledger projection: tool observations, attempts, agents.
 * Model self-report is never trusted as a substitute for a recorded execution.
 */
@Service
@RequiredArgsConstructor
public class RuntimeLedgerService {

    private static final ObjectMapper JSON = new ObjectMapper();

    private final JdbcTemplate jdbc;
    private final TaskRuntimeService taskRuntimeService;
    private final TaskTreeService taskTreeService;

    private static String text(Object value, String fallback) {
        if (value == null) return fallback;
        String s = String.valueOf(value).trim();
        return s.isEmpty() ? fallback : s;
    }

    private static String json(Object value) {
        if (value == null) return null;
        try {
            return value instanceof String s ? s : JSON.writeValueAsString(value);
        } catch (JsonProcessingException e) {
            return JSON.valueToTree(value).toString();
        }
    }

    private static Object parse(String raw) {
        if (raw == null || raw.isBlank()) return null;
        try {
            return JSON.readValue(raw, Object.class);
        } catch (Exception e) {
            return raw;
        }
    }

    private static String sha256(String textValue) {
        try {
            MessageDigest digest = MessageDigest.getInstance("SHA-256");
            return HexFormat.of().formatHex(digest.digest(textValue.getBytes(StandardCharsets.UTF_8)));
        } catch (Exception e) {
            throw new IllegalStateException(e);
        }
    }

    private void requireTask(String taskId) {
        taskRuntimeService.getExternal(taskId);
    }

    @Transactional
    public Map<String, Object> recordObservation(String taskId, Map<String, Object> body) {
        requireTask(taskId);
        Map<String, Object> safe = body == null ? Map.of() : body;
        String agentId = text(safe.get("agent_id") != null ? safe.get("agent_id") : safe.get("agentId"), "main");
        String toolCallId = text(safe.get("tool_call_id") != null ? safe.get("tool_call_id") : safe.get("toolCallId"), null);
        String toolName = text(safe.get("tool_name") != null ? safe.get("tool_name") : safe.get("toolName"), "unknown");
        String target = text(safe.get("target"), "");
        boolean ok = !(safe.get("ok") instanceof Boolean b && !b);
        if (safe.get("ok") == null) ok = !(safe.get("error") != null && !String.valueOf(safe.get("error")).isBlank());
        String argsJson = json(safe.get("args"));
        String resultJson = json(safe.get("result"));
        String contentHash = sha256(resultJson == null ? "" : resultJson);
        String errorText = safe.get("error") == null ? null : String.valueOf(safe.get("error"));
        String summary = text(safe.get("summary"), ok ? ("tool " + toolName + " succeeded") : ("tool " + toolName + " failed"));
        if (toolCallId != null) {
            List<Map<String, Object>> existing = jdbc.queryForList(
                    "SELECT id, content_sha256 FROM task_evidence WHERE task_id=? AND agent_id=? AND tool_call_id=? ORDER BY created_at ASC LIMIT 1",
                    taskId, agentId, toolCallId);
            if (!existing.isEmpty()) {
                Map<String, Object> out = new LinkedHashMap<>();
                out.put("evidence_id", existing.get(0).get("id"));
                out.put("content_sha256", existing.get(0).get("content_sha256"));
                out.put("duplicate", true);
                return out;
            }
        }
        String evidenceId = UUID.randomUUID().toString();
        LocalDateTime now = LocalDateTime.now();
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("agent_id", agentId);
        payload.put("tool_call_id", toolCallId);
        payload.put("tool_name", toolName);
        payload.put("target", target);
        payload.put("ok", ok);
        payload.put("args", parse(argsJson));
        payload.put("result", parse(resultJson));
        if (errorText != null) payload.put("error", errorText);
        String payloadJson = json(payload);
        jdbc.update("INSERT INTO task_evidence (id, task_id, evidence_type, source, summary, payload, created_at, agent_id, tool_call_id, content_sha256) VALUES (?,?,?,?,?,?,?,?,?,?)",
                evidenceId, taskId, "tool_result", toolName, summary, payloadJson, Timestamp.valueOf(now),
                agentId, toolCallId, contentHash);

        String fingerprint = sha256(taskId + "|" + agentId + "|" + toolCallId + "|" + toolName + "|" + argsJson);
        String attemptId = UUID.randomUUID().toString();
        jdbc.update("INSERT INTO task_attempt (id, task_id, hypothesis_id, tool, fingerprint, status, evidence_ids, created_at, args_hash, result_hash, agent_id, target, error_text) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                attemptId, taskId, "", toolName, fingerprint, ok ? "success" : "error",
                json(List.of(evidenceId)), Timestamp.valueOf(now),
                sha256(argsJson == null ? "" : argsJson), contentHash, agentId, target, errorText);

        Map<String, Object> out = new LinkedHashMap<>();
        out.put("evidence_id", evidenceId);
        out.put("attempt_id", attemptId);
        out.put("content_sha256", contentHash);
        out.put("ok", ok);
        out.put("duplicate", false);
        return out;
    }

    @Transactional
    public Map<String, Object> upsertAgent(String taskId, Map<String, Object> body) {
        requireTask(taskId);
        Map<String, Object> safe = body == null ? Map.of() : body;
        String id = text(safe.get("id") != null ? safe.get("id") : safe.get("agent_id"), null);
        if (id == null) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "agent id 必填");
        }
        String parent = text(safe.get("parent_agent_id") != null ? safe.get("parent_agent_id") : safe.get("parentAgentId"), null);
        String name = text(safe.get("name"), id.equals("main") ? "main" : "subagent");
        String role = text(safe.get("role"), id.equals("main") ? "supervisor" : "worker");
        String brief = text(safe.get("brief"), "");
        String status = text(safe.get("status"), "queued");
        String resultJson = json(safe.get("result") != null ? safe.get("result") : safe.get("result_json"));
        String usageJson = json(safe.get("usage") != null ? safe.get("usage") : safe.get("usage_json"));
        LocalDateTime now = LocalDateTime.now();
        Object finished = (status.equals("done") || status.equals("failed") || status.equals("cancelled") || status.equals("interrupted"))
                ? Timestamp.valueOf(now) : null;
        jdbc.update("INSERT INTO task_agent (id, task_id, parent_agent_id, name, role, brief, status, result_json, usage_json, created_at, updated_at, finished_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?) "
                        + "ON DUPLICATE KEY UPDATE parent_agent_id=VALUES(parent_agent_id), name=VALUES(name), role=VALUES(role), brief=VALUES(brief), status=VALUES(status), result_json=VALUES(result_json), usage_json=VALUES(usage_json), updated_at=VALUES(updated_at), finished_at=VALUES(finished_at)",
                id, taskId, parent, name, role, brief, status, resultJson, usageJson, Timestamp.valueOf(now), Timestamp.valueOf(now), finished);
        return agentView(id, taskId);
    }

    private Map<String, Object> agentView(String id, String taskId) {
        return jdbc.queryForObject(
                "SELECT id, task_id, parent_agent_id, name, role, brief, status, result_json, usage_json, created_at, updated_at, finished_at FROM task_agent WHERE id=? AND task_id=?",
                (rs, n) -> {
                    Map<String, Object> m = new LinkedHashMap<>();
                    m.put("id", rs.getString("id"));
                    m.put("task_id", rs.getString("task_id"));
                    m.put("parent_agent_id", rs.getString("parent_agent_id"));
                    m.put("name", rs.getString("name"));
                    m.put("role", rs.getString("role"));
                    m.put("brief", rs.getString("brief"));
                    m.put("status", rs.getString("status"));
                    m.put("result", parse(rs.getString("result_json")));
                    m.put("usage", parse(rs.getString("usage_json")));
                    m.put("created_at", rs.getTimestamp("created_at") == null ? null : rs.getTimestamp("created_at").toLocalDateTime());
                    m.put("updated_at", rs.getTimestamp("updated_at") == null ? null : rs.getTimestamp("updated_at").toLocalDateTime());
                    m.put("finished_at", rs.getTimestamp("finished_at") == null ? null : rs.getTimestamp("finished_at").toLocalDateTime());
                    return m;
                }, id, taskId);
    }

    public List<Map<String, Object>> listAgents(String taskId) {
        requireTask(taskId);
        List<String> ids = jdbc.queryForList("SELECT id FROM task_agent WHERE task_id=? ORDER BY created_at ASC", String.class, taskId);
        List<Map<String, Object>> out = new ArrayList<>();
        for (String id : ids) out.add(agentView(id, taskId));
        return out;
    }

    public List<Map<String, Object>> attempts(String taskId) {
        requireTask(taskId);
        return jdbc.query("SELECT id, task_id, hypothesis_id, tool, fingerprint, status, evidence_ids, created_at, args_hash, result_hash, duplicate_of, agent_id, target, error_text FROM task_attempt WHERE task_id=? ORDER BY created_at ASC",
                (rs, n) -> {
                    Map<String, Object> m = new LinkedHashMap<>();
                    m.put("id", rs.getString("id"));
                    m.put("task_id", rs.getString("task_id"));
                    m.put("tool", rs.getString("tool"));
                    m.put("status", rs.getString("status"));
                    m.put("agent_id", rs.getString("agent_id"));
                    m.put("target", rs.getString("target"));
                    m.put("error", rs.getString("error_text"));
                    m.put("evidence_ids", parse(rs.getString("evidence_ids")));
                    m.put("content_sha256", rs.getString("result_hash"));
                    m.put("created_at", rs.getTimestamp("created_at"));
                    return m;
                }, taskId);
    }

    public List<Map<String, Object>> evidence(String taskId) {
        requireTask(taskId);
        return jdbc.query("SELECT id, task_id, evidence_type, source, summary, payload, created_at, agent_id, tool_call_id, content_sha256 FROM task_evidence WHERE task_id=? ORDER BY created_at ASC",
                (rs, n) -> {
                    Map<String, Object> m = new LinkedHashMap<>();
                    m.put("evidence_id", rs.getString("id"));
                    m.put("task_id", rs.getString("task_id"));
                    m.put("type", rs.getString("evidence_type"));
                    m.put("source", rs.getString("source"));
                    m.put("summary", rs.getString("summary"));
                    m.put("payload", parse(rs.getString("payload")));
                    m.put("agent_id", rs.getString("agent_id"));
                    m.put("tool_call_id", rs.getString("tool_call_id"));
                    m.put("content_sha256", rs.getString("content_sha256"));
                    m.put("created_at", rs.getTimestamp("created_at"));
                    return m;
                }, taskId);
    }

    public Map<String, Object> investigation(String taskId) {
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("task", taskRuntimeService.getExternal(taskId));
        out.put("agents", listAgents(taskId));
        out.put("attempts", attempts(taskId));
        out.put("evidence", evidence(taskId));
        Map<String, Object> tree = taskTreeService.get(taskId);
        out.put("hypotheses", tree.getOrDefault("hypotheses", List.of()));
        out.put("findings", taskTreeService.findings(taskId));
        return out;
    }
}
