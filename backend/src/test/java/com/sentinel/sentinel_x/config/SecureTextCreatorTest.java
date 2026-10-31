package com.sentinel.sentinel_x.config;

import com.google.code.kaptcha.util.Config;
import org.junit.jupiter.api.Test;

import java.util.Properties;

import static org.assertj.core.api.Assertions.assertThat;

/** P1/安全审计：验证码文本使用配置长度/字符集。 */
class SecureTextCreatorTest {

    @Test
    void generatesConfiguredLengthAndCharset() {
        Properties props = new Properties();
        props.setProperty("kaptcha.textproducer.char.length", "6");
        props.setProperty("kaptcha.textproducer.char.string", "ABC123");
        SecureTextCreator creator = new SecureTextCreator();
        creator.setConfig(new Config(props));

        String text = creator.getText();
        assertThat(text).hasSize(6);
        assertThat(text).matches("[ABC123]{6}");
    }

    @Test
    void kaptchaConfigUsesSecureProducer() {
        String text = new KaptchaConfig().captchaProducer().createText();
        assertThat(text).hasSize(4).matches("[0-9A-Z]{4}");
    }
}
