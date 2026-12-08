package com.sentinel.sentinel_x.task;

import com.sentinel.sentinel_x.dto.TaskCreateRequest;
import com.sentinel.sentinel_x.dto.TaskView;
import com.sentinel.sentinel_x.testsupport.AiastestCleanup;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.jdbc.core.JdbcTemplate;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * P5-01/02/03 报告定稿契约（契约 §3）。
 *
 * <p>覆盖：九段固定标题、finalize 幂等（两次返回同一 report_id）、
 * regenerate 版本递增但 id 不变、report_finalized 事件 payload、
 * 以及“thinking 事件绝不进正文”的硬约束。</p>
 */
@SpringBootTest
class ReportFinalizerTest {

    private static final long USER_ID = AiastestCleanup.TEST_USER_ID;

    @Autowired
    private TaskRuntimeService runtimeService;

    @Autowired
    private TaskTreeService taskTreeService;

    @Autowired
    private TaskPocService taskPocService;

    @Autowired
    private ReportFinalizerService reportFinalizerService;

    @Autowired
    private JdbcTemplate jdbc;

    private final List<String> createdTaskIds = new ArrayList<>();

    @BeforeEach
    void cleanBefore() {
        AiastestCleanup.deleteAllTestTasks(jdbc);
        createdTaskIds.clear();
    }

    @AfterEach
    void cleanAfter() {
        for (String taskId : createdTaskIds) {
            AiastestCleanup.deleteTask(jdbc, taskId);
        }
        createdTaskIds.clear();
    }

    private TaskView newTask(String suffix) {
        TaskCreateRequest request = new TaskCreateRequest();
        request.setTarget(AiastestCleanup.testTarget(suffix));
        request.setMode("auto");
        request.setScope(Map.of("allow_hosts", List.of("127.0.0.1")));
        TaskView view = runtimeService.create(USER_ID, request);
        createdTaskIds.add(view.getTaskId());
        return view;
    }

    private String addEvidence(String taskId, String summary) {
        Map<String, Object> evidence = taskTreeService.addEvidence(
                taskId, "http_exchange", "p5-fixture", summary, Map.of("status", 200));
        return String.valueOf(evidence.get("id"));
    }

    private String addVerifiedPoc(String taskId, String evidenceId) {
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("name", "越权读取 /api/users/2");
        body.put("request_raw", "{\"method\":\"GET\",\"url\":\"http://127.0.0.1/api/users/2\"}");
        body.put("expected_result", "200");
        body.put("confidence", "high");
        body.put("verified", 1);
        body.put("evidence_ids", List.of(evidenceId));
        Map<String, Object> poc = taskPocService.addPoc(taskId, body);
        return String.valueOf(poc.get("id"));
    }

