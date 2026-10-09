package com.sentinel.sentinel_x.utils;

import com.lowagie.text.pdf.BaseFont;
import org.jsoup.Jsoup;
import org.jsoup.nodes.Document;
import org.xhtmlrenderer.pdf.ITextRenderer;

import java.io.ByteArrayOutputStream;
import java.io.File;

/**
 * HTML 转 PDF 工具：基于 jsoup 清洗为 XHTML，再由 Flying Saucer（OpenPDF）渲染。
 * 自动在常见系统路径中查找中文字体并注册，避免 PDF 中文乱码。
 */
public final class HtmlPdfConverter {

    private static volatile String cachedFontPath;

    private HtmlPdfConverter() {
    }

    public static byte[] convertToPdf(String html) {
        try {
            Document doc = Jsoup.parse(html);
            doc.outputSettings()
                    .syntax(Document.OutputSettings.Syntax.xml)
                    .escapeMode(org.jsoup.nodes.Entities.EscapeMode.xhtml)
                    .charset("UTF-8");

            String fontPath = resolveCjkFontPath();
            if (fontPath != null) {
                BaseFont baseFont = BaseFont.createFont(fontPath, BaseFont.IDENTITY_H, BaseFont.EMBEDDED);
                String family = new String(baseFont.getFamilyFontName()[0][0]);
                injectStyle(doc, "* { font-family: '" + family + "' !important; }\n@page { size: A4; margin: 1.8cm; }");
            } else {
                injectStyle(doc, "@page { size: A4; margin: 1.8cm; }");
            }

            ITextRenderer renderer = new ITextRenderer();
            renderer.setDocumentFromString(doc.outerHtml(), null);
            renderer.layout();
            ByteArrayOutputStream os = new ByteArrayOutputStream();
            renderer.createPDF(os);
            return os.toByteArray();
        } catch (Exception e) {
            throw new RuntimeException("PDF 生成失败: " + e.getMessage(), e);
        }
    }

    private static void injectStyle(Document doc, String css) {
        org.jsoup.nodes.Element style = doc.head().appendElement("style");
        style.text(css);
    }

    /**
     * 查找本机可用的中文字体（TTC 用 ",0" 指定第一个 face）。
     * 找到后缓存，找不到返回 null（PDF 将退化为内置字体，中文可能无法显示）。
     */
    private static String resolveCjkFontPath() {
        if (cachedFontPath != null) {
            return cachedFontPath;
        }
        String[] candidates = {
                "C:/Windows/Fonts/msyh.ttc,0",
                "C:/Windows/Fonts/simsun.ttc,0",
                "C:/Windows/Fonts/simhei.ttf",
                "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc,0",
                "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc,0",
                "/usr/share/fonts/wqy-zenhei/wqy-zenhei.ttc,0",
                "/System/Library/Fonts/PingFang.ttc,0",
                "/System/Library/Fonts/STHeiti Light.ttc,0"
        };
        for (String path : candidates) {
            String file = path.split(",")[0];
            if (new File(file).isFile()) {
                cachedFontPath = path;
                return path;
            }
        }
        return null;
    }
}
