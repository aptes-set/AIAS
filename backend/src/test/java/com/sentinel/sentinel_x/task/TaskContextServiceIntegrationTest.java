package com.sentinel.sentinel_x.task;

import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.dto.TaskCreateRequest;
import com.sentinel.sentinel_x.dto.TaskView;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.transaction.annotation.Transactional;

import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * P4.5 验收：任务运行时状态（预算计数 + 上下文投影）必须落库、可读回、可继续。
 *
 * <p>这是“打了一半接着跑”的基础：worker 的步数/秒数/token 与投影摘要都在这里，
 * 进程重启不会丢。</p>
 */
@SpringBootTest
@Transactional
class TaskContextServiceIntegrationTest {

    @Autowired
    private TaskRuntimeService taskRuntimeService;

    @Autowired
    private TaskContextService taskContextService;

    private TaskView newTask(String target) {
        TaskCreateRequest request = new TaskCreateRequest();
        request.setTarget(target);
        return taskRuntimeService.create(1L, request);
    }

    @Test
    void getOrInitStartsFromZero() {
        TaskView task = newTask("https://ctx-fresh.example");
        Map<String, Object> state = taskContextService.getOrInit(task.getTaskId(), Map.of("note", "init"));
        assertEquals(0, state.get("steps"));
        assertEquals(0, state.get("seconds_spent"));
        assertEquals(0L, state.get("tokens_spent"));
        assertNotNull(state.get("context"));
    }

    @Test
    void saveAndReadBackCountersAndProjection() {
        TaskView task = newTask("https://ctx-save.example");
        taskContextService.getOrInit(task.getTaskId(), Map.of());

        taskContextService.save(task.getTaskId(),
                Map.of("target_summary", Map.of("tech", "nginx"), "open_experiments", 2),
                7, 42, 1234L);

        Map<String, Object> state = taskContextService.get(task.getTaskId());
        assertEquals(7, state.get("steps"));
        assertEquals(42, state.get("seconds_spent"));
        assertEquals(1234L, state.get("tokens_spent"));
        @SuppressWarnings("unchecked")
        Map<String, Object> context = (Map<String, Object>) state.get("context");
        assertEquals(2, context.get("open_experiments"));
    }

    @Test
    void extendBudgetAddsBlackChunkOnTopOfBase() {
        TaskView task = newTask("https://ctx-extend.example");
        taskContextService.getOrInit(task.getTaskId(), Map.of());

        taskContextService.extendBudget(task.getTaskId(), 400, 7200, 4_000_000L, 100, 200, 300);

        Map<String, Object> state = taskContextService.get(task.getTaskId());
        @SuppressWarnings("unchecked")
        Map<String, Object> context = (Map<String, Object>) state.get("context");
        @SuppressWarnings("unchecked")
        Map<String, Object> budget = (Map<String, Object>) context.get("budget");
        assertEquals(500, budget.get("steps_limit"));
        assertEquals(7400, budget.get("seconds_limit"));
        assertEquals(4_000_300L, ((Number) budget.get("tokens_limit")).longValue());
    }

    @Test
    void resumeByUserExtendsBudgetInsteadOfStopping() {
        TaskView task = newTask("https://ctx-resume.example");
        taskContextService.getOrInit(task.getTaskId(), Map.of());
        // 状态机只允许 running → waiting_user；先进入 running 再模拟用户暂停/继续
        taskRuntimeService.transitionExternal(task.getTaskId(), "running", "system", "test", Map.of());
        taskRuntimeService.intervene(1L, task.getTaskId(), "pause", "手工暂停");
        taskRuntimeService.intervene(1L, task.getTaskId(), "resume", "继续跑");

        Map<String, Object> state = taskContextService.get(task.getTaskId());
        @SuppressWarnings("unchecked")
        Map<String, Object> budget = (Map<String, Object>)
                ((Map<String, Object>) state.get("context")).get("budget");
        assertNotNull(budget, "resume 必须写入 budget（用户决定继续，不是系统停）");
        assertTrue(((Number) budget.get("steps_limit")).intValue() > 0);
    }

    @Test
    void countersAreClampedToZero() {
        TaskView task = newTask("https://ctx-clamp.example");
        taskContextService.save(task.getTaskId(), Map.of(), -5, -1, -100L);
        Map<String, Object> state = taskContextService.get(task.getTaskId());
        assertEquals(0, state.get("steps"));
        assertEquals(0, state.get("seconds_spent"));
        assertEquals(0L, state.get("tokens_spent"));
    }

    @Test
    void unknownTaskIsRejected() {
        BusinessException ex = assertThrows(BusinessException.class,
                () -> taskContextService.getOrInit("no-such-task", Map.of()));
        assertTrue(String.valueOf(ex.getMessage()).contains("任务不存在"), ex.getMessage());
    }
}
