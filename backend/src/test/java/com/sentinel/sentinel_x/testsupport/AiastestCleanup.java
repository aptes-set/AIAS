package com.sentinel.sentinel_x.testsupport;

import org.springframework.jdbc.core.JdbcTemplate;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * P2-02 测试数据隔离工具。
 *
 * <p>规则：</p>
 * <ul>
 *     <li>测试只写独立库 {@code aias_test}，绝不写主库 {@code aias}；</li>
 *     <li>E2E/集成测试创建的任务 target 必须以 {@link #TARGET_PREFIX} 开头，
 *         {@link #deleteTask} 只接受这种任务，避免误删真实任务；</li>
 *     <li>清理严格按 {@code task_id} 删除任务域 9 张表，不碰
 *         {@code asset / vulnerability / scan_report} 等业务表。</li>
 * </ul>
 */
public final class AiastestCleanup {

    /** 测试任务 target 前缀（P2-02：E2E 任务可识别、可精确清理）。 */
    public static final String TARGET_PREFIX = "AIAS-TEST-";

    /** 测试用户 ID 段：与真实用户（从 1 开始）隔开，便于按 user_id 兜底排查。 */
    public static final long TEST_USER_ID = 999_001L;

    /** 只允许清理任务域的表，顺序为"子表先、主表后"。 */
    private static final List<String> TASK_TABLES = List.of(
            "task_event",
            "task_report",
            "task_tree",
            "task_attempt",
            "task_evidence",
            "task_finding",
            "task_scope",
            "task_transition",
            "task"
    );

    /**
     * P5（V27）新增/扩展的任务域表：清理时必须一并删，但不参与
     * {@link #taskTables()} 的"每张表都应有行"断言（并非每个用例都会造 claim/poc）。
     */
    private static final List<String> P5_TABLES = List.of(
            "task_claim",
            "task_experiment",
            "task_poc",
            "task_context",
            "task_message",
            "task_finding_verification"
    );

    private AiastestCleanup() {
    }

    public static List<String> taskTables() {
        return TASK_TABLES;
    }

    public static String testTarget(String suffix) {
        return TARGET_PREFIX + (suffix == null ? "task" : suffix);
    }

    /**
     * 按 task_id 精确清理任务域数据。
     *
     * @return 每张表的删除行数
     * @throws IllegalStateException 目标任务不是 AIAS-TEST- 前缀的测试任务
     */
    public static Map<String, Integer> deleteTask(JdbcTemplate jdbc, String taskId) {
        if (taskId == null || taskId.isBlank()) {
            throw new IllegalArgumentException("taskId 不能为空");
        }
        List<String> targets = jdbc.queryForList(
                "SELECT target_url FROM task WHERE id = ?", String.class, taskId);
        if (!targets.isEmpty()) {
            String target = targets.get(0);
            if (target == null || !target.startsWith(TARGET_PREFIX)) {
                throw new IllegalStateException(
                        "拒绝清理非 AIAS-TEST- 任务: " + taskId + " target=" + target);
            }
        }
        Map<String, Integer> deleted = new LinkedHashMap<>();
        for (String table : P5_TABLES) {
            deleted.put(table, jdbc.update(
                    "DELETE FROM " + table + " WHERE task_id = ?", taskId));
        }
        for (String table : TASK_TABLES) {
            deleted.put(table, jdbc.update(
                    "DELETE FROM " + table + " WHERE " + keyColumn(table) + " = ?", taskId));
        }
        return deleted;
    }

    /** 批量清理所有 AIAS-TEST- 前缀的残留测试任务（仅测试库使用）。 */
    public static int deleteAllTestTasks(JdbcTemplate jdbc) {
        List<String> ids = jdbc.queryForList(
                "SELECT id FROM task WHERE target_url LIKE ?", String.class, TARGET_PREFIX + "%");
        int removed = 0;
        for (String id : new ArrayList<>(ids)) {
            deleteTask(jdbc, id);
            removed++;
        }
        return removed;
    }

    /** 统计某任务在任务域各表的行数，用于断言"清理后为 0"。 */
    public static Map<String, Integer> rowCounts(JdbcTemplate jdbc, String taskId) {
        Map<String, Integer> counts = new LinkedHashMap<>();
        for (String table : TASK_TABLES) {
            counts.put(table, rowCount(jdbc, table, keyColumn(table), taskId));
        }
        return counts;
    }

    public static int rowCount(JdbcTemplate jdbc, String table, String column, String value) {
        Integer count = jdbc.queryForObject(
                "SELECT COUNT(*) FROM " + table + " WHERE " + column + " = ?", Integer.class, value);
        return count == null ? 0 : count;
    }

    /** 业务表总行数快照，用于证明清理没有波及 asset / vulnerability / scan_report。 */
    public static long tableCount(JdbcTemplate jdbc, String table) {
        Long count = jdbc.queryForObject("SELECT COUNT(*) FROM " + table, Long.class);
        return count == null ? 0L : count;
    }

    private static String keyColumn(String table) {
        return "task".equals(table) ? "id" : "task_id";
    }
}
