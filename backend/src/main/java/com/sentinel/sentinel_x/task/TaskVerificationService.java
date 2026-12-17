package com.sentinel.sentinel_x.task;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import lombok.RequiredArgsConstructor;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/**
 * 独立验证记录的 backend 事实层。
 *
 * <p>Python 侧 Verifier 完成只读重放后，把完整 record POST 到内部入口；这里
 * 再判定 verification_level。AI-first 口径：AI 的结论（ai_verdict/status）与
 * Verifier 的结论（verdict）分开保存，Verifier 只能附加事后意见，绝不改写 AI
 * 的 status。只有 verdict=confirmed、read_only=true 且 calls 里真实包含
 * baseline/payload 两个成功观测的记录才可标 independent_verified；否则
 * confirmed 只能标 ai_confirmed，非 confirmed 保留 candidate。</p>
 */
@Service
@RequiredArgsConstructor
public class TaskVerificationService {

    private static final ObjectMapper JSON = new ObjectMapper();

    private final JdbcTemplate jdbc;

    @Transactional
    public Map<String, Object> save(String taskId, Map<String, Object> body) {
        if (taskId == null || taskId.isBlank()) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "taskId 必填");
        }
        Map<String, Object> record = new LinkedHashMap<>();
        Object wrapped = body == null ? null : body.get("record");
        if (wrapped instanceof Map<?, ?> map) {
            for (Map.Entry<?, ?> entry : map.entrySet()) {
                record.put(String.valueOf(entry.getKey()), entry.getValue());
            }
        } else if (body != null) {
            record.putAll(body);
        }
        String findingKey = text(record.get("finding_key"));
        if (findingKey.isBlank()) {
            findingKey = text(record.get("finding_id"));
        }
        if (findingKey.isBlank()) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "finding_key/finding_id 必填");
        }
        String verdict = text(record.get("verdict")).toLowerCase();
        if (!List.of("confirmed", "refuted", "candidate", "blocked").contains(verdict)) {
            verdict = "blocked";
        }
        boolean readOnly = bool(record.get("read_only"));
        boolean independentlyVerified = "confirmed".equals(verdict)
                && readOnly && hasValidReplayCalls(record.get("calls"));
        Object wrappedRequested = body == null ? null : body.get("requested_status");
        Object rawRequested = firstNonBlank(record.get("ai_verdict"),
                record.get("requested_status"),
                wrapped instanceof Map<?, ?> ? wrappedRequested : null,
                record.get("status"),
                "candidate");
        String status = text(rawRequested).toLowerCase(Locale.ROOT);
        if (status.isBlank()) {
            status = "candidate";
        }
        String level = independentlyVerified ? "independent_verified"
                : ("confirmed".equals(status) ? "ai_confirmed" : "candidate");
        record.put("task_id", taskId);
        record.put("finding_key", findingKey);
        record.put("verdict", verdict);
        record.put("ai_verdict", status);
        record.put("verification_level", level);
        record.put("status", status);
        record.put("read_only", readOnly);

        LocalDateTime now = LocalDateTime.now();
        String blob = write(record);
        jdbc.update("""
                        INSERT INTO task_finding_verification (
                            task_id, finding_key, finding_id, group_id, title, status, ai_verdict, verdict,
                            verification_level, confidence, evidence_ref, read_only, budget,
                            budget_used, record_json, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON DUPLICATE KEY UPDATE
                            finding_id = VALUES(finding_id),
                            group_id = VALUES(group_id),
                            title = VALUES(title),
                            status = VALUES(status),
                            ai_verdict = VALUES(ai_verdict),
                            verdict = VALUES(verdict),
                            verification_level = VALUES(verification_level),
                            confidence = VALUES(confidence),
                            evidence_ref = VALUES(evidence_ref),
                            read_only = VALUES(read_only),
                            budget = VALUES(budget),
                            budget_used = VALUES(budget_used),
                            record_json = VALUES(record_json),
                            updated_at = VALUES(updated_at)
                        """,
                taskId,
                findingKey,
                text(record.get("finding_id")),
                text(record.get("group_id")),
                text(record.get("title")),
                status,
                status,
                verdict,
                level,
                number(record.get("confidence")),
                text(record.get("evidence_ref")),
                readOnly ? 1 : 0,
                integer(record.get("budget")),
                integer(record.get("budget_used")),
                blob,
                now,
                now);
        return withProjection(record);
    }

    public List<Map<String, Object>> list(String taskId) {
        List<Map<String, Object>> rows = jdbc.query(
                "SELECT record_json FROM task_finding_verification "
                        + "WHERE task_id = ? ORDER BY updated_at DESC, finding_key ASC",
                (rs, rowNum) -> parse(rs.getString("record_json")), taskId);
        List<Map<String, Object>> out = new ArrayList<>();
        for (Map<String, Object> row : rows) {
            if (row != null) {
                out.add(withProjection(row));
            }
        }
        return out;
    }

    public boolean hasValidIndependent(String taskId, String evidenceRef) {
        if (taskId == null || taskId.isBlank() || evidenceRef == null || evidenceRef.isBlank()) {
            return false;
        }
        Integer count = jdbc.queryForObject(
                "SELECT COUNT(*) FROM task_finding_verification "
                        + "WHERE task_id = ? AND evidence_ref = ? "
                        + "AND verdict = 'confirmed' AND verification_level = 'independent_verified' "
                        + "AND read_only = 1",
                Integer.class, taskId, evidenceRef);
        return count != null && count > 0;
    }

    /**
     * 验证旁路投影：只给 finding 附加验证级别/Verifier 意见，永不改写 AI 给出的
     * requestedStatus。confirmed 只有在存在有效独立验证记录时才标
     * independent_verified，否则标 ai_confirmed（没有服务端 proof 也照样 confirmed）。
     */
    @Transactional(readOnly = true)
    public Map<String, Object> resolveGate(String taskId, String verificationRef,
                                           String requestedStatus, String severity,
                                           boolean hasEvidence) {
        String status = requestedStatus == null ? "candidate" : requestedStatus.trim().toLowerCase();
        if (status.isBlank()) {
            status = "candidate";
        }
        String level;
        String verdict = "";
        String evidenceRef = "";
        if ("confirmed".equals(status)) {
            boolean valid = hasValidIndependent(taskId, verificationRef);
            if (valid) {
                level = "independent_verified";
                verdict = "confirmed";
                evidenceRef = verificationRef == null ? "" : verificationRef.trim();
            } else {
                level = "ai_confirmed";
            }
        } else {
            // 非 confirmed 不冒充独立验证；有证据时沿用旧投影 critic_only，否则 candidate。
            level = hasEvidence ? "critic_only" : "candidate";
        }
        if (verdict.isBlank() && verificationRef != null && !verificationRef.isBlank()) {
            verdict = latestVerdict(taskId, verificationRef);
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("status", status);
        out.put("ai_verdict", status);
        out.put("verification_level", level);
        out.put("verification_verdict", verdict);
        out.put("verification_evidence_ref", evidenceRef);
        return out;
    }

    private String latestVerdict(String taskId, String evidenceRef) {
        List<String> rows = jdbc.query(
                "SELECT verdict FROM task_finding_verification "
                        + "WHERE task_id = ? AND evidence_ref = ? ORDER BY updated_at DESC LIMIT 1",
                (rs, rowNum) -> rs.getString("verdict"), taskId, evidenceRef);
        return rows.isEmpty() || rows.get(0) == null ? "" : rows.get(0);
    }

    @SuppressWarnings("unchecked")
    private static boolean hasValidReplayCalls(Object raw) {
        if (!(raw instanceof List<?> calls) || calls.isEmpty()) {
            return false;
        }
        boolean baseline = false;
        boolean payload = false;
        for (Object item : calls) {
            if (!(item instanceof Map<?, ?> call)) {
                return false;
            }
            if (Boolean.FALSE.equals(call.get("ok")) || text(call.get("tool")).isBlank()) {
                return false;
            }
            String phase = text(call.get("phase")).toLowerCase();
            if ("baseline".equals(phase)) baseline = true;
            if ("payload".equals(phase)) payload = true;
        }
        return baseline && payload;
    }

    private static Map<String, Object> parse(String blob) {
        try {
            @SuppressWarnings("unchecked")
            Map<String, Object> value = JSON.readValue(blob, Map.class);
            return value;
        } catch (Exception ignored) {
            return null;
        }
    }

    private static Map<String, Object> withProjection(Map<String, Object> record) {
        Map<String, Object> out = new LinkedHashMap<>(record);
        Object level = record.get("verification_level");
        out.putIfAbsent("verification_level", level == null ? "candidate" : String.valueOf(level));
        Object status = record.get("status");
        String aiVerdict = text(record.get("ai_verdict"));
        if (aiVerdict.isBlank()) {
            aiVerdict = text(status).isBlank() ? "candidate" : text(status);
        }
        out.put("ai_verdict", aiVerdict);
        out.putIfAbsent("verdict", "");
        out.putIfAbsent("evidence_ref", "");
        return out;
    }

    private static Object firstNonBlank(Object... values) {
        for (Object value : values) {
            if (value != null && !String.valueOf(value).trim().isBlank()) {
                return value;
            }
        }
        return null;
    }

    private static String write(Object value) {
        try {
            return JSON.writeValueAsString(value);
        } catch (JsonProcessingException e) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "验证记录序列化失败");
        }
    }

    private static String text(Object value) {
        return value == null ? "" : String.valueOf(value).trim();
    }

    private static boolean bool(Object value) {
        if (value instanceof Boolean b) return b;
        return value != null && "true".equalsIgnoreCase(String.valueOf(value).trim());
    }

    private static Double number(Object value) {
        if (value instanceof Number n) return n.doubleValue();
        try {
            return value == null || String.valueOf(value).isBlank()
                    ? null : Double.parseDouble(String.valueOf(value));
        } catch (NumberFormatException e) {
            return null;
        }
    }

    private static int integer(Object value) {
        if (value instanceof Number n) return n.intValue();
        try {
            return value == null ? 0 : Integer.parseInt(String.valueOf(value).trim());
        } catch (NumberFormatException e) {
            return 0;
        }
    }
}
