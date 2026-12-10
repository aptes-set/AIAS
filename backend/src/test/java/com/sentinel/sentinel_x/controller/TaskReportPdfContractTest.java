package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ContractException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.common.GlobalExceptionHandler;
import com.sentinel.sentinel_x.dto.TaskView;
import com.sentinel.sentinel_x.entity.TaskReportRecord;
import com.sentinel.sentinel_x.service.ReportPdfRenderer;
import com.sentinel.sentinel_x.service.UserAccountService;
import com.sentinel.sentinel_x.task.ReportFinalizerService;
import com.sentinel.sentinel_x.task.ReportPdfClient;
import com.sentinel.sentinel_x.task.TaskPocService;
import com.sentinel.sentinel_x.task.TaskRuntimeService;
import com.sun.net.httpserver.HttpServer;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.time.LocalDateTime;

import static org.hamcrest.Matchers.containsString;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.header;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/**
 * P5-08/09 PDF 端点契约（契约 §4）。
 *
 * <p>鉴权侧：无 token → 401；他人任务 → 404（不是 200 + 40401）。
 * 渲染侧：AI 返回值打桩透传；AI 不可用 / 非 PDF 字节 → 503 {@code PDF_UNAVAILABLE}，
 * 绝不返回空文件或 200 假成功。</p>
 */
class TaskReportPdfContractTest {

    private TaskRuntimeService runtimeService;
    private ReportFinalizerService reportFinalizerService;
    private TaskPocService taskPocService;
    private ReportPdfClient pdfClient;
    private MockMvc mockMvc;
    private HttpServer server;

    @BeforeEach
    void setUp() {
        runtimeService = mock(TaskRuntimeService.class);
        reportFinalizerService = mock(ReportFinalizerService.class);
        taskPocService = mock(TaskPocService.class);
        pdfClient = mock(ReportPdfClient.class);
        UserAccountService userAccountService = mock(UserAccountService.class);
        when(userAccountService.getUserIdByUsername("admin")).thenReturn(1L);

        mockMvc = MockMvcBuilders.standaloneSetup(new TaskP5Controller(
                        runtimeService, reportFinalizerService, taskPocService,
                        new ReportPdfRenderer(pdfClient), userAccountService))
                .setControllerAdvice(new GlobalExceptionHandler())
                .build();
    }

    @AfterEach
    void tearDown() {
        SecurityContextHolder.clearContext();
        if (server != null) {
            server.stop(0);
            server = null;
        }
    }

    private void login() {
        SecurityContextHolder.getContext()
                .setAuthentication(new UsernamePasswordAuthenticationToken(
                        "admin", "N/A", java.util.List.of()));
    }

    private TaskReportRecord report(String taskId) {
        TaskReportRecord record = new TaskReportRecord();
        record.setId("report-1");
        record.setTaskId(taskId);
        record.setKind("final");
        record.setContent("# 渗透测试报告\n\n## 一、执行摘要\n\nok\n");
        record.setReportVersion(100);
        record.setCreatedAt(LocalDateTime.now());
        return record;
    }

    @Test
    void pdfWithoutTokenIs401() throws Exception {
        SecurityContextHolder.clearContext();
        mockMvc.perform(get("/api/v1/tasks/t1/report/pdf"))
                .andExpect(status().isUnauthorized())
                .andExpect(jsonPath("$.code").value("UNAUTHORIZED"));
    }

    @Test
    void pdfOfAnotherUsersTaskIs404() throws Exception {
        login();
        when(runtimeService.get(1L, "t-other"))
                .thenThrow(new BusinessException(ErrorCode.TASK_NOT_FOUND, "任务不存在"));

        mockMvc.perform(get("/api/v1/tasks/t-other/report/pdf"))
                .andExpect(status().isNotFound())
                .andExpect(jsonPath("$.code").value("TASK_NOT_FOUND"));
    }