    @Test
    void finalizeProducesNineFixedSectionsAndIsIdempotent() {
        TaskView task = newTask("report-nine-" + UUID.randomUUID());
        String taskId = task.getTaskId();
        String evidenceId = addEvidence(taskId, "GET /api/users/2 返回他人资料");
        String pocId = addVerifiedPoc(taskId, evidenceId);

        Map<String, Object> finding = taskTreeService.addFinding(
                taskId, null, "越权访问他人资料", "high", "confirmed",
                List.of(evidenceId), pocId);
        assertEquals(pocId, finding.get("poc_id"));

        taskPocService.upsertClaim(taskId, Map.of(
                "claim_key", "idor-users", "statement", "/api/users/{id} 缺少属主校验"));
        taskPocService.addExperiment(taskId, Map.of(
                "method", "manual_replay", "outcome", "confirmed", "summary", "复现成功"));

        // 终态流程自动出报告（P5：stop 不再写旧的六段占位报告）
        runtimeService.stop(USER_ID, taskId, "p5 report test");

        var record = reportFinalizerService.findReport(taskId);
        assertNotNull(record, "任务停止后必须已经有报告");
        String markdown = record.getContent();

        for (String title : ReportFinalizerService.SECTION_TITLES) {
            assertTrue(markdown.contains("## " + title), "缺少固定段：" + title);
        }
        assertTrue(markdown.contains("渗透测试报告"), "标题必须包含‘渗透测试报告’");
        assertTrue(markdown.contains("越权访问他人资料"), "发现详情必须来自 task_finding");
        assertTrue(markdown.contains("越权读取 /api/users/2"), "发现详情必须带 PoC 名称");
        assertTrue(markdown.contains(pocId), "发现详情必须带 poc_id");

        Object sections = reportFinalizerService.view(record).get("sections");
        assertTrue(sections instanceof List<?> list && list.size() == 9,
                "sections 必须是 9 段：" + sections);

        // 幂等：重复 finalize 返回同一 report_id，不新增版本
        Map<String, Object> first = reportFinalizerService.finalizeForUser(taskId, "manual", false);
        Map<String, Object> second = reportFinalizerService.finalizeForUser(taskId, "manual", false);
        assertEquals(first.get("report_id"), record.getId());
        assertEquals(first.get("report_id"), second.get("report_id"));
        assertEquals(first.get("report_version"), second.get("report_version"));

        // regenerate：同一 report_id，版本递增
        Map<String, Object> regenerated = reportFinalizerService.finalizeForUser(taskId, "manual", true);
        assertEquals(record.getId(), regenerated.get("report_id"));
        int before = ((Number) first.get("report_version")).intValue();
        int after = ((Number) regenerated.get("report_version")).intValue();
        assertTrue(after > before, "regenerate 必须递增 report_version：" + before + " -> " + after);

        // 事件：report_finalized + 契约要求字段（解析 JSON，别按字符串拼写断言）
        List<Map<String, Object>> events = jdbc.queryForList(
                "SELECT type, payload FROM task_event WHERE task_id = ? AND type = 'report_finalized'"
                        + " ORDER BY seq", taskId);
        assertFalse(events.isEmpty(), "必须写 report_finalized 事件");
        String payload = String.valueOf(events.get(events.size() - 1).get("payload"));
        Map<String, Object> eventPayload = parseJson(payload);
        assertNotNull(eventPayload.get("report_id"), payload);
        assertEquals(9, ((Number) eventPayload.get("section_count")).intValue(), payload);
        assertNotNull(eventPayload.get("kind"), payload);
        assertNotNull(eventPayload.get("final_reason"), payload);
    }

    private Map<String, Object> parseJson(String json) {
        try {
            @SuppressWarnings("unchecked")
            Map<String, Object> parsed = new com.fasterxml.jackson.databind.ObjectMapper()
                    .readValue(json, Map.class);
            return parsed;
        } catch (Exception e) {
            throw new IllegalStateException("事件 payload 不是合法 JSON：" + json, e);
        }
    }

    @Test
    void thinkingEventsNeverEnterReportBody() {
        TaskView task = newTask("report-thinking-" + UUID.randomUUID());
        String taskId = task.getTaskId();
        runtimeService.appendExternalEvent(taskId, "thinking",
                Map.of("text", "THINKING-INTERNAL-SECRET-12345", "tokens", 42));

        Map<String, Object> report = reportFinalizerService.finalizeForUser(taskId, "manual", false);
        String markdown = String.valueOf(report.get("markdown"));
        assertFalse(markdown.contains("THINKING-INTERNAL-SECRET-12345"),
                "thinking 事件不允许进入报告正文");
        assertTrue(markdown.contains("## 一、执行摘要"));
        assertTrue(markdown.contains("## 九、结论与后续动作"));
    }

    @Test
    void aiFinalizeIsIdempotentForIdenticalMarkdown() {
        TaskView task = newTask("report-ai-" + UUID.randomUUID());
        String taskId = task.getTaskId();
        String markdown = "# 渗透测试报告\n\n## 一、执行摘要\n\nAI 版本\n";

        Map<String, Object> first = reportFinalizerService.finalizeFromAi(
                taskId, "final", markdown, Map.of("evidence_chain", Map.of(
                        "verdict", "confirmed", "evidence_ids", List.of(), "confidence", 0.5)),
                "ready_to_report");
        Map<String, Object> second = reportFinalizerService.finalizeFromAi(
                taskId, "final", markdown, Map.of(), "ready_to_report");

        assertEquals(first.get("report_id"), second.get("report_id"));
        assertEquals(first.get("report_version"), second.get("report_version"),
                "相同 markdown 的重复 AI finalize 不许递增版本");
        assertEquals("final", second.get("kind"));
    }
}
