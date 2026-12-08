package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.common.GlobalExceptionHandler;
import com.sentinel.sentinel_x.common.Result;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.MvcResult;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/**
 * P0-2 契约测试：不存在的路径必须是 HTTP 404 + code 40400，方法不支持必须是 405 + code 40500。
 *
 * <p>回归背景：已下线的旧控制面（{@code /api/ai/orchestrator/**}、{@code /api/ai/pentest/**}、
 * {@code /api/v1/agent/**}）之前会落到 {@code @ExceptionHandler(Exception.class)}，
 * 返回 HTTP 200 + {@code code=50000}，导致前端/监控无法区分“接口已删除”和“服务故障”。</p>
 */
class NotFoundContractTest {

    private MockMvc mockMvc;

    @BeforeEach
    void setUp() {
        mockMvc = MockMvcBuilders.standaloneSetup(new ProbeController())
                .setControllerAdvice(new GlobalExceptionHandler())
                .build();
    }

    @Test
    void deletedOrchestratorApiReturns404() throws Exception {
        assertNotFound("/api/ai/orchestrator/start");
    }

    @Test
    void deletedPentestApiReturns404() throws Exception {
        assertNotFound("/api/ai/pentest/start");
    }

    @Test
    void deletedAgentApiReturns404() throws Exception {
        assertNotFound("/api/v1/agent/users/1/pentest/start");
    }

    @Test
    void unknownPathReturns404WithPathDetail() throws Exception {
        mockMvc.perform(get("/api/v1/definitely-missing"))
                .andExpect(status().isNotFound())
                .andExpect(jsonPath("$.code").value(ErrorCode.API_NOT_FOUND))
                .andExpect(jsonPath("$.details.path").value("/api/v1/definitely-missing"))
                .andExpect(jsonPath("$.trace_id").isNotEmpty())
                .andExpect(jsonPath("$.data").doesNotExist());
    }

    @Test
    void existingPathWithWrongMethodReturns405() throws Exception {
        mockMvc.perform(post("/api/v1/probe"))
                .andExpect(status().isMethodNotAllowed())
                .andExpect(jsonPath("$.code").value(ErrorCode.METHOD_NOT_ALLOWED))
                .andExpect(jsonPath("$.trace_id").isNotEmpty());
    }

    private void assertNotFound(String path) throws Exception {
        MvcResult result = mockMvc.perform(get(path))
                .andExpect(status().isNotFound())
                .andExpect(jsonPath("$.code").value(ErrorCode.API_NOT_FOUND))
                .andReturn();
        String body = result.getResponse().getContentAsString();
        assertTrue(body.contains("\"code\":40400"), "响应体应带 code=40400，实际: " + body);
        assertTrue(body.contains(path), "响应体应回显路径，实际: " + body);
        assertEquals(404, result.getResponse().getStatus());
    }

    /** 只用于验证“路径存在但方法不支持”，不参与产品路由。 */
    @RestController
    static class ProbeController {

        @GetMapping("/api/v1/probe")
        Result<String> probe() {
            return Result.success("ok");
        }
    }
}
