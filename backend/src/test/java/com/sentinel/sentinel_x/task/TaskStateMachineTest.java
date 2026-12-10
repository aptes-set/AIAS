package com.sentinel.sentinel_x.task;

import com.sentinel.sentinel_x.common.BusinessException;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertDoesNotThrow;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

class TaskStateMachineTest {

    @Test
    void createdCanOnlyPlan() {
        assertTrue(TaskStateMachine.canTransition(TaskState.CREATED, TaskState.PLANNING));
        assertFalse(TaskStateMachine.canTransition(TaskState.CREATED, TaskState.RUNNING));
        assertFalse(TaskStateMachine.canTransition(TaskState.CREATED, TaskState.DONE));
    }

    @Test
    void planningCanAskTheUserForCredentials() {
        // BYOK（DEF-01 / N-18）：缺 key 可能在规划阶段就被发现，必须能请用户介入，
        // 否则 fresh 栈上的任务只能停在 planning（L5 的 BYOK-01 就是这么红的）。
        assertTrue(TaskStateMachine.canTransition(TaskState.PLANNING, TaskState.WAITING_USER));
        assertTrue(TaskStateMachine.canTransition(TaskState.WAITING_USER, TaskState.RUNNING));
        // 但不能从 planning 直接跳到终态或别的等待态
        assertFalse(TaskStateMachine.canTransition(TaskState.PLANNING, TaskState.WAITING_CAPTCHA));
        assertFalse(TaskStateMachine.canTransition(TaskState.PLANNING, TaskState.DONE));
    }

    @Test
    void runningCanWaitOrFinalize() {
        assertTrue(TaskStateMachine.canTransition(TaskState.RUNNING, TaskState.WAITING_CAPTCHA));
        assertTrue(TaskStateMachine.canTransition(TaskState.RUNNING, TaskState.WAITING_CREDENTIAL));
        assertTrue(TaskStateMachine.canTransition(TaskState.RUNNING, TaskState.FINALIZING));
        assertFalse(TaskStateMachine.canTransition(TaskState.RUNNING, TaskState.DONE));
    }

    @Test
    void runningCanEnterWaitingLoginOrBlockedBiometric() {
        assertTrue(TaskStateMachine.canTransition(TaskState.RUNNING, TaskState.WAITING_LOGIN));
        assertTrue(TaskStateMachine.canTransition(TaskState.RUNNING, TaskState.BLOCKED_BIOMETRIC));
        assertTrue(TaskStateMachine.canTransition(TaskState.WAITING_LOGIN, TaskState.RUNNING));
        assertTrue(TaskStateMachine.canTransition(TaskState.BLOCKED_BIOMETRIC, TaskState.RUNNING));
        assertTrue(TaskStateMachine.canTransition(TaskState.WAITING_LOGIN, TaskState.FINALIZING));
        assertTrue(TaskStateMachine.canTransition(TaskState.WAITING_LOGIN, TaskState.WAITING_CAPTCHA));
        assertFalse(TaskStateMachine.canTransition(TaskState.BLOCKED_BIOMETRIC, TaskState.DONE));
        assertTrue(TaskState.WAITING_LOGIN.waiting());
        assertTrue(TaskState.BLOCKED_BIOMETRIC.waiting());
        assertFalse(TaskState.WAITING_LOGIN.terminal());
    }

    @Test
    void waitingCanResumeOrFinalize() {
        assertTrue(TaskStateMachine.canTransition(TaskState.WAITING_CAPTCHA, TaskState.RUNNING));
        assertTrue(TaskStateMachine.canTransition(TaskState.WAITING_CREDENTIAL, TaskState.RUNNING));
        assertTrue(TaskStateMachine.canTransition(TaskState.WAITING_CAPTCHA, TaskState.FINALIZING));
        assertFalse(TaskStateMachine.canTransition(TaskState.WAITING_CAPTCHA, TaskState.DONE));
    }

    @Test
    void finalizingCanTerminateOnly() {
        assertTrue(TaskStateMachine.canTransition(TaskState.FINALIZING, TaskState.DONE));
        assertTrue(TaskStateMachine.canTransition(TaskState.FINALIZING, TaskState.STOPPED));
        assertTrue(TaskStateMachine.canTransition(TaskState.FINALIZING, TaskState.FAILED));
        assertFalse(TaskStateMachine.canTransition(TaskState.FINALIZING, TaskState.RUNNING));
    }

    @Test
    void illegalTransitionThrowsBusinessException() {
        assertThrows(BusinessException.class,
                () -> TaskStateMachine.assertTransition(TaskState.RUNNING, TaskState.DONE));
        assertDoesNotThrow(
                () -> TaskStateMachine.assertTransition(TaskState.RUNNING, TaskState.FINALIZING));
    }

    @Test
    void terminalStatesAreTerminal() {
        assertTrue(TaskState.DONE.terminal());
        assertTrue(TaskState.STOPPED.terminal());
        assertTrue(TaskState.FAILED.terminal());
        assertFalse(TaskState.FINALIZING.terminal());
        assertFalse(TaskState.RUNNING.terminal());
    }
}
