package com.sentinel.sentinel_x.task;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.sentinel.sentinel_x.common.ContractException;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.LinkedHashMap;
import java.util.Map;

/**
 * P5-08 后端侧 PDF 桥：把报告 markdown 交给 AI 服务（WeasyPrint）渲染，取字节透传。
 *
 * <p>契约 §4：入口 {@code POST {AI_SERVICE_URL}/api/internal/v1/report/pdf}，
 * body {@code {task_id,title,markdown}}，header {@code X-Internal-Token}。
 * AI 不可用、超时、非 2xx、空响应、非 PDF 字节一律 503 {@code PDF_UNAVAILABLE}，
 * 绝不返回空文件或 200 假成功。</p>
 *
 * <p>刻意不引入 Maven 依赖：用 JDK 17 自带的 {@link HttpClient}；
 * 也刻意不在 backend 本地渲染（避免 openhtmltopdf + 中文字体的第二套实现）。</p>
 */
@Slf4j
@Component
public class ReportPdfClient {

    private static final ObjectMapper JSON = new ObjectMapper();
    private static final String PATH = "/api/internal/v1/report/pdf";

    @Value("${ai.service.url:http://localhost:8100}")
    private String aiServiceUrl = "http://localhost:8100";

    @Value("${ai.service.internal-token:}")
    private String internalToken = "";

    @Value("${ai.service.connect-timeout-ms:3000}")
    private int connectTimeoutMs = 3000;

    @Value("${ai.service.read-timeout-ms:60000}")
    private int readTimeoutMs = 60000;

    public byte[] render(String taskId, String title, String markdown) {
        String base = aiServiceUrl == null ? "" : aiServiceUrl.trim();
        if (base.isEmpty()) {
            throw ContractException.pdfUnavailable("AI_SERVICE_URL 未配置");
        }
        if (internalToken == null || internalToken.isBlank()) {
            throw ContractException.pdfUnavailable("INTERNAL_API_TOKEN 未配置");
        }
        URI uri = URI.create(stripTrailingSlash(base) + PATH);
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("task_id", taskId);
        payload.put("title", title == null || title.isBlank() ? "渗透测试报告" : title);
        payload.put("markdown", markdown == null ? "" : markdown);

        try {
            HttpClient client = HttpClient.newBuilder()
                    .version(HttpClient.Version.HTTP_1_1)
                    .connectTimeout(Duration.ofMillis(Math.max(500, connectTimeoutMs)))
                    .build();
            HttpRequest request = HttpRequest.newBuilder(uri)
                    .timeout(Duration.ofMillis(Math.max(1000, readTimeoutMs)))
                    .header("Content-Type", "application/json;charset=UTF-8")
                    .header("X-Internal-Token", internalToken)
                    .POST(HttpRequest.BodyPublishers.ofString(
                            JSON.writeValueAsString(payload), StandardCharsets.UTF_8))
                    .build();
            HttpResponse<byte[]> response = client.send(request, HttpResponse.BodyHandlers.ofByteArray());
            int status = response.statusCode();
            byte[] body = response.body();
            if (status < 200 || status >= 300) {
                String preview = body == null ? "" : new String(body, StandardCharsets.UTF_8);
                if (preview.length() > 300) {
                    preview = preview.substring(0, 300) + "…";
                }
                log.warn("AI PDF 渲染返回非 2xx taskId={} url={} status={} body={}",
                        taskId, uri, status, preview);
                throw ContractException.pdfUnavailable("AI 渲染返回 HTTP " + status);
            }
            if (body == null || body.length == 0) {
                throw ContractException.pdfUnavailable("AI 渲染返回空字节");
            }
            if (!looksLikePdf(body)) {
                throw ContractException.pdfUnavailable("AI 渲染返回的不是 PDF（magic bytes 不匹配）");
            }
            log.info("PDF 渲染成功 taskId={} bytes={}", taskId, body.length);
            return body;
        } catch (ContractException e) {
            throw e;
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
            throw ContractException.pdfUnavailable("调用被中断");
        } catch (Exception e) {
            log.warn("PDF 渲染失败 taskId={} url={}: {}", taskId, uri, e.toString());
            throw ContractException.pdfUnavailable(e.getClass().getSimpleName() + ": " + e.getMessage());
        }
    }

    private boolean looksLikePdf(byte[] body) {
        return body.length >= 5
                && body[0] == '%' && body[1] == 'P' && body[2] == 'D' && body[3] == 'F';
    }

    private String stripTrailingSlash(String value) {
        return value.endsWith("/") ? value.substring(0, value.length() - 1) : value;
    }
}
