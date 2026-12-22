package com.sentinel.sentinel_x.task;

import com.sentinel.sentinel_x.dto.TaskCreateRequest;
import com.sentinel.sentinel_x.dto.TaskAuthorizationUpdateRequest;
import com.sentinel.sentinel_x.dto.TaskEventPage;
import com.sentinel.sentinel_x.dto.TaskEventView;
import com.sentinel.sentinel_x.dto.TaskReportView;
import com.sentinel.sentinel_x.dto.TaskResumeRequest;
import com.sentinel.sentinel_x.dto.TaskView;

import java.util.List;
import java.util.Map;

/**
 * AIAS 8.0 TaskRuntime: the only public task state entry point.
 */
public interface TaskRuntimeService {

    TaskView create(Long userId, TaskCreateRequest request);

    /** Supplement/replace authorization metadata on an owned task. */
    TaskView updateAuthorization(Long userId, String taskId,
                                 TaskAuthorizationUpdateRequest request);

    List<TaskView> list(Long userId);

    /**
     * P2-11 分页：page 从 1 开始，size 上限 100，返回 {items,total,page,size}。
     */
    Map<String, Object> listPaged(Long userId, int page, int size);

    List<TaskView> listExternal(String state, int limit);

    TaskView get(Long userId, String taskId);

    TaskEventPage events(Long userId, String taskId, long since);

    /**
     * P2-09 干预：action = note | hint | pause | resume。
     * pause/resume 走 TaskStateMachine，非法转移抛 TASK_INVALID_TRANSITION。
     */
    TaskEventView intervene(Long userId, String taskId, String action, String message);

    /** 兼容旧调用：只记一条 note 事件。 */
    default TaskEventView intervene(Long userId, String taskId, String message) {
        return intervene(userId, taskId, "note", message);
    }

    /** P2-10 统一时间线：事件 + 证据表 + finding 表，字段 {seq,kind,title,detail,createdAt,refId}。 */
    List<Map<String, Object>> timeline(Long userId, String taskId);

    TaskEventPage eventsExternal(String taskId, long since);

    TaskReportView report(Long userId, String taskId);

    TaskReportView reportExternal(String taskId);

    TaskView stop(Long userId, String taskId, String reason);

    TaskView resume(Long userId, String taskId, TaskResumeRequest request);

    TaskView getExternal(String taskId);

    /**
     * N-23: real owner of a task (null when the task does not exist).
     *
     * <p>Internal write endpoints (auth_session create/read) use this to stop
     * trusting a caller-declared {@code X-User-Id}.</p>
     */
    Long ownerOf(String taskId);

    /** Internal execution runtime: append one durable event. */
    TaskEventView appendExternalEvent(String taskId, String type, Object payload);

    /** Internal execution runtime: state transition without a user session. */
    TaskView transitionExternal(String taskId, String toState, String actor, String reason,
                                Map<String, Object> metadata);

    /** Internal worker: finalize the task and generate an incomplete report if needed. */
    TaskView finalizeExternal(String taskId, String reason);

    /** Internal worker heartbeat.  Returns the task view incl. stopRequested/state. */
    TaskView heartbeatExternal(String taskId, String workerId);

    /** Internal worker: successful completion -> final report -> done. */
    TaskView completeExternal(String taskId, String reason);
}
