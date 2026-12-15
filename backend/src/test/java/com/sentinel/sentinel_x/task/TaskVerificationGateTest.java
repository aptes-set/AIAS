package com.sentinel.sentinel_x.task;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sentinel.sentinel_x.common.ContractException;
import com.sentinel.sentinel_x.controller.InternalTaskTreeController;
import com.sentinel.sentinel_x.entity.TaskEvidenceRecord;
import com.sentinel.sentinel_x.entity.TaskFindingRecord;
import com.sentinel.sentinel_x.entity.TaskRecord;
import com.sentinel.sentinel_x.entity.TaskTreeRecord;
import com.sentinel.sentinel_x.mapper.TaskAttemptRecordMapper;
import com.sentinel.sentinel_x.mapper.TaskEvidenceRecordMapper;
import com.sentinel.sentinel_x.mapper.TaskFindingRecordMapper;
import com.sentinel.sentinel_x.mapper.TaskRecordMapper;
import com.sentinel.sentinel_x.mapper.TaskTreeRecordMapper;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/**
 * Backend enforcement tests for the verification gate.
 *
 * These are service/controller tests (standalone MockMvc, no Flyway/MySQL needed):
 * the real TaskTreeService + real TaskVerificationService enforce the gate; only
 * persistence mappers and the JdbcTemplate boundary are mocked. The full MySQL
 * Flyway integration path remains exercised separately by the project's existing
 * integration suite.
 */
class TaskVerificationGateTest {

    private static final String TASK_ID = "task-verification-1";
    private static final String EVIDENCE_ID = "ev-verification-1";
    private static final ObjectMapper JSON = new ObjectMapper();

    private TaskFindingRecordMapper findingMapper;
    private TaskTreeRecordMapper treeMapper;
    private TaskPocService pocService;
    private TaskTreeService taskTreeService;
    private TaskVerificationService verificationService;
    private JdbcTemplate jdbc;
    private MockMvc mvc;

    @BeforeEach
    void setUp() {
        TaskRecordMapper taskMapper = mock(TaskRecordMapper.class);
        treeMapper = mock(TaskTreeRecordMapper.class);
        TaskAttemptRecordMapper attemptMapper = mock(TaskAttemptRecordMapper.class);
        TaskEvidenceRecordMapper evidenceMapper = mock(TaskEvidenceRecordMapper.class);
        findingMapper = mock(TaskFindingRecordMapper.class);
        pocService = mock(TaskPocService.class);
        jdbc = mock(JdbcTemplate.class);
        verificationService = new TaskVerificationService(jdbc);

        TaskRecord task = new TaskRecord();
        task.setId(TASK_ID);
        when(taskMapper.selectById(TASK_ID)).thenReturn(task);
        TaskEvidenceRecord evidence = new TaskEvidenceRecord();
        evidence.setId(EVIDENCE_ID);
        evidence.setTaskId(TASK_ID);
        when(evidenceMapper.selectById(EVIDENCE_ID)).thenReturn(evidence);
        when(findingMapper.selectOne(any(QueryWrapper.class))).thenReturn(null);
        when(findingMapper.insert(any(TaskFindingRecord.class))).thenReturn(1);

        taskTreeService = new TaskTreeService(
                taskMapper, treeMapper, attemptMapper, evidenceMapper, findingMapper,
                pocService, verificationService);
        mvc = MockMvcBuilders.standaloneSetup(
                new InternalTaskTreeController(taskTreeService, verificationService)).build();
    }

    private static Map<String, Object> findingBody(String status, String severity,
                                                   String verificationRef) {
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("title", "IDOR on /orders/7");
        body.put("severity", severity);
        body.put("status", status);
        body.put("evidence_ids", List.of(EVIDENCE_ID));
        body.put("verification_ref", verificationRef == null ? "" : verificationRef);
        return body;
    }

    private static Map<String, Object> verificationRecord(boolean readOnly, boolean validCalls) {
        Map<String, Object> record = new LinkedHashMap<>();
        record.put("task_id", TASK_ID);
        record.put("finding_key", "fnd_0123456789ab");
        record.put("finding_id", "fnd_0123456789ab");
        record.put("title", "IDOR on /orders/7");
        record.put("status", "confirmed");
        record.put("verdict", "confirmed");
        record.put("read_only", readOnly);
        record.put("evidence_ref", "obs_0123456789abcdef");
        record.put("budget", 2);
        record.put("budget_used", validCalls ? 2 : 0);
        record.put("calls", validCalls ? List.of(
                Map.of("tool", "authz_compare", "phase", "baseline", "ok", true),
                Map.of("tool", "authz_compare", "phase", "payload", "ok", true)
        ) : List.of());
        return record;
    }

    @Test
    void findingEndpointDowngradesHighConfirmedWithoutVerificationRefToCriticOnly() throws Exception {
        mvc.perform(post("/api/internal/v1/tasks/" + TASK_ID + "/tree/finding")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(JSON.writeValueAsString(findingBody("confirmed", "high", ""))))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(200))
                .andExpect(jsonPath("$.data.status").value("candidate"))
                .andExpect(jsonPath("$.data.verification_level").value("critic_only"));

