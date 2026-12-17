package com.sentinel.sentinel_x.task;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.baomidou.mybatisplus.core.conditions.update.LambdaUpdateWrapper;
import com.baomidou.mybatisplus.core.MybatisConfiguration;
import com.baomidou.mybatisplus.core.metadata.TableInfoHelper;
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
import org.apache.ibatis.builder.MapperBuilderAssistant;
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
 * AI-first backend verification tests (supersedes the old V40 rejection/downgrade gate).
 *
 * Verifier/EvidenceProof is an optional post-hoc record: it never changes the AI's
 * requested status and never rejects finding_create. Only a genuine independent replay
 * may project independent_verified; otherwise confirmed is recorded as ai_confirmed.
 * Real TaskTreeService + real TaskVerificationService run here; only persistence
 * mappers/JdbcTemplate are mocked. Full MySQL/Flyway coverage is in
 * TaskVerificationIntegrationTest.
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
        // saveWithExpectedVersion uses a MyBatis-Plus LambdaUpdateWrapper; pure unit tests
        // have no MyBatis context, so initialize the entity's lambda column cache once.
        if (TableInfoHelper.getTableInfo(TaskTreeRecord.class) == null) {
            TableInfoHelper.initTableInfo(
                    new MapperBuilderAssistant(new MybatisConfiguration(), ""), TaskTreeRecord.class);
        }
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
    void findingEndpointKeepsHighConfirmedWithoutVerificationRefAsAiConfirmed() throws Exception {
        mvc.perform(post("/api/internal/v1/tasks/" + TASK_ID + "/tree/finding")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(JSON.writeValueAsString(findingBody("confirmed", "high", ""))))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(200))
                .andExpect(jsonPath("$.data.status").value("confirmed"))
                .andExpect(jsonPath("$.data.ai_verdict").value("confirmed"))
                .andExpect(jsonPath("$.data.verification_level").value("ai_confirmed"));

        TaskFindingRecord saved = captureFinding();
        assertEquals("confirmed", saved.getStatus());
        assertEquals("confirmed", saved.getAiVerdict());
        assertEquals("ai_confirmed", saved.getVerificationLevel());
        assertNotEquals("independent_verified", saved.getVerificationLevel());
        // PoC gate is bypassed too: no assertion should run for AI-first confirmed findings.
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
                .andExpect(jsonPath("$.data.ai_verdict").value("confirmed"))
                .andExpect(jsonPath("$.data.verification_level").value("independent_verified"))
                .andExpect(jsonPath("$.data.verification_verdict").value("confirmed"))
                .andExpect(jsonPath("$.data.verification_evidence_ref")
                        .value("obs_0123456789abcdef"));

        TaskFindingRecord saved = captureFinding();
        assertEquals("confirmed", saved.getStatus());
        assertEquals("confirmed", saved.getAiVerdict());
        assertEquals("independent_verified", saved.getVerificationLevel());
        assertEquals("obs_0123456789abcdef", saved.getVerificationEvidenceRef());
    }

    @Test
    void lowRiskConfirmedWithoutRecordStaysConfirmedAsAiConfirmed() throws Exception {
        mvc.perform(post("/api/internal/v1/tasks/" + TASK_ID + "/tree/finding")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(JSON.writeValueAsString(findingBody("confirmed", "low", ""))))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.status").value("confirmed"))
                .andExpect(jsonPath("$.data.ai_verdict").value("confirmed"))
                .andExpect(jsonPath("$.data.verification_level").value("ai_confirmed"));
    }

    @Test
    void verificationRecordIsNormalizedAndOnlyGenuineReplayCanBeIndependentVerified() {
        Map<String, Object> saved = verificationService.save(
                TASK_ID, Map.of("record", verificationRecord(true, true)));
        assertEquals("independent_verified", saved.get("verification_level"));
        assertEquals("confirmed", saved.get("status"));

        Map<String, Object> forged = verificationService.save(
                TASK_ID, Map.of("record", verificationRecord(true, false)));
        assertEquals("confirmed", forged.get("status"), "Verifier record must not rewrite AI status");
        assertEquals("confirmed", forged.get("ai_verdict"));
        assertEquals("confirmed", forged.get("verdict"), "Verifier verdict stays separate");
        assertEquals("ai_confirmed", forged.get("verification_level"),
                "confirmed verdict without baseline+payload successful calls must not be verified");

        Map<String, Object> notReadOnly = verificationService.save(
                TASK_ID, Map.of("record", verificationRecord(false, true)));
        assertEquals("confirmed", notReadOnly.get("status"));
        assertEquals("ai_confirmed", notReadOnly.get("verification_level"));

        Map<String, Object> refutedRecord = verificationRecord(true, true);
        refutedRecord.put("verdict", "refuted");
        Map<String, Object> refuted = verificationService.save(
                TASK_ID, Map.of("record", refutedRecord));
        assertEquals("confirmed", refuted.get("status"), "AI status is preserved");
        assertEquals("confirmed", refuted.get("ai_verdict"));
        assertEquals("refuted", refuted.get("verdict"), "Verifier verdict is preserved verbatim");
        assertEquals("ai_confirmed", refuted.get("verification_level"),
                "refuted verifier verdict can never become independent_verified");
    }

    @Test
    void verifyEndpointAcceptsHighConfirmedWithoutVerificationRecord() throws Exception {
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
        when(treeMapper.update(nullable(TaskTreeRecord.class), any(LambdaUpdateWrapper.class))).thenReturn(1);

        Map<String, Object> finding = taskTreeService.verifyHypothesis(
                TASK_ID, "h1", List.of(EVIDENCE_ID), "IDOR", "high", "");
        assertEquals("confirmed", finding.get("status"));
        assertEquals("confirmed", finding.get("ai_verdict"));
        assertEquals("ai_confirmed", finding.get("verification_level"));
        assertNotEquals("independent_verified", finding.get("verification_level"));
        TaskFindingRecord saved = captureFinding();
        assertEquals("confirmed", saved.getStatus());
        assertEquals("confirmed", saved.getAiVerdict());
        assertEquals("ai_confirmed", saved.getVerificationLevel());
    }

    @Test
    void verificationApiPersistsAndListsRequiredFields() throws Exception {
        Map<String, Object> body = Map.of("record", verificationRecord(true, true));
        mvc.perform(post("/api/internal/v1/tasks/" + TASK_ID + "/tree/verification")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(JSON.writeValueAsString(body)))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.status").value("confirmed"))
                .andExpect(jsonPath("$.data.ai_verdict").value("confirmed"))
                .andExpect(jsonPath("$.data.verification_level").value("independent_verified"))
                .andExpect(jsonPath("$.data.verdict").value("confirmed"))
                .andExpect(jsonPath("$.data.evidence_ref").value("obs_0123456789abcdef"));

        Map<String, Object> listed = verificationRecord(true, true);
        listed.put("verification_level", "independent_verified");
        when(jdbc.query(contains("SELECT record_json"), any(org.springframework.jdbc.core.RowMapper.class),
                any(Object[].class))).thenReturn(List.of(listed));
        mvc.perform(get("/api/internal/v1/tasks/" + TASK_ID + "/tree/verifications"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data[0].ai_verdict").value("confirmed"))
                .andExpect(jsonPath("$.data[0].verification_level").value("independent_verified"))
                .andExpect(jsonPath("$.data[0].verdict").value("confirmed"))
                .andExpect(jsonPath("$.data[0].evidence_ref").value("obs_0123456789abcdef"));
    }

    @Test
    void resolveGateNeverRewritesAiRequestedStatus() {
        Map<String, Object> noProof = verificationService.resolveGate(
                TASK_ID, "", "confirmed", "critical", true);
        assertEquals("confirmed", noProof.get("status"));
        assertEquals("confirmed", noProof.get("ai_verdict"));
        assertEquals("ai_confirmed", noProof.get("verification_level"));
        assertNotEquals("independent_verified", noProof.get("verification_level"));

        when(jdbc.queryForObject(contains("task_finding_verification"), eq(Integer.class),
                eq(TASK_ID), eq("obs_ref"))).thenReturn(1);
        Map<String, Object> independent = verificationService.resolveGate(
                TASK_ID, "obs_ref", "confirmed", "critical", true);
        assertEquals("confirmed", independent.get("status"));
        assertEquals("independent_verified", independent.get("verification_level"));
        assertEquals("confirmed", independent.get("verification_verdict"));
        assertEquals("obs_ref", independent.get("verification_evidence_ref"));

        Map<String, Object> candidate = verificationService.resolveGate(
                TASK_ID, "obs_ref", "candidate", "high", true);
        assertEquals("candidate", candidate.get("status"), "candidate stays candidate");
        assertEquals("critic_only", candidate.get("verification_level"));

        Map<String, Object> rejected = verificationService.resolveGate(
                TASK_ID, "", "rejected", "high", false);
        assertEquals("rejected", rejected.get("status"));
        assertEquals("candidate", rejected.get("verification_level"));
    }

    @Test
    void aiVerdictAndRequestedStatusTakePrecedenceOverVerdictRecord() {
        Map<String, Object> record = verificationRecord(true, true);
        record.put("status", "candidate");
        record.put("ai_verdict", "confirmed");
        record.put("verdict", "confirmed");
        Map<String, Object> saved = verificationService.save(TASK_ID, Map.of("record", record));
        assertEquals("confirmed", saved.get("status"));
        assertEquals("confirmed", saved.get("ai_verdict"));
        assertEquals("confirmed", saved.get("verdict"), "verifier verdict must not be overwritten");
        assertEquals("independent_verified", saved.get("verification_level"));

        Map<String, Object> requestedOnly = verificationRecord(true, false);
        requestedOnly.remove("status");
        requestedOnly.put("requested_status", "confirmed");
        requestedOnly.put("verdict", "blocked");
        Map<String, Object> savedRequested = verificationService.save(
                TASK_ID, Map.of("record", requestedOnly));
        assertEquals("confirmed", savedRequested.get("status"));
        assertEquals("confirmed", savedRequested.get("ai_verdict"));
        assertEquals("blocked", savedRequested.get("verdict"));
        assertEquals("ai_confirmed", savedRequested.get("verification_level"));
    }

    private TaskFindingRecord captureFinding() {
        org.mockito.ArgumentCaptor<TaskFindingRecord> captor =
                org.mockito.ArgumentCaptor.forClass(TaskFindingRecord.class);
        verify(findingMapper, atLeastOnce()).insert(captor.capture());
        return captor.getValue();
    }
}
