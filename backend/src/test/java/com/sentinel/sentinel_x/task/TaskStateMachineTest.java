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
    void planningCannotAskTheUserDirectly() {
        // 2026-12-10 反例：为了让 BYOK 在 planning 阶段也能转 waiting_user，我一度放开了
        // PLANNING→WAITING_USER，结果 TaskRuntimeP2ContractIntegrationTest 立刻变红
        // （它把"planning 只能进 running/等待登录/终结"当成契约）。
        // 正确修法在 worker：先 planning→running，再 running→waiting_user。
        assertFalse(TaskStateMachine.canTransition(TaskState.PLANNING, TaskState.WAITING_USER));
        assertTrue(TaskStateMachine.canTransition(TaskState.PLANNING, TaskState.RUNNING));
        assertTrue(TaskStateMachine.canTransition(TaskState.RUNNING, TaskState.WAITING_USER));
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
