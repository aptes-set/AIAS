package com.sentinel.sentinel_x.service;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.common.TaskStatus;
import com.sentinel.sentinel_x.entity.FindingStatusHistory;
import com.sentinel.sentinel_x.entity.TaskState;
import com.sentinel.sentinel_x.entity.TaskTransition;
import com.sentinel.sentinel_x.mapper.FindingStatusHistoryMapper;
import com.sentinel.sentinel_x.mapper.TaskStateMapper;
import com.sentinel.sentinel_x.mapper.TaskTransitionMapper;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.stream.Collectors;

/**
 * MySQL 侧状态机实现。对齐 sqlite 侧 {@code app/db/state_machine.py} 的四条硬约束：
 * <ol>
 *   <li>合法性在 UPDATE 之前判，非法迁移抛错且零写入；</li>
 *   <li>状态与 version 一起走 CAS（{@code WHERE task_id=? AND version=?}），
 *       未抢到返回 {@code false}（不抛 ConflictException，由调用方决定重试/回队）；</li>
 *   <li>状态更新与 task_transition 插入在同一个 {@code @Transactional} 里，同成同败；</li>
 *   <li>replay 从 WAITING 沿事实表重放并比对投影，能发现直接改投影或伪造历史。</li>
 * </ol>
 */
@Service
public class TaskStateMachineServiceImpl implements TaskStateMachineService {

    private static final Logger log = LoggerFactory.getLogger(TaskStateMachineServiceImpl.class);

    /**
     * finding 状态九档白名单。来源：{@code ai-platform/app/findings/store.py}
     * 的 {@code FINDING_STATUSES}（与 sqlite/ARTEX findings DDL 的 CHECK 同源）。
     * Java 侧复制一份常量是因为 backend 没有 ARTEX findings 投影表，没法在写前查库。
     */
    public static final List<String> FINDING_STATUSES = List.of(
            "open", "triaged", "confirmed", "fixed", "accepted",
            "false_positive", "duplicate", "wontfix", "archived");

    /** 迁移矩阵：与 sqlite 侧 TASK_TRANSITIONS 逐条一致。 */
    private static final Map<String, Set<String>> TASK_TRANSITIONS = Map.of(
            "WAITING", Set.of("RUNNING", "STOPPED"),
            "RUNNING", Set.of("FINISHED", "FAILED", "STOPPED"),
            "FINISHED", Set.of("WAITING"),
            "FAILED", Set.of("WAITING"),
            "STOPPED", Set.of("WAITING"));

    private static final String TASK_NOT_FOUND = "任务状态行不存在：";
    private static final String REPLAY_MISMATCH = "重放不一致：";

    private final TaskStateMapper taskStateMapper;
    private final TaskTransitionMapper taskTransitionMapper;
    private final FindingStatusHistoryMapper findingStatusHistoryMapper;

    public TaskStateMachineServiceImpl(TaskStateMapper taskStateMapper,
                                       TaskTransitionMapper taskTransitionMapper,
                                       FindingStatusHistoryMapper findingStatusHistoryMapper) {
        this.taskStateMapper = taskStateMapper;
        this.taskTransitionMapper = taskTransitionMapper;
        this.findingStatusHistoryMapper = findingStatusHistoryMapper;
    }

    // ------------------------------------------------------------------ 建行 / 读

    @Override
    @Transactional
    public Map<String, Object> ensureTaskState(String taskId) {
        String key = requireTaskId(taskId);
        taskStateMapper.insertWaitingIfAbsent(key, LocalDateTime.now());
        return currentState(key);
    }

