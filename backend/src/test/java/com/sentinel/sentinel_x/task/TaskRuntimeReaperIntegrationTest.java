package com.sentinel.sentinel_x.task;

import com.baomidou.mybatisplus.core.conditions.update.UpdateWrapper;
import com.sentinel.sentinel_x.dto.TaskCreateRequest;
import com.sentinel.sentinel_x.dto.TaskView;
import com.sentinel.sentinel_x.entity.TaskRecord;
import com.sentinel.sentinel_x.mapper.TaskRecordMapper;
import com.sentinel.sentinel_x.testsupport.AiastestCleanup;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.annotation.Propagation;
import org.springframework.transaction.annotation.Transactional;

import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;

/**
 * P1-4 验收：worker 掉线后，planning/running 的新 task 必须被回收成终态并留下 incomplete 报告，
 * 而 waiting_*（等人）不能被当成超时误杀。
 *
 * <p>注意：这里必须 {@code NOT_SUPPORTED}。报告由 {@code TaskReportWriter} 以
 * REQUIRES_NEW 写入并立即提交，如果测试跑在同一个外层事务里，外层快照读不到新插入的报告行
 * （REPEATABLE READ），会误判成“报告没生成”。清理用 task_id 精确删除。</p>
 */
@SpringBootTest
@Transactional(propagation = Propagation.NOT_SUPPORTED)
class TaskRuntimeReaperIntegrationTest {

    @Autowired
    private TaskRuntimeService taskRuntimeService;

    @Autowired
    private TaskRecordMapper taskRecordMapper;

    @Autowired
    private TaskRuntimeReaperTask reaper;

    @Autowired
    private JdbcTemplate jdbcTemplate;

    private final List<String> created = new ArrayList<>();

    @AfterEach
    void cleanup() {
        for (String taskId : created) {
            AiastestCleanup.deleteTask(jdbcTemplate, taskId);
        }
        created.clear();
    }

    private TaskView createTask(String suffix) {
        TaskCreateRequest request = new TaskCreateRequest();
        request.setTarget(AiastestCleanup.testTarget(suffix));
        TaskView task = taskRuntimeService.create(1L, request);
        created.add(task.getTaskId());
        return task;
    }

    private void backdate(String taskId, String state, int minutesAgo) {
        UpdateWrapper<TaskRecord> update = new UpdateWrapper<>();
        update.eq("id", taskId)
                .set("state", state)
                .set("updated_at", LocalDateTime.now().minusMinutes(minutesAgo));
        taskRecordMapper.update(null, update);
    }

    @Test
    void staleRunningTaskIsStoppedWithIncompleteReport() {
        TaskView task = createTask("reaper-running");
        backdate(task.getTaskId(), "running", 90);

        reaper.reapStaleTasks(LocalDateTime.now());

        TaskView after = taskRuntimeService.get(1L, task.getTaskId());
        assertEquals("stopped", after.getState());
        assertEquals("incomplete", after.getReportKind());
        assertNotNull(after.getReportId());
    }

    @Test
    void stalePlanningTaskIsReapedToo() {
        TaskView task = createTask("reaper-planning");
        backdate(task.getTaskId(), "planning", 120);

        reaper.reapStaleTasks(LocalDateTime.now());

        assertEquals("stopped", taskRuntimeService.get(1L, task.getTaskId()).getState());
    }

    @Test
    void waitingStateIsNeverReaped() {
        TaskView task = createTask("reaper-waiting");
        backdate(task.getTaskId(), "waiting_login", 600);

        int reaped = reaper.reapStaleTasks(LocalDateTime.now());

        assertEquals(0, reaped, "waiting_* 是等人，不是超时");
        TaskView after = taskRuntimeService.get(1L, task.getTaskId());
        assertEquals("waiting_login", after.getState());
        assertNull(after.getReportId(), "被误杀就会生成报告，这里必须没有");
    }

    @Test
    void freshTaskIsNotReaped() {
        TaskView task = createTask("reaper-fresh");
        backdate(task.getTaskId(), "running", 1);

        assertEquals(0, reaper.reapStaleTasks(LocalDateTime.now()));
        assertEquals("running", taskRuntimeService.get(1L, task.getTaskId()).getState());
    }
}
