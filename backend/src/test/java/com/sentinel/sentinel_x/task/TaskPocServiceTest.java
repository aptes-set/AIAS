package com.sentinel.sentinel_x.task;

import com.sentinel.sentinel_x.common.ContractException;
import com.sentinel.sentinel_x.dto.EngagementDTO;
import com.sentinel.sentinel_x.dto.TaskCreateRequest;
import com.sentinel.sentinel_x.dto.TaskView;
import com.sentinel.sentinel_x.entity.Engagement;
import com.sentinel.sentinel_x.service.EngagementService;
import com.sentinel.sentinel_x.testsupport.AiastestCleanup;
import com.sun.net.httpserver.HttpServer;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.jdbc.core.JdbcTemplate;

import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * P5-04 / P5-06 / P5-07：claims / experiments / pocs CRUD 与 replay 边界。
 *
 * <p>replay 关键点：<b>真发请求</b>（本地 JDK HttpServer），但目标 host 必须在
 * {@code task_scope.allow_hosts} 里；越界必须 409 {@code SCOPE_DENIED}，且不能真发出去。</p>
 */
@SpringBootTest
class TaskPocServiceTest {

    private static final long USER_ID = AiastestCleanup.TEST_USER_ID;

    @Autowired
    private TaskRuntimeService runtimeService;

    @Autowired
    private TaskPocService taskPocService;

    @Autowired
    private EngagementService engagementService;

    @Autowired
    private JdbcTemplate jdbc;

    private final List<String> createdTaskIds = new ArrayList<>();
    private final List<Long> createdEngagementIds = new ArrayList<>();
    private HttpServer server;

    @BeforeEach
    void cleanBefore() {
        AiastestCleanup.deleteAllTestTasks(jdbc);
        createdTaskIds.clear();
    }

    @AfterEach
    void cleanAfter() throws Exception {
        for (String taskId : createdTaskIds) {
            AiastestCleanup.deleteTask(jdbc, taskId);
        }
        createdTaskIds.clear();
        // ROE-01：任务必须先删，再删交战（task.engagement_id 指向它）
        for (Long engagementId : createdEngagementIds) {
            jdbc.update("DELETE FROM engagement WHERE id = ?", engagementId);
        }
        createdEngagementIds.clear();
        if (server != null) {
            server.stop(0);
            server = null;
        }
    }

    private TaskView newTask(String suffix, List<String> allowHosts) {
        return newTask(suffix, allowHosts, null);
    }

    private TaskView newTask(String suffix, List<String> allowHosts, Long engagementId) {
        TaskCreateRequest request = new TaskCreateRequest();
        request.setTarget(AiastestCleanup.testTarget(suffix));
        request.setMode("auto");
        request.setScope(Map.of("allow_hosts", allowHosts));
        request.setEngagementId(engagementId);
        TaskView view = runtimeService.create(USER_ID, request);
        createdTaskIds.add(view.getTaskId());
        return view;
    }

    /**
     * ROE-01：replay 现在要求「active + 窗口内 + 目标在范围」。
     *
     * <p>这是**测试前置**的变化（不是断言变化）：以前 replay 只看 task_scope，
     * 现在还要一张 active 交战。目标的 {@code in_scope} 同时包含任务 target 与
     * {@code 127.0.0.1}——建任务时会校验 target，回放时校验 127.0.0.1。</p>
     */
    private Long newActiveEngagement(String taskTarget) {
        EngagementDTO dto = new EngagementDTO();
        dto.setName("ROE replay " + UUID.randomUUID());
        dto.setAuthorizationRef("E2E-ROE-" + UUID.randomUUID());
        dto.setStatus("active");
        dto.setRiskProfile("standard");
        dto.setWindowStart(java.time.LocalDateTime.now().minusHours(1));
        dto.setWindowEnd(java.time.LocalDateTime.now().plusHours(2));
        dto.setTargets(List.of(
                Map.of("type", "host", "value", taskTarget, "in_scope", true),
                Map.of("type", "host", "value", "127.0.0.1", "in_scope", true)));
        Engagement engagement = engagementService.create(dto, USER_ID);
        createdEngagementIds.add(engagement.getId());
        return engagement.getId();
    }

