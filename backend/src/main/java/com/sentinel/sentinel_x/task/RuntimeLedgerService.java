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
        projectObservationGraph(taskId, agentId, toolName, target, ok, evidenceId, summary,
                errorText, safe.get("args"), safe.get("result"));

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
        projectAgentGraph(taskId, id, parent, name, role, brief, status, safe.get("result"));
        return agentView(id, taskId);
    }

    private static String graphNodeId(String taskId, String key) {
        return UUID.nameUUIDFromBytes((taskId + "|node|" + key).getBytes(StandardCharsets.UTF_8)).toString();
    }

    private static String graphEdgeId(String taskId, String src, String dst, String relation) {
        return UUID.nameUUIDFromBytes((taskId + "|edge|" + src + "|" + dst + "|" + relation).getBytes(StandardCharsets.UTF_8)).toString();
    }

    private void upsertGraphNode(String taskId, String key, String type, String label, String status, Object data) {
        LocalDateTime now = LocalDateTime.now();
        jdbc.update("INSERT INTO task_graph_node (id, task_id, node_key, node_type, label, status, data_json, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?) "
                        + "ON DUPLICATE KEY UPDATE node_type=VALUES(node_type), label=VALUES(label), status=COALESCE(VALUES(status),status), data_json=COALESCE(VALUES(data_json),data_json), updated_at=VALUES(updated_at)",
                graphNodeId(taskId, key), taskId, key, type, label == null ? "" : label, status, json(data),
                Timestamp.valueOf(now), Timestamp.valueOf(now));
    }

    private void upsertGraphEdge(String taskId, String src, String dst, String relation) {
        jdbc.update("INSERT IGNORE INTO task_graph_edge (id, task_id, src_key, dst_key, relation, created_at) VALUES (?,?,?,?,?,?)",
                graphEdgeId(taskId, src, dst, relation), taskId, src, dst, relation, Timestamp.valueOf(LocalDateTime.now()));
    }

    @SuppressWarnings("unchecked")
    private void projectObservationGraph(String taskId, String agentId, String toolName, String target,
                                         boolean ok, String evidenceId, String summary, String error,
                                         Object rawArgs, Object rawResult) {
        try {
            String actualTarget = target == null ? "" : target.trim();
            if (actualTarget.isEmpty() && rawArgs instanceof Map<?, ?> args) {
                for (String key : List.of("url", "target", "host", "domain")) {
                    Object v = args.get(key);
                    if (v != null && !String.valueOf(v).isBlank()) {
                        actualTarget = String.valueOf(v).trim();
                        break;
                    }
                }
            }
            ensureAgentNode(taskId, agentId);
            String evidenceKey = "evidence:" + evidenceId;
            Map<String, Object> evidenceData = new LinkedHashMap<>();
            evidenceData.put("evidence_id", evidenceId);
            evidenceData.put("tool", toolName);
            evidenceData.put("agent_id", agentId);
            evidenceData.put("target", actualTarget);
            evidenceData.put("ok", ok);
            if (error != null) evidenceData.put("error", error);
            String label = toolName + (ok ? " · " : " 失败 · ")
                    + (summary == null || summary.isBlank() ? evidenceId.substring(0, 8) : summary.substring(0, Math.min(120, summary.length())));
            upsertGraphNode(taskId, evidenceKey, "evidence", label, ok ? "ok" : "error", evidenceData);
            upsertGraphEdge(taskId, "agent:" + agentId, evidenceKey, "produced");
            if (!actualTarget.isEmpty()) {
                String assetKey = "asset:" + actualTarget;
                Map<String, Object> assetData = new LinkedHashMap<>();
                assetData.put("target", actualTarget);
                assetData.put("last_tool", toolName);
                upsertGraphNode(taskId, assetKey, "asset", actualTarget, ok ? "observed" : "error", assetData);
                upsertGraphEdge(taskId, assetKey, evidenceKey, "observed_by");
            }
        } catch (Exception ignored) {
            // Graph projection is additive evidence; never break the canonical ledger write.
        }
    }

    private void ensureAgentNode(String taskId, String agentId) {
        if (agentId == null || agentId.isBlank()) return;
        List<Map<String, Object>> rows = jdbc.queryForList(
                "SELECT name, role, parent_agent_id FROM task_agent WHERE task_id=? AND id=?", taskId, agentId);
        if (rows.isEmpty()) {
            Map<String, Object> data = new LinkedHashMap<>();
            data.put("agent_id", agentId);
            upsertGraphNode(taskId, "agent:" + agentId, "agent", agentId, "running", data);
            return;
        }
        Map<String, Object> row = rows.get(0);
        Map<String, Object> data = new LinkedHashMap<>();
        data.put("agent_id", agentId);
        data.put("role", row.get("role"));
        data.put("parent_agent_id", row.get("parent_agent_id"));
        upsertGraphNode(taskId, "agent:" + agentId, "agent", text(row.get("name"), agentId), "running", data);
    }

    private void projectAgentGraph(String taskId, String id, String parent, String name, String role,
                                   String brief, String status, Object result) {
        try {
            String key = "agent:" + id;
            Map<String, Object> data = new LinkedHashMap<>();
            data.put("agent_id", id);
            data.put("name", name);
            data.put("role", role);
            data.put("parent_agent_id", parent);
            if (result != null) data.put("result", result);
            String agentStatus = switch (status == null ? "" : status) {
                case "done", "completed", "success" -> "done";
                case "failed", "error" -> "failed";
                case "cancelled", "canceled", "interrupted", "stopped" -> "stopped";
                case "queued", "pending" -> "queued";
                case "paused" -> "paused";
                case "partial" -> "partial";
                default -> "running";
            };
            upsertGraphNode(taskId, key, "agent", name + (role == null || role.isBlank() ? "" : " · " + role), agentStatus, data);
            if (!"main".equals(id)) {
                String intentKey = "intent:" + id;
                String intentLabel = brief == null || brief.isBlank() ? name : brief;
                if (intentLabel.length() > 160) intentLabel = intentLabel.substring(0, 160) + "…";
                Map<String, Object> intentData = new LinkedHashMap<>();
                intentData.put("agent_id", id);
                intentData.put("name", name);
                intentData.put("role", role);
                intentData.put("brief", brief);
                if (result != null) intentData.put("result", result);
                upsertGraphNode(taskId, intentKey, "intent", intentLabel, agentStatus, intentData);
                String root = "agent:" + (parent == null || parent.isBlank() ? "main" : parent);
                upsertGraphEdge(taskId, root, intentKey, "spawned");
                upsertGraphEdge(taskId, intentKey, key, "assigned_to");
            }
        } catch (Exception ignored) {
            // see projectObservationGraph
        }
    }

    /** Materialize graph for agents/evidence recorded before V46 projection existed. */
    private void backfillGraphIfEmpty(String taskId) {
        Integer count = jdbc.queryForObject("SELECT COUNT(*) FROM task_graph_node WHERE task_id=?", Integer.class, taskId);
        if (count != null && count > 0) return;
        for (Map<String, Object> a : listAgents(taskId)) {
            projectAgentGraph(taskId, text(a.get("id"), null), text(a.get("parent_agent_id"), null),
                    text(a.get("name"), "agent"), text(a.get("role"), "worker"),
                    text(a.get("brief"), ""), text(a.get("status"), "queued"), a.get("result"));
        }
        for (Map<String, Object> e : evidence(taskId)) {
            Object p = e.get("payload");
            Map<?, ?> payload = p instanceof Map<?, ?> m ? m : Map.of();
            Object args = payload.get("args");
            Object res = payload.get("result");
            projectObservationGraph(taskId, text(e.get("agent_id"), "main"), text(e.get("source"), "unknown"),
                    text(payload.get("target"), ""), !Boolean.FALSE.equals(payload.get("ok")),
                    text(e.get("evidence_id"), ""), text(e.get("summary"), ""),
                    payload.get("error") == null ? null : String.valueOf(payload.get("error")), args, res);
        }
    }

    public Map<String, Object> graph(String taskId) {
        requireTask(taskId);
        backfillGraphIfEmpty(taskId);
        List<Map<String, Object>> nodes = jdbc.query(
                "SELECT id, node_key, node_type, label, status, data_json, created_at, updated_at FROM task_graph_node WHERE task_id=? ORDER BY created_at ASC",
                (rs, n) -> {
                    Map<String, Object> m = new LinkedHashMap<>();
                    m.put("id", rs.getString("id"));
                    m.put("key", rs.getString("node_key"));
                    m.put("type", rs.getString("node_type"));
                    m.put("label", rs.getString("label"));
                    m.put("status", rs.getString("status"));
                    m.put("data", parse(rs.getString("data_json")));
                    m.put("created_at", rs.getTimestamp("created_at"));
                    m.put("updated_at", rs.getTimestamp("updated_at"));
                    return m;
                }, taskId);
        List<Map<String, Object>> edges = jdbc.query(
                "SELECT id, task_id, src_key, dst_key, relation, created_at FROM task_graph_edge WHERE task_id=? ORDER BY created_at ASC",
                (rs, n) -> {
                    Map<String, Object> m = new LinkedHashMap<>();
                    m.put("id", rs.getString("id"));
                    m.put("source", rs.getString("src_key"));
                    m.put("target", rs.getString("dst_key"));
                    m.put("relation", rs.getString("relation"));
                    m.put("created_at", rs.getTimestamp("created_at"));
                    return m;
                }, taskId);
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("nodes", nodes);
        out.put("edges", edges);
        return out;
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
        out.put("graph", graph(taskId));
        return out;
    }
}
