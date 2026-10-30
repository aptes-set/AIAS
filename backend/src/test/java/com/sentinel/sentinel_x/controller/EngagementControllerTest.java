package com.sentinel.sentinel_x.controller;

import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.sentinel.sentinel_x.common.GlobalExceptionHandler;
import com.sentinel.sentinel_x.dto.EngagementDTO;
import com.sentinel.sentinel_x.entity.Engagement;
import com.sentinel.sentinel_x.service.EngagementService;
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
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.put;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/**
 * EngagementController（P1 交战 API）单元测试。
 */
class EngagementControllerTest {

    private EngagementService engagementService;
    private UserAccountService userAccountService;
    private MockMvc mockMvc;

    @BeforeEach
    void setUp() {
        engagementService = mock(EngagementService.class);
        userAccountService = mock(UserAccountService.class);
        when(userAccountService.getUserIdByUsername("admin")).thenReturn(1L);
        EngagementController controller = new EngagementController(engagementService, userAccountService);
        mockMvc = MockMvcBuilders.standaloneSetup(controller)
                .setControllerAdvice(new GlobalExceptionHandler())
                .build();
        SecurityContextHolder.getContext().setAuthentication(
                new UsernamePasswordAuthenticationToken("admin", "N/A", List.of()));
    }

    @AfterEach
    void tearDown() {
        SecurityContextHolder.clearContext();
    }

    private Engagement sample(Long id, String status) {
        Engagement e = new Engagement();
        e.setId(id);
        e.setUserId(1L);
        e.setName("acme-Q4");
        e.setStatus(status);
        e.setRiskProfile("standard");
        return e;
    }

    @Test
    void pageShouldReturnEngagements() throws Exception {
        Page<Engagement> page = new Page<>(1, 10);
        page.setRecords(List.of(sample(1L, "active")));
        page.setTotal(1);
        when(engagementService.page(eq(1L), eq(1), eq(10), any())).thenReturn(page);

        mockMvc.perform(get("/api/engagements").param("pageNum", "1").param("pageSize", "10"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(200))
                .andExpect(jsonPath("$.data.total").value(1))
                .andExpect(jsonPath("$.data.records[0].name").value("acme-Q4"));
    }

    @Test
    void createShouldPassThroughToServiceWithCurrentUser() throws Exception {
        when(engagementService.create(any(), eq(1L))).thenReturn(sample(9L, "draft"));

        String body = "{\"name\":\"acme-Q4\",\"authorizationRef\":\"AUTH-1\","
                + "\"targets\":[{\"type\":\"url\",\"value\":\"https://app.test\"}]}";

        mockMvc.perform(post("/api/engagements")
                        .contentType(MediaType.APPLICATION_JSON).content(body))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(200))
                .andExpect(jsonPath("$.data.id").value(9));

        ArgumentCaptor<EngagementDTO> captor = ArgumentCaptor.forClass(EngagementDTO.class);
        verify(engagementService).create(captor.capture(), eq(1L));
        assertThat(captor.getValue().getName()).isEqualTo("acme-Q4");
        assertThat(captor.getValue().getTargets()).hasSize(1);
    }

    @Test
    void createWithoutNameShouldFail() throws Exception {
        mockMvc.perform(post("/api/engagements")
                        .contentType(MediaType.APPLICATION_JSON).content("{\"name\":\"\"}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(40002));

        verify(engagementService, never()).create(any(), any());
    }

    @Test
    void updateShouldPassThrough() throws Exception {
        when(engagementService.update(any(), eq(1L))).thenReturn(sample(2L, "active"));

        mockMvc.perform(put("/api/engagements")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"id\":2,\"name\":\"acme-Q4\",\"status\":\"active\"}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.status").value("active"));
    }

    @Test
    void closeShouldReturnClosedEngagement() throws Exception {
        when(engagementService.close(eq(3L), eq(1L))).thenReturn(sample(3L, "closed"));

        mockMvc.perform(post("/api/engagements/3/close"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.status").value("closed"));
    }

    @Test
    void getShouldReturnEngagement() throws Exception {
        when(engagementService.get(eq(4L), eq(1L))).thenReturn(sample(4L, "active"));

        mockMvc.perform(get("/api/engagements/4"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.id").value(4));
    }
}