    @Override
    public Map<String, Object> currentState(String taskId) {
        String key = requireTaskId(taskId);
        TaskState row = taskStateMapper.selectById(key);
        if (row == null) {
            throw new BusinessException(ErrorCode.TASK_NOT_FOUND, TASK_NOT_FOUND + key);
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("taskId", row.getTaskId());
        out.put("state", row.getState());
        out.put("version", row.getVersion());
        out.put("updatedAt", row.getUpdatedAt());
        return out;
    }

    // ------------------------------------------------------------------ 任务迁移

    @Override
    @Transactional
    public boolean transition(String taskId, String toState, String actor, String reason) {
        String key = requireTaskId(taskId);
        String target = normalizeState(toState);
        String who = requireActor(actor);
        String note = reason == null ? "" : reason;
        if (note.length() > 255) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "reason 最长 255 字符");
        }

        TaskState current = taskStateMapper.selectById(key);
        if (current == null) {
            throw new BusinessException(ErrorCode.TASK_NOT_FOUND, TASK_NOT_FOUND + key);
        }
        String source = current.getState();
        assertTransition(source, target);

        LocalDateTime now = LocalDateTime.now();
        int updated = taskStateMapper.casUpdate(key, target, current.getVersion(), now);
        if (updated == 0) {
            // CAS 未抢到：return false（不抛），由调用方重读状态后决定重试/回队。
            // 本事务未写任何行，正常提交（空事务）即可。
            log.warn("task transition CAS lost: taskId={} from={} to={} expectVersion={}",
                    key, source, target, current.getVersion());
            return false;
        }

