package com.sentinel.sentinel_x.task;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.baomidou.mybatisplus.core.conditions.update.LambdaUpdateWrapper;
import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.dto.TaskCreateRequest;
import com.sentinel.sentinel_x.dto.TaskAuthorizationUpdateRequest;
import com.sentinel.sentinel_x.dto.TaskEventPage;
import com.sentinel.sentinel_x.dto.TaskEventView;
import com.sentinel.sentinel_x.dto.TaskReportView;
import com.sentinel.sentinel_x.dto.TaskResumeRequest;
import com.sentinel.sentinel_x.dto.TaskView;
import com.sentinel.sentinel_x.entity.TaskEventRecord;
import com.sentinel.sentinel_x.entity.TaskEvidenceRecord;
import com.sentinel.sentinel_x.entity.TaskFindingRecord;
import com.sentinel.sentinel_x.entity.TaskRecord;
import com.sentinel.sentinel_x.entity.TaskReportRecord;
import com.sentinel.sentinel_x.entity.TaskScopeRecord;
import com.sentinel.sentinel_x.entity.TaskTransitionRecord;
import com.sentinel.sentinel_x.entity.TaskTreeRecord;
import com.sentinel.sentinel_x.entity.Engagement;
import com.sentinel.sentinel_x.mapper.TaskEventRecordMapper;
import com.sentinel.sentinel_x.mapper.TaskEvidenceRecordMapper;
import com.sentinel.sentinel_x.mapper.TaskRecordMapper;
import com.sentinel.sentinel_x.mapper.TaskReportRecordMapper;
import com.sentinel.sentinel_x.mapper.TaskScopeRecordMapper;
import com.sentinel.sentinel_x.mapper.TaskTreeRecordMapper;
import com.sentinel.sentinel_x.mapper.TaskFindingRecordMapper;
import com.sentinel.sentinel_x.mapper.TaskTransitionRecordMapper;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.UUID;

@Slf4j
@Service
@RequiredArgsConstructor
public class TaskRuntimeServiceImpl implements TaskRuntimeService {

    private static final ObjectMapper JSON = new ObjectMapper();
    private static final int MAX_PAGE_SIZE = 100;
    private static final int MAX_INTERVENTION_MESSAGE = 2000;
    private static final int MAX_DETAIL_LENGTH = 2000;
    private static final List<String> AUTHORIZATION_SCOPE_KEYS = List.of(
            "allow_hosts", "exclude_hosts", "authorizer", "authorizer_contact",
            "authorization_url", "authorization_notes",
            "authorization_window_start", "authorization_window_end"
    );

    /** 时间线排序：时间优先，其次事件序号，最后按 kind/refId 保证稳定。 */
    private static final Comparator<Map<String, Object>> TIMELINE_ORDER = (a, b) -> {
        LocalDateTime left = (LocalDateTime) a.get("createdAt");
        LocalDateTime right = (LocalDateTime) b.get("createdAt");
        int compared = 0;
        if (left != null && right != null) {
            compared = left.compareTo(right);
        } else if (left != null) {
            compared = 1;
        } else if (right != null) {
            compared = -1;
        }
        if (compared != 0) {
            return compared;
        }
        compared = Long.compare(toLong(a.get("seq")), toLong(b.get("seq")));
        if (compared != 0) {
            return compared;
        }
        compared = String.valueOf(a.get("kind")).compareTo(String.valueOf(b.get("kind")));
        if (compared != 0) {
            return compared;
        }
        return String.valueOf(a.get("refId")).compareTo(String.valueOf(b.get("refId")));
    };

    private final TaskRecordMapper taskMapper;
    private final TaskTransitionRecordMapper transitionMapper;
    private final TaskEventRecordMapper eventMapper;
    private final TaskContextService taskContextService;
    /** P4.5：用户 resume 时追加的预算 chunk（与 worker 的 env 默认值保持同一数量级）。 */
    @org.springframework.beans.factory.annotation.Value("${aias.task.budget-steps:2000}")
    private int budgetBaseSteps = 400;
    @org.springframework.beans.factory.annotation.Value("${aias.task.budget-seconds:21600}")
    private int budgetBaseSeconds = 7200;
    @org.springframework.beans.factory.annotation.Value("${aias.task.budget-tokens:8000000}")
    private long budgetBaseTokens = 4_000_000L;
    @org.springframework.beans.factory.annotation.Value("${aias.task.budget-chunk-steps:2000}")
    private int budgetChunkSteps = 400;
    @org.springframework.beans.factory.annotation.Value("${aias.task.budget-chunk-seconds:21600}")
    private int budgetChunkSeconds = 7200;
    @org.springframework.beans.factory.annotation.Value("${aias.task.budget-chunk-tokens:8000000}")
    private long budgetChunkTokens = 4_000_000L;
    private final TaskScopeRecordMapper scopeMapper;
    private final TaskReportRecordMapper reportMapper;
    private final TaskReportWriter reportWriter;
    private final TaskTreeRecordMapper treeMapper;
    private final TaskFindingRecordMapper findingMapper;
    private final TaskEvidenceRecordMapper evidenceMapper;
    /** P5：确定性九段报告定稿（独立事务 + 重试，失败不阻断任务终态）。 */
    private final ReportFinalizerService reportFinalizerService;

