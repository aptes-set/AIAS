package com.sentinel.sentinel_x.task;

import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;

import java.util.EnumMap;
import java.util.EnumSet;
import java.util.Map;
import java.util.Set;

/**
 * The only allowed task-state graph. Any state change must go through this class.
 */
public final class TaskStateMachine {

    private static final Map<TaskState, Set<TaskState>> ALLOWED = new EnumMap<>(TaskState.class);

    static {
        ALLOWED.put(TaskState.CREATED, EnumSet.of(TaskState.PLANNING));
        ALLOWED.put(TaskState.PLANNING, EnumSet.of(
                TaskState.RUNNING,
                // BYOK/凭据缺失可能在规划阶段就被发现（worker 第一个 tick 之前），
                // 此时必须允许请用户介入，否则任务只能卡在 planning（DEF-01 的同源缺口）。
                TaskState.WAITING_USER,
                // 仅登录测试：任务创建后可直接进入等待人工登录
                TaskState.WAITING_LOGIN,
                TaskState.FINALIZING,
                TaskState.FAILED
        ));
        ALLOWED.put(TaskState.RUNNING, EnumSet.of(
                TaskState.WAITING_USER,
                TaskState.WAITING_CAPTCHA,
                TaskState.WAITING_CREDENTIAL,
                TaskState.WAITING_APPROVAL,
                TaskState.WAITING_LOGIN,
                TaskState.BLOCKED_BIOMETRIC,
                TaskState.FINALIZING
        ));
        ALLOWED.put(TaskState.WAITING_USER, EnumSet.of(TaskState.RUNNING, TaskState.FINALIZING));
        ALLOWED.put(TaskState.WAITING_CAPTCHA, EnumSet.of(
                TaskState.RUNNING,
                TaskState.FINALIZING,
                TaskState.BLOCKED_BIOMETRIC
        ));
        ALLOWED.put(TaskState.WAITING_CREDENTIAL, EnumSet.of(
                TaskState.RUNNING,
                TaskState.FINALIZING,
                TaskState.BLOCKED_BIOMETRIC
        ));
        ALLOWED.put(TaskState.WAITING_APPROVAL, EnumSet.of(TaskState.RUNNING, TaskState.FINALIZING));
        ALLOWED.put(TaskState.WAITING_LOGIN, EnumSet.of(
                TaskState.RUNNING,
                TaskState.FINALIZING,
                TaskState.BLOCKED_BIOMETRIC,
                // 图形验证码错误：从 waiting_login 细化到 waiting_captcha
                TaskState.WAITING_CAPTCHA
        ));
        // 刷脸等场景：人工切换浏览器/完成人脸验证后回到 running
        ALLOWED.put(TaskState.BLOCKED_BIOMETRIC, EnumSet.of(TaskState.RUNNING, TaskState.FINALIZING));
        ALLOWED.put(TaskState.FINALIZING, EnumSet.of(
                TaskState.DONE,
                TaskState.STOPPED,
                TaskState.FAILED
        ));
        ALLOWED.put(TaskState.DONE, EnumSet.noneOf(TaskState.class));
        ALLOWED.put(TaskState.STOPPED, EnumSet.noneOf(TaskState.class));
        ALLOWED.put(TaskState.FAILED, EnumSet.noneOf(TaskState.class));
    }

    private TaskStateMachine() {
    }

    public static boolean canTransition(TaskState from, TaskState to) {
        if (from == null || to == null) {
            return false;
        }
        return ALLOWED.getOrDefault(from, Set.of()).contains(to);
    }

    public static void assertTransition(TaskState from, TaskState to) {
        if (!canTransition(from, to)) {
            throw new BusinessException(
                    ErrorCode.TASK_INVALID_TRANSITION,
                    "非法任务状态转换: " + from.value() + " -> " + to.value()
            );
        }
    }

    public static Set<TaskState> nextStates(TaskState from) {
        return Set.copyOf(ALLOWED.getOrDefault(from, Set.of()));
    }
}
