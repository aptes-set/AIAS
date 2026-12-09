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
import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * ROE-01 / ROE-02（N-29）：PoC replay 的授权闸门。
 *
 * <p>背景：<b>task_scope.allow_hosts 只回答"这个 host 在不在任务白名单里"</b>，
 * 它回答不了"谁授权、授权到什么时候"。replay 是唯一会把 PoC 原样真发出去的执行点，
 * 所以它必须在发送前再过一次交战闸门（active + window + targets-in-scope）。</p>
 *
 * <p>本类断言四件事，且都以"字节有没有发出去"为准：</p>
 * <ol>
 *   <li>没有交战的公共任务 → 409 {@code ROE_DENIED}，本地探针 <b>0 次命中</b>，
 *       并落一条 {@code layer=poe_replay} 的 {@code roe_denied} 事件；</li>
 *   <li>交战窗口已过 → 同样拒绝（过期授权不是授权）；</li>
 *   <li>目标不在交战 targets 内 → 同样拒绝（白名单内有、授权范围外）；</li>
 *   <li>active + 窗口内 + 目标在范围 → 放行且真的打到本地服务。</li>
 * </ol>
 */
@SpringBootTest
class RoeReplayGateTest {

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
    private final AtomicInteger hits = new AtomicInteger();
    private HttpServer server;
    private int port;

