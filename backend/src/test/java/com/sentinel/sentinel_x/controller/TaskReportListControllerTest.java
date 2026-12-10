package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.common.GlobalExceptionHandler;
import com.sentinel.sentinel_x.dto.TaskReportFeedItem;
import com.sentinel.sentinel_x.mapper.TaskReportRecordMapper;
import com.sentinel.sentinel_x.service.ReportPdfRenderer;
import com.sentinel.sentinel_x.service.UserAccountService;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

import java.time.LocalDateTime;
import java.util.List;

import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/**
 * B1：{@code GET /api/v1/task-reports} 列表契约。
 *
 * <p>两条验收 A1-3：本人可见（分页正确）/ 他人为空（返回空 items，不是 403）。</p>
 */
class TaskReportListControllerTest {

    private TaskReportRecordMapper mapper;
    private UserAccountService userAccountService;
    private MockMvc mockMvc;

    @BeforeEach
    void setUp() {
        mapper = mock(TaskReportRecordMapper.class);
        userAccountService = mock(UserAccountService.class);
        ReportPdfRenderer renderer = mock(ReportPdfRenderer.class);
        when(userAccountService.getUserIdByUsername("alice")).thenReturn(7L);
        mockMvc = MockMvcBuilders.standaloneSetup(
                        new TaskReportListController(mapper, userAccountService, renderer))
                .setControllerAdvice(new GlobalExceptionHandler())
                .build();
        SecurityContextHolder.getContext().setAuthentication(
                new UsernamePasswordAuthenticationToken("alice", "N/A", List.of()));
    }

    @AfterEach
    void tearDown() {
        SecurityContextHolder.clearContext();
    }

    private TaskReportFeedItem item(String id, String taskId) {
        TaskReportFeedItem row = new TaskReportFeedItem();
        row.setReportId(id);
        row.setTaskId(taskId);
        row.setKind("final");
        row.setCreatedAt(LocalDateTime.now());
        row.setTargetUrl("http://lab.local");
        return row;
    }

    @Test
    void ownReportsAreListedWithPaging() throws Exception {
        when(mapper.countFeed(7L, null)).thenReturn(2L);
        when(mapper.selectFeed(7L, null, 0, 5))
                .thenReturn(List.of(item("r1", "t1"), item("r2", "t2")));

        mockMvc.perform(get("/api/v1/task-reports").param("page", "1").param("size", "5"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(200))
                .andExpect(jsonPath("$.data.items").isArray())
                .andExpect(jsonPath("$.data.items.length()").value(2))
                .andExpect(jsonPath("$.data.items[0].reportId").value("r1"))
                .andExpect(jsonPath("$.data.items[0].taskId").value("t1"))
                .andExpect(jsonPath("$.data.items[0].title").value("final · http://lab.local"))
                .andExpect(jsonPath("$.data.total").value(2))
                .andExpect(jsonPath("$.data.page").value(1))
                .andExpect(jsonPath("$.data.size").value(5));
    }

    @Test
    void otherUsersReportsReturnEmptyItemsNot403() throws Exception {
        // SQL 侧按 user_id 过滤，跨用户时 countFeed 就是 0；这里断言控制器不会再去查明细，
        // 也不会返回 403（403 会让调用方知道"存在但不可见"，等于可枚举）。
        when(mapper.countFeed(7L, null)).thenReturn(0L);

        mockMvc.perform(get("/api/v1/task-reports").param("page", "1").param("size", "20"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(200))
                .andExpect(jsonPath("$.data.items.length()").value(0))
                .andExpect(jsonPath("$.data.total").value(0));

        verify(mapper, never()).selectFeed(any(), any(), anyInt(), anyInt());
    }

    @Test
    void contentOfForeignReportIs404() throws Exception {
        when(mapper.selectOwned(anyString(), any())).thenReturn(null);

        mockMvc.perform(get("/api/v1/task-reports/r-foreign/content"))
                .andExpect(status().isNotFound())
                .andExpect(jsonPath("$.code").value("REPORT_NOT_FOUND"));
    }
}
