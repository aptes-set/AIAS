package com.sentinel.sentinel_x.service;

import com.sentinel.sentinel_x.common.ContractException;
import com.sentinel.sentinel_x.task.ReportPdfClient;
import com.sentinel.sentinel_x.utils.HtmlPdfConverter;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Service;

/**
 * B5 / N-14：任务报告 PDF 渲染，AI 不可用时**降级**而不是 503。
 *
 * <p>原行为：{@link ReportPdfClient} 调 AI 中台的 WeasyPrint，AI 停机/超时/非 2xx 时抛
 * {@code PDF_UNAVAILABLE}（HTTP 503），用户点"导出 PDF"直接失败。</p>
 *
 * <p>现行为：AI 失败 → 用后端已有的 {@link HtmlPdfConverter}（Flying Saucer + Noto CJK 字体）
 * 把 markdown 渲染成简版 HTML 再出 PDF，结果标注 {@code degraded=true}，
 * 由调用方写进响应头 {@code X-Aias-Pdf-Mode: degraded} 与页面提示。
 * AI 恢复后自动回到原路径（{@code degraded=false}）。</p>
 *
 * <p>不做：不静默返回空 PDF；降级渲染也失败时仍然 503 {@code PDF_UNAVAILABLE}。</p>
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class ReportPdfRenderer {

    private final ReportPdfClient reportPdfClient;

    /** 渲染结果：bytes + 是否走了降级路径。 */
    public record RenderedPdf(byte[] bytes, boolean degraded) {
    }

    public RenderedPdf render(String taskId, String title, String markdown) {
        try {
            return new RenderedPdf(reportPdfClient.render(taskId, title, markdown), false);
        } catch (ContractException e) {
            log.warn("AI PDF 渲染不可用，降级为后端本地渲染 taskId={} code={} msg={}",
                    taskId, e.getCode(), e.getMessage());
        } catch (RuntimeException e) {
            log.warn("AI PDF 渲染异常，降级为后端本地渲染 taskId={}: {}", taskId, e.toString());
        }
        try {
            return new RenderedPdf(HtmlPdfConverter.convertToPdf(toHtml(title, markdown)), true);
        } catch (RuntimeException e) {
            throw ContractException.pdfUnavailable("PDF 渲染不可用，本地降级渲染也失败: " + e.getMessage());
        }
    }

    /**
     * markdown → 简版 HTML。
     *
     * <p>刻意只做"可打印"而不是"完整 markdown 渲染"：降级路径的定位是**别让用户拿不到文件**，
     * 排版保真度让位给稳定性（正文按 pre 保留换行与缩进，标题单独一行）。</p>
     */
    public String toHtml(String title, String markdown) {
        String safeTitle = escape(title == null || title.isBlank() ? "渗透测试报告" : title);
        String safeBody = escape(markdown == null ? "" : markdown);
        return """
                <!DOCTYPE html>
                <html lang="zh-CN"><head><meta charset="utf-8"/>
                <style>
                  body { font-size: 11pt; line-height: 1.65; padding: 8px 4px; color: #1d1d1f; }
                  h1 { font-size: 17pt; margin: 0 0 4px; }
                  .degraded { color: #8a5a00; font-size: 9.5pt; margin: 0 0 14px; }
                  pre { white-space: pre-wrap; word-wrap: break-word; font-size: 10.5pt;
                        font-family: inherit; margin: 0; }
                </style></head>
                <body>
                  <h1>%s</h1>
                  <p class="degraded">（降级渲染：AI 渲染服务不可用，本文件由后端本地渲染生成，版式简化）</p>
                  <pre>%s</pre>
                </body></html>
                """.formatted(safeTitle, safeBody);
    }

    private String escape(String value) {
        return value.replace("&", "&amp;")
                .replace("<", "&lt;")
                .replace(">", "&gt;")
                .replace("\"", "&quot;");
    }
}
