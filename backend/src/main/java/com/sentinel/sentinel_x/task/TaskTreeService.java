package com.sentinel.sentinel_x.task;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.baomidou.mybatisplus.core.conditions.update.LambdaUpdateWrapper;
import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ContractException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.entity.TaskAttemptRecord;
import com.sentinel.sentinel_x.entity.TaskEvidenceRecord;
import com.sentinel.sentinel_x.entity.TaskFindingRecord;
import com.sentinel.sentinel_x.entity.TaskRecord;
import com.sentinel.sentinel_x.entity.TaskTreeRecord;
import com.sentinel.sentinel_x.mapper.TaskAttemptRecordMapper;
import com.sentinel.sentinel_x.mapper.TaskEvidenceRecordMapper;
import com.sentinel.sentinel_x.mapper.TaskFindingRecordMapper;
import com.sentinel.sentinel_x.mapper.TaskRecordMapper;
import com.sentinel.sentinel_x.mapper.TaskTreeRecordMapper;
import lombok.RequiredArgsConstructor;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Duration;
import java.time.LocalDateTime;
import java.time.OffsetDateTime;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;

/**
 * P4 decision tree. The tree is the decision surface, not a display graph.
 * All mutations go through version-checked JSON updates; attempts are also
 * normalized in task_attempt so dedupe does not depend on scanning the JSON.
 */
@Service
@RequiredArgsConstructor
public class TaskTreeService {

    private static final ObjectMapper JSON = new ObjectMapper();
    private static final int NO_EVIDENCE_ROUNDS = 3;
    /** P1-2：finding 允许的状态（confirmed 必须带 evidence）。 */
    private static final List<String> FINDING_STATUSES =
            List.of("candidate", "confirmed", "rejected");
    /** P1-3：树里允许显式改的假设状态；verified 只能走 verifyHypothesis。
     *  S2-02：ai-platform 侧把假设树的 dead 改名成 exhausted，这里接受 exhausted 作为
     *  只读别名，并在落库前规范化回 dead —— 前端契约、既有 Java 测试与 DB 存量值都不用动。 */
    private static final List<String> HYPOTHESIS_STATUSES =
            List.of("open", "verifying", "dead", "exhausted", "rejected");

    private final TaskRecordMapper taskMapper;
    private final TaskTreeRecordMapper treeMapper;
    private final TaskAttemptRecordMapper attemptMapper;
    private final TaskEvidenceRecordMapper evidenceMapper;
    private final TaskFindingRecordMapper findingMapper;
    /** P5-05：confirmed finding 必须挂在 verified=1 的 PoC 上。 */
    private final TaskPocService pocService;
    /** 独立验证事实表：high/critical confirmed 的 backend 侧硬门禁。 */
    private final TaskVerificationService verificationService;

    @Transactional
    public Map<String, Object> getOrCreate(String taskId) {
        TaskRecord task = requireTask(taskId);
        TaskTreeRecord record = treeMapper.selectById(taskId);
        if (record == null) {
            record = new TaskTreeRecord();
            record.setTaskId(taskId);
            record.setTree(write(initialTree(task)));
            record.setVersion(1);
            record.setUpdatedAt(LocalDateTime.now());
            try {
                treeMapper.insert(record);
            } catch (DuplicateKeyException ignored) {
                record = treeMapper.selectById(taskId);
            }
        }
        return read(record);
    }

    public Map<String, Object> get(String taskId) {
        return getOrCreate(taskId);
    }

    public List<Map<String, Object>> frontier(String taskId, int limit) {
        Map<String, Object> tree = get(taskId);
        List<Map<String, Object>> candidates = new ArrayList<>();
        for (Map<String, Object> h : hypotheses(tree)) {
            String status = String.valueOf(h.get("status"));
            if ("open".equals(status) || "verifying".equals(status)) {
                Map<String, Object> copy = new LinkedHashMap<>(h);
                double score = score(copy);
                copy.put("score", Math.round(score * 1000.0) / 1000.0);
                copy.put("rank_reason", String.format(
                        "confidence=%.2f impact=%.2f cost=%.2f freshness=%.2f",
                        number(copy.get("confidence")), number(copy.get("impact")),
                        number(copy.get("cost")), freshness(copy)));
                candidates.add(copy);
            }
        }
        candidates.sort(Comparator
                .comparingDouble((Map<String, Object> h) -> number(h.get("score"))).reversed()
                .thenComparingDouble((Map<String, Object> h) -> number(h.get("failure_count"))));
        return candidates.subList(0, Math.min(Math.max(limit, 1), candidates.size()));
    }

    @Transactional
    public Map<String, Object> addHypothesis(String taskId, String dimension, String claim,
                                             String parentId, double confidence) {
        return addHypothesis(taskId, dimension, claim, parentId, confidence,
                defaultImpact(dimension), 0.3, "", "");
    }