        TaskFindingRecord saved = captureFinding();
        assertEquals("candidate", saved.getStatus());
        assertEquals("critic_only", saved.getVerificationLevel());
        assertNotEquals("independent_verified", saved.getVerificationLevel());
        verify(pocService, never()).assertConfirmedAllowed(anyString(), anyString());
    }

    @Test
    void findingEndpointAcceptsHighConfirmedOnlyWithStoredIndependentRecord() throws Exception {
        when(jdbc.queryForObject(contains("task_finding_verification"), eq(Integer.class),
                eq(TASK_ID), eq("obs_0123456789abcdef"))).thenReturn(1);

        mvc.perform(post("/api/internal/v1/tasks/" + TASK_ID + "/tree/finding")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(JSON.writeValueAsString(
                                findingBody("confirmed", "high", "obs_0123456789abcdef"))))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.status").value("confirmed"))
                .andExpect(jsonPath("$.data.verification_level").value("independent_verified"))
                .andExpect(jsonPath("$.data.verification_verdict").value("confirmed"))
                .andExpect(jsonPath("$.data.verification_evidence_ref")
                        .value("obs_0123456789abcdef"));

        TaskFindingRecord saved = captureFinding();
        assertEquals("confirmed", saved.getStatus());
        assertEquals("independent_verified", saved.getVerificationLevel());
        assertEquals("obs_0123456789abcdef", saved.getVerificationEvidenceRef());
    }

    @Test
    void lowRiskConfirmedWithoutRecordStaysConfirmedButNeverClaimsIndependentVerified() throws Exception {
        mvc.perform(post("/api/internal/v1/tasks/" + TASK_ID + "/tree/finding")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(JSON.writeValueAsString(findingBody("confirmed", "low", ""))))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.status").value("confirmed"))
                .andExpect(jsonPath("$.data.verification_level").value("critic_only"));
    }

    @Test
    void verificationRecordIsNormalizedAndOnlyGenuineReplayCanBeIndependentVerified() {
        Map<String, Object> saved = verificationService.save(
                TASK_ID, Map.of("record", verificationRecord(true, true)));
        assertEquals("independent_verified", saved.get("verification_level"));
        assertEquals("confirmed", saved.get("status"));

        Map<String, Object> forged = verificationService.save(
                TASK_ID, Map.of("record", verificationRecord(true, false)));
        assertEquals("candidate", forged.get("verification_level"),
                "confirmed verdict without baseline+payload successful calls must not be verified");

        Map<String, Object> notReadOnly = verificationService.save(
                TASK_ID, Map.of("record", verificationRecord(false, true)));
        assertEquals("candidate", notReadOnly.get("verification_level"));
    }

    @Test
    void verifyEndpointRejectsHighConfirmedWithoutVerificationRecord() throws Exception {
        TaskTreeRecord tree = new TaskTreeRecord();
        tree.setTaskId(TASK_ID);
        tree.setTree("""
                {"version":1,"hypotheses":[{"id":"h1","claim":"IDOR","status":"open",
                 "confidence":0.5,"failure_count":0,"evidence_ids":[]}],
                 "attempts":[],"edges":[],"target":{},"stats":{}}
                """);
        tree.setVersion(1);
        tree.setUpdatedAt(java.time.LocalDateTime.now());
        when(treeMapper.selectById(TASK_ID)).thenReturn(tree);
        ContractException ex = assertThrows(ContractException.class, () ->
                taskTreeService.verifyHypothesis(
                        TASK_ID, "h1", List.of(EVIDENCE_ID), "IDOR", "high", ""));
        assertEquals(409, ex.getStatus());
        assertEquals(ContractException.VERIFICATION_REQUIRED, ex.getCode());
        assertTrue(ex.getMessage().contains("独立验证"), ex.getMessage());
    }

    @Test
    void verificationApiPersistsAndListsRequiredFields() throws Exception {
        Map<String, Object> body = Map.of("record", verificationRecord(true, true));
        mvc.perform(post("/api/internal/v1/tasks/" + TASK_ID + "/tree/verification")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(JSON.writeValueAsString(body)))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.verification_level").value("independent_verified"))
                .andExpect(jsonPath("$.data.verdict").value("confirmed"))
                .andExpect(jsonPath("$.data.evidence_ref").value("obs_0123456789abcdef"));

        Map<String, Object> listed = verificationRecord(true, true);
        listed.put("verification_level", "independent_verified");
        when(jdbc.query(contains("SELECT record_json"), any(org.springframework.jdbc.core.RowMapper.class),
                any(Object[].class))).thenReturn(List.of(listed));
        mvc.perform(get("/api/internal/v1/tasks/" + TASK_ID + "/tree/verifications"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data[0].verification_level").value("independent_verified"))
                .andExpect(jsonPath("$.data[0].verdict").value("confirmed"))
                .andExpect(jsonPath("$.data[0].evidence_ref").value("obs_0123456789abcdef"));
    }

    private TaskFindingRecord captureFinding() {
        org.mockito.ArgumentCaptor<TaskFindingRecord> captor =
                org.mockito.ArgumentCaptor.forClass(TaskFindingRecord.class);
        verify(findingMapper, atLeastOnce()).insert(captor.capture());
        return captor.getValue();
    }
}
