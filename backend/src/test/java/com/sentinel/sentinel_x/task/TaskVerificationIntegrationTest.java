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
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * Real MySQL/Flyway integration test for V40 + verification persistence/enforcement.
 *
 * Run with an isolated fresh database, never the shared test DB:
 *   $env:MYSQL_TEST_DATABASE='aias_test_boundary_<unique>'
 *   mvn -Dtest=TaskVerificationIntegrationTest test
 */
@SpringBootTest
class TaskVerificationIntegrationTest {

    private static final long USER_ID = AiastestCleanup.TEST_USER_ID;

    @Autowired
    private TaskRuntimeService runtimeService;

    @Autowired
    private TaskTreeService taskTreeService;

    @Autowired
    private TaskPocService taskPocService;

    @Autowired
    private TaskVerificationService verificationService;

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

    private String evidence(String taskId, String summary) {
        return String.valueOf(taskTreeService.addEvidence(
                taskId, "tool_result", "authz_compare", summary, Map.of("verdict", "bypass")).get("id"));
    }

    private String verifiedPoc(String taskId) {
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("name", "verification-gate-poc");
        body.put("request_raw", "{\"method\":\"GET\",\"url\":\"http://127.0.0.1/gate\"}");
        body.put("verified", 1);
        return String.valueOf(taskPocService.addPoc(taskId, body).get("id"));
    }

    private Map<String, Object> verificationRecord(String taskId, String evidenceRef) {
        Map<String, Object> record = new LinkedHashMap<>();
        record.put("task_id", taskId);
        record.put("finding_key", "fnd_v40_integration");
        record.put("finding_id", "fnd_v40_integration");
        record.put("title", "V40 real DB verified finding");
        record.put("status", "confirmed");
        record.put("verdict", "confirmed");
        record.put("read_only", true);
        record.put("evidence_ref", evidenceRef);
        record.put("budget", 2);
        record.put("budget_used", 2);
        record.put("calls", List.of(
                Map.of("tool", "authz_compare", "phase", "baseline", "ok", true),
                Map.of("tool", "authz_compare", "phase", "payload", "ok", true)
        ));
        return record;
    }

    @Test
    void realMigrationPersistsRecordAndHighRiskConfirmedRequiresIt() {
        assertFalse(jdbc.queryForList(
                "SELECT 1 FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = DATABASE() "
                        + "AND TABLE_NAME = 'task_finding' AND COLUMN_NAME = 'verification_level'").isEmpty(),
                "V40 must add task_finding.verification_level");
        assertFalse(jdbc.queryForList(
                "SELECT 1 FROM information_schema.TABLES WHERE TABLE_SCHEMA = DATABASE() "
                        + "AND TABLE_NAME = 'task_finding_verification'").isEmpty(),
                "V40 must create task_finding_verification");

        TaskView rejectedTask = newTask("v40-downgrade-" + UUID.randomUUID());
        String ev1 = evidence(rejectedTask.getTaskId(), "valid independent evidence");
        Map<String, Object> downgraded = taskTreeService.addFindingEnforced(
                rejectedTask.getTaskId(), null, "High confirmed without verification", "high",
                "confirmed", List.of(ev1), null, "");
        assertEquals("candidate", downgraded.get("status"));
        assertEquals("critic_only", downgraded.get("verification_level"));
        assertFalse("independent_verified".equals(downgraded.get("verification_level")));

        TaskView verifiedTask = newTask("v40-verified-" + UUID.randomUUID());
        String ev2 = evidence(verifiedTask.getTaskId(), "validated authz first");
        String evidenceRef = "obs_v40_integration";
        Map<String, Object> saved = verificationService.save(
                verifiedTask.getTaskId(), Map.of("record", verificationRecord(verifiedTask.getTaskId(), evidenceRef)));
        assertEquals("independent_verified", saved.get("verification_level"));
        assertEquals("confirmed", saved.get("verdict"));
        assertEquals(evidenceRef, saved.get("evidence_ref"));
        List<Map<String, Object>> queried = verificationService.list(verifiedTask.getTaskId());
        assertEquals(1, queried.size());
        assertEquals("independent_verified", queried.get(0).get("verification_level"));
        assertEquals("confirmed", queried.get(0).get("verdict"));
        assertEquals(evidenceRef, queried.get(0).get("evidence_ref"));

        String pocId = verifiedPoc(verifiedTask.getTaskId());
        Map<String, Object> confirmed = taskTreeService.addFindingEnforced(
                verifiedTask.getTaskId(), null, "High confirmed with verification", "high",
                "confirmed", List.of(ev2), pocId, evidenceRef);
        assertEquals("confirmed", confirmed.get("status"));
        assertEquals("independent_verified", confirmed.get("verification_level"));
        assertEquals(evidenceRef, confirmed.get("verification_evidence_ref"));
        assertEquals("confirmed", confirmed.get("verification_verdict"));
        assertTrue(String.valueOf(confirmed.get("id")).length() > 0);
    }
}
