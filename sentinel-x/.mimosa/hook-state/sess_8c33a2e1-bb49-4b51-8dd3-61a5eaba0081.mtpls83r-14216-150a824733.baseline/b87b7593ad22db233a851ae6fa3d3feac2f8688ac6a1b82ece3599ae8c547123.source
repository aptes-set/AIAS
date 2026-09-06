package com.sentinel.sentinel_x.controller;

import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.dto.ScanTaskCreateDTO;
import com.sentinel.sentinel_x.entity.ScanTask;
import com.sentinel.sentinel_x.service.ScanTaskService;
import com.sentinel.sentinel_x.service.UserAccountService;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.http.MediaType;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.doThrow;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.delete;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/**
 * ScanTaskController CRUD 主流程单元测试（MockMvc standalone + Mockito）。
 */
class ScanTaskControllerTest {

    private ScanTaskService scanTaskService;
    private UserAccountService userAccountService;
    private MockMvc mockMvc;

    @BeforeEach
    void setUp() {
        scanTaskService = mock(ScanTaskService.class);
        userAccountService = mock(UserAccountService.class);
        when(userAccountService.getUserIdByUsername("admin")).thenReturn(1L);
        ScanTaskController controller = new ScanTaskController(scanTaskService, userAccountService);
        mockMvc = MockMvcBuilders.standaloneSetup(controller)
                .setControllerAdvice(new com.sentinel.sentinel_x.common.GlobalExceptionHandler())
                .build();
        SecurityContextHolder.getContext()
                .setAuthentication(new UsernamePasswordAuthenticationToken("admin", "N/A"));
    }

    @AfterEach
    void tearDown() {
        SecurityContextHolder.clearContext();
    }

    private ScanTask sampleTask(Long id, String status) {
        ScanTask task = new ScanTask();
        task.setId(id);
        task.setTaskName("端口扫描-192.168.1.1");
        task.setTarget("192.168.1.1");
        task.setScanType("port_scan");
        task.setStatus(status);
        task.setUserId(1L);
        return task;
    }

    @Test
    void createTaskShouldReturnTaskId() throws Exception {
        when(scanTaskService.createTask(any(ScanTaskCreateDTO.class), eq(1L))).thenReturn(66L);

        mockMvc.perform(post("/api/scan-tasks")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("""
                                {"taskName":"端口扫描-192.168.1.1","target":"192.168.1.1","scanType":"port_scan","options":{"ports":"common"}}
                                """))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(200))
                .andExpect(jsonPath("$.data").value(66));

        ArgumentCaptor<ScanTaskCreateDTO> captor = ArgumentCaptor.forClass(ScanTaskCreateDTO.class);
        verify(scanTaskService).createTask(captor.capture(), eq(1L));
        assertThat(captor.getValue().getScanType()).isEqualTo("port_scan");
        assertThat(captor.getValue().getOptions()).containsEntry("ports", "common");
    }

    @Test
    void listShouldReturnPagedTasks() throws Exception {
        Page<ScanTask> page = new Page<>(1, 10);
        page.setRecords(List.of(sampleTask(66L, "RUNNING")));
        page.setTotal(1);
        when(scanTaskService.getTaskPage(any(), eq(1L))).thenReturn(page);

        mockMvc.perform(get("/api/scan-tasks"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(200))
                .andExpect(jsonPath("$.data.records[0].status").value("RUNNING"));
    }

    @Test
    void detailShouldReturnTask() throws Exception {
        when(scanTaskService.getTaskDetail(66L, 1L)).thenReturn(sampleTask(66L, "FINISHED"));

        mockMvc.perform(get("/api/scan-tasks/66"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.taskName").value("端口扫描-192.168.1.1"));
    }

    @Test
    void deleteTaskShouldDelegateToService() throws Exception {
        mockMvc.perform(delete("/api/scan-tasks/66"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(200));

        verify(scanTaskService).deleteTask(eq(66L), eq(1L));
    }

    @Test
    void stopTaskShouldDelegateToService() throws Exception {
        mockMvc.perform(post("/api/scan-tasks/66/stop"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data").value("任务已停止"));

        verify(scanTaskService).stopTask(eq(66L), eq(1L));
    }

    @Test
    void detailOfOtherUsersTaskShouldReturnError() throws Exception {
        when(scanTaskService.getTaskDetail(66L, 1L))
                .thenThrow(new BusinessException(ErrorCode.NO_PERMISSION, "任务不存在或无权限操作"));

        mockMvc.perform(get("/api/scan-tasks/66"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(30001));
    }
}