    /**
     * 多租户：建任务时校验交战归属/状态。
     *
     * <p>用 service 而不是 mapper，是为了复用已有的"不属于我 = 403"口径，
     * 不在这里另写一套（否则两套判定迟早不一致）。</p>
     */
    private final com.sentinel.sentinel_x.service.EngagementService engagementService;

    /**
     * 解析可选 engagementId：null/<=0 视为"不挂交战"（公共任务）。
     *
     * <p>校验三件事，缺一不可：</p>
     * <ol>
     *   <li>交战存在且属于当前用户（{@code engagementService.get} 内部抛 403）；</li>
     *   <li>交战未关闭（closed 的边界不能再接新任务）；</li>
     *   <li>目标在交战范围内（如果交战声明了 targets）——范围外不静默接受。</li>
     * </ol>
     */
    private Long resolveEngagementId(Long userId, TaskCreateRequest request, String target) {
        Long engagementId = request.getEngagementId();
        if (engagementId == null || engagementId <= 0) {
            return null;
        }
        Engagement engagement = engagementService.get(engagementId, userId);
        if ("closed".equals(engagement.getStatus())) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "交战已关闭，不能再挂新任务");
        }
        // active 交战额外做一次目标范围校验（draft/paused 允许先绑，执行期内核还会再拦一次）
        if ("active".equals(engagement.getStatus())
                && !engagementService.isTargetAllowed(engagementId, userId, target)) {
            throw new BusinessException(ErrorCode.NO_PERMISSION, "目标不在该交战的授权范围内");
        }
        return engagementId;
    }

    @Override
    @Transactional
    public TaskView create(Long userId, TaskCreateRequest request) {
        if (userId == null || userId <= 0) {
            throw new BusinessException(ErrorCode.USER_NOT_FOUND, "当前用户不存在");
        }
        String target = request.getTarget() == null ? "" : request.getTarget().trim();
        if (target.isEmpty()) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "target 必填");
        }

        LocalDateTime now = LocalDateTime.now();
        TaskRecord task = new TaskRecord();
        task.setId(UUID.randomUUID().toString());
        task.setUserId(userId);
        // 多租户锚点：校验归属/状态/范围后再落库，白填的 engagementId 直接 400/403。
        Long engagementId = resolveEngagementId(userId, request, target);
        task.setEngagementId(engagementId);
        task.setTargetUrl(target);
        task.setMode(normalizeMode(request.getMode()));
        task.setState(TaskState.CREATED.value());
        task.setStopRequested(0);
        task.setCreatedAt(now);
        task.setUpdatedAt(now);
        task.setVersion(0);
        taskMapper.insert(task);

        TaskScopeRecord scope = new TaskScopeRecord();
        scope.setTaskId(task.getId());
        // P1-11：authorizationRef 与 scope 一起落库（不进 task 表，避免再开一套列），
        // 缺省只 WARN 不拦截，和老 scan_task 的“只提示不拦截”口径对齐。
        Map<String, Object> scopeData = new LinkedHashMap<>(
                request.getScope() == null ? Map.of() : request.getScope());
        String authorizationRef = request.getAuthorizationRef() == null
                ? "" : request.getAuthorizationRef().trim();
        if (authorizationRef.isEmpty()) {
            log.warn("任务创建未填写 authorizationRef（只提示不拦截）taskId={} target={}",
                    task.getId(), target);
        } else {
            scopeData.put("authorization_ref", authorizationRef);
        }
        // 创建任务时的 hint 是用户真实意图；此前只存在于请求 DTO，创建后即丢。
        // 存进 scope JSON（避免新增列），由 TaskView.userIntent 暴露给 AI worker。
        String hint = request.getHint() == null ? "" : request.getHint().trim();
        if (!hint.isEmpty()) {
            scopeData.put("user_intent", hint);
        }
        scope.setScope(writeJson(scopeData));
        scope.setReadOnly(Boolean.TRUE.equals(request.getReadOnly()) ? 1 : 0);
        scope.setCreatedAt(now);
        scopeMapper.insert(scope);

        // created -> planning; this also writes transition + state event.
        transition(task, TaskState.PLANNING, "system", "task accepted", Map.of());
        log.info("Task created taskId={} userId={} mode={} tenant={}",
                task.getId(), userId, task.getMode(),
                com.sentinel.sentinel_x.tenant.TenantContext.tenantOf(engagementId));
        return view(task);
    }

    @Override
    @Transactional
    public TaskView updateAuthorization(Long userId, String taskId,
                                        TaskAuthorizationUpdateRequest request) {
        TaskRecord task = requireOwned(userId, taskId);
        String authorizationRef = request == null || request.getAuthorizationRef() == null
                ? "" : request.getAuthorizationRef().trim();
        if (authorizationRef.isEmpty()) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "authorizationRef 必填");
        }
        Long engagementId = task.getEngagementId();
        if (request.getEngagementId() != null) {
            if (request.getEngagementId() <= 0) {
                engagementId = null;
            } else {
                Engagement engagement = engagementService.get(request.getEngagementId(), userId);
                if ("closed".equals(engagement.getStatus())) {
                    throw new BusinessException(ErrorCode.PARAM_ERROR, "交战已关闭，不能再挂任务");
                }
                if ("active".equals(engagement.getStatus())
                        && !engagementService.isTargetAllowed(
                        request.getEngagementId(), userId, task.getTargetUrl())) {
                    throw new BusinessException(ErrorCode.NO_PERMISSION, "目标不在该交战的授权范围内");
                }
                engagementId = request.getEngagementId();
            }
        }

        TaskScopeRecord scopeRecord = scopeMapper.selectById(taskId);
        Map<String, Object> scopeMap = new LinkedHashMap<>();
        if (scopeRecord == null) {
            scopeRecord = new TaskScopeRecord();
            scopeRecord.setTaskId(taskId);
            scopeRecord.setReadOnly(0);
            scopeRecord.setCreatedAt(LocalDateTime.now());
        } else if (scopeRecord.getScope() != null) {
            try {
                scopeMap.putAll(JSON.readValue(scopeRecord.getScope(), Map.class));
            } catch (Exception ignored) {
                scopeMap.clear();
            }
        }
        Map<String, Object> incoming = request.getScope() == null ? Map.of() : request.getScope();
        for (String key : AUTHORIZATION_SCOPE_KEYS) {
            if (!incoming.containsKey(key)) {
                continue;
            }
            Object value = incoming.get(key);
            boolean empty = value == null
                    || (value instanceof String text && text.trim().isEmpty())
                    || (value instanceof List<?> list && list.isEmpty())
                    || (value instanceof Map<?, ?> map && map.isEmpty());
            if (empty) {
                scopeMap.remove(key);
            } else {
                scopeMap.put(key, value);
            }
        }
        scopeMap.put("authorization_ref", authorizationRef);
        scopeRecord.setScope(writeJson(scopeMap));
        if (scopeMapper.selectById(taskId) == null) {
            scopeMapper.insert(scopeRecord);
        } else {
            scopeMapper.updateById(scopeRecord);
        }

        task.setEngagementId(engagementId);
        task.setUpdatedAt(LocalDateTime.now());
        task.setVersion((task.getVersion() == null ? 0 : task.getVersion()) + 1);
        taskMapper.updateById(task);

        Map<String, Object> eventPayload = new LinkedHashMap<>();
        eventPayload.put("authorization_ref", authorizationRef);
        eventPayload.put("engagement_id", engagementId);
        for (String key : AUTHORIZATION_SCOPE_KEYS) {
            if (scopeMap.containsKey(key)) {
                eventPayload.put(key, scopeMap.get(key));
            }
        }
        appendEvent(taskId, "authorization_updated", eventPayload);
        return view(task);
    }

    @Override
    public List<TaskView> list(Long userId) {
        QueryWrapper<TaskRecord> query = new QueryWrapper<>();
        query.eq("user_id", userId).orderByDesc("created_at");
        List<TaskView> result = new ArrayList<>();
        for (TaskRecord task : taskMapper.selectList(query)) {
            result.add(view(task));
        }
        return result;
    }

    @Override
    public Map<String, Object> listPaged(Long userId, int page, int size) {
        int safePage = Math.max(1, page);
        int safeSize = Math.min(MAX_PAGE_SIZE, Math.max(1, size));
        long offset = (long) (safePage - 1) * safeSize;

        QueryWrapper<TaskRecord> countQuery = new QueryWrapper<>();
        countQuery.eq("user_id", userId);
        long total = taskMapper.selectCount(countQuery);

        QueryWrapper<TaskRecord> query = new QueryWrapper<>();
        query.eq("user_id", userId)
                .orderByDesc("created_at")
                .orderByDesc("id")
                .last("LIMIT " + safeSize + " OFFSET " + offset);
        List<TaskView> items = new ArrayList<>();
        for (TaskRecord task : taskMapper.selectList(query)) {
            items.add(view(task));
        }

        Map<String, Object> result = new LinkedHashMap<>();
        result.put("items", items);
        // total 用 int 承载：单个用户的计划任务数远小于 Integer.MAX_VALUE，且 Long 会被
        // 全局 Jackson 序列化成字符串（见 JacksonConfig），前端分页组件需要数字。
        result.put("total", (int) Math.min(Integer.MAX_VALUE, total));
        result.put("page", safePage);
        result.put("size", safeSize);
        return result;
    }

    @Override
    public List<TaskView> listExternal(String state, int limit) {
        QueryWrapper<TaskRecord> query = new QueryWrapper<>();
        if (state != null && !state.isBlank()) {
            query.eq("state", state);
        }
        query.orderByAsc("updated_at").last("LIMIT " + Math.max(1, Math.min(limit, 100)));
        List<TaskView> result = new ArrayList<>();
        for (TaskRecord task : taskMapper.selectList(query)) {
            result.add(view(task));
        }
        return result;
    }

    @Override
    public TaskView get(Long userId, String taskId) {
        return view(requireOwned(userId, taskId));
    }

    @Override
    public TaskView getExternal(String taskId) {
        return view(requireTask(taskId));
    }

    /**
     * N-23: the true owner of a task, or null when the task does not exist.
     *
     * <p>Internal endpoints must not trust a caller-declared {@code X-User-Id};
     * they compare it against this value (and write it under this value).</p>
     */
    @Override
    public Long ownerOf(String taskId) {
        if (taskId == null || taskId.isBlank()) {
            return null;
        }
        TaskRecord task = taskMapper.selectById(taskId);
        return task == null ? null : task.getUserId();
    }

    @Override
    public TaskEventPage events(Long userId, String taskId, long since) {
        return eventPage(requireOwned(userId, taskId), since);
    }

    @Override
    @Transactional
    public TaskEventView intervene(Long userId, String taskId, String action, String message) {
        TaskRecord task = requireOwned(userId, taskId);
        String normalizedAction = normalizeInterventionAction(action);
        String text = message == null ? "" : message.trim();
        if (text.length() > MAX_INTERVENTION_MESSAGE) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "message 过长（上限 2000 字符）");
        }
        TaskState state = TaskState.from(task.getState());

        switch (normalizedAction) {
            case "pause" -> {
                // pause 走状态机：只有能合法进入 waiting_user 的状态才允许暂停。
                if (!TaskStateMachine.canTransition(state, TaskState.WAITING_USER)) {
                    throw new BusinessException(
                            ErrorCode.TASK_INVALID_TRANSITION,
                            "当前状态不可暂停: " + state.value());
                }
                TaskEventView event = appendEvent(taskId, "intervention_pause",
                        interventionPayload(normalizedAction, text, state, TaskState.WAITING_USER));
                transition(task, TaskState.WAITING_USER, "user",
                        text.isEmpty() ? "intervention pause" : "intervention pause: " + text,
                        Map.of("intervention", "pause", "message", text));
                return event;
            }
            case "resume" -> {
                if (!state.waiting()) {
                    throw new BusinessException(
                            ErrorCode.TASK_INVALID_TRANSITION,
                            "当前状态不可恢复: " + state.value());
                }
                TaskEventView event = appendEvent(taskId, "intervention_resume",
                        interventionPayload(normalizedAction, text, state, TaskState.RUNNING));
                transition(task, TaskState.RUNNING, "user",
                        text.isEmpty() ? "intervention resume" : "intervention resume: " + text,
                        Map.of("intervention", "resume", "message", text));
                // P4.5：继续 = 追加预算 chunk，worker 下一 tick 读新额度继续跑（不是系统替用户停）
                try {
                    Map<String, Object> ctxState = taskContextService.extendBudget(
                            taskId, budgetBaseSteps, budgetBaseSeconds, budgetBaseTokens,
                            budgetChunkSteps, budgetChunkSeconds, budgetChunkTokens);
                    appendEvent(taskId, "budget_extended",
                            Map.of("action", "resume", "context", ctxState.get("context")));
                } catch (RuntimeException e) {
                    log.warn("resume 追加预算失败 taskId={}: {}", taskId, e.getMessage());
                }
                return event;
            }
            default -> {
                // note / hint 只记录用户输入，不改变任务状态。
                return appendEvent(taskId, "intervention_" + normalizedAction,
                        interventionPayload(normalizedAction, text, state, state));
            }
        }
    }

    @Override
    public List<Map<String, Object>> timeline(Long userId, String taskId) {
        TaskRecord task = requireOwned(userId, taskId);
        List<Map<String, Object>> items = new ArrayList<>();

        QueryWrapper<TaskEventRecord> eventQuery = new QueryWrapper<>();
        eventQuery.eq("task_id", task.getId()).orderByAsc("seq");
        for (TaskEventRecord row : eventMapper.selectList(eventQuery)) {
            Map<String, Object> item = eventTimelineItem(row);
            if (item != null) {
                items.add(item);
            }
        }

        // evidence / finding 以表为准：事件表里的同名事件不再重复展示，
        // 也不会出现"没有事件就看不到证据"的丢数据问题（P2-10 / P4-12）。
        QueryWrapper<TaskEvidenceRecord> evidenceQuery = new QueryWrapper<>();
        evidenceQuery.eq("task_id", task.getId()).orderByAsc("created_at");
        for (TaskEvidenceRecord evidence : evidenceMapper.selectList(evidenceQuery)) {
            items.add(evidenceTimelineItem(evidence));
        }

        QueryWrapper<TaskFindingRecord> findingQuery = new QueryWrapper<>();
        findingQuery.eq("task_id", task.getId()).orderByAsc("created_at");
        for (TaskFindingRecord finding : findingMapper.selectList(findingQuery)) {
            items.add(findingTimelineItem(finding));
        }

        items.sort(TIMELINE_ORDER);
        return items;
    }

    @Override
    public TaskEventPage eventsExternal(String taskId, long since) {
        return eventPage(requireTask(taskId), since);
    }

    @Override
    public TaskReportView report(Long userId, String taskId) {
        requireOwned(userId, taskId);
        return reportView(requireReport(taskId));
    }

    @Override
    public TaskReportView reportExternal(String taskId) {
        requireTask(taskId);
        return reportView(requireReport(taskId));
    }

    private TaskEventPage eventPage(TaskRecord task, long since) {
        long from = Math.max(0, since);
        QueryWrapper<TaskEventRecord> query = new QueryWrapper<>();
        query.eq("task_id", task.getId()).ge("seq", from).orderByAsc("seq");
        List<TaskEventRecord> rows = eventMapper.selectList(query);

        List<TaskEventView> events = new ArrayList<>();
        long next = from;
        for (TaskEventRecord row : rows) {
            TaskEventView item = new TaskEventView();
            item.setSeq(row.getSeq());
            item.setType(row.getType());
            item.setPayload(row.getPayload());
            item.setCreatedAt(row.getCreatedAt());
            events.add(item);
            next = row.getSeq();
        }
        if (!rows.isEmpty()) {
            next = rows.get(rows.size() - 1).getSeq() + 1;
        }

        QueryWrapper<TaskEventRecord> countQuery = new QueryWrapper<>();
        countQuery.eq("task_id", task.getId());
        TaskEventPage page = new TaskEventPage();
        page.setEvents(events);
        page.setNextSince(next);
        page.setTotal(eventMapper.selectCount(countQuery));
        page.setState(task.getState());
        return page;
    }

    @Override
    @Transactional
    public TaskView stop(Long userId, String taskId, String reason) {
        TaskRecord task = requireOwned(userId, taskId);
        TaskState state = TaskState.from(task.getState());

        if (state.terminal()) {
            return view(task);
        }
        if (state == TaskState.FINALIZING) {
            String existingReason = task.getFinalizeReason() == null ? "user requested" : task.getFinalizeReason();
            finalizeIncomplete(task, existingReason);
            return view(task);
        }

        String stopReason = (reason == null || reason.isBlank()) ? "user requested" : reason.trim();
        task.setStopRequested(1);
        task.setFinalizeReason(stopReason);

        LambdaUpdateWrapper<TaskRecord> stopUpdate = new LambdaUpdateWrapper<>();
        stopUpdate.eq(TaskRecord::getId, taskId)
                .set(TaskRecord::getStopRequested, 1)
                .set(TaskRecord::getFinalizeReason, stopReason)
                .set(TaskRecord::getUpdatedAt, LocalDateTime.now());
        taskMapper.update(null, stopUpdate);

        transition(task, TaskState.FINALIZING, "user", stopReason, Map.of("stop_requested", true));
        finalizeIncomplete(task, stopReason);
        return view(task);
    }

    @Override
    @Transactional
    public TaskView resume(Long userId, String taskId, TaskResumeRequest request) {
        TaskRecord task = requireOwned(userId, taskId);
        TaskState state = TaskState.from(task.getState());
        if (!state.waiting()) {
            throw new BusinessException(
                    ErrorCode.TASK_INVALID_TRANSITION,
                    "当前状态不可恢复: " + state.value()
            );
        }
        String resumeType = request == null || request.getType() == null
                ? "user" : request.getType().trim();
        transition(
                task,
                TaskState.RUNNING,
                "user",
                "resume:" + resumeType,
                Map.of("resume_type", resumeType,
                        "payload", request == null || request.getPayload() == null
                                ? Map.of() : request.getPayload())
        );
        return view(task);
    }

    @Override
    @Transactional
    public TaskEventView appendExternalEvent(String taskId, String type, Object payload) {
        requireTask(taskId);
        if (type == null || type.isBlank()) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "事件类型不能为空");
        }
        return appendEvent(taskId, type.trim(), payload == null ? Map.of() : payload);
    }

    @Override
    @Transactional
    public TaskView transitionExternal(String taskId, String toState, String actor, String reason,
                                       Map<String, Object> metadata) {
        TaskRecord task = requireTask(taskId);
        TaskState target = TaskState.from(toState);
        transition(task, target, actor == null ? "runtime" : actor, reason, metadata);
        return view(task);
    }

    @Override
    @Transactional
    public TaskView finalizeExternal(String taskId, String reason) {
        TaskRecord task = requireTask(taskId);
        TaskState state = TaskState.from(task.getState());
        if (state.terminal()) {
            return view(task);
        }
        if (state != TaskState.FINALIZING) {
            transition(task, TaskState.FINALIZING, "runtime",
                    reason == null ? "runtime finalize" : reason,
                    Map.of("finalize_requested", true));
        }
        finalizeIncomplete(task, reason == null ? "runtime finalize" : reason);
        return view(task);
    }

    @Override
    @Transactional
    public TaskView heartbeatExternal(String taskId, String workerId) {
        TaskRecord task = requireTask(taskId);
        LocalDateTime now = LocalDateTime.now();
        LambdaUpdateWrapper<TaskRecord> update = new LambdaUpdateWrapper<>();
        update.eq(TaskRecord::getId, taskId)
                .set(TaskRecord::getHeartbeatAt, now)
                .set(TaskRecord::getWorkerId, workerId == null ? null : workerId.trim());
        taskMapper.update(null, update);
        task.setHeartbeatAt(now);
        task.setWorkerId(workerId);
        return view(task);
    }

    @Override
    @Transactional
    public TaskView completeExternal(String taskId, String reason) {
        TaskRecord task = requireTask(taskId);
        TaskState state = TaskState.from(task.getState());
        if (state.terminal()) {
            return view(task);
        }
        String safeReason = reason == null || reason.isBlank() ? "task completed by AI" : reason;
        if (state != TaskState.FINALIZING) {
            transition(task, TaskState.FINALIZING, "runtime", safeReason,
                    Map.of("complete_requested", true));
        }
        if (reportFinalizerService.findReport(taskId) == null) {
            String finalReason = safeReason.toLowerCase(Locale.ROOT).contains("ready_to_report")
                    ? safeReason : safeReason + " [ready_to_report]";
            try {
                Map<String, Object> finalized =
                        reportFinalizerService.finalizeForTerminalTask(task, finalReason);
                appendEvent(taskId, "report_finalized", Map.of(
                        "kind", String.valueOf(finalized.getOrDefault("kind", "final")),
                        "report_id", String.valueOf(finalized.getOrDefault("report_id", "")),
                        "section_count", ReportFinalizerService.SECTION_COUNT,
                        "final_reason", safeReason,
                        "report_version", finalized.getOrDefault("report_version",
                                ReportFinalizerService.REPORT_VERSION_BASE)));
            } catch (RuntimeException ex) {
                log.error("final report failed taskId={}: {}", taskId, ex.toString());
                appendEvent(taskId, "report_failed", Map.of(
                        "reason", safeReason, "error", String.valueOf(ex.getMessage())));
            }
        }
        if (TaskState.from(task.getState()) == TaskState.FINALIZING) {
            transition(task, TaskState.DONE, "runtime", safeReason,
                    Map.of("report_kind", "final"));
        }
        return view(task);
    }

    private void finalizeIncomplete(TaskRecord task, String reason) {
        TaskReportRecord existing = reportFinalizerService.findReport(task.getId());
        if (existing == null) {
            // P5：报告正文走独立的 REQUIRES_NEW 事务（内部 3 次重试），
            // 但 report_finalized 事件写在本事务里：REQUIRES_NEW 与刚插入的
            // task_event 会在 (task_id, seq) 唯一索引上互相等锁（实测会 Lock wait timeout）。
            // 报告失败也绝不回滚任务终态——只记一条 report_failed。
            try {
                Map<String, Object> finalized =
                        reportFinalizerService.finalizeForTerminalTask(task, reason);
                appendEvent(task.getId(), "report_finalized", Map.of(
                        "kind", String.valueOf(finalized.getOrDefault("kind", "incomplete")),
                        "report_id", String.valueOf(finalized.getOrDefault("report_id", "")),
                        "section_count", ReportFinalizerService.SECTION_COUNT,
                        "final_reason", reason == null ? "" : reason,
                        "report_version", finalized.getOrDefault("report_version",
                                ReportFinalizerService.REPORT_VERSION_BASE)
                ));
            } catch (RuntimeException ex) {
                log.error("报告定稿失败（不阻断任务终态） taskId={} reason={}: {}",
                        task.getId(), reason, ex.toString());
                try {
                    appendEvent(task.getId(), "report_failed", Map.of(
                            "reason", reason == null ? "" : reason,
                            "error", String.valueOf(ex.getMessage())
                    ));
                } catch (RuntimeException nested) {
                    log.warn("report_failed 事件也写失败 taskId={}: {}",
                            task.getId(), nested.toString());
                }
            }
        }
        if (TaskState.from(task.getState()) == TaskState.FINALIZING) {
            transition(task, TaskState.STOPPED, "system",
                    "incomplete report generated", Map.of("report_kind", "incomplete"));
        }
    }

    private TaskReportRecord findReport(String taskId) {
        QueryWrapper<TaskReportRecord> query = new QueryWrapper<>();
        query.eq("task_id", taskId).last("LIMIT 1");
        return reportMapper.selectOne(query);
    }

    private TaskReportRecord requireReport(String taskId) {
        TaskReportRecord report = findReport(taskId);
        if (report == null) {
            throw new BusinessException(ErrorCode.TASK_NOT_FOUND, "报告尚未生成");
        }
        return report;
    }

    /**
     * P5：GET /report 返回 P5 视图（markdown/fiveLens/sections/version/finalReason）。
     * report_id 与 created_at 保持稳定，重复 finalize 不会换 id。
     */
    private TaskReportView reportView(TaskReportRecord report) {
        TaskReportView view = new TaskReportView();
        view.setReportId(report.getId());
        view.setTaskId(report.getTaskId());
        view.setKind(report.getKind());
        view.setContent(report.getContent());
        view.setMarkdown(report.getContent());
        view.setFiveLens(readJsonMap(report.getFiveLens()));
        view.setSections(readJsonList(report.getSections()));
        view.setReportVersion(report.getReportVersion());
        view.setFinalReason(report.getFinalReason());
        view.setCreatedAt(report.getCreatedAt());
        view.setUpdatedAt(report.getUpdatedAt());
        return view;
    }

    @SuppressWarnings("unchecked")
    private Map<String, Object> readJsonMap(String json) {
        if (json == null || json.isBlank()) {
            return Map.of();
        }
        try {
            Map<String, Object> parsed = JSON.readValue(json, Map.class);
            return parsed == null ? Map.of() : parsed;
        } catch (Exception ignored) {
            return Map.of();
        }
    }

    @SuppressWarnings("unchecked")
    private List<Map<String, Object>> readJsonList(String json) {
        if (json == null || json.isBlank()) {
            return List.of();
        }
        try {
            List<Map<String, Object>> parsed = JSON.readValue(json, List.class);
            return parsed == null ? List.of() : parsed;
        } catch (Exception ignored) {
            return List.of();
        }
    }

    private TaskRecord requireOwned(Long userId, String taskId) {
        TaskRecord task = taskMapper.selectById(taskId);
        if (task == null || userId == null || !userId.equals(task.getUserId())) {
            throw new BusinessException(ErrorCode.TASK_NOT_FOUND, "任务不存在");
        }
        return task;
    }

    private TaskRecord requireTask(String taskId) {
        TaskRecord task = taskMapper.selectById(taskId);
        if (task == null) {
            throw new BusinessException(ErrorCode.TASK_NOT_FOUND, "任务不存在");
        }
        return task;
    }

    private void transition(TaskRecord task,
                            TaskState to,
                            String actor,
                            String reason,
                            Map<String, Object> metadata) {
        TaskState from = TaskState.from(task.getState());
        if (from == to) {
            return;
        }
        TaskStateMachine.assertTransition(from, to);

        // B0-3：有登录用户时，actor 一律取服务端身份（请求体传值不采信）；
        // 内部 runtime 调用没有登录用户，保留传入的 runtime/system 语义值。
        actor = com.sentinel.sentinel_x.util.ActorResolver.currentActorOr(actor);

        int expectedVersion = task.getVersion() == null ? 0 : task.getVersion();
        LocalDateTime now = LocalDateTime.now();
        LambdaUpdateWrapper<TaskRecord> update = new LambdaUpdateWrapper<>();
        update.eq(TaskRecord::getId, task.getId())
                .eq(TaskRecord::getVersion, expectedVersion)
                .set(TaskRecord::getState, to.value())
                .set(TaskRecord::getUpdatedAt, now)
                .set(TaskRecord::getVersion, expectedVersion + 1);
        if (to == TaskState.RUNNING && task.getStartedAt() == null) {
            update.set(TaskRecord::getStartedAt, now);
        }
        if (to.terminal()) {
            update.set(TaskRecord::getFinishedAt, now);
        }
        if (to == TaskState.FINALIZING && (task.getFinalizeReason() == null
                || task.getFinalizeReason().isBlank())) {
            update.set(TaskRecord::getFinalizeReason, reason);
        }

        int changed = taskMapper.update(null, update);
        if (changed == 0) {
            throw new BusinessException(ErrorCode.TASK_CONFLICT, "任务状态已被其他操作修改，请重试");
        }

        task.setState(to.value());
        task.setUpdatedAt(now);
        task.setVersion(expectedVersion + 1);
        if (to == TaskState.RUNNING && task.getStartedAt() == null) {
            task.setStartedAt(now);
        }
        if (to.terminal()) {
            task.setFinishedAt(now);
        }
        if (to == TaskState.FINALIZING && (task.getFinalizeReason() == null
                || task.getFinalizeReason().isBlank())) {
            task.setFinalizeReason(reason);
        }

        TaskTransitionRecord transition = new TaskTransitionRecord();
        transition.setTaskId(task.getId());
        transition.setFromState(from.value());
        transition.setToState(to.value());
        transition.setActor(actor == null ? "system" : actor);
        transition.setReason(reason);
        transition.setMetadata(writeJson(metadata == null ? Map.of() : metadata));
        transition.setCreatedAt(now);
        transitionMapper.insert(transition);

        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("from", from.value());
        payload.put("to", to.value());
        payload.put("actor", actor);
        payload.put("reason", reason);
        appendEvent(task.getId(), "state_changed", payload);
    }

    /**
     * Per-task event sequence. The service is a singleton in the current deployment;
     * the DB unique key is the final guard.
     */
    private synchronized TaskEventView appendEvent(String taskId, String type, Object payload) {
        // B0-3：事件 payload 里的 actor 由服务端认证身份覆盖，请求体伪造的 actor 不落库。
        Object authoritativePayload = com.sentinel.sentinel_x.util.ActorResolver.overrideActor(payload);
        long seq = eventMapper.maxSeq(taskId) + 1;
        TaskEventRecord event = new TaskEventRecord();
        event.setTaskId(taskId);
        event.setSeq(seq);
        event.setType(type);
        event.setPayload(writeJson(authoritativePayload));
        event.setCreatedAt(LocalDateTime.now());
        eventMapper.insert(event);
        TaskEventView view = new TaskEventView();
        view.setSeq(event.getSeq());
        view.setType(event.getType());
        view.setPayload(event.getPayload());
        view.setCreatedAt(event.getCreatedAt());
        return view;
    }

    private TaskView view(TaskRecord task) {
        TaskView view = new TaskView();
        view.setTaskId(task.getId());
        view.setTarget(task.getTargetUrl());
        view.setMode(task.getMode());
        view.setState(task.getState());
        view.setStopRequested(task.getStopRequested() != null && task.getStopRequested() == 1);
        view.setFinalizeReason(task.getFinalizeReason());
        view.setCreatedAt(task.getCreatedAt());
        view.setUpdatedAt(task.getUpdatedAt());
        view.setHeartbeatAt(task.getHeartbeatAt());
        view.setWorkerId(task.getWorkerId());
        view.setStartedAt(task.getStartedAt());
        view.setFinishedAt(task.getFinishedAt());
        view.setVersion(task.getVersion());
        view.setEngagementId(task.getEngagementId());

        TaskScopeRecord scopeRecord = scopeMapper.selectById(task.getId());
        if (scopeRecord != null && scopeRecord.getScope() != null) {
            try {
                Map<String, Object> scopeMap = JSON.readValue(scopeRecord.getScope(), Map.class);
                view.setScope(scopeMap);
                // P1-11：把 authorization_ref 提升成 TaskView 的一级字段，前端不用翻 scope。
                Object authorizationRef = scopeMap.get("authorization_ref");
                if (authorizationRef != null) {
                    view.setAuthorizationRef(String.valueOf(authorizationRef));
                }
                Object userIntent = scopeMap.get("user_intent");
                if (userIntent != null) {
                    view.setUserIntent(String.valueOf(userIntent));
                }
            } catch (Exception ignored) {
                view.setScope(Map.of());
            }
        } else {
            view.setScope(Map.of());
        }
        TaskTreeRecord tree = treeMapper.selectById(task.getId());
        view.setTreeVersion(tree == null ? null : tree.getVersion());
        TaskReportRecord report = findReport(task.getId());
        if (report != null) {
            view.setReportId(report.getId());
            view.setReportKind(report.getKind());
        }
        QueryWrapper<TaskFindingRecord> findingQuery = new QueryWrapper<>();
        findingQuery.eq("task_id", task.getId());
        view.setFindingCount(findingMapper.selectCount(findingQuery));
        return view;
    }

    private String normalizeMode(String mode) {
        String normalized = mode == null ? "auto" : mode.trim().toLowerCase();
        return switch (normalized) {
            case "recon", "auto", "guided", "deep", "continuous", "login" -> normalized;
            default -> "auto";
        };
    }

    private String writeJson(Object value) {
        try {
            return JSON.writeValueAsString(value);
        } catch (JsonProcessingException e) {
            throw new BusinessException(ErrorCode.SYSTEM_ERROR, "任务数据序列化失败");
        }
    }

    private String summarizePayload(String payload) {
        if (payload == null) return "";
        return payload.length() > MAX_DETAIL_LENGTH
                ? payload.substring(0, MAX_DETAIL_LENGTH) + "…"
                : payload;
    }

    private String normalizeInterventionAction(String action) {
        String normalized = action == null ? "note" : action.trim().toLowerCase(Locale.ROOT);
        if (normalized.isEmpty()) {
            return "note";
        }
        return switch (normalized) {
            case "note", "hint", "pause", "resume" -> normalized;
            default -> throw new BusinessException(
                    ErrorCode.PARAM_ERROR, "不支持的干预动作: " + action + "（可选 note|hint|pause|resume）");
        };
    }

    private Map<String, Object> interventionPayload(String action, String message,
                                                    TaskState from, TaskState to) {
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("action", action);
        payload.put("message", message);
        payload.put("actor", "user");
        payload.put("state", from.value());
        payload.put("target_state", to.value());
        return payload;
    }

    private Map<String, Object> eventTimelineItem(TaskEventRecord row) {
        String type = row.getType() == null ? "" : row.getType();
        // evidence / finding 以表为准，事件里的同名类型跳过，避免同一条证据出现两次。
        if ("evidence".equals(type) || "finding".equals(type)) {
            return null;
        }
        String kind = "tool_result".equals(type) ? "tool_call" : type;
        return timelineItem(row.getSeq(), kind, eventTitle(type, row.getPayload()),
                summarizePayload(row.getPayload()), row.getCreatedAt(), null);
    }

    private Map<String, Object> evidenceTimelineItem(TaskEvidenceRecord evidence) {
        String title = firstNonBlank(evidence.getSummary(), evidence.getSource(),
                evidence.getEvidenceType(), "evidence");
        return timelineItem(0L, "evidence", title, summarizePayload(evidence.getPayload()),
                evidence.getCreatedAt(), evidence.getId());
    }

    private Map<String, Object> findingTimelineItem(TaskFindingRecord finding) {
        String title = firstNonBlank(finding.getTitle(), "finding");
        String detail = "severity=" + finding.getSeverity() + ", status=" + finding.getStatus();
        return timelineItem(0L, "finding", title, detail, finding.getCreatedAt(), finding.getId());
    }

    private Map<String, Object> timelineItem(long seq, String kind, String title, String detail,
                                             LocalDateTime createdAt, String refId) {
        Map<String, Object> item = new LinkedHashMap<>();
        item.put("seq", seq);
        item.put("kind", kind);
        item.put("title", title);
        item.put("detail", detail);
        item.put("createdAt", createdAt);
        item.put("refId", refId);
        // 旧字段（type/summary）保留到 P2-12 前端切换完成，避免任务详情页在过渡期白屏。
        item.put("type", kind);
        item.put("summary", title);
        return item;
    }

    private String eventTitle(String type, String payload) {
        Map<String, Object> body = parsePayload(payload);
        return switch (type) {
            case "state_changed" -> "状态 " + firstNonBlank(body.get("from"), "?")
                    + " → " + firstNonBlank(body.get("to"), "?");
            case "report" -> "报告生成：" + firstNonBlank(body.get("kind"), "report");
            case "tool_call", "tool_result" -> "工具调用：" + firstNonBlank(body.get("tool"), type);
            case "observation" -> firstNonBlank(body.get("title"), body.get("summary"), "观察");
            case "error" -> firstNonBlank(body.get("message"), "错误");
            default -> type.startsWith("intervention_")
                    ? firstNonBlank(body.get("message"),
                    "用户干预：" + type.substring("intervention_".length()))
                    : firstNonBlank(body.get("title"), body.get("message"), type);
        };
    }

    private Map<String, Object> parsePayload(String payload) {
        if (payload == null || payload.isBlank()) {
            return Map.of();
        }
        try {
            @SuppressWarnings("unchecked")
            Map<String, Object> parsed = JSON.readValue(payload, Map.class);
            return parsed == null ? Map.of() : parsed;
        } catch (Exception ignored) {
            return Map.of();
        }
    }

    private String firstNonBlank(Object... values) {
        for (Object value : values) {
            if (value != null && !String.valueOf(value).isBlank()) {
                return String.valueOf(value);
            }
        }
        return "";
    }

    private static long toLong(Object value) {
        if (value instanceof Number number) {
            return number.longValue();
        }
        try {
            return Long.parseLong(String.valueOf(value));
        } catch (Exception ignored) {
            return 0L;
        }
    }
}
