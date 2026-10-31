package com.sentinel.sentinel_x.config;

import org.junit.jupiter.api.Test;

import java.awt.image.BufferedImage;

import static org.assertj.core.api.Assertions.assertThat;

/** P1 安全审计：自绘验证码，SecureRandom + 固定尺寸。 */
class CaptchaGeneratorTest {

    @Test
    void textIsFourConfiguredChars() {
        CaptchaGenerator generator = new CaptchaGenerator();
        assertThat(generator.createText()).hasSize(4).matches("[0-9A-Z]{4}");
    }

    @Test
    void imageHasExpectedSize() {
        CaptchaGenerator generator = new CaptchaGenerator();
        BufferedImage image = generator.createImage(generator.createText());
        assertThat(image.getWidth()).isEqualTo(120);
        assertThat(image.getHeight()).isEqualTo(40);
    }

    @Test
    void textIsNotPredictableConstant() {
        CaptchaGenerator generator = new CaptchaGenerator();
        long distinct = java.util.stream.IntStream.range(0, 50)
                .mapToObj(i -> generator.createText())
                .distinct()
                .count();
        assertThat(distinct).isGreaterThan(1);
    }

    @Test
    void imageIsPngRenderable() throws Exception {
        CaptchaGenerator generator = new CaptchaGenerator();
        BufferedImage image = generator.createImage(generator.createText());
        java.io.ByteArrayOutputStream out = new java.io.ByteArrayOutputStream();
        assertThat(javax.imageio.ImageIO.write(image, "png", out)).isTrue();
        assertThat(out.size()).isGreaterThan(100);
    }
}