    private int startLocalServer() throws Exception {
        server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/probe", exchange -> {
            byte[] body = "replay-ok".getBytes(StandardCharsets.UTF_8);
            exchange.getResponseHeaders().add("Content-Type", "text/plain");
            exchange.sendResponseHeaders(200, body.length);
            try (OutputStream out = exchange.getResponseBody()) {
                out.write(body);
            }
        });
        server.start();
        return server.getAddress().getPort();
    }

    @Test
    void claimUpsertIsIdempotentByClaimKey() {
        TaskView task = newTask("poc-claim-" + UUID.randomUUID(), List.of("127.0.0.1"));
        Map<String, Object> first = taskPocService.upsertClaim(task.getTaskId(), Map.of(
                "claim_key", "auth-bypass", "statement", "登录接口可绕过", "status", "open"));
        Map<String, Object> second = taskPocService.upsertClaim(task.getTaskId(), Map.of(
                "claim_key", "auth-bypass", "statement", "登录接口可绕过（复述）", "status", "supported"));

        assertEquals(first.get("id"), second.get("id"), "同 claim_key 必须 upsert 同一行");
        assertEquals("supported", second.get("status"));
        assertEquals(1, taskPocService.listClaims(task.getTaskId()).size());
        assertEquals(2L, countEvents(task.getTaskId(), "claim_updated"),
                "写入 + 更新各一条事件（claim 的 created/updated 都留痕）");
    }

    @Test
    void experimentWritesRowAndEvent() {
        TaskView task = newTask("poc-exp-" + UUID.randomUUID(), List.of("127.0.0.1"));
        Map<String, Object> claim = taskPocService.upsertClaim(task.getTaskId(), Map.of(
                "claim_key", "sqli-login", "statement", "登录处 SQL 注入"));
        Map<String, Object> experiment = taskPocService.addExperiment(task.getTaskId(), Map.of(
                "claim_id", claim.get("id"), "method", "sqlmap", "outcome", "confirmed",
                "request", "POST /login", "response", "500", "summary", "布尔盲注可注入"));

        assertEquals("confirmed", experiment.get("outcome"));
        assertEquals(claim.get("id"), experiment.get("claim_id"));
        assertEquals(1, taskPocService.listExperiments(task.getTaskId()).size());
        assertEquals(1L, countEvents(task.getTaskId(), "experiment_recorded"));
    }

    @Test
    void replayInsideAllowListHitsTheRealEndpoint() throws Exception {
        int port = startLocalServer();
        String suffix = "poc-replay-ok-" + UUID.randomUUID();
        Long engagementId = newActiveEngagement(AiastestCleanup.testTarget(suffix));
        TaskView task = newTask(suffix, List.of("127.0.0.1"), engagementId);
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("name", "本地回环探针");
        body.put("request_raw", "{\"method\":\"GET\",\"url\":\"http://127.0.0.1:" + port + "/probe\"}");
        body.put("expected_result", "replay-ok");
        body.put("verified", 1);
        Map<String, Object> poc = taskPocService.addPoc(task.getTaskId(), body);

        Map<String, Object> result = taskPocService.replay(
                task.getTaskId(), String.valueOf(poc.get("id")));

        assertEquals(200, result.get("status"));
        assertTrue(String.valueOf(result.get("bodyPreview")).contains("replay-ok"));
        assertEquals(true, result.get("matchedExpected"));
        assertEquals(false, result.get("evidence"), "replay 不写证据，必须显式 evidence=false");
        assertEquals(1L, countEvents(task.getTaskId(), "poc_created"));
    }

    @Test
    void replayOutsideAllowListIsRejectedWithScopeDenied() {
        TaskView task = newTask("poc-replay-denied-" + UUID.randomUUID(), List.of("127.0.0.1"));
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("name", "越界目标");
        body.put("request_raw", "{\"method\":\"GET\",\"url\":\"http://not-in-scope.invalid/probe\"}");
        Map<String, Object> poc = taskPocService.addPoc(task.getTaskId(), body);

        ContractException ex = assertThrows(ContractException.class,
                () -> taskPocService.replay(task.getTaskId(), String.valueOf(poc.get("id"))));
        assertEquals(409, ex.getStatus());
        assertEquals(ContractException.SCOPE_DENIED, ex.getCode());
        assertTrue(ex.getMessage().contains("not-in-scope.invalid"), ex.getMessage());
    }

    @Test
    void replayOfUnknownPocIs404() {
        TaskView task = newTask("poc-replay-missing-" + UUID.randomUUID(), List.of("127.0.0.1"));
        ContractException ex = assertThrows(ContractException.class,
                () -> taskPocService.replay(task.getTaskId(), UUID.randomUUID().toString()));
        assertEquals(404, ex.getStatus());
        assertEquals("POC_NOT_FOUND", ex.getCode());
    }

    @Test
    void pocWriteValidatesTaskOwnershipOfFindingAndEvidence() {
        TaskView mine = newTask("poc-mine-" + UUID.randomUUID(), List.of("127.0.0.1"));
        TaskView other = newTask("poc-other-" + UUID.randomUUID(), List.of("127.0.0.1"));
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("name", "外部 finding");
        body.put("request_raw", "{\"method\":\"GET\",\"url\":\"http://127.0.0.1/\"}");
        body.put("finding_id", "no-such-finding");
        var ex = assertThrows(RuntimeException.class,
                () -> taskPocService.addPoc(mine.getTaskId(), body));
        assertNotNull(ex);
        assertFalse(taskPocService.listPocs(mine.getTaskId()).size() > 0);
        assertEquals(0, taskPocService.listPocs(other.getTaskId()).size());
    }

    private long countEvents(String taskId, String type) {
        Long count = jdbc.queryForObject(
                "SELECT COUNT(*) FROM task_event WHERE task_id = ? AND type = ?",
                Long.class, taskId, type);
        return count == null ? 0L : count;
    }
}
