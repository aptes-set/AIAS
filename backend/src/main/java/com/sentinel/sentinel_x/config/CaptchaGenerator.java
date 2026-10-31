package com.sentinel.sentinel_x.config;

import org.springframework.stereotype.Component;

import java.awt.Color;
import java.awt.Font;
import java.awt.Graphics2D;
import java.awt.RenderingHints;
import java.awt.image.BufferedImage;
import java.security.SecureRandom;

/**
 * P1 安全审计替代 kaptcha：无第三方依赖，SecureRandom 生成文本，Java2D 绘制 PNG。
 *
 * <p>保留原有验证码能力（4 位大写字母/数字、120x40、干扰线），移除
 * kaptcha 2.3.2 的 java.util.Random 弱点与 CVE-2018-18531 依赖。</p>
 */
@Component
public class CaptchaGenerator {

    private static final String CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ";
    private static final SecureRandom RANDOM = new SecureRandom();
    private static final int WIDTH = 120;
    private static final int HEIGHT = 40;

    public String createText() {
        StringBuilder text = new StringBuilder(4);
        for (int i = 0; i < 4; i++) {
            text.append(CHARS.charAt(RANDOM.nextInt(CHARS.length())));
        }
        return text.toString();
    }

    public BufferedImage createImage(String text) {
        BufferedImage image = new BufferedImage(WIDTH, HEIGHT, BufferedImage.TYPE_INT_RGB);
        Graphics2D g = image.createGraphics();
        try {
            g.setRenderingHint(RenderingHints.KEY_ANTIALIASING, RenderingHints.VALUE_ANTIALIAS_ON);
            g.setColor(new Color(245, 247, 250));
            g.fillRect(0, 0, WIDTH, HEIGHT);
            for (int i = 0; i < 8; i++) {
                g.setColor(new Color(RANDOM.nextInt(180), RANDOM.nextInt(180), RANDOM.nextInt(180)));
                g.drawLine(RANDOM.nextInt(WIDTH), RANDOM.nextInt(HEIGHT),
                        RANDOM.nextInt(WIDTH), RANDOM.nextInt(HEIGHT));
            }
            g.setFont(new Font(Font.SANS_SERIF, Font.BOLD, 28));
            for (int i = 0; i < text.length(); i++) {
                g.setColor(new Color(RANDOM.nextInt(120), RANDOM.nextInt(120), RANDOM.nextInt(120)));
                g.drawString(String.valueOf(text.charAt(i)), 14 + i * 24, 30);
            }
        } finally {
            g.dispose();
        }
        return image;
    }
}