        TaskTransition transition = new TaskTransition();
        transition.setTaskId(key);
        transition.setFromState(source);
        transition.setToState(target);
        transition.setActor(who);
        transition.setReason(note);
        transition.setCreatedAt(now);
        taskTransitionMapper.insert(transition);
        log.info("task transition committed: taskId={} from={} to={} version={} actor={}",
                key, source, target, current.getVersion() + 1, who);
        return true;
    }

    // ------------------------------------------------------------------ finding 历史

    @Override
    @Transactional
    public Map<String, Object> transitionFinding(long findingId, String toStatus, String actor) {
        String target = toStatus == null ? "" : toStatus.trim();
        if (!FINDING_STATUSES.contains(target)) {
            throw new BusinessException(ErrorCode.PARAM_ERROR,
                    "status=" + toStatus + " 非法；允许 " + FINDING_STATUSES);
        }
        String who = requireActor(actor);

        // backend 没有 ARTEX findings 投影表（V28 已移走旧 finding，task_finding 是 CHAR(36)
        // 主键且语义不同），所以这里以「该 finding 最新一条历史」为当前状态；从未有过历史
        // 的 finding 取默认 'open'（与 app/findings DDL 默认值一致）。
        FindingStatusHistory latest = lastHistory(findingId);
        String source = latest == null ? FINDING_STATUSES.get(0) : latest.getToStatus();

        Map<String, Object> out = new LinkedHashMap<>();
        out.put("findingId", findingId);
        out.put("fromStatus", source);
        out.put("toStatus", source);
        out.put("changed", false);
        out.put("historyId", 0L);
        out.put("actor", who);
        if (source.equals(target)) {
            out.put("updatedAt", latest == null ? null : latest.getCreatedAt());
            return out;
        }

        LocalDateTime now = LocalDateTime.now();
        FindingStatusHistory history = new FindingStatusHistory();
        history.setFindingId(findingId);
        history.setFromStatus(source);
        history.setToStatus(target);
        history.setActor(who);
        history.setCreatedAt(now);
        findingStatusHistoryMapper.insert(history);

        out.put("toStatus", target);
        out.put("changed", true);
        out.put("historyId", history.getId());
        out.put("updatedAt", now);
        log.info("finding status recorded: findingId={} from={} to={} actor={}",
                findingId, source, target, who);
        return out;
    }

    private FindingStatusHistory lastHistory(long findingId) {
        QueryWrapper<FindingStatusHistory> wrapper = new QueryWrapper<>();
        wrapper.eq("finding_id", findingId).orderByDesc("id").last("LIMIT 1");
        List<FindingStatusHistory> rows = findingStatusHistoryMapper.selectList(wrapper);
        return rows.isEmpty() ? null : rows.get(0);
    }

    // ------------------------------------------------------------------ 重放

    @Override
    public List<Map<String, Object>> replay(String taskId) {
        String key = requireTaskId(taskId);
        Map<String, Object> stored = currentState(key);

        QueryWrapper<TaskTransition> wrapper = new QueryWrapper<>();
        wrapper.eq("task_id", key).orderByAsc("id");
        List<TaskTransition> rows = taskTransitionMapper.selectList(wrapper);

        String state = INITIAL_TASK_STATE;
        List<Map<String, Object>> history = new ArrayList<>();
        for (TaskTransition row : rows) {
            String source = row.getFromState();
            String target = row.getToState();
            if (!state.equals(source)) {
                throw new BusinessException(ErrorCode.TASK_CONFLICT, REPLAY_MISMATCH
                        + "第 " + row.getId() + " 条 from_state=" + source
                        + " 与重放当前态 " + state + " 不符");
            }
            try {
                assertTransition(source, target);
            } catch (BusinessException illegal) {
                throw new BusinessException(ErrorCode.TASK_CONFLICT, REPLAY_MISMATCH
                        + "第 " + row.getId() + " 条迁移非法（" + source + " → " + target + "）："
                        + illegal.getMessage());
            }
            state = target;
            Map<String, Object> item = new LinkedHashMap<>();
            item.put("id", row.getId());
            item.put("taskId", row.getTaskId());
            item.put("fromState", source);
            item.put("toState", target);
            item.put("actor", row.getActor());
            item.put("reason", row.getReason());
            item.put("createdAt", row.getCreatedAt());
            history.add(item);
        }
        if (!state.equals(stored.get("state"))) {
            throw new BusinessException(ErrorCode.TASK_CONFLICT, REPLAY_MISMATCH
                    + "重放到 " + state + "，但 task_state.state=" + stored.get("state")
                    + "（投影被改过？）");
        }
        return history;
    }

    // ------------------------------------------------------------------ 内部

    private static String requireTaskId(String taskId) {
        String key = taskId == null ? "" : taskId.trim();
        if (key.isEmpty()) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "taskId 不能为空");
        }
        if (key.length() > 36) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "taskId 最长 36 字符");
        }
        return key;
    }

    private static String requireActor(String actor) {
        String who = actor == null ? "" : actor.trim();
        if (who.isEmpty()) {
            throw new BusinessException(ErrorCode.PARAM_ERROR,
                    "actor 不能为空：审计事实必须记录操作者");
        }
        if (who.length() > 64) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "actor 最长 64 字符");
        }
        return who;
    }

    /** 任意写法 → TaskStatus 的规范 code；认不出直接抛（不猜成任何一档）。 */
    private static String normalizeState(String value) {
        String raw = value == null ? "" : value.trim();
        TaskStatus status = raw.isEmpty() ? null : TaskStatus.fromCode(raw);
        if (status == null) {
            throw new BusinessException(ErrorCode.TASK_INVALID_TRANSITION,
                    "未知任务状态：" + value + "；允许 " + allowedStates());
        }
        return status.getCode();
    }

    private static String allowedStates() {
        StringBuilder sb = new StringBuilder("[");
        TaskStatus[] values = TaskStatus.values();
        for (int i = 0; i < values.length; i++) {
            if (i > 0) {
                sb.append(", ");
            }
            sb.append(values[i].getCode());
        }
        return sb.append(']').toString();
    }

    private static void assertTransition(String fromState, String toState) {
        String source = fromState == null ? "" : fromState.trim();
        String target = normalizeState(toState);
        Set<String> allowed = TASK_TRANSITIONS.getOrDefault(source, Set.of());
        if (!allowed.contains(target)) {
            String detail = allowed.isEmpty()
                    ? "无（来源状态不在取值域内或为未知状态）"
                    : allowed.stream().sorted().collect(Collectors.joining(", "));
            throw new BusinessException(ErrorCode.TASK_INVALID_TRANSITION,
                    "任务状态不能从 " + source + " 迁移到 " + target + "；允许：" + detail);
        }
    }
}
