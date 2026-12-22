package com.sentinel.sentinel_x.task;

import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.dto.TaskCreateRequest;
import com.sentinel.sentinel_x.dto.TaskEventPage;
import com.sentinel.sentinel_x.dto.TaskEventView;
import com.sentinel.sentinel_x.dto.TaskView;
import com.sentinel.sentinel_x.testsupport.AiastestCleanup;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.jdbc.core.JdbcTemplate;

import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * P2-08 / P2-09 / P2-10 / P2-11 服务层契约集成测试。
 *
 * <p>使用独立测试库 aias_test；每个用例只创建 {@code AIAS-TEST-} 前缀任务，
 * {@code @AfterEach} 按 task_id 精确清理，不写 aias 主库、不碰 asset/vulnerability/scan_report。</p>
 */
@SpringBootTest
class TaskRuntimeP2ContractIntegrationTest {

    private static final long USER_ID = AiastestCleanup.TEST_USER_ID;
    private static final long OTHER_USER_ID = AiastestCleanup.TEST_USER_ID + 1;

    @Autowired
    private TaskRuntimeService runtimeService;

    @Autowired
    private TaskTreeService taskTreeService;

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
        request.setScope(Map.of("allow_hosts", List.of("127.0.0.1"), "read_only", false));
        TaskView view = runtimeService.create(USER_ID, request);
        createdTaskIds.add(view.getTaskId());
        return view;
    }

    // ---------------------------------------------------------------- P2-11 分页

    @Test
    void listIsPagedAndSizeIsHardCappedAt100() {
        TaskView first = newTask("page-a");
        TaskView second = newTask("page-b");
        TaskView third = newTask("page-c");

        Map<String, Object> page1 = runtimeService.listPaged(USER_ID, 1, 2);
        assertEquals(2, ((List<?>) page1.get("items")).size());
        assertEquals(1, page1.get("page"));
        assertEquals(2, page1.get("size"));
        assertEquals(3, page1.get("total"));

        Map<String, Object> page2 = runtimeService.listPaged(USER_ID, 2, 2);
        assertEquals(1, ((List<?>) page2.get("items")).size());
        assertEquals(2, page2.get("page"));

        @SuppressWarnings("unchecked")
        List<TaskView> firstPageItems = (List<TaskView>) page1.get("items");
        @SuppressWarnings("unchecked")
        List<TaskView> secondPageItems = (List<TaskView>) page2.get("items");
        List<String> firstPageIds = firstPageItems.stream().map(TaskView::getTaskId).toList();
        List<String> secondPageIds = secondPageItems.stream().map(TaskView::getTaskId).toList();
        List<String> union = new ArrayList<>(firstPageIds);
        union.addAll(secondPageIds);
        assertEquals(3, union.size(), "两页必须拼出全部 3 条、且不重复");
        assertTrue(java.util.Collections.disjoint(firstPageIds, secondPageIds));
        assertTrue(union.containsAll(List.of(first.getTaskId(), second.getTaskId(), third.getTaskId())));

        Map<String, Object> capped = runtimeService.listPaged(USER_ID, 1, 5_000);
        assertEquals(100, capped.get("size"), "size 上限 100");

        Map<String, Object> coerced = runtimeService.listPaged(USER_ID, 0, 0);
        assertEquals(1, coerced.get("page"), "page 最小为 1");
        assertEquals(1, coerced.get("size"), "size 最小为 1");
    }

    // ---------------------------------------------------------------- P2-09 干预

    @Test
    void interventionsWriteEventsAndPauseResumeGoThroughStateMachine() {
        TaskView task = newTask("intervene");
        String taskId = task.getTaskId();
        assertEquals("planning", task.getState());

        TaskEventView note = runtimeService.intervene(USER_ID, taskId, "note", "优先看 auth");
        assertEquals("intervention_note", note.getType());
        assertEquals("planning", runtimeService.get(USER_ID, taskId).getState(),
                "note 不改变状态");

        TaskEventView hint = runtimeService.intervene(USER_ID, taskId, "hint", "试试 /login");
        assertEquals("intervention_hint", hint.getType());

        // TaskStateMachine 未允许 planning -> waiting_user（该文件不在本次改动范围），
        // 所以 planning 下 pause 必须按设计返回 409 TASK_INVALID_TRANSITION。
        BusinessException pauseFromPlanning = assertThrows(BusinessException.class,
                () -> runtimeService.intervene(USER_ID, taskId, "pause", "operator pause"));
        assertEquals(ErrorCode.TASK_INVALID_TRANSITION, pauseFromPlanning.getCode());
        assertEquals("planning", runtimeService.get(USER_ID, taskId).getState());

        runtimeService.transitionExternal(taskId, "running", "runtime", "worker started", Map.of());

        TaskEventView pause = runtimeService.intervene(USER_ID, taskId, "pause", "operator pause");
        assertEquals("intervention_pause", pause.getType());
        assertEquals("waiting_user", runtimeService.get(USER_ID, taskId).getState());

        TaskEventView resume = runtimeService.intervene(USER_ID, taskId, "resume", "continue");
        assertEquals("intervention_resume", resume.getType());
        assertEquals("running", runtimeService.get(USER_ID, taskId).getState());

        BusinessException resumeAgain = assertThrows(BusinessException.class,
                () -> runtimeService.intervene(USER_ID, taskId, "resume", "again"));
        assertEquals(ErrorCode.TASK_INVALID_TRANSITION, resumeAgain.getCode());

        BusinessException badAction = assertThrows(BusinessException.class,
                () -> runtimeService.intervene(USER_ID, taskId, "delete", "nope"));
        assertEquals(ErrorCode.PARAM_ERROR, badAction.getCode());

        List<String> kinds = runtimeService.timeline(USER_ID, taskId).stream()
                .map(item -> String.valueOf(item.get("kind")))
                .toList();
        assertTrue(kinds.contains("intervention_note"));
        assertTrue(kinds.contains("intervention_hint"));
        assertTrue(kinds.contains("intervention_pause"));
        assertTrue(kinds.contains("intervention_resume"));
        assertTrue(kinds.contains("state_changed"), "pause/resume 必须留下状态事件");
    }

    // ---------------------------------------------------------------- P2-10 时间线

    @Test
    void timelineReadsEvidenceFromTableEvenWithoutAnyEvent() {
        TaskView task = newTask("timeline");
        String taskId = task.getTaskId();
        taskTreeService.getOrCreate(taskId);

        Map<String, Object> evidence = taskTreeService.addEvidence(
                taskId, "http_exchange", "http_request", "HTTP 200 OK",
                Map.of("status", 200, "url", "/login"));
        String evidenceId = String.valueOf(evidence.get("id"));

        // 事件表里没有任何 evidence 事件，时间线仍然必须出现这条证据行。
        TaskEventPage events = runtimeService.events(USER_ID, taskId, 0);
        assertTrue(events.getEvents().stream().noneMatch(event -> "evidence".equals(event.getType())));

        List<Map<String, Object>> timeline = runtimeService.timeline(USER_ID, taskId);
        Map<String, Object> item = timeline.stream()
                .filter(entry -> "evidence".equals(entry.get("kind")))
                .findFirst()
                .orElseThrow(() -> new AssertionError("时间线缺少 evidence 行"));
        assertEquals(evidenceId, item.get("refId"));
        assertEquals("HTTP 200 OK", item.get("title"));
        assertTrue(String.valueOf(item.get("detail")).contains("200"));
        for (String key : List.of("seq", "kind", "title", "detail", "createdAt", "refId")) {
            assertTrue(item.containsKey(key), "时间线字段缺失: " + key);
        }

        // 再补一个同名事件：时间线不能因此出现两条 evidence（表为准，事件忽略）。
        runtimeService.appendExternalEvent(taskId, "evidence", Map.of("id", evidenceId));
        long evidenceRows = runtimeService.timeline(USER_ID, taskId).stream()
                .filter(entry -> "evidence".equals(entry.get("kind")))
                .count();
        assertEquals(1, evidenceRows);

        // 时间线按时间升序。
        LocalDateTime previous = null;
        for (Map<String, Object> entry : runtimeService.timeline(USER_ID, taskId)) {
            LocalDateTime createdAt = (LocalDateTime) entry.get("createdAt");
            if (previous != null && createdAt != null) {
                assertFalse(createdAt.isBefore(previous), "时间线必须按 createdAt 升序");
            }
            if (createdAt != null) {
                previous = createdAt;
            }
        }
    }

    // ---------------------------------------------------------------- P2-08 TaskView 字段

    @Test
    void taskViewCarriesScopeTreeVersionReportAndFindingCount() {
        TaskView created = newTask("view-fields");

        // 情况一：树/报告/finding 都还没有，字段显式给出空值而不是缺字段。
        assertNotNull(created.getScope());
        assertEquals(List.of("127.0.0.1"), created.getScope().get("allow_hosts"));
        assertNull(created.getTreeVersion());
        assertNull(created.getReportId());
        assertNull(created.getReportKind());
        assertEquals(0L, created.getFindingCount());

        String taskId = created.getTaskId();
        taskTreeService.getOrCreate(taskId);
        taskTreeService.addHypothesis(taskId, "business", "contract hypothesis", "", 0.5);
        List<Map<String, Object>> frontier = taskTreeService.frontier(taskId, 5);
        String hypothesisId = String.valueOf(frontier.get(0).get("id"));
        Map<String, Object> evidence = taskTreeService.addEvidence(
                taskId, "http_exchange", "http_request", "HTTP 200", Map.of("status", 200));
        taskTreeService.verifyHypothesis(taskId, hypothesisId,
                List.of(String.valueOf(evidence.get("id"))), "Auth boundary", "high");
        runtimeService.stop(USER_ID, taskId, "p2 contract done");

        // 情况二：树/报告/finding 都有真实值。
        TaskView after = runtimeService.get(USER_ID, taskId);
        assertEquals("stopped", after.getState());
        assertTrue(after.getTreeVersion() != null && after.getTreeVersion() >= 1);
        assertNotNull(after.getReportId());
        assertEquals("incomplete", after.getReportKind());
        assertEquals(1L, after.getFindingCount());
        assertNotNull(after.getScope());
    }

    // ---------------------------------------------------------------- P2-05 归属负例（服务层）

    @Test
    void otherUsersTaskIsRejectedOnEveryRuntimeEntry() {
        TaskView task = newTask("ownership");
        String taskId = task.getTaskId();

        assertEquals(ErrorCode.TASK_NOT_FOUND, assertThrows(BusinessException.class,
                () -> runtimeService.get(OTHER_USER_ID, taskId)).getCode());
        assertEquals(ErrorCode.TASK_NOT_FOUND, assertThrows(BusinessException.class,
                () -> runtimeService.events(OTHER_USER_ID, taskId, 0)).getCode());
        assertEquals(ErrorCode.TASK_NOT_FOUND, assertThrows(BusinessException.class,
                () -> runtimeService.timeline(OTHER_USER_ID, taskId)).getCode());
        assertEquals(ErrorCode.TASK_NOT_FOUND, assertThrows(BusinessException.class,
                () -> runtimeService.report(OTHER_USER_ID, taskId)).getCode());
        assertEquals(ErrorCode.TASK_NOT_FOUND, assertThrows(BusinessException.class,
                () -> runtimeService.intervene(OTHER_USER_ID, taskId, "note", "hijack")).getCode());
        assertEquals(ErrorCode.TASK_NOT_FOUND, assertThrows(BusinessException.class,
                () -> runtimeService.stop(OTHER_USER_ID, taskId, "hijack")).getCode());
        assertEquals(ErrorCode.TASK_NOT_FOUND, assertThrows(BusinessException.class,
                () -> runtimeService.resume(OTHER_USER_ID, taskId, null)).getCode());

        // 本人仍然可读，负例不是"任务不存在"造成的假阳性。
        assertEquals(taskId, runtimeService.get(USER_ID, taskId).getTaskId());
    }
}