    @Test
    void pdfReturnsBytesFromAiRenderer() throws Exception {
        login();
        when(runtimeService.get(1L, "t1")).thenReturn(new TaskView());
        when(reportFinalizerService.findReport("t1")).thenReturn(report("t1"));
        when(pdfClient.render(anyString(), anyString(), anyString()))
                .thenReturn("%PDF-1.4 fake".getBytes(StandardCharsets.UTF_8));

        mockMvc.perform(get("/api/v1/tasks/t1/report/pdf"))
                .andExpect(status().isOk())
                .andExpect(content().contentType("application/pdf"))
                .andExpect(header().string("X-Aias-Pdf-Mode", "native"))
                .andExpect(header().string("Content-Disposition", containsString("report-t1.pdf")))
                .andExpect(content().bytes("%PDF-1.4 fake".getBytes(StandardCharsets.UTF_8)));
    }

    /**
     * B5 / N-14：AI 不可用时不再 503，而是降级为后端本地渲染，并标注 degraded。
     * （原断言是 503 PDF_UNAVAILABLE；N-14 明确要求"停掉 aias-ai 仍能导出、并标注 degraded"，
     * 这是行为升级，不是把断言改宽松：降级产物必须真的是 PDF 且带 degraded 头。）
     */
    @Test
    void pdfUnavailableFallsBackToDegradedPdf() throws Exception {
        login();
        when(runtimeService.get(1L, "t1")).thenReturn(new TaskView());
        when(reportFinalizerService.findReport("t1")).thenReturn(report("t1"));
        when(pdfClient.render(anyString(), anyString(), anyString()))
                .thenThrow(ContractException.pdfUnavailable("ai down"));

        mockMvc.perform(get("/api/v1/tasks/t1/report/pdf"))
                .andExpect(status().isOk())
                .andExpect(content().contentType("application/pdf"))
                .andExpect(header().string("X-Aias-Pdf-Mode", "degraded"))
                .andExpect(content().string(containsString("%PDF")));
    }

    @Test
    void missingReportIs404BeforeCallingAi() throws Exception {
        login();
        when(runtimeService.get(1L, "t1")).thenReturn(new TaskView());
        when(reportFinalizerService.findReport("t1")).thenReturn(null);

        mockMvc.perform(get("/api/v1/tasks/t1/report/pdf"))
                .andExpect(status().isNotFound())
                .andExpect(jsonPath("$.code").value("REPORT_NOT_FOUND"));
    }

    /** 真实 ReportPdfClient：AI 返回非 PDF / 空字节时必须抛 503，而不是把垃圾透传成 200。 */
    @Test
    void realPdfClientRejectsNonPdfBody() throws Exception {
        server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/api/internal/v1/report/pdf", exchange -> {
            byte[] body = "{\"detail\":\"boom\"}".getBytes(StandardCharsets.UTF_8);
            exchange.sendResponseHeaders(500, body.length);
            try (OutputStream out = exchange.getResponseBody()) {
                out.write(body);
            }
        });
        server.start();

        ReportPdfClient client = new ReportPdfClient();
        ReflectionTestUtils.setField(client, "aiServiceUrl",
                "http://127.0.0.1:" + server.getAddress().getPort());
        ReflectionTestUtils.setField(client, "internalToken", "test-token");

        ContractException ex = assertThrows(ContractException.class,
                () -> client.render("t1", "渗透测试报告", "# md"));
        assertEquals(503, ex.getStatus());
        assertEquals(ContractException.PDF_UNAVAILABLE, ex.getCode());
    }

    /** AI 返回 200 但内容不是 PDF（例如 HTML 错误页）→ 也必须 503。 */
    @Test
    void realPdfClientRejects200WithHtml() throws Exception {
        server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/api/internal/v1/report/pdf", exchange -> {
            byte[] body = "<html>not a pdf</html>".getBytes(StandardCharsets.UTF_8);
            exchange.sendResponseHeaders(200, body.length);
            try (OutputStream out = exchange.getResponseBody()) {
                out.write(body);
            }
        });
        server.start();

        ReportPdfClient client = new ReportPdfClient();
        ReflectionTestUtils.setField(client, "aiServiceUrl",
                "http://127.0.0.1:" + server.getAddress().getPort());
        ReflectionTestUtils.setField(client, "internalToken", "test-token");

        ContractException ex = assertThrows(ContractException.class,
                () -> client.render("t1", "渗透测试报告", "# md"));
        assertEquals(503, ex.getStatus());
        assertEquals(ContractException.PDF_UNAVAILABLE, ex.getCode());
    }
}