    @Transactional
    public Map<String, Object> addHypothesis(String taskId, String dimension, String claim,
                                             String parentId, double confidence,
                                             double impact, double cost,
                                             String precondition, String effect) {
        Map<String, Object> tree = get(taskId);
        Map<String, Object> hypothesis = new LinkedHashMap<>();
        hypothesis.put("id", UUID.randomUUID().toString());
        hypothesis.put("parent_id", parentId == null ? "" : parentId);
        hypothesis.put("dimension", dimension == null ? "business" : dimension);
        hypothesis.put("claim", claim == null ? "" : claim);
        hypothesis.put("status", "open");
        hypothesis.put("confidence", clamp(confidence));
        hypothesis.put("impact", clamp(impact));
        hypothesis.put("cost", clamp(cost));
        hypothesis.put("evidence_ids", new ArrayList<>());
        hypothesis.put("failure_count", 0);
        hypothesis.put("no_evidence_rounds", 0);
        hypothesis.put("created_at", LocalDateTime.now().toString());
        hypotheses(tree).add(hypothesis);
        if (parentId != null && !parentId.isBlank()) {
            Map<String, Object> edge = new LinkedHashMap<>();
            edge.put("from", parentId);
            edge.put("to", hypothesis.get("id"));
            edge.put("type", "hypothesis");
            edge.put("status", "candidate");
            edge.put("precondition", precondition == null ? "" : precondition);
            edge.put("effect", effect == null ? "" : effect);
            edge.put("evidence_ids", new ArrayList<>());
            edge.put("confidence", hypothesis.get("confidence"));
            edges(tree).add(edge);
        }
        recompute(tree);
        save(taskId, tree);
        return hypothesis;
    }

    @Transactional
    public Map<String, Object> recordAttempt(String taskId, String hypothesisId, String tool,
                                             String fingerprint, String status,
                                             List<String> evidenceIds) {
        return recordAttempt(taskId, hypothesisId, tool, fingerprint, status, evidenceIds, null, null);
    }