    @BeforeEach
    void setUp() throws Exception {
        AiastestCleanup.deleteAllTestTasks(jdbc);
        createdTaskIds.clear();
        createdEngagementIds.clear();
        hits.set(0);
        server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/probe", exchange -> {
            hits.incrementAndGet();
            byte[] body = "roe-ok".getBytes(StandardCharsets.UTF_8);
            exchange.getResponseHeaders().add("Content-Type", "text/plain");
            exchange.sendResponseHeaders(200, body.length);
            try (OutputStream out = exchange.getResponseBody()) {
                out.write(body);
            }
        });
        server.start();
        port = server.getAddress().getPort();
    }

    @AfterEach
    void tearDown() {
        for (String taskId : createdTaskIds) {
            AiastestCleanup.deleteTask(jdbc, taskId);
        }
        createdTaskIds.clear();
        for (Long engagementId : createdEngagementIds) {
            jdbc.update("DELETE FROM engagement WHERE id = ?", engagementId);
        }
        createdEngagementIds.clear();
        if (server != null) {
            server.stop(0);
            server = null;
        }
    }

    // ------------------------------------------------------------------ 工具

    private TaskView newTask(String suffix, Long engagementId) {
        TaskCreateRequest request = new TaskCreateRequest();
        request.setTarget(AiastestCleanup.testTarget(suffix));
        request.setMode("auto");
        request.setScope(Map.of("allow_hosts", List.of("127.0.0.1")));
        request.setEngagementId(engagementId);
        TaskView view = runtimeService.create(USER_ID, request);
        createdTaskIds.add(view.getTaskId());
        return view;
    }

    private Long newEngagement(String taskTarget, String status,
                               LocalDateTime start, LocalDateTime end,
                               List<String> inScope) {
        EngagementDTO dto = new EngagementDTO();
        dto.setName("ROE gate " + UUID.randomUUID());
        dto.setAuthorizationRef("E2E-ROE-" + UUID.randomUUID());
        dto.setStatus(status);
        dto.setRiskProfile("standard");
        dto.setWindowStart(start);
        dto.setWindowEnd(end);
        List<Map<String, Object>> targets = new ArrayList<>();
        targets.add(Map.of("type", "host", "value", taskTarget, "in_scope", true));
        for (String host : inScope) {
            targets.add(Map.of("type", "host", "value", host, "in_scope", true));
        }
        dto.setTargets(targets);
        Engagement engagement = engagementService.create(dto, USER_ID);
        createdEngagementIds.add(engagement.getId());
        return engagement.getId();
    }

    /** 把已有交战改成 active + 指定窗口（走 service.update，保持与线上同一条路径）。 */
    private void activate(Long engagementId, String taskTarget,
                          LocalDateTime start, LocalDateTime end) {
        EngagementDTO dto = new EngagementDTO();
        dto.setId(engagementId);
        dto.setName("ROE gate activated " + UUID.randomUUID());
        dto.setAuthorizationRef("E2E-ROE-" + UUID.randomUUID());
        dto.setStatus("active");
        dto.setRiskProfile("standard");
        dto.setWindowStart(start);
        dto.setWindowEnd(end);
        dto.setTargets(List.of(
                Map.of("type", "host", "value", taskTarget, "in_scope", true),
                Map.of("type", "host", "value", "127.0.0.1", "in_scope", true)));
        engagementService.update(dto, USER_ID);
    }

    private Map<String, Object> addVerifiedPoc(String taskId) {        Map<String, Object> body = new LinkedHashMap<>();
        body.put("name", "本地回环探针");
        body.put("request_raw", "{\"method\":\"GET\",\"url\":\"http://127.0.0.1:" + port + "/probe\"}");
        body.put("expected_result", "roe-ok");
        body.put("verified", 1);
        return taskPocService.addPoc(taskId, body);
    }

    private List<Map<String, Object>> roeDeniedEvents(String taskId) {
        List<Map<String, Object>> rows = jdbc.queryForList(
                "SELECT payload FROM task_event WHERE task_id = ? AND type = 'roe_denied'",
                taskId);
        return rows;
    }

    // ------------------------------------------------------------------ 用例

    @Test
    void replayWithoutEngagementIsDeniedAuditedAndSendsNothing() {
        TaskView task = newTask("roe-none-" + UUID.randomUUID(), null);
        Map<String, Object> poc = addVerifiedPoc(task.getTaskId());

        ContractException ex = assertThrows(ContractException.class,
                () -> taskPocService.replay(task.getTaskId(), String.valueOf(poc.get("id"))));

        assertEquals(409, ex.getStatus());
        assertEquals(TaskPocService.ROE_DENIED, ex.getCode());
        assertEquals("poe_replay", ex.getDetails().get("layer"));
        assertEquals(0, hits.get(), "ROE 拒绝必须发生在发送之前：本地探针一次都不许命中");

        List<Map<String, Object>> events = roeDeniedEvents(task.getTaskId());
        assertEquals(1, events.size(), "被拒的越权尝试必须留一条 roe_denied 审计事件");
        String payload = String.valueOf(events.get(0).get("payload"));
        assertTrue(payload.contains("poe_replay"), payload);
        assertTrue(payload.contains("layer"), payload);
        assertTrue(payload.contains("no_engagement"), payload);
    }

    @Test
    void replayInsideActiveWindowHitsTheEndpoint() {
        String suffix = "roe-ok-" + UUID.randomUUID();
        Long engagementId = newEngagement(AiastestCleanup.testTarget(suffix), "active",
                LocalDateTime.now().minusHours(1), LocalDateTime.now().plusHours(2),
                List.of("127.0.0.1"));
        TaskView task = newTask(suffix, engagementId);
        Map<String, Object> poc = addVerifiedPoc(task.getTaskId());

        Map<String, Object> result = taskPocService.replay(
                task.getTaskId(), String.valueOf(poc.get("id")));

        assertEquals(200, result.get("status"));
        assertEquals(1, hits.get(), "合法授权必须真的发出去（不是只返回 200）");
        assertTrue(String.valueOf(result.get("bodyPreview")).contains("roe-ok"));
        assertEquals(0, roeDeniedEvents(task.getTaskId()).size(), "放行不应写 roe_denied");
    }

    @Test
    void replayOutsideEngagementWindowIsDenied() {
        String suffix = "roe-expired-" + UUID.randomUUID();
        // 先以 draft 绑定任务（draft 不做目标/窗口校验），再把交战激活成**已过期**的窗口。
        // 这条路径同时复现了线上真实顺序：授权书过期后，任务还挂在那个交战上。
        String taskTarget = AiastestCleanup.testTarget(suffix);
        Long engagementId = newEngagement(taskTarget, "draft",
                LocalDateTime.now().minusHours(8), LocalDateTime.now().minusHours(4),
                List.of("127.0.0.1"));
        TaskView task = newTask(suffix, engagementId);
        activate(engagementId, taskTarget,
                LocalDateTime.now().minusHours(8), LocalDateTime.now().minusHours(4));
        Map<String, Object> poc = addVerifiedPoc(task.getTaskId());

        ContractException ex = assertThrows(ContractException.class,
                () -> taskPocService.replay(task.getTaskId(), String.valueOf(poc.get("id"))));

        assertEquals(409, ex.getStatus());
        assertEquals(TaskPocService.ROE_DENIED, ex.getCode());
        assertEquals(0, hits.get(), "过期授权不许发请求");
        String payload = String.valueOf(roeDeniedEvents(task.getTaskId()).get(0).get("payload"));
        assertTrue(payload.contains("out_of_window"), payload);
    }

    @Test
    void replayToHostOutsideEngagementTargetsIsDenied() {
        String suffix = "roe-scope-" + UUID.randomUUID();
        // 交战只授权了任务 target，没有 127.0.0.1：task_scope 允许、授权范围不允许。
        Long engagementId = newEngagement(AiastestCleanup.testTarget(suffix), "active",
                LocalDateTime.now().minusHours(1), LocalDateTime.now().plusHours(2),
                List.of());
        TaskView task = newTask(suffix, engagementId);
        Map<String, Object> poc = addVerifiedPoc(task.getTaskId());

        ContractException ex = assertThrows(ContractException.class,
                () -> taskPocService.replay(task.getTaskId(), String.valueOf(poc.get("id"))));

        assertEquals(409, ex.getStatus());
        assertEquals(TaskPocService.ROE_DENIED, ex.getCode());
        assertEquals(0, hits.get());
        String payload = String.valueOf(roeDeniedEvents(task.getTaskId()).get(0).get("payload"));
        assertTrue(payload.contains("target_out_of_scope"), payload);
        assertNotNull(ex.getDetails().get("reason"));
    }
}