    @Transactional
    public Map<String, Object> recordAttempt(String taskId, String hypothesisId, String tool,
                                             String fingerprint, String status,
                                             List<String> evidenceIds,
                                             String argsHash, String resultHash) {
        Map<String, Object> tree = get(taskId);
        Map<String, Object> hypothesis = findHypothesis(tree, hypothesisId);
        if (hypothesis == null) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "假设不存在");
        }

        QueryWrapper<TaskAttemptRecord> existingQuery = new QueryWrapper<>();
        existingQuery.eq("task_id", taskId).eq("fingerprint", fingerprint).last("LIMIT 1");
        TaskAttemptRecord existing = attemptMapper.selectOne(existingQuery);

        TaskAttemptRecord attempt = new TaskAttemptRecord();
        attempt.setId(UUID.randomUUID().toString());
        attempt.setTaskId(taskId);
        attempt.setHypothesisId(hypothesisId);
        attempt.setTool(tool);
        attempt.setFingerprint(fingerprint);
        attempt.setStatus(existing == null ? normalizeStatus(status) : "duplicate");
        attempt.setArgsHash(argsHash);
        attempt.setResultHash(resultHash);
        attempt.setDuplicateOf(existing == null ? null : existing.getId());
        attempt.setEvidenceIds(write(evidenceIds == null ? List.of() : evidenceIds));
        attempt.setCreatedAt(LocalDateTime.now());
        attemptMapper.insert(attempt);

        Map<String, Object> attemptNode = new LinkedHashMap<>();
        attemptNode.put("id", attempt.getId());
        attemptNode.put("hypothesis_id", hypothesisId);
        attemptNode.put("tool", tool);
        attemptNode.put("fingerprint", fingerprint);
        attemptNode.put("status", attempt.getStatus());
        attemptNode.put("args_hash", argsHash);
        attemptNode.put("result_hash", resultHash);
        attemptNode.put("created_at", attempt.getCreatedAt().toString());
        attempts(tree).add(attemptNode);

        Map<String, Object> result = new LinkedHashMap<>();
        result.put("duplicate", existing != null);
        result.put("attempt_id", attempt.getId());
        result.put("fingerprint", fingerprint);

        if (existing != null) {
            recompute(tree);
            save(taskId, tree);
            result.put("hypothesis_status", hypothesis.get("status"));
            result.put("failure_count", hypothesis.get("failure_count"));
            return result;
        }

        int failures = (int) number(hypothesis.get("failure_count"));
        int noEvidence = (int) number(hypothesis.get("no_evidence_rounds"));
        boolean hasEvidence = evidenceIds != null && !evidenceIds.isEmpty();
        if ("success".equals(attempt.getStatus())) {
            if (!hasEvidence) {
                noEvidence++;
                hypothesis.put("no_evidence_rounds", noEvidence);
            } else {
                noEvidence = 0;
                hypothesis.put("no_evidence_rounds", 0);
            }
            if ("open".equals(String.valueOf(hypothesis.get("status")))) {
                hypothesis.put("status", "verifying");
            }
        } else if (!"duplicate".equals(attempt.getStatus())
                && !"unknown".equals(attempt.getStatus())) {
            failures++;
            hypothesis.put("failure_count", failures);
            if (!hasEvidence) {
                noEvidence++;
                hypothesis.put("no_evidence_rounds", noEvidence);
            }
        }

        if (failures >= 3 || noEvidence >= NO_EVIDENCE_ROUNDS) {
            hypothesis.put("status", "dead");
            addPivot(tree, hypothesisId, hypothesis);
        }
        if (hasEvidence) {
            @SuppressWarnings("unchecked")
            List<String> ids = (List<String>) hypothesis.computeIfAbsent("evidence_ids", k -> new ArrayList<>());
            for (String id : evidenceIds) {
                if (!ids.contains(id)) ids.add(id);
            }
        }
        recompute(tree);
        save(taskId, tree);

        result.put("hypothesis_status", hypothesis.get("status"));
        result.put("failure_count", hypothesis.get("failure_count"));
        result.put("no_evidence_rounds", hypothesis.get("no_evidence_rounds"));
        return result;
    }

    @Transactional
    public Map<String, Object> addEvidence(String taskId, String evidenceType, String source,
                                           String summary, Object payload) {
        requireTask(taskId);
        TaskEvidenceRecord record = new TaskEvidenceRecord();
        record.setId(UUID.randomUUID().toString());
        record.setTaskId(taskId);
        record.setEvidenceType(evidenceType == null ? "tool_result" : evidenceType);
        record.setSource(source);
        record.setSummary(summary);
        record.setPayload(write(payload == null ? Map.of() : payload));
        record.setCreatedAt(LocalDateTime.now());
        evidenceMapper.insert(record);
        return evidenceView(record);
    }

    public List<Map<String, Object>> evidence(String taskId) {
        QueryWrapper<TaskEvidenceRecord> query = new QueryWrapper<>();
        query.eq("task_id", taskId).orderByAsc("created_at");
        List<Map<String, Object>> result = new ArrayList<>();
        for (TaskEvidenceRecord record : evidenceMapper.selectList(query)) {
            result.add(evidenceView(record));
        }
        return result;
    }

    /**
     * P2 证据详情（camelCase 契约）：evidenceId/taskId/type/source/summary/payload/createdAt。
     * evidence 不属于该任务时按 40401 拒绝，避免跨任务读证据。
     */
    public Map<String, Object> evidenceDetail(String taskId, String evidenceId) {
        TaskEvidenceRecord record = evidenceId == null ? null : evidenceMapper.selectById(evidenceId);
        if (record == null || !taskId.equals(record.getTaskId())) {
            throw new BusinessException(ErrorCode.TASK_NOT_FOUND, "证据不存在");
        }
        Map<String, Object> view = new LinkedHashMap<>();
        view.put("evidenceId", record.getId());
        view.put("taskId", record.getTaskId());
        view.put("type", record.getEvidenceType());
        view.put("source", record.getSource());
        view.put("summary", record.getSummary());
        view.put("payload", readValue(record.getPayload(), null));
        view.put("createdAt", record.getCreatedAt());
        return view;
    }

    @Transactional
    public Map<String, Object> verifyHypothesis(String taskId, String hypothesisId,
                                                 List<String> evidenceIds, String title,
                                                 String severity) {
        return verifyHypothesis(taskId, hypothesisId, evidenceIds, title, severity, "", false);
    }

    /**
     * 内部 HTTP 确认入口用的强制校验重载：high/critical 没有有效独立验证时
     * 直接 409 VERIFICATION_REQUIRED，不写 confirmed finding。
     */
    @Transactional
    public Map<String, Object> verifyHypothesis(String taskId, String hypothesisId,
                                                 List<String> evidenceIds, String title,
                                                 String severity, String verificationRef) {
        return verifyHypothesis(taskId, hypothesisId, evidenceIds, title, severity,
                verificationRef, true);
    }

    private Map<String, Object> verifyHypothesis(String taskId, String hypothesisId,
                                                  List<String> evidenceIds, String title,
                                                  String severity, String verificationRef,
                                                  boolean verificationGate) {
        if (evidenceIds == null || evidenceIds.isEmpty()) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "verified finding 必须有 evidence");
        }
        // Gate: every evidence id must exist in this task.
        for (String evidenceId : evidenceIds) {
            TaskEvidenceRecord evidence = evidenceMapper.selectById(evidenceId);
            if (evidence == null || !taskId.equals(evidence.getTaskId())) {
                throw new BusinessException(ErrorCode.PARAM_ERROR, "evidence 不存在或不属于当前任务");
            }
        }
        Map<String, Object> tree = get(taskId);
        Map<String, Object> hypothesis = findHypothesis(tree, hypothesisId);
        if (hypothesis == null) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "假设不存在");
        }
        String safeSeverity = severity == null || severity.isBlank() ? "medium" : severity.trim().toLowerCase();
        String verificationLevel = "critic_only";
        String verificationVerdict = "";
        String verificationEvidenceRef = "";
        if (verificationGate) {
            boolean valid = verificationService.hasValidIndependent(taskId, verificationRef);
            if (("high".equals(safeSeverity) || "critical".equals(safeSeverity)) && !valid) {
                throw ContractException.verificationRequired(taskId,
                        "hypothesis confirmation requires task_finding_verification record");
            }
            Map<String, Object> gate = verificationService.resolveGate(
                    taskId, verificationRef, "confirmed", safeSeverity, true);
            verificationLevel = String.valueOf(gate.get("verification_level"));
            verificationVerdict = String.valueOf(gate.get("verification_verdict"));
            verificationEvidenceRef = String.valueOf(gate.get("verification_evidence_ref"));
        }
        hypothesis.put("status", "verified");
        @SuppressWarnings("unchecked")
        List<String> ids = (List<String>) hypothesis.computeIfAbsent("evidence_ids", k -> new ArrayList<>());
        for (String id : evidenceIds) {
            if (!ids.contains(id)) ids.add(id);
        }
        for (Map<String, Object> edge : edges(tree)) {
            if (hypothesisId.equals(String.valueOf(edge.get("to")))) {
                edge.put("status", "confirmed");
                edge.put("evidence_ids", new ArrayList<>(evidenceIds));
                edge.put("confidence", hypothesis.get("confidence"));
            }
        }
        QueryWrapper<TaskFindingRecord> query = new QueryWrapper<>();
        query.eq("task_id", taskId).eq("hypothesis_id", hypothesisId).last("LIMIT 1");
        TaskFindingRecord finding = findingMapper.selectOne(query);
        if (finding == null) {
            finding = new TaskFindingRecord();
            finding.setId(UUID.randomUUID().toString());
            finding.setTaskId(taskId);
            finding.setHypothesisId(hypothesisId);
            finding.setTitle(title == null ? String.valueOf(hypothesis.get("claim")) : title);
            finding.setSeverity(safeSeverity);
            finding.setStatus("confirmed");
            finding.setEvidenceIds(write(evidenceIds));
            finding.setVerificationLevel(verificationLevel);
            finding.setVerificationVerdict(verificationVerdict);
            finding.setVerificationEvidenceRef(verificationEvidenceRef);
            finding.setCreatedAt(LocalDateTime.now());
            findingMapper.insert(finding);
        } else {
            finding.setStatus("confirmed");
            finding.setTitle(title == null ? finding.getTitle() : title);
            finding.setSeverity(safeSeverity);
            finding.setEvidenceIds(write(evidenceIds));
            finding.setVerificationLevel(verificationLevel);
            finding.setVerificationVerdict(verificationVerdict);
            finding.setVerificationEvidenceRef(verificationEvidenceRef);
            findingMapper.updateById(finding);
        }
        recompute(tree);
        save(taskId, tree);
        return findingView(finding);
    }

    /**
     * P4 兼容入口：只有 evidence 门禁（{@code confirmed} 必须有 evidence）。
     *
     * <p>保留它是为了不改变 P1-2 已验收的行为与既有测试；P5-05 的 PoC 硬门禁在
     * {@link #addFinding(String, String, String, String, String, List, String)}，
     * HTTP 入口（internal {@code /tree/finding}）一律走那一个。</p>
     */
    @Transactional
    public Map<String, Object> addFinding(String taskId, String hypothesisId, String title,
                                          String severity, String status,
                                          List<String> evidenceIds) {
        return addFindingInternal(taskId, hypothesisId, title, severity, status,
                evidenceIds, null, false, "", false);
    }

    /**
     * P5-05 入口：{@code status=confirmed} 时，{@code poc_id} 必须指向本任务
     * verified=1 的 PoC，否则 409 {@code POC_REQUIRED}。
     */
    @Transactional
    public Map<String, Object> addFinding(String taskId, String hypothesisId, String title,
                                          String severity, String status,
                                          List<String> evidenceIds, String pocId) {
        return addFindingInternal(taskId, hypothesisId, title, severity, status,
                evidenceIds, pocId, true, "", false);
    }

    /**
     * 内部 finding 创建入口的验证门：high/critical confirmed 没有有效
     * verification_ref 时默认降级 candidate；低/中风险保留 confirmed 但只标
     * critic_only，绝不伪造 independent_verified。
     */
    @Transactional
    public Map<String, Object> addFindingEnforced(String taskId, String hypothesisId, String title,
                                                  String severity, String status,
                                                  List<String> evidenceIds, String pocId,
                                                  String verificationRef) {
        return addFindingInternal(taskId, hypothesisId, title, severity, status,
                evidenceIds, pocId, true, verificationRef, true);
    }

    private Map<String, Object> addFindingInternal(String taskId, String hypothesisId, String title,
                                                   String severity, String status,
                                                   List<String> evidenceIds, String pocId,
                                                   boolean pocGate, String verificationRef,
                                                   boolean verificationGate) {
        requireTask(taskId);
        String normalizedStatus = status == null || status.isBlank()
                ? "candidate" : status.trim().toLowerCase();
        if (!FINDING_STATUSES.contains(normalizedStatus)) {
            throw new BusinessException(ErrorCode.PARAM_ERROR,
                    "status 只允许 " + FINDING_STATUSES);
        }
        List<String> ids = requireOwnedEvidence(taskId, evidenceIds);
        if ("confirmed".equals(normalizedStatus) && ids.isEmpty()) {
            throw new BusinessException(ErrorCode.PARAM_ERROR,
                    "confirmed finding 必须有 evidence（无证据不确认）");
        }
        String safeTitle = title == null || title.isBlank() ? "(untitled)" : title.trim();
        String safeHypothesis = hypothesisId == null || hypothesisId.isBlank() ? null : hypothesisId.trim();
        String safeSeverity = severity == null || severity.isBlank() ? "medium" : severity.trim().toLowerCase();
        String effectiveStatus = normalizedStatus;
        String verificationLevel = ids.isEmpty() ? "candidate" : "critic_only";
        String verificationVerdict = "";
        String verificationEvidenceRef = "";
        if (verificationGate) {
            Map<String, Object> gate = verificationService.resolveGate(
                    taskId, verificationRef, normalizedStatus, safeSeverity, !ids.isEmpty());
            effectiveStatus = String.valueOf(gate.get("status"));
            verificationLevel = String.valueOf(gate.get("verification_level"));
            verificationVerdict = String.valueOf(gate.get("verification_verdict"));
            verificationEvidenceRef = String.valueOf(gate.get("verification_evidence_ref"));
        }
        if (pocGate && "confirmed".equals(effectiveStatus)) {
            // P5-05：无 PoC / PoC verified=0 / PoC 属于其它任务 → 409 POC_REQUIRED
            pocService.assertConfirmedAllowed(taskId, pocId);
        }

        QueryWrapper<TaskFindingRecord> query = new QueryWrapper<>();
        query.eq("task_id", taskId);
        if (safeHypothesis != null) {
            query.eq("hypothesis_id", safeHypothesis);
        } else {
            query.eq("title", safeTitle).isNull("hypothesis_id");
        }
        query.last("LIMIT 1");
        TaskFindingRecord finding = findingMapper.selectOne(query);
        String safePocId = pocId == null || pocId.isBlank() ? null : pocId.trim();
        if (finding == null) {
            finding = new TaskFindingRecord();
            finding.setId(UUID.randomUUID().toString());
            finding.setTaskId(taskId);
            finding.setHypothesisId(safeHypothesis);
            finding.setTitle(safeTitle);
            finding.setSeverity(safeSeverity);
            finding.setStatus(effectiveStatus);
            finding.setEvidenceIds(write(ids));
            finding.setPocId(safePocId);
            finding.setVerificationLevel(verificationLevel);
            finding.setVerificationVerdict(verificationVerdict);
            finding.setVerificationEvidenceRef(verificationEvidenceRef);
            finding.setCreatedAt(LocalDateTime.now());
            findingMapper.insert(finding);
        } else {
            finding.setTitle(safeTitle);
            finding.setSeverity(safeSeverity);
            finding.setStatus(effectiveStatus);
            finding.setEvidenceIds(write(mergeIds(finding.getEvidenceIds(), ids)));
            finding.setVerificationLevel(verificationLevel);
            finding.setVerificationVerdict(verificationVerdict);
            finding.setVerificationEvidenceRef(verificationEvidenceRef);
            if (safePocId != null) {
                finding.setPocId(safePocId);
            }
            findingMapper.updateById(finding);
        }
        return findingView(finding);
    }

    /**
     * P1-3：tree_update 里“标记假设 dead/rejected/open”的真实落库入口。
     *
     * <p>只允许把假设标成 open / verifying / dead / rejected；verified 必须走
     * {@link #verifyHypothesis}（它带 evidence 门禁并产出 finding），避免绕过门禁。</p>
     */
    @Transactional
    public Map<String, Object> updateHypothesisStatus(String taskId, String hypothesisId,
                                                      String status, List<String> evidenceIds) {
        requireTask(taskId);
        String normalized = status == null ? "" : status.trim().toLowerCase();
        if (!HYPOTHESIS_STATUSES.contains(normalized)) {
            throw new BusinessException(ErrorCode.PARAM_ERROR,
                    "status 只允许 " + HYPOTHESIS_STATUSES + "（verified 请走 /tree/verify）");
        }
        // S2-02：exhausted 是 app 侧新词，落库统一存 dead（前端/统计/存量 JSON 都不用迁）。
        if ("exhausted".equals(normalized)) {
            normalized = "dead";
        }
        List<String> ids = requireOwnedEvidence(taskId, evidenceIds);
        Map<String, Object> tree = get(taskId);
        Map<String, Object> hypothesis = findHypothesis(tree, hypothesisId);
        if (hypothesis == null) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "假设不存在：" + hypothesisId);
        }
        hypothesis.put("status", normalized);
        if (!ids.isEmpty()) {
            @SuppressWarnings("unchecked")
            List<String> existing = (List<String>) hypothesis.computeIfAbsent(
                    "evidence_ids", k -> new ArrayList<>());
            for (String id : ids) {
                if (!existing.contains(id)) existing.add(id);
            }
        }
        recompute(tree);
        save(taskId, tree);

        Map<String, Object> view = new LinkedHashMap<>(hypothesis);
        view.put("task_id", taskId);
        return view;
    }

    public List<Map<String, Object>> findings(String taskId) {
        QueryWrapper<TaskFindingRecord> query = new QueryWrapper<>();
        query.eq("task_id", taskId).orderByDesc("created_at");
        List<Map<String, Object>> result = new ArrayList<>();
        for (TaskFindingRecord finding : findingMapper.selectList(query)) {
            result.add(findingView(finding));
        }
        return result;
    }

    public Map<String, Object> attackChain(String taskId) {
        Map<String, Object> tree = get(taskId);
        List<Map<String, Object>> confirmed = new ArrayList<>();
        List<Map<String, Object>> candidate = new ArrayList<>();
        List<Map<String, Object>> dead = new ArrayList<>();
        for (Map<String, Object> h : hypotheses(tree)) {
            Map<String, Object> node = new LinkedHashMap<>(h);
            String status = String.valueOf(h.get("status"));
            if ("verified".equals(status)) {
                confirmed.add(node);
            } else if ("dead".equals(status) || "rejected".equals(status)) {
                dead.add(node);
            } else {
                candidate.add(node);
            }
        }
        List<Map<String, Object>> chainEdges = new ArrayList<>();
        for (Map<String, Object> edge : edges(tree)) {
            Map<String, Object> copy = new LinkedHashMap<>(edge);
            String status = String.valueOf(edge.get("status"));
            if (!"confirmed".equals(status)) {
                copy.put("status", "candidate");
            }
            chainEdges.add(copy);
        }
        Map<String, Object> result = new LinkedHashMap<>();
        result.put("task_id", taskId);
        result.put("candidate", candidate);
        result.put("confirmed", confirmed);
        result.put("dead", dead);
        result.put("edges", chainEdges);
        result.put("target", tree.get("target"));
        return result;
    }

    @Transactional
    public Map<String, Object> updateTargetModel(String taskId, Map<String, Object> patch) {
        Map<String, Object> tree = get(taskId);
        @SuppressWarnings("unchecked")
        Map<String, Object> target = (Map<String, Object>) tree.computeIfAbsent("target", k -> new LinkedHashMap<>());
        if (patch != null) {
            for (Map.Entry<String, Object> entry : patch.entrySet()) {
                String key = entry.getKey();
                Object value = entry.getValue();
                if (value instanceof List<?> incoming) {
                    @SuppressWarnings("unchecked")
                    List<Object> existing = (List<Object>) target.computeIfAbsent(key, k -> new ArrayList<>());
                    for (Object item : incoming) {
                        if (!existing.contains(item)) existing.add(item);
                    }
                } else if (value != null) {
                    target.put(key, value);
                }
            }
        }
        target.put("updated_at", LocalDateTime.now().toString());
        recompute(tree);
        save(taskId, tree);
        return tree;
    }

    public Map<String, Object> save(String taskId, Map<String, Object> tree) {
        return saveWithExpectedVersion(taskId, tree, null);
    }

    public Map<String, Object> saveWithExpectedVersion(String taskId, Map<String, Object> tree,
                                                       Integer expectedOverride) {
        TaskTreeRecord current = treeMapper.selectById(taskId);
        if (current == null) {
            throw new BusinessException(ErrorCode.TASK_NOT_FOUND, "树不存在");
        }
        int expected = expectedOverride == null
                ? (current.getVersion() == null ? 1 : current.getVersion())
                : expectedOverride;
        int next = expected + 1;
        tree.put("version", next);
        LambdaUpdateWrapper<TaskTreeRecord> update = new LambdaUpdateWrapper<>();
        update.eq(TaskTreeRecord::getTaskId, taskId)
                .eq(TaskTreeRecord::getVersion, expected)
                .set(TaskTreeRecord::getTree, write(tree))
                .set(TaskTreeRecord::getVersion, next)
                .set(TaskTreeRecord::getUpdatedAt, LocalDateTime.now());
        if (treeMapper.update(null, update) == 0) {
            // P4-08：stale version 必须被拒绝，且错误里带上期望/实际版本，便于客户端重读。
            TaskTreeRecord latest = treeMapper.selectById(taskId);
            int actual = latest == null || latest.getVersion() == null ? expected : latest.getVersion();
            throw new BusinessException(ErrorCode.TASK_CONFLICT,
                    "树版本冲突：期望版本 " + expected + "，当前版本 " + actual
                            + "，该树已被其他操作更新，请重新读取后再提交（未做任何静默覆盖）");
        }
        return tree;
    }

    private void addPivot(Map<String, Object> tree, String parentId, Map<String, Object> dead) {
        Map<String, Object> pivot = new LinkedHashMap<>();
        pivot.put("id", UUID.randomUUID().toString());
        pivot.put("parent_id", parentId);
        pivot.put("dimension", "pivot");
        pivot.put("claim", "Pivot: 换一个攻击面验证 " + dead.get("claim"));
        pivot.put("status", "open");
        pivot.put("confidence", 0.45);
        pivot.put("impact", Math.max(0.4, number(dead.get("impact"))));
        pivot.put("cost", 0.25);
        pivot.put("evidence_ids", new ArrayList<>());
        pivot.put("failure_count", 0);
        pivot.put("no_evidence_rounds", 0);
        pivot.put("created_at", LocalDateTime.now().toString());
        hypotheses(tree).add(pivot);
        Map<String, Object> edge = new LinkedHashMap<>();
        edge.put("from", parentId);
        edge.put("to", pivot.get("id"));
        edge.put("type", "pivot");
        edge.put("status", "candidate");
        edge.put("precondition", "原假设不可验证或已失效");
        edge.put("effect", "切换到相邻攻击面");
        edge.put("evidence_ids", new ArrayList<>());
        edge.put("confidence", 0.45);
        edges(tree).add(edge);
    }

    private TaskRecord requireTask(String taskId) {
        TaskRecord task = taskMapper.selectById(taskId);
        if (task == null) {
            throw new BusinessException(ErrorCode.TASK_NOT_FOUND, "任务不存在");
        }
        return task;
    }

    private Map<String, Object> initialTree(TaskRecord task) {
        Map<String, Object> root = new LinkedHashMap<>();
        root.put("id", UUID.randomUUID().toString());
        root.put("parent_id", "");
        root.put("dimension", "business");
        root.put("claim", "先建立目标业务模型，再验证最可能的攻击面");
        root.put("status", "open");
        root.put("confidence", 0.5);
        root.put("impact", 0.8);
        root.put("cost", 0.3);
        root.put("evidence_ids", new ArrayList<>());
        root.put("failure_count", 0);
        root.put("no_evidence_rounds", 0);
        root.put("created_at", LocalDateTime.now().toString());

        Map<String, Object> target = new LinkedHashMap<>();
        target.put("url", task.getTargetUrl());
        target.put("tech_stack", new ArrayList<>());
        target.put("actors", new ArrayList<>());
        target.put("objects", new ArrayList<>());
        target.put("workflows", new ArrayList<>());
        target.put("trust_boundaries", new ArrayList<>());
        target.put("attack_surface", new ArrayList<>());
        target.put("evidence_ids", new ArrayList<>());
        target.put("updated_at", LocalDateTime.now().toString());

        Map<String, Object> tree = new LinkedHashMap<>();
        tree.put("version", 1);
        tree.put("target", target);
        tree.put("hypotheses", new ArrayList<>(List.of(root)));
        tree.put("attempts", new ArrayList<>());
        tree.put("edges", new ArrayList<>());
        tree.put("stats", new LinkedHashMap<>());
        recompute(tree);
        return tree;
    }

    @SuppressWarnings("unchecked")
    private List<Map<String, Object>> hypotheses(Map<String, Object> tree) {
        return (List<Map<String, Object>>) tree.computeIfAbsent("hypotheses", k -> new ArrayList<>());
    }

    @SuppressWarnings("unchecked")
    private List<Map<String, Object>> attempts(Map<String, Object> tree) {
        return (List<Map<String, Object>>) tree.computeIfAbsent("attempts", k -> new ArrayList<>());
    }

    @SuppressWarnings("unchecked")
    private List<Map<String, Object>> edges(Map<String, Object> tree) {
        return (List<Map<String, Object>>) tree.computeIfAbsent("edges", k -> new ArrayList<>());
    }

    private Map<String, Object> findHypothesis(Map<String, Object> tree, String id) {
        for (Map<String, Object> h : hypotheses(tree)) {
            if (id.equals(String.valueOf(h.get("id")))) return h;
        }
        return null;
    }

    private void recompute(Map<String, Object> tree) {
        List<Map<String, Object>> hyps = hypotheses(tree);
        Map<String, Object> stats = new LinkedHashMap<>();
        stats.put("total", hyps.size());
        stats.put("open", count(hyps, "open"));
        stats.put("verifying", count(hyps, "verifying"));
        stats.put("verified", count(hyps, "verified"));
        stats.put("dead", count(hyps, "dead"));
        long attemptCount = attempts(tree).size();
        long duplicates = attempts(tree).stream()
                .filter(a -> "duplicate".equals(String.valueOf(a.get("status")))).count();
        stats.put("attempts", attemptCount);
        stats.put("duplicates", duplicates);
        stats.put("duplicate_rate", attemptCount == 0 ? 0.0
                : Math.round((duplicates * 10000.0 / attemptCount)) / 10000.0);
        tree.put("stats", stats);
    }

    private long count(List<Map<String, Object>> hyps, String status) {
        return hyps.stream().filter(h -> status.equals(String.valueOf(h.get("status")))).count();
    }

    private double score(Map<String, Object> h) {
        double confidence = number(h.get("confidence"));
        double impact = number(h.get("impact"));
        double cost = number(h.get("cost"));
        double freshness = freshness(h);
        double failurePenalty = Math.min(0.2, number(h.get("failure_count")) * 0.05);
        return confidence * 0.45 + impact * 0.30 - cost * 0.15 + freshness * 0.10 - failurePenalty;
    }

    private double freshness(Map<String, Object> h) {
        String created = String.valueOf(h.get("created_at"));
        try {
            LocalDateTime time = OffsetDateTime.parse(created).toLocalDateTime();
            double hours = Math.max(0, Duration.between(time, LocalDateTime.now()).toMinutes() / 60.0);
            return 1.0 / (1.0 + hours / 24.0);
        } catch (Exception e) {
            return 0.8;
        }
    }

    private double defaultImpact(String dimension) {
        if (dimension == null) return 0.6;
        return switch (dimension) {
            case "auth", "authz", "injection" -> 0.9;
            case "web", "business" -> 0.75;
            case "pivot" -> 0.5;
            default -> 0.6;
        };
    }

    private String normalizeStatus(String status) {
        if ("success".equals(status) || "failed".equals(status)
                || "unknown".equals(status) || "duplicate".equals(status)) {
            return status;
        }
        return "unknown";
    }

    private double number(Object value) {
        if (value instanceof Number n) return n.doubleValue();
        try {
            return Double.parseDouble(String.valueOf(value));
        } catch (Exception e) {
            return 0;
        }
    }

    private double clamp(double value) {
        return Math.max(0, Math.min(1, value));
    }

    private Map<String, Object> evidenceView(TaskEvidenceRecord record) {
        Map<String, Object> view = new LinkedHashMap<>();
        view.put("id", record.getId());
        view.put("task_id", record.getTaskId());
        view.put("type", record.getEvidenceType());
        view.put("source", record.getSource());
        view.put("summary", record.getSummary());
        view.put("payload", readValue(record.getPayload(), null));
        view.put("created_at", record.getCreatedAt().toString());
        return view;
    }

    private Map<String, Object> findingView(TaskFindingRecord record) {
        Map<String, Object> view = new LinkedHashMap<>();
        view.put("id", record.getId());
        view.put("task_id", record.getTaskId());
        view.put("hypothesis_id", record.getHypothesisId());
        view.put("title", record.getTitle());
        view.put("severity", record.getSeverity());
        view.put("status", record.getStatus());
        view.put("evidence_ids", readValue(record.getEvidenceIds(), List.of()));
        view.put("poc_id", record.getPocId());
        String level = record.getVerificationLevel();
        if (level == null || level.isBlank()) {
            Object evidence = readValue(record.getEvidenceIds(), List.of());
            boolean hasEvidence = evidence instanceof List<?> list && !list.isEmpty();
            level = hasEvidence ? "critic_only" : "candidate";
        }
        view.put("verification_level", level);
        view.put("verification_verdict", record.getVerificationVerdict() == null
                ? "" : record.getVerificationVerdict());
        view.put("verification_evidence_ref", record.getVerificationEvidenceRef() == null
                ? "" : record.getVerificationEvidenceRef());
        Map<String, Object> verification = new LinkedHashMap<>();
        verification.put("level", level);
        verification.put("verdict", record.getVerificationVerdict() == null
                ? "" : record.getVerificationVerdict());
        verification.put("evidence_ref", record.getVerificationEvidenceRef() == null
                ? "" : record.getVerificationEvidenceRef());
        view.put("verification", verification);
        view.put("created_at", record.getCreatedAt().toString());
        return view;
    }

    private Map<String, Object> read(TaskTreeRecord record) {
        try {
            @SuppressWarnings("unchecked")
            Map<String, Object> tree = JSON.readValue(record.getTree(), Map.class);
            tree.putIfAbsent("version", record.getVersion());
            return tree;
        } catch (Exception e) {
            throw new BusinessException(ErrorCode.SYSTEM_ERROR, "树数据损坏");
        }
    }

    private String write(Object value) {
        try {
            return JSON.writeValueAsString(value);
        } catch (JsonProcessingException e) {
            throw new BusinessException(ErrorCode.SYSTEM_ERROR, "树数据序列化失败");
        }
    }

    /** P1-2/P1-3：evidence 必须是本任务的，跨任务取证一律 40002。 */
    private List<String> requireOwnedEvidence(String taskId, List<String> evidenceIds) {
        List<String> ids = new ArrayList<>();
        if (evidenceIds == null) {
            return ids;
        }
        for (String evidenceId : evidenceIds) {
            if (evidenceId == null || evidenceId.isBlank()) {
                continue;
            }
            TaskEvidenceRecord evidence = evidenceMapper.selectById(evidenceId);
            if (evidence == null || !taskId.equals(evidence.getTaskId())) {
                throw new BusinessException(ErrorCode.PARAM_ERROR, "evidence 不存在或不属于当前任务");
            }
            if (!ids.contains(evidenceId)) {
                ids.add(evidenceId);
            }
        }
        return ids;
    }

    /** 合并已落库的 evidence_ids 与新传入的，保持顺序且去重。 */
    @SuppressWarnings("unchecked")
    private List<String> mergeIds(String existingJson, List<String> incoming) {
        List<String> merged = new ArrayList<>();
        Object existing = readValue(existingJson, List.of());
        if (existing instanceof List<?> list) {
            for (Object item : list) {
                if (item != null) {
                    merged.add(String.valueOf(item));
                }
            }
        }
        for (String id : incoming) {
            if (!merged.contains(id)) {
                merged.add(id);
            }
        }
        return merged;
    }

    private Object readValue(String value, Object fallback) {
        if (value == null || value.isBlank()) return fallback;
        try {
            return JSON.readValue(value, Object.class);
        } catch (Exception e) {
            return fallback;
        }
    }
}
